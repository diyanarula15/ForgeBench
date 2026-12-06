"""Certification gates G01-G07, AST fairness/test-quality audit, and normalized outcome helpers."""

from __future__ import annotations

import ast
import io
import keyword
import re
import tokenize

from forgebench.domain.canonical import sha256_bytes, sha256_json
from forgebench.domain.models import (
    EnvironmentSpec,
    ExecutionReport,
    GateOutcome,
    GateStatus,
    MutantRecord,
    MutantStatus,
    TaskCategory,
    TaskContract,
)
from forgebench.domain.policy import QualityPolicy
from forgebench.quality.diff import extract_python_semantic_tokens

PRIVATE_ATTR_RE = re.compile(r"^_[a-zA-Z0-9]")


def normalize_test_outcomes(report: ExecutionReport) -> dict[str, str]:
    """Return deterministic mapping of pytest node_id -> outcome for replay comparison."""
    return {
        item.node_id: item.outcome for item in sorted(report.test_outcomes, key=lambda t: t.node_id)
    }


def check_g01_environment(env: EnvironmentSpec) -> GateOutcome:
    ok = bool(env.lock_hash and env.test_argv and env.python_version)
    return GateOutcome(
        gate_id="G01",
        name="environment",
        status=GateStatus.PASS if ok else GateStatus.FAIL,
        summary=f"Pinned {env.adapter_version} on Python {env.python_version} ({env.assurance_label})",
        evidence_hashes=[env.baseline_report_hash],
        details={"lock_hash": env.lock_hash, "isolation_mode": env.isolation_mode.value},
    )


def check_g02_baseline(env: EnvironmentSpec, baseline_report: ExecutionReport) -> GateOutcome:
    passed = (
        env.baseline_passed
        and not baseline_report.infra_error
        and baseline_report.exit_code == 0
        and baseline_report.collected_count > 0
        and baseline_report.failed_count == 0
        and baseline_report.error_count == 0
    )
    return GateOutcome(
        gate_id="G02",
        name="baseline",
        status=GateStatus.PASS if passed else GateStatus.FAIL,
        summary=(
            f"Baseline passed ({baseline_report.passed_count}/{baseline_report.collected_count} tests)"
            if passed
            else f"Baseline failed (failed={baseline_report.failed_count}, errors={baseline_report.error_count})"
        ),
        evidence_hashes=[env.baseline_report_hash],
        details={
            "collected": baseline_report.collected_count,
            "passed": baseline_report.passed_count,
        },
    )


def check_g03_necessity(
    base_new_suite_report: ExecutionReport,
    base_report_hash: str,
    contract: TaskContract,
) -> GateOutcome:
    """Verify unchanged base (or mutated base for bug_repair) fails new tests for semantic reason."""
    if contract.category == TaskCategory.REFACTORING:
        ok = bool(contract.structural_oracle)
        return GateOutcome(
            gate_id="G03",
            name="necessity",
            status=GateStatus.PASS if ok else GateStatus.FAIL,
            summary="Declared structural oracle verified for refactoring task"
            if ok
            else "Missing structural oracle",
            evidence_hashes=[base_report_hash],
        )

    if base_new_suite_report.infra_error or base_new_suite_report.timed_out:
        return GateOutcome(
            gate_id="G03",
            name="necessity",
            status=GateStatus.FAIL,
            summary="Baseline check on new tests hit infrastructure error or timeout; not counted as meaningful failure.",
            evidence_hashes=[base_report_hash],
            details={"error_code": base_new_suite_report.error_code},
        )

    semantic_failures = [
        tc
        for tc in base_new_suite_report.test_outcomes
        if tc.outcome == "failed" and tc.failure_kind in {"assertion", "other"}
    ]
    # Also allow ImportError when contract explicitly introduces a brand-new public symbol in an existing module
    # (e.g., `from shop.pricing import calculate_bulk_discount`), provided it is not a SyntaxError.
    missing_public_symbol_failures = [
        tc
        for tc in base_new_suite_report.test_outcomes
        if tc.outcome in {"failed", "error"}
        and tc.failure_kind == "import_error"
        and "syntaxerror" not in tc.message.lower()
        and ("cannot import name" in tc.message.lower() or "has no attribute" in tc.message.lower())
    ]

    meaningful = semantic_failures or missing_public_symbol_failures
    passed = bool(meaningful) and base_new_suite_report.exit_code != 0
    return GateOutcome(
        gate_id="G03",
        name="necessity",
        status=GateStatus.PASS if passed else GateStatus.FAIL,
        summary=(
            f"Base fails new acceptance suite meaningfully ({len(meaningful)} fail-to-pass cases)"
            if passed
            else "Base did not fail new acceptance suite meaningfully (possible pre-existing feature or setup error)"
        ),
        evidence_hashes=[base_report_hash],
        details={
            "semantic_failures": [tc.node_id for tc in semantic_failures],
            "missing_public_symbol_failures": [tc.node_id for tc in missing_public_symbol_failures],
        },
    )


def check_g04_solvability(
    ref_results: dict[str, dict[str, tuple[ExecutionReport, str]]],
    policy: QualityPolicy,
) -> GateOutcome:
    """Verify at least min_independent_references pass both visible acceptance and frozen holdout."""
    passing_refs: list[str] = []
    evidence_hashes: list[str] = []
    details: dict[str, object] = {}

    for ref_name, reports in sorted(ref_results.items()):
        vis_report, vis_hash = reports["visible"]
        hold_report, hold_hash = reports["holdout"]
        evidence_hashes.extend([vis_hash, hold_hash])

        vis_ok = _report_all_passed(vis_report)
        hold_ok = (
            _report_all_passed(hold_report) if policy.certification.require_holdout_pass else True
        )
        details[ref_name] = {
            "visible_passed": vis_ok,
            "visible_counts": f"{vis_report.passed_count}/{vis_report.collected_count}",
            "holdout_passed": hold_ok,
            "holdout_counts": f"{hold_report.passed_count}/{hold_report.collected_count}",
        }
        if vis_ok and hold_ok:
            passing_refs.append(ref_name)

    needed = policy.certification.min_independent_references
    passed = len(passing_refs) >= needed
    return GateOutcome(
        gate_id="G04",
        name="solvability",
        status=GateStatus.PASS if passed else GateStatus.FAIL,
        summary=(
            f"{len(passing_refs)}/{needed} independent references passed visible and holdout suites"
            if passed
            else f"Only {len(passing_refs)}/{needed} independent references passed visible and holdout suites"
        ),
        evidence_hashes=evidence_hashes,
        details={"passing_references": passing_refs, "per_reference": details},
    )


def check_g05_regression(
    baseline_test_ids: list[str],
    ref_regression_results: dict[str, tuple[ExecutionReport, str]],
) -> GateOutcome:
    """Verify all pre-existing baseline tests still collect and pass with zero skips or regressions."""
    expected = set(baseline_test_ids)
    failures: dict[str, object] = {}
    evidence_hashes: list[str] = []

    for ref_name, (report, rhash) in sorted(ref_regression_results.items()):
        evidence_hashes.append(rhash)
        outcomes = normalize_test_outcomes(report)
        missing = sorted(expected - set(outcomes.keys()))
        non_passing = sorted(tid for tid in expected if outcomes.get(tid) != "passed")
        if missing or non_passing or report.infra_error:
            failures[ref_name] = {
                "missing_ids": missing,
                "non_passing_ids": non_passing,
                "infra_error": report.infra_error,
            }

    passed = not failures and bool(ref_regression_results)
    return GateOutcome(
        gate_id="G05",
        name="regression",
        status=GateStatus.PASS if passed else GateStatus.FAIL,
        summary=(
            f"All {len(expected)} baseline tests preserved across {len(ref_regression_results)} references"
            if passed
            else f"Baseline regression or test deselection detected in {sorted(failures.keys())}"
        ),
        evidence_hashes=evidence_hashes,
        details={"baseline_count": len(expected), "failures": failures},
    )


class _AlphaRenameTransformer(ast.NodeTransformer):
    """Alpha-rename local bindings and parameter names while preserving public API and control flow."""

    def __init__(self) -> None:
        self._map: dict[str, str] = {}
        self._bound: set[str] = set()

    def _slot(self, name: str) -> str:
        if name not in self._map:
            self._map[name] = f"_v{len(self._map)}"
        return self._map[name]

    def _bind_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> ast.AST:
        if (
            node.body
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
            and isinstance(node.body[0].value.value, str)
        ):
            node.body = node.body[1:]
        for arg in (
            *node.args.posonlyargs,
            *node.args.args,
            *node.args.kwonlyargs,
            *([node.args.vararg] if node.args.vararg else []),
            *([node.args.kwarg] if node.args.kwarg else []),
        ):
            if arg.arg not in {"self", "cls"}:
                self._bound.add(arg.arg)
                arg.arg = self._slot(arg.arg)
        for child in ast.walk(node):
            if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
                self._bound.add(child.id)
            elif isinstance(child, ast.ExceptHandler) and child.name:
                self._bound.add(child.name)
                child.name = self._slot(child.name)
        self.generic_visit(node)
        return node

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        return self._bind_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
        return self._bind_function(node)

    def visit_Name(self, node: ast.Name) -> ast.AST:
        if node.id in self._bound:
            node.id = self._slot(node.id)
        return node


def _alpha_normalize_patch_structure(patch_text: str) -> str:
    """Canonicalize added Python lines by alpha-renaming local identifiers so variable renaming cannot pass G06."""
    added_lines: list[str] = []
    for raw in patch_text.splitlines():
        if raw.startswith("+++") or raw.startswith("---"):
            continue
        if raw.startswith("+"):
            added_lines.append(raw[1:])
    added_src = "\n".join(added_lines)
    if not added_src.strip():
        return ""
    non_empty = [ln for ln in added_lines if ln.strip()]
    min_indent = min((len(ln) - len(ln.lstrip(" ")) for ln in non_empty), default=0)
    dedented = "\n".join(ln[min_indent:] if len(ln) >= min_indent else ln for ln in added_lines)
    try:
        tree = ast.parse(dedented)
        return ast.dump(_AlphaRenameTransformer().visit(tree), include_attributes=False)
    except SyntaxError:
        pass
    builtins_set = (
        frozenset(dir(__builtins__))
        if not isinstance(__builtins__, dict)
        else frozenset(__builtins__.keys())
    )
    mapping: dict[str, str] = {}
    out: list[str] = []
    prev_tok = ""
    try:
        for tok in tokenize.generate_tokens(io.StringIO(added_src).readline):
            if tok.type in {
                tokenize.COMMENT,
                tokenize.NL,
                tokenize.NEWLINE,
                tokenize.INDENT,
                tokenize.DEDENT,
                tokenize.ENDMARKER,
                tokenize.ENCODING,
            }:
                continue
            if tok.type == tokenize.NAME:
                name = tok.string
                if keyword.iskeyword(name) or name in builtins_set or prev_tok == ".":
                    out.append(name)
                else:
                    if name not in mapping:
                        mapping[name] = f"_v{len(mapping)}"
                    out.append(mapping[name])
            else:
                out.append(tok.string)
            prev_tok = tok.string
    except (tokenize.TokenError, IndentationError):
        return ""
    return " ".join(out)


def check_g06_fairness(
    qa_test_code: str,
    ref_a_patch: str,
    ref_b_patch: str,
    contract: TaskContract,
) -> GateOutcome:
    """Detect implementation-private assertions in QA tests and confirm Reference A/B structural independence."""
    private_refs = find_private_symbol_assertions(qa_test_code, contract)
    identical_refs = sha256_bytes(ref_a_patch.encode("utf-8")) == sha256_bytes(
        ref_b_patch.encode("utf-8")
    )
    toks_a = extract_python_semantic_tokens(ref_a_patch)
    toks_b = extract_python_semantic_tokens(ref_b_patch)
    same_tokens = toks_a == toks_b
    norm_a = _alpha_normalize_patch_structure(ref_a_patch)
    norm_b = _alpha_normalize_patch_structure(ref_b_patch)
    ast_isomorphic = bool(norm_a and norm_b and norm_a == norm_b)

    issues: list[str] = []
    if private_refs:
        issues.append(f"Tests reference undeclared private symbols: {private_refs}")
    if identical_refs or same_tokens:
        issues.append("Reference A and Reference B are identical")
    elif ast_isomorphic:
        issues.append(
            "Reference A and Reference B are structurally isomorphic (differ only by local variable renaming)"
        )

    passed = not issues
    return GateOutcome(
        gate_id="G06",
        name="fairness",
        status=GateStatus.PASS if passed else GateStatus.FAIL,
        summary="Public-interface behavioral tests verified and Reference A/B are structurally distinct"
        if passed
        else "; ".join(issues),
        details={
            "private_symbol_references": private_refs,
            "references_distinct": not (identical_refs or same_tokens or ast_isomorphic),
            "ast_isomorphic": ast_isomorphic,
        },
    )


def check_g07_traceability(
    contract: TaskContract,
    qa_test_code: str,
    trace_matrix: dict[str, list[str]],
    visible_report: ExecutionReport,
    visible_report_hash: str,
    mutants: list[MutantRecord] | None = None,
) -> GateOutcome:
    """Verify 100% mandatory requirement coverage with real executed assertions and no skips."""
    mandatory_ids = [r.id for r in contract.requirements if r.priority == "mandatory"]
    executed_by_func: dict[str, str] = {}
    for tc in visible_report.test_outcomes:
        func_name = tc.node_id.split("::")[-1].split("[")[0]
        # Preserve failure/skip if any parametrized variant did not pass.
        prev = executed_by_func.get(func_name)
        if prev is None or prev == "passed":
            executed_by_func[func_name] = tc.outcome

    weak_tests = find_weak_or_tautological_tests(qa_test_code)
    defined_tests = find_defined_test_functions(qa_test_code)

    covered: list[str] = []
    uncovered: list[str] = []
    skipped_mapped: list[str] = []
    mapped_all: set[str] = set()

    for req_id in mandatory_ids:
        mapped = trace_matrix.get(req_id, [])
        mapped_all.update(mapped)
        valid_exec = [
            fn for fn in mapped if executed_by_func.get(fn) == "passed" and fn not in weak_tests
        ]
        skipped = [fn for fn in mapped if executed_by_func.get(fn) in {"skipped", "xfail"}]
        if skipped:
            skipped_mapped.extend(skipped)
        if valid_exec and not skipped:
            covered.append(req_id)
        else:
            uncovered.append(req_id)

    for extra_id in [i.id for i in contract.invariants] + [c.id for c in contract.constraints]:
        mapped_all.update(trace_matrix.get(extra_id, []))

    untraced_tests = sorted(t for t in defined_tests if t not in mapped_all)
    coverage_ratio = (len(covered) / len(mandatory_ids)) if mandatory_ids else 0.0

    mutant_verified_ids: list[str] = []
    unverified_by_mutation: list[str] = []
    targeted_req_count = 0
    if mutants:
        for req_id in mandatory_ids:
            req_killed = [
                m
                for m in mutants
                if m.requirement_id == req_id and m.eligible and m.status == MutantStatus.KILLED
            ]
            if not req_killed:
                continue
            targeted_req_count += 1
            mapped_funcs = set(trace_matrix.get(req_id, []))
            killed_by_mapped = any(
                kt.split("::")[-1].split("[")[0] in mapped_funcs
                for m in req_killed
                for kt in m.killing_tests
            )
            if killed_by_mapped:
                mutant_verified_ids.append(req_id)
            else:
                unverified_by_mutation.append(req_id)

    exec_backed_ratio = (
        round(len(mutant_verified_ids) / targeted_req_count, 4) if targeted_req_count > 0 else None
    )
    passed = (
        coverage_ratio >= 1.0
        and not uncovered
        and not skipped_mapped
        and not untraced_tests
        and not weak_tests
        and not unverified_by_mutation
    )
    return GateOutcome(
        gate_id="G07",
        name="traceability",
        status=GateStatus.PASS if passed else GateStatus.FAIL,
        summary=(
            f"Mandatory coverage {len(covered)}/{len(mandatory_ids)} (100%) with meaningful assertions"
            + (
                f" ({len(mutant_verified_ids)}/{targeted_req_count} mutant-verified)"
                if targeted_req_count > 0
                else ""
            )
            if passed
            else (
                f"Traceability incomplete: uncovered={uncovered}, untraced={untraced_tests}, "
                f"weak={sorted(weak_tests)}, skipped={skipped_mapped}, "
                f"mutant_unverified={unverified_by_mutation}"
            )
        ),
        evidence_hashes=[visible_report_hash],
        details={
            "coverage_ratio": round(coverage_ratio, 4),
            "covered_ids": covered,
            "uncovered_ids": uncovered,
            "untraced_tests": untraced_tests,
            "weak_tests": sorted(weak_tests),
            "skipped_tests": skipped_mapped,
            "mutant_verified_ids": mutant_verified_ids,
            "unverified_by_mutation": unverified_by_mutation,
            "execution_backed_coverage_ratio": exec_backed_ratio,
            "trace_matrix_hash": sha256_json(trace_matrix),
        },
    )


def find_defined_test_functions(test_code: str) -> set[str]:
    try:
        tree = ast.parse(test_code)
    except SyntaxError:
        return set()
    return {
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("test_")
    }


def find_private_symbol_assertions(test_code: str, contract: TaskContract) -> list[str]:
    """Flag accesses to private `_foo` attributes/imports in tests unless mentioned in contract."""
    try:
        tree = ast.parse(test_code)
    except SyntaxError:
        return []
    contract_text = (
        contract.objective
        + " "
        + " ".join(r.behavior + " " + r.oracle for r in contract.requirements)
    )
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            attr = node.attr
            if (
                PRIVATE_ATTR_RE.match(attr)
                and not (attr.startswith("__") and attr.endswith("__"))
                and attr not in contract_text
            ):
                found.add(attr)
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if PRIVATE_ATTR_RE.match(alias.name) and alias.name not in contract_text:
                    found.add(alias.name)
    return sorted(found)


def find_weak_or_tautological_tests(test_code: str) -> set[str]:
    """Detect test functions with no assertions, tautological asserts, or `assert x is not None` only."""
    try:
        tree = ast.parse(test_code)
    except SyntaxError:
        return {"<syntax_error>"}
    weak: set[str] = set()
    for node in tree.body:
        if not isinstance(
            node, (ast.FunctionDef, ast.AsyncFunctionDef)
        ) or not node.name.startswith("test_"):
            continue
        asserts = [sub for sub in ast.walk(node) if isinstance(sub, ast.Assert)]
        raises_calls = [
            sub
            for sub in ast.walk(node)
            if isinstance(sub, ast.Call)
            and isinstance(sub.func, ast.Attribute)
            and sub.func.attr == "raises"
        ]
        if not asserts and not raises_calls:
            weak.add(node.name)
            continue
        if asserts and not raises_calls and all(_is_weak_assert(a) for a in asserts):
            weak.add(node.name)
    return weak


def _is_weak_assert(node: ast.Assert) -> bool:
    test = node.test
    # `assert True`
    if isinstance(test, ast.Constant) and test.value is True:
        return True
    # `assert x == x`
    if (
        isinstance(test, ast.Compare)
        and len(test.ops) == 1
        and isinstance(test.ops[0], ast.Eq)
        and len(test.comparators) == 1
        and ast.dump(test.left) == ast.dump(test.comparators[0])
    ):
        return True
    # `assert x is not None` alone
    return (
        isinstance(test, ast.Compare)
        and len(test.ops) == 1
        and isinstance(test.ops[0], ast.IsNot)
        and len(test.comparators) == 1
        and isinstance(test.comparators[0], ast.Constant)
        and test.comparators[0].value is None
    )


def _report_all_passed(report: ExecutionReport) -> bool:
    return (
        not report.infra_error
        and not report.timed_out
        and report.exit_code == 0
        and report.collected_count > 0
        and report.failed_count == 0
        and report.error_count == 0
        and report.skipped_count == 0
    )
