"""Deterministic AST + semantic mutation engine, differential fuzzing judge, and Counterexample Arena."""

from __future__ import annotations

import ast
import io
import json
import re
import tokenize
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from forgebench.domain.canonical import canonical_json_str, sha256_bytes
from forgebench.domain.models import (
    ArtifactVisibility,
    EnvironmentSpec,
    ExecutionReport,
    GateOutcome,
    GateStatus,
    MutantRecord,
    MutantStatus,
    TaskContract,
    utc_now_iso,
)
from forgebench.domain.policy import QualityPolicy
from forgebench.evaluation.runner_client import RunnerClient
from forgebench.model_gateway import SemanticMutantProposal
from forgebench.persistence.db import Database
from forgebench.quality.diff import apply_patch_safely, build_unified_diff, parse_unified_diff
from runner.protocol import ExecutionRequest, ResourceLimits

TOKEN_WORD_RE = re.compile(r"[a-z0-9_]+")
COUNTEREXAMPLE_MARKER = "FORGEBENCH_COUNTEREXAMPLE:"
EQUIVALENT_MARKER = "FORGEBENCH_EQUIVALENT_PROBED:"


@dataclass(frozen=True)
class MutantCandidate:
    operator_kind: str
    operator_name: str
    requirement_id: str
    critical: bool
    path: str
    line_start: int
    description: str
    mutated_source: str
    witness_summary: str
    repair_test_addition: str | None = None
    enclosing_function: str | None = None


def _find_enclosing_public_function(source: str, line_no: int) -> str | None:
    """Return the enclosing top-level public function name for line_no, if any."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    for node in tree.body:
        if (
            isinstance(node, ast.FunctionDef)
            and not node.name.startswith("_")
            and node.lineno <= line_no <= (node.end_lineno or node.lineno)
        ):
            return node.name
    return None


def _attribute_requirement(
    rel_path: str,
    line_no: int,
    lines: list[str],
    enclosing_fn: str | None,
    contract: TaskContract,
) -> str:
    """Map a structural mutant at rel_path:line_no to the best-matching contract requirement ID."""
    if len(contract.requirements) == 1:
        return contract.requirements[0].id
    window_start = max(0, line_no - 3)
    window_end = min(len(lines), line_no + 2)
    context_text = " ".join(lines[window_start:window_end])
    if enclosing_fn:
        context_text += f" {enclosing_fn}"
    ctx_tokens = {w for w in TOKEN_WORD_RE.findall(context_text.lower()) if len(w) >= 3}

    best_req = contract.requirements[0].id
    best_score = -1
    for req in contract.requirements:
        score = 0
        ev_text = " ".join(req.evidence).lower()
        if rel_path.lower() in ev_text:
            score += 2
        if enclosing_fn and enclosing_fn.lower() in (
            ev_text + " " + req.behavior.lower() + " " + req.oracle.lower()
        ):
            score += 6
        req_tokens = {
            w
            for w in TOKEN_WORD_RE.findall(f"{req.behavior} {req.oracle} {ev_text}".lower())
            if len(w) >= 3
        }
        score += len(ctx_tokens & req_tokens)
        if score > best_score:
            best_score = score
            best_req = req.id
    return best_req


def generate_ast_structural_mutants(
    patched_snapshot_dir: Path,
    ref_patch_text: str,
    contract: TaskContract,
    *,
    max_mutants: int = 12,
) -> list[MutantCandidate]:
    """Generate deterministic structural mutants (18+ operators) attributed per requirement."""
    file_patches = parse_unified_diff(ref_patch_text)
    mutants: list[MutantCandidate] = []
    seen_sources: set[tuple[str, str]] = set()

    token_swaps: dict[tuple[int, str], tuple[str, str]] = {
        (tokenize.OP, ">="): ("boundary_gte_gt", ">"),
        (tokenize.OP, "<="): ("boundary_lte_lt", "<"),
        (tokenize.OP, ">"): ("boundary_gt_gte", ">="),
        (tokenize.OP, "<"): ("boundary_lt_lte", "<="),
        (tokenize.OP, "=="): ("eq_to_neq", "!="),
        (tokenize.OP, "!="): ("neq_to_eq", "=="),
        (tokenize.NAME, "and"): ("bool_and_or", "or"),
        (tokenize.NAME, "or"): ("bool_or_and", "and"),
        (tokenize.OP, "+"): ("arith_add_sub", "-"),
        (tokenize.OP, "-"): ("arith_sub_add", "+"),
        (tokenize.OP, "*"): ("arith_mul_floordiv", "//"),
        (tokenize.OP, "/"): ("arith_div_mul", "*"),
        (tokenize.NAME, "True"): ("bool_true_false", "False"),
        (tokenize.NAME, "False"): ("bool_false_true", "True"),
        (tokenize.NUMBER, "0"): ("const_zero_one", "1"),
        (tokenize.NUMBER, "1"): ("const_one_zero", "0"),
    }

    for fp in file_patches:
        rel_path = fp.target_path
        if not rel_path.endswith(".py"):
            continue
        full_path = patched_snapshot_dir / rel_path
        if not full_path.is_file():
            continue
        source = full_path.read_text(encoding="utf-8")
        lines = source.splitlines()
        added_lines = fp.added_line_numbers
        if not added_lines:
            continue

        def _try_add(
            line_no: int,
            op_name: str,
            new_line: str,
            desc_detail: str,
            *,
            _rel_path: str = rel_path,
            _source: str = source,
            _lines: list[str] = lines,
        ) -> bool:
            mutated_lines = list(_lines)
            mutated_lines[line_no - 1] = new_line
            mutated_src = "\n".join(mutated_lines) + "\n"
            if (_rel_path, mutated_src) in seen_sources:
                return False
            try:
                ast.parse(mutated_src)
            except SyntaxError:
                return False
            seen_sources.add((_rel_path, mutated_src))
            enclosing_fn = _find_enclosing_public_function(_source, line_no)
            req_id = _attribute_requirement(_rel_path, line_no, _lines, enclosing_fn, contract)
            mutants.append(
                MutantCandidate(
                    operator_kind="structural",
                    operator_name=op_name,
                    requirement_id=req_id,
                    critical=False,
                    path=_rel_path,
                    line_start=line_no,
                    description=f"AST mutation on {_rel_path}:{line_no}: {desc_detail}",
                    mutated_source=mutated_src,
                    witness_summary=(
                        f"Structural operator {op_name} alters branch/calculation on {_rel_path}:{line_no}."
                    ),
                    enclosing_function=enclosing_fn,
                )
            )
            return True

        try:
            tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
        except (tokenize.TokenError, IndentationError):
            continue

        # 1. Token-level relational, boolean, arithmetic, and constant mutations.
        for idx, tok in enumerate(tokens):
            line_no = tok.start[0]
            if line_no not in added_lines or line_no < 1 or line_no > len(lines):
                continue
            if tok.start[0] != tok.end[0]:
                continue
            orig_line = lines[line_no - 1]
            stripped = orig_line.strip()
            if not stripped or stripped.startswith(
                ("#", "def ", "class ", "import ", "from ", '"""', "'''")
            ):
                continue

            col_start = tok.start[1]
            col_end = tok.end[1]

            # Special multi-token operators: `not in` / `in` (excluding `for x in`), `is not` / `is`, unary `not`.
            if tok.type == tokenize.NAME and tok.string == "not":
                next_tok = tokens[idx + 1] if idx + 1 < len(tokens) else None
                if next_tok and next_tok.type == tokenize.NAME and next_tok.string == "in":
                    new_line = orig_line[:col_start] + "in" + orig_line[next_tok.end[1] :]
                    _try_add(line_no, "membership_not_in_to_in", new_line, "not in -> in")
                elif stripped.startswith(("if not ", "elif not ", "return not ")):
                    new_line = orig_line[:col_start] + orig_line[col_end:].lstrip(" ")
                    _try_add(line_no, "unary_drop_not", new_line, "drop unary not")
                if len(mutants) >= max_mutants:
                    return mutants
                continue

            if tok.type == tokenize.NAME and tok.string == "in" and not stripped.startswith("for "):
                prev_tok = tokens[idx - 1] if idx > 0 else None
                if prev_tok is None or prev_tok.string != "not":
                    new_line = orig_line[:col_start] + "not in" + orig_line[col_end:]
                    _try_add(line_no, "membership_in_to_not_in", new_line, "in -> not in")
                    if len(mutants) >= max_mutants:
                        return mutants
                continue

            if tok.type == tokenize.NAME and tok.string == "is":
                next_tok = tokens[idx + 1] if idx + 1 < len(tokens) else None
                if next_tok and next_tok.type == tokenize.NAME and next_tok.string == "not":
                    new_line = orig_line[:col_start] + "is" + orig_line[next_tok.end[1] :]
                    _try_add(line_no, "identity_is_not_to_is", new_line, "is not -> is")
                else:
                    new_line = orig_line[:col_start] + "is not" + orig_line[col_end:]
                    _try_add(line_no, "identity_is_to_is_not", new_line, "is -> is not")
                if len(mutants) >= max_mutants:
                    return mutants
                continue

            swap = token_swaps.get((tok.type, tok.string))
            if swap is None:
                continue
            op_name, repl_tok = swap
            new_line = orig_line[:col_start] + repl_tok + orig_line[col_end:]
            _try_add(line_no, op_name, new_line, f"{tok.string} -> {repl_tok}")
            if len(mutants) >= max_mutants:
                return mutants

        # 2. Return-value mutation: `return <non-None expr>` -> `return None`.
        for line_no in sorted(added_lines):
            if len(mutants) >= max_mutants:
                return mutants
            if line_no < 1 or line_no > len(lines):
                continue
            orig_line = lines[line_no - 1]
            stripped = orig_line.strip()
            if stripped.startswith("return ") and stripped != "return None":
                indent = orig_line[: len(orig_line) - len(orig_line.lstrip(" "))]
                _try_add(
                    line_no, "return_none", f"{indent}return None", f"{stripped} -> return None"
                )
    return mutants


def build_semantic_mutant_candidates(
    patched_snapshot_dir: Path,
    proposals: list[SemanticMutantProposal],
) -> list[MutantCandidate]:
    """Materialize adversary semantic defect proposals onto Reference A patched source."""
    candidates: list[MutantCandidate] = []
    for prop in proposals:
        full_path = patched_snapshot_dir / prop.path
        if not full_path.is_file():
            continue
        source = full_path.read_text(encoding="utf-8")
        if prop.find not in source:
            continue
        idx = source.find(prop.find)
        line_no = source[:idx].count("\n") + 1
        mutated_src = source.replace(prop.find, prop.replace, 1)
        enclosing_fn = _find_enclosing_public_function(source, line_no)
        candidates.append(
            MutantCandidate(
                operator_kind="semantic",
                operator_name=prop.operator_name,
                requirement_id=prop.requirement_id,
                critical=prop.critical,
                path=prop.path,
                line_start=line_no,
                description=prop.description,
                mutated_source=mutated_src,
                witness_summary=prop.witness,
                repair_test_addition=prop.repair_test_addition,
                enclosing_function=enclosing_fn,
            )
        )
    return candidates


def _module_import_name(rel_path: str) -> str:
    """Derive Python import dotted path from repository-relative file path."""
    clean = rel_path.replace("\\", "/")
    if clean.startswith("src/"):
        clean = clean[4:]
    if clean.endswith("/__init__.py"):
        clean = clean[: -len("/__init__.py")]
    elif clean.endswith(".py"):
        clean = clean[:-3]
    return clean.replace("/", ".")


def _build_differential_probe_test(
    *,
    rel_path: str,
    alt_rel_path: str,
    func_name: str,
    seed: int = 42,
) -> str:
    """Generate an isolated Hypothesis differential probe script comparing two module variants."""
    mod_import = _module_import_name(rel_path)
    return f"""import importlib.util
import inspect
import json
from pathlib import Path
from hypothesis import given, settings, strategies as st

_TESTED = 0
_COUNTEREXAMPLE = None

def _load_mod(path_str: str, mod_name: str):
    spec = importlib.util.spec_from_file_location(mod_name, path_str)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

def _strategy_for(param: inspect.Parameter):
    ann = str(param.annotation)
    if "bool" in ann:
        return st.booleans()
    if "int" in ann:
        return st.integers(min_value=-50, max_value=50)
    if "float" in ann:
        return st.floats(min_value=-50.0, max_value=50.0, allow_nan=False, allow_infinity=False)
    if "bytes" in ann:
        return st.binary(max_size=16)
    if "str" in ann:
        return st.text(alphabet="abc0123_-= ", max_size=16)
    if "list" in ann or "Sequence" in ann or "Iterable" in ann:
        return st.lists(st.integers(min_value=-10, max_value=10), max_size=6)
    if "dict" in ann or "Mapping" in ann:
        return st.dictionaries(st.text(alphabet="abc", min_size=1, max_size=4), st.integers(-5, 5), max_size=4)
    return st.one_of(
        st.integers(min_value=-10, max_value=10),
        st.text(alphabet="ab01= ", max_size=10),
        st.lists(st.integers(min_value=-5, max_value=5), max_size=5),
        st.none(),
    )

def _call_outcome(fn, args):
    try:
        res = fn(*args)
        if hasattr(res, "__iter__") and not isinstance(res, (str, bytes, list, dict, tuple, set)):
            res = list(res)
        return ("OK", repr(res))
    except Exception as exc:
        return ("EXC", type(exc).__name__)

def test_differential_probe():
    global _TESTED, _COUNTEREXAMPLE
    root = Path.cwd()
    mod_a = _load_mod(str(root / {rel_path!r}), "_fb_diff_ref")
    mod_b = _load_mod(str(root / {alt_rel_path!r}), "_fb_diff_alt")
    fn_a = getattr(mod_a, {func_name!r}, None)
    fn_b = getattr(mod_b, {func_name!r}, None)
    if not callable(fn_a) or not callable(fn_b):
        print("{EQUIVALENT_MARKER}" + json.dumps({{"tested": 0, "reason": "not_callable"}}))
        return
    sig = inspect.signature(fn_a)
    params = [
        p for p in sig.parameters.values()
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    if not params or len(params) > 4:
        print("{EQUIVALENT_MARKER}" + json.dumps({{"tested": 0, "reason": "unsupported_arity"}}))
        return
    # Skip parameters whose annotation suggests custom domain objects not representable by primitive strategies.
    strat_list = [_strategy_for(p) for p in params]
    combo = st.tuples(*strat_list)

    @settings(max_examples=40, derandomize=True, database=None, deadline=None)
    @given(combo)
    def _run(args):
        global _TESTED, _COUNTEREXAMPLE
        if _COUNTEREXAMPLE is not None:
            return
        out_a = _call_outcome(fn_a, args)
        out_b = _call_outcome(fn_b, args)
        _TESTED += 1
        if out_a != out_b:
            _COUNTEREXAMPLE = {{
                "module_import": {mod_import!r},
                "func_name": {func_name!r},
                "args_repr": repr(args),
                "ref_outcome": list(out_a),
                "alt_outcome": list(out_b),
            }}

    _run()
    if _COUNTEREXAMPLE is not None:
        print("{COUNTEREXAMPLE_MARKER}" + json.dumps(_COUNTEREXAMPLE))
        raise AssertionError("Differential divergence discovered")
    print("{EQUIVALENT_MARKER}" + json.dumps({{"tested": _TESTED}}))
"""


def _synthesize_deterministic_arena_test(
    ce: dict[str, object], op_name: str, req_id: str
) -> str | None:
    """Compile a proven differential counterexample into a standalone pytest regression test (0 LLM calls)."""
    mod_import = str(ce.get("module_import") or "").strip()
    func_name = str(ce.get("func_name") or "").strip()
    args_repr = str(ce.get("args_repr") or "").strip()
    ref_out = ce.get("ref_outcome")
    if (
        not mod_import
        or not func_name
        or not args_repr
        or not isinstance(ref_out, list)
        or len(ref_out) != 2
    ):
        return None
    safe_slug = re.sub(r"[^a-z0-9_]+", "_", f"{req_id}_{op_name}".lower()).strip("_")
    kind, val_repr = str(ref_out[0]), str(ref_out[1])
    if kind == "EXC":
        # Guard against non-builtin exception names that would fail NameError unless imported.
        if val_repr not in {
            "ValueError",
            "TypeError",
            "KeyError",
            "IndexError",
            "ZeroDivisionError",
            "RuntimeError",
            "OverflowError",
        }:
            return None
        test_code = (
            f"def test_arena_diff_{safe_slug}():\n"
            f"    import pytest\n"
            f"    from {mod_import} import {func_name}\n"
            f"    with pytest.raises({val_repr}):\n"
            f"        {func_name}(*{args_repr})\n"
        )
    else:
        # Ensure expected result repr is literal-evaluable before emitting test code.
        try:
            ast.literal_eval(val_repr)
            ast.literal_eval(args_repr)
        except (ValueError, SyntaxError):
            return None
        test_code = (
            f"def test_arena_diff_{safe_slug}():\n"
            f"    from {mod_import} import {func_name}\n"
            f"    res = {func_name}(*{args_repr})\n"
            f"    if hasattr(res, '__iter__') and not isinstance(res, (str, bytes, list, dict, tuple, set)):\n"
            f"        res = list(res)\n"
            f"    assert res == {val_repr}\n"
        )
    try:
        ast.parse(test_code)
    except SyntaxError:
        return None
    return test_code


def _extract_marker_json(text: str, marker: str) -> dict[str, object] | None:
    for line in text.splitlines():
        if marker in line:
            raw = line.split(marker, 1)[1].strip()
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                continue
    return None


def _probe_surviving_mutant_differential(
    *,
    patched_dir: Path,
    cand: MutantCandidate,
    env_spec: EnvironmentSpec,
    runner_client: RunnerClient,
    limits: ResourceLimits,
) -> tuple[
    Literal["empirically_undetected", "counterexample", "inconclusive"], str | None, str | None
]:
    """Run isolated Hypothesis differential fuzzing comparing Reference A vs a surviving mutant."""
    if not cand.enclosing_function or not cand.path.endswith(".py"):
        return "inconclusive", None, None
    alt_rel = "_forgebench_mut_variant.py"
    probe_rel = "_forgebench_diff_probe.py"
    probe_code = _build_differential_probe_test(
        rel_path=cand.path,
        alt_rel_path=alt_rel,
        func_name=cand.enclosing_function,
    )
    probe_limits = ResourceLimits(
        timeout_seconds=min(10, limits.timeout_seconds),
        memory_mb=limits.memory_mb,
        cpu_count=limits.cpu_count,
        pid_limit=limits.pid_limit,
        max_log_bytes=limits.max_log_bytes,
    )
    req = ExecutionRequest(
        snapshot_dir=patched_dir,
        test_argv=[env_spec.test_argv[0], "-m", "pytest", "-s", probe_rel],
        extra_files={
            alt_rel: cand.mutated_source,
            probe_rel: probe_code,
        },
        limits=probe_limits,
        isolation_mode=env_spec.isolation_mode,
        env_id=env_spec.id,
        seed=42,
    )
    rep = runner_client.runner.execute(req)
    combined = rep.stdout_excerpt + "\n" + rep.stderr_excerpt
    ce = _extract_marker_json(combined, COUNTEREXAMPLE_MARKER)
    if ce is not None:
        witness = (
            f"Differential fuzzer proved non-equivalence on {ce.get('func_name')}{ce.get('args_repr')}: "
            f"ref={ce.get('ref_outcome')} vs mutant={ce.get('alt_outcome')}"
        )
        synth_test = _synthesize_deterministic_arena_test(
            ce, cand.operator_name, cand.requirement_id
        )
        return "counterexample", witness, synth_test
    eq = _extract_marker_json(combined, EQUIVALENT_MARKER)
    if eq is not None and rep.exit_code == 0 and not rep.infra_error and not rep.timed_out:
        tested_raw = eq.get("tested", 0)
        tested = int(tested_raw) if isinstance(tested_raw, (int, float)) else 0
        if tested >= 25:
            return (
                "empirically_undetected",
                f"Empirically undetected by differential Hypothesis probe across {tested} generated inputs on {cand.enclosing_function}() (NOT proven mathematically equivalent).",
                None,
            )
    return "inconclusive", None, None


def run_differential_reference_probe(
    *,
    base_snapshot_dir: Path,
    ref_a_patch: str,
    ref_b_patch: str,
    contract: TaskContract,
    env_spec: EnvironmentSpec,
    runner_client: RunnerClient,
    policy: QualityPolicy,
) -> dict[str, object]:
    """Differentially fuzz Reference A vs Reference B on modified public functions to detect contract ambiguity."""
    import shutil
    import tempfile

    stage = Path(tempfile.mkdtemp(prefix="forgebench_refdiff_"))
    try:
        dir_a = stage / "ref_a"
        dir_b = stage / "ref_b"
        shutil.copytree(
            base_snapshot_dir,
            dir_a,
            ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache"),
        )
        if contract.mutated_base_patch:
            apply_patch_safely(dir_a, contract.mutated_base_patch, allow_test_edits=False)
        shutil.copytree(dir_a, dir_b)
        apply_patch_safely(
            dir_a, ref_a_patch, allowed_paths=contract.allowed_paths, allow_test_edits=False
        )
        apply_patch_safely(
            dir_b, ref_b_patch, allowed_paths=contract.allowed_paths, allow_test_edits=False
        )

        # Find public functions touched by Reference A.
        targets: list[tuple[str, str]] = []
        for fp in parse_unified_diff(ref_a_patch):
            if not fp.target_path.endswith(".py"):
                continue
            fpath = dir_a / fp.target_path
            if not fpath.is_file():
                continue
            src = fpath.read_text(encoding="utf-8")
            seen_fns: set[str] = set()
            for ln in sorted(fp.added_line_numbers):
                fn = _find_enclosing_public_function(src, ln)
                if fn and fn not in seen_fns:
                    seen_fns.add(fn)
                    targets.append((fp.target_path, fn))

        limits = ResourceLimits(
            timeout_seconds=min(10, policy.budgets.execution_timeout_seconds),
            memory_mb=policy.budgets.execution_memory_mb,
            cpu_count=policy.budgets.execution_cpu_count,
            pid_limit=policy.budgets.execution_pid_limit,
            max_log_bytes=policy.budgets.max_log_bytes,
        )
        for rel_path, fn_name in targets[:3]:
            b_file = dir_b / rel_path
            if not b_file.is_file():
                continue
            alt_rel = "_forgebench_ref_b_variant.py"
            probe_rel = "_forgebench_ref_diff_probe.py"
            probe_code = _build_differential_probe_test(
                rel_path=rel_path,
                alt_rel_path=alt_rel,
                func_name=fn_name,
            )
            req = ExecutionRequest(
                snapshot_dir=dir_a,
                test_argv=[env_spec.test_argv[0], "-m", "pytest", "-s", probe_rel],
                extra_files={
                    alt_rel: b_file.read_text(encoding="utf-8"),
                    probe_rel: probe_code,
                },
                limits=limits,
                isolation_mode=env_spec.isolation_mode,
                env_id=env_spec.id,
                seed=42,
            )
            rep = runner_client.runner.execute(req)
            ce = _extract_marker_json(
                rep.stdout_excerpt + "\n" + rep.stderr_excerpt, COUNTEREXAMPLE_MARKER
            )
            if ce is not None:
                return {"diverged": True, "counterexample": ce}
        return {"diverged": False, "probed_functions": [f"{p}:{fn}" for p, fn in targets[:3]]}
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def evaluate_mutants(
    *,
    task_id: str,
    task_version: int,
    base_snapshot_dir: Path,
    ref_a_patch: str,
    qa_test_path: str,
    qa_test_code: str,
    env_spec: EnvironmentSpec,
    contract: TaskContract,
    semantic_proposals: list[SemanticMutantProposal],
    runner_client: RunnerClient,
    policy: QualityPolicy,
    db: Database,
    mutated_base_patch: str | None = None,
    enable_differential_probe: bool = False,
) -> tuple[list[MutantRecord], dict[str, MutantCandidate]]:
    """Run semantic + structural mutants in isolated workspaces and classify each accurately."""
    import shutil
    import tempfile

    ref_stage = Path(tempfile.mkdtemp(prefix="forgebench_mutref_"))
    try:
        shutil.copytree(
            base_snapshot_dir,
            ref_stage / "repo",
            ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache"),
        )
        patched_dir = ref_stage / "repo"
        if mutated_base_patch:
            apply_patch_safely(patched_dir, mutated_base_patch, allow_test_edits=False)
        apply_patch_safely(
            patched_dir, ref_a_patch, allowed_paths=contract.allowed_paths, allow_test_edits=False
        )

        semantic_cands = build_semantic_mutant_candidates(patched_dir, semantic_proposals)
        remaining_budget = max(
            0, policy.certification.target_eligible_mutants - len(semantic_cands)
        )
        structural_max = (
            min(max(remaining_budget, 2), 4)
            if len(semantic_cands) >= 3
            else min(max(remaining_budget, policy.certification.min_eligible_mutants, 6), 10)
        )
        structural_cands = generate_ast_structural_mutants(
            patched_dir,
            ref_a_patch,
            contract,
            max_mutants=structural_max,
        )
        all_candidates = semantic_cands + structural_cands

        records: list[MutantRecord] = []
        candidate_map: dict[str, MutantCandidate] = {}
        limits = ResourceLimits(
            timeout_seconds=min(30, policy.budgets.execution_timeout_seconds),
            memory_mb=policy.budgets.execution_memory_mb,
            cpu_count=policy.budgets.execution_cpu_count,
            pid_limit=policy.budgets.execution_pid_limit,
            max_log_bytes=policy.budgets.max_log_bytes,
        )

        def _eval_candidate(cand: MutantCandidate) -> tuple[str, MutantCandidate, MutantRecord]:
            mutant_id = str(uuid.uuid4())
            orig_src = (patched_dir / cand.path).read_text(encoding="utf-8")
            mutant_diff = build_unified_diff(cand.path, orig_src, cand.mutated_source)
            patch_hash = sha256_bytes(mutant_diff.encode("utf-8"))
            op_kind: Literal["structural", "semantic"] = (
                "semantic" if cand.operator_kind == "semantic" else "structural"
            )

            try:
                ast.parse(cand.mutated_source)
            except SyntaxError:
                return (
                    mutant_id,
                    cand,
                    MutantRecord(
                        id=mutant_id,
                        task_id=task_id,
                        task_version=task_version,
                        operator_kind=op_kind,
                        operator_name=cand.operator_name,
                        requirement_id=cand.requirement_id,
                        critical=cand.critical,
                        path=cand.path,
                        line_start=cand.line_start,
                        description=cand.description,
                        patch_hash=patch_hash,
                        status=MutantStatus.INVALID,
                        eligible=False,
                        witness_summary="Mutant failed Python syntax compilation.",
                    ),
                )

            if not mutant_diff.strip():
                return (
                    mutant_id,
                    cand,
                    MutantRecord(
                        id=mutant_id,
                        task_id=task_id,
                        task_version=task_version,
                        operator_kind=op_kind,
                        operator_name=cand.operator_name,
                        requirement_id=cand.requirement_id,
                        critical=cand.critical,
                        path=cand.path,
                        line_start=cand.line_start,
                        description=cand.description,
                        patch_hash=patch_hash,
                        status=MutantStatus.EQUIVALENT,
                        eligible=False,
                        witness_summary="Mutant produced no code difference from Reference A.",
                    ),
                )

            report = _run_mutant_once(
                patched_dir=patched_dir,
                cand=cand,
                qa_test_path=qa_test_path,
                qa_test_code=qa_test_code,
                env_spec=env_spec,
                runner_client=runner_client,
                limits=limits,
                task_id=task_id,
                task_version=task_version,
                patch_hash=patch_hash,
            )

            verified_runs = 1
            status, eligible, killing = _classify_mutant_report(report)

            if status == MutantStatus.INCONCLUSIVE:
                second = _run_mutant_once(
                    patched_dir=patched_dir,
                    cand=cand,
                    qa_test_path=qa_test_path,
                    qa_test_code=qa_test_code,
                    env_spec=env_spec,
                    runner_client=runner_client,
                    limits=limits,
                    task_id=task_id,
                    task_version=task_version,
                    patch_hash=patch_hash,
                )
                verified_runs = 2
                status2, eligible2, killing2 = _classify_mutant_report(second)
                if status2 == status:
                    status, eligible, killing = status2, eligible2, killing2
                else:
                    status, eligible, killing = MutantStatus.INCONCLUSIVE, False, []

            witness = cand.witness_summary
            final_cand = cand
            if (
                enable_differential_probe
                and status == MutantStatus.SURVIVED
                and eligible
                and cand.repair_test_addition is None
            ):
                verdict, diff_witness, synth_test = _probe_surviving_mutant_differential(
                    patched_dir=patched_dir,
                    cand=cand,
                    env_spec=env_spec,
                    runner_client=runner_client,
                    limits=limits,
                )
                if verdict == "empirically_undetected" and diff_witness:
                    # Finite fuzzing never proves equivalence: retain SURVIVED (eligible=True) and record probe evidence.
                    witness = diff_witness
                elif verdict == "counterexample" and diff_witness:
                    witness = diff_witness
                    if synth_test:
                        final_cand = MutantCandidate(
                            operator_kind=cand.operator_kind,
                            operator_name=cand.operator_name,
                            requirement_id=cand.requirement_id,
                            critical=cand.critical,
                            path=cand.path,
                            line_start=cand.line_start,
                            description=cand.description,
                            mutated_source=cand.mutated_source,
                            witness_summary=diff_witness,
                            repair_test_addition=synth_test,
                            enclosing_function=cand.enclosing_function,
                        )

            return (
                mutant_id,
                final_cand,
                MutantRecord(
                    id=mutant_id,
                    task_id=task_id,
                    task_version=task_version,
                    operator_kind=op_kind,
                    operator_name=cand.operator_name,
                    requirement_id=cand.requirement_id,
                    critical=cand.critical,
                    path=cand.path,
                    line_start=cand.line_start,
                    description=cand.description,
                    patch_hash=patch_hash,
                    status=status,
                    eligible=eligible,
                    witness_summary=witness,
                    killing_tests=killing,
                    replay_verified_count=verified_runs,
                ),
            )

        max_workers = max(1, policy.budgets.max_parallel_runner_jobs)
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            for mid, cand_obj, rec in pool.map(_eval_candidate, all_candidates):
                candidate_map[mid] = cand_obj
                records.append(rec)

        _persist_mutants(db, task_id, task_version, records)
        return records, candidate_map
    finally:
        shutil.rmtree(ref_stage, ignore_errors=True)


def _run_mutant_once(
    *,
    patched_dir: Path,
    cand: MutantCandidate,
    qa_test_path: str,
    qa_test_code: str,
    env_spec: EnvironmentSpec,
    runner_client: RunnerClient,
    limits: ResourceLimits,
    task_id: str,
    task_version: int,
    patch_hash: str,
) -> ExecutionReport:
    extra_files = {
        qa_test_path: qa_test_code,
        cand.path: cand.mutated_source,
    }
    req = ExecutionRequest(
        snapshot_dir=patched_dir,
        test_argv=[env_spec.test_argv[0], "-m", "pytest", qa_test_path],
        extra_files=extra_files,
        limits=limits,
        isolation_mode=env_spec.isolation_mode,
        env_id=env_spec.id,
        patch_hash=patch_hash,
        seed=42,
    )
    report, _ = runner_client.run_and_record(
        req,
        role=f"mutant:{cand.operator_name}",
        task_id=task_id,
        task_version=task_version,
        visibility=ArtifactVisibility.OPERATOR,
    )
    return report


def _classify_mutant_report(report: ExecutionReport) -> tuple[MutantStatus, bool, list[str]]:
    """Classify mutant strictly: infra/timeout is INCONCLUSIVE, import/setup crash is INVALID."""
    if report.timed_out or report.infra_error:
        return MutantStatus.INCONCLUSIVE, False, []
    if report.collected_count == 0 and report.exit_code != 0:
        return MutantStatus.INVALID, False, []

    setup_or_import_errors = [
        tc
        for tc in report.test_outcomes
        if tc.outcome == "error" or tc.failure_kind in {"import_error", "setup_error"}
    ]
    semantic_kills = [
        tc.node_id
        for tc in report.test_outcomes
        if tc.outcome == "failed" and tc.failure_kind in {"assertion", "other"}
    ]
    if semantic_kills:
        return MutantStatus.KILLED, True, sorted(semantic_kills)
    if setup_or_import_errors:
        return MutantStatus.INVALID, False, []
    return MutantStatus.SURVIVED, True, []


def summarize_mutation_records(records: list[MutantRecord]) -> dict[str, object]:
    killed = [m for m in records if m.status == MutantStatus.KILLED and m.eligible]
    survived = [m for m in records if m.status == MutantStatus.SURVIVED and m.eligible]
    invalid = [m for m in records if m.status == MutantStatus.INVALID]
    equivalent = [m for m in records if m.status == MutantStatus.EQUIVALENT]
    inconclusive = [m for m in records if m.status == MutantStatus.INCONCLUSIVE]

    eligible_total = len(killed) + len(survived)
    score = round(len(killed) / eligible_total, 4) if eligible_total > 0 else None
    critical_survived = [m.id for m in survived if m.critical]
    critical_inconclusive = [m.id for m in inconclusive if m.critical]

    by_req: dict[str, dict[str, int]] = {}
    for m in records:
        bucket = by_req.setdefault(m.requirement_id, {"killed": 0, "survived": 0, "excluded": 0})
        if m.status == MutantStatus.KILLED and m.eligible:
            bucket["killed"] += 1
        elif m.status == MutantStatus.SURVIVED and m.eligible:
            bucket["survived"] += 1
        else:
            bucket["excluded"] += 1

    return {
        "killed": len(killed),
        "survived": len(survived),
        "eligible": eligible_total,
        "mutation_score": score,
        "excluded": {
            "invalid": len(invalid),
            "equivalent": len(equivalent),
            "inconclusive": len(inconclusive),
        },
        "critical_survived": critical_survived,
        "critical_inconclusive": critical_inconclusive,
        "per_requirement": by_req,
    }


def check_g08_strength(records: list[MutantRecord], policy: QualityPolicy) -> GateOutcome:
    """Gate G08: verify eligible mutant count, mutation score threshold, and zero critical survivors."""
    summary = summarize_mutation_records(records)
    eligible = int(str(summary["eligible"]))
    score_raw = summary["mutation_score"]
    score = float(score_raw) if isinstance(score_raw, (int, float)) else 0.0
    crit_surv = summary["critical_survived"]
    crit_inc = summary["critical_inconclusive"]
    assert isinstance(crit_surv, list) and isinstance(crit_inc, list)

    issues: list[str] = []
    if eligible < policy.certification.min_eligible_mutants:
        issues.append(
            f"Only {eligible} eligible mutants (minimum {policy.certification.min_eligible_mutants})"
        )
    if score < policy.certification.min_mutation_score:
        issues.append(
            f"Mutation score {score} < required {policy.certification.min_mutation_score}"
        )
    if crit_surv:
        issues.append(f"{len(crit_surv)} critical eligible mutant(s) survived")
    if crit_inc:
        issues.append(f"{len(crit_inc)} critical mutant(s) remained inconclusive")

    passed = not issues
    return GateOutcome(
        gate_id="G08",
        name="strength",
        status=GateStatus.PASS if passed else GateStatus.FAIL,
        summary=(
            f"Mutation score {score:.2%} ({summary['killed']}/{eligible} eligible killed, 0 critical survivors)"
            if passed
            else "; ".join(issues)
        ),
        details=summary,
    )


def _persist_mutants(
    db: Database, task_id: str, task_version: int, records: list[MutantRecord]
) -> None:
    now = utc_now_iso()
    with db.transaction() as conn:
        conn.execute(
            "DELETE FROM mutations WHERE task_id = ? AND task_version = ?;",
            (task_id, task_version),
        )
        for rec in records:
            conn.execute(
                """
                INSERT INTO mutations (
                    id, task_id, task_version, operator_kind, operator_name, requirement_id,
                    critical, patch_hash, status, eligible, witness_summary, killing_tests_json,
                    payload_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    rec.id,
                    task_id,
                    task_version,
                    rec.operator_kind,
                    rec.operator_name,
                    rec.requirement_id,
                    1 if rec.critical else 0,
                    rec.patch_hash,
                    rec.status.value,
                    1 if rec.eligible else 0,
                    rec.witness_summary,
                    canonical_json_str(rec.killing_tests),
                    canonical_json_str(rec.model_dump(mode="json")),
                    now,
                ),
            )
