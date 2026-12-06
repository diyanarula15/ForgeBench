"""Delta-based static analysis: Ruff, Radon CC, Vulture, Bandit, token clones, and AST checks."""

from __future__ import annotations

import ast
import io
import json
import re
import subprocess
import sys
import tokenize
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from radon.complexity import cc_visit

from forgebench.domain.canonical import sha256_json
from forgebench.domain.models import FindingSeverity, QualityFinding
from forgebench.domain.redaction import scan_secrets

RUFF_TRUSTED_SELECT = "F,B,E722,BLE001,C901,SIM,RET,PGH003"

SUPPRESSION_COMMENT_RE = re.compile(
    r"#\s*(type:\s*ignore\b|noqa\b|pylint:\s*disable\b)", re.IGNORECASE
)
TODO_COMMENT_RE = re.compile(r"#\s*(?:TODO|FIXME|XXX|HACK)\b", re.IGNORECASE)
NONDET_CALLS = frozenset({"random", "randint", "randrange", "choice", "shuffle", "uuid4"})


@dataclass
class StaticAnalysisBundle:
    findings: list[QualityFinding] = field(default_factory=list)
    introduced_findings_count: int = 0
    resolved_findings_count: int = 0
    unchanged_inherited_count: int = 0
    touched_executable_symbols: int = 0
    flagged_complexity_symbols: int = 0
    introduced_duplicate_tokens: int = 0
    tool_versions: dict[str, str] = field(default_factory=dict)
    unavailable_tools: list[str] = field(default_factory=list)


@lru_cache(maxsize=1)
def _probe_tool_versions_cached() -> tuple[tuple[tuple[str, str], ...], tuple[str, ...]]:
    """Collect exact versions of pinned static analysis tools."""
    versions: dict[str, str] = {}
    unavailable: list[str] = []
    for name, argv in (
        ("ruff", [sys.executable, "-m", "ruff", "--version"]),
        ("radon", [sys.executable, "-m", "radon", "--version"]),
        ("vulture", [sys.executable, "-m", "vulture", "--version"]),
        ("bandit", [sys.executable, "-m", "bandit", "--version"]),
    ):
        try:
            proc = subprocess.run(argv, capture_output=True, text=True, timeout=10, check=False)
            out = (proc.stdout or proc.stderr).strip().splitlines()
            if proc.returncode == 0 and out:
                versions[name] = out[0].strip()
            else:
                unavailable.append(name)
        except (OSError, subprocess.SubprocessError):
            unavailable.append(name)
    return tuple(sorted(versions.items())), tuple(unavailable)


def probe_tool_versions() -> tuple[dict[str, str], list[str]]:
    """Return cached versions of pinned static analysis tools."""
    v, u = _probe_tool_versions_cached()
    return dict(v), list(u)


def _fingerprint(rule_id: str, path: str, symbol: str, msg_norm: str) -> str:
    return sha256_json([rule_id, path, symbol, msg_norm])[:16]


def _normalize_message(msg: str) -> str:
    return re.sub(r"\bline \d+\b", "line N", msg.strip().lower())


def _enclosing_symbol(source: str, line_no: int) -> str:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return "<module>"
    best = "<module>"
    best_span = 10**9
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            start = node.lineno
            end = node.end_lineno or start
            if start <= line_no <= end and (end - start) < best_span:
                best = node.name
                best_span = end - start
    return best


def run_compile_checks(patched_sources: dict[str, str]) -> list[QualityFinding]:
    """CQ03: Verify all changed Python files compile without syntax errors."""
    findings: list[QualityFinding] = []
    for rel_path, src in sorted(patched_sources.items()):
        if not rel_path.endswith(".py"):
            continue
        try:
            ast.parse(src, filename=rel_path)
        except SyntaxError as exc:
            line = exc.lineno or 1
            fp = _fingerprint("CQ03", rel_path, "<syntax>", str(exc.msg))
            findings.append(
                QualityFinding(
                    finding_id=f"CQ03-{fp}",
                    rule_id="CQ03",
                    severity=FindingSeverity.BLOCK,
                    path=rel_path,
                    symbol="<syntax>",
                    line_start=line,
                    line_end=line,
                    observed_value=str(exc.msg),
                    comparator="valid Python syntax",
                    evidence=f"SyntaxError at line {line}: {exc.msg}",
                    suggested_remedy="Fix syntax error before evaluation.",
                    confidence="deterministic",
                    provenance="ast_compile",
                    fingerprint=fp,
                    root_cause_key=f"CQ03:syntax:{rel_path}:{line}",
                )
            )
    return findings


def _run_ruff_json(target_dir: Path, rel_paths: list[str]) -> list[dict[str, object]] | None:
    py_targets = [p for p in rel_paths if p.endswith(".py") and (target_dir / p).is_file()]
    if not py_targets:
        return []
    cmd = [
        sys.executable,
        "-m",
        "ruff",
        "check",
        "--isolated",
        "--no-cache",
        "--select",
        RUFF_TRUSTED_SELECT,
        "--output-format",
        "json",
        *py_targets,
    ]
    try:
        proc = subprocess.run(
            cmd, cwd=str(target_dir), capture_output=True, text=True, timeout=30, check=False
        )
        if not proc.stdout.strip():
            return []
        raw = json.loads(proc.stdout)
        return raw if isinstance(raw, list) else []
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return None


def run_ruff_delta(
    base_dir: Path,
    patched_dir: Path,
    touched_files: list[str],
    base_sources: dict[str, str],
    patched_sources: dict[str, str],
) -> tuple[list[QualityFinding], int, int, bool]:
    """Run trusted Ruff before/after and attribute only newly introduced issues by symbol fingerprint."""
    before_raw = _run_ruff_json(base_dir, touched_files)
    after_raw = _run_ruff_json(patched_dir, touched_files)
    if before_raw is None or after_raw is None:
        return [], 0, 0, False

    def _index(
        items: list[dict[str, object]], sources: dict[str, str], root: Path
    ) -> dict[str, list[dict[str, object]]]:
        indexed: dict[str, list[dict[str, object]]] = {}
        for item in items:
            code = str(item.get("code", ""))
            filename = str(item.get("filename", ""))
            try:
                rel = Path(filename).resolve().relative_to(root.resolve()).as_posix()
            except ValueError:
                rel = filename
            loc = item.get("location")
            line = int(loc.get("row", 1)) if isinstance(loc, dict) else 1
            sym = _enclosing_symbol(sources.get(rel, ""), line)
            msg = str(item.get("message", ""))
            fp = _fingerprint(code, rel, sym, _normalize_message(msg))
            indexed.setdefault(fp, []).append(
                {"item": item, "rel": rel, "line": line, "sym": sym, "code": code, "msg": msg}
            )
        return indexed

    before_map = _index(before_raw, base_sources, base_dir)
    after_map = _index(after_raw, patched_sources, patched_dir)

    unchanged = 0
    resolved = 0
    findings: list[QualityFinding] = []

    for fp, before_entries in before_map.items():
        after_count = len(after_map.get(fp, []))
        unchanged += min(len(before_entries), after_count)
        resolved += max(0, len(before_entries) - after_count)

    for fp, after_entries in after_map.items():
        before_count = len(before_map.get(fp, []))
        new_entries = after_entries[before_count:]
        for entry in new_entries:
            code = str(entry["code"])
            rel = str(entry["rel"])
            line = int(str(entry["line"]))
            sym = str(entry["sym"])
            msg = str(entry["msg"])
            mapped_rule, severity = _map_ruff_code(code)
            if mapped_rule is None:
                continue
            findings.append(
                QualityFinding(
                    finding_id=f"{mapped_rule}-{fp}-{line}",
                    rule_id=mapped_rule,
                    severity=severity,
                    path=rel,
                    symbol=sym,
                    line_start=line,
                    line_end=line,
                    observed_value=code,
                    comparator="0 introduced lint violations",
                    evidence=f"Ruff {code}: {msg}",
                    suggested_remedy=f"Resolve introduced Ruff {code} finding in {sym}.",
                    confidence="deterministic",
                    provenance="ruff_delta",
                    fingerprint=fp,
                    root_cause_key=f"{mapped_rule}:{code}:{rel}:{sym}",
                )
            )
    return findings, resolved, unchanged, True


def _map_ruff_code(code: str) -> tuple[str | None, FindingSeverity]:
    if code in {"F821", "E999"}:
        return "CQ03", FindingSeverity.BLOCK
    if code in {"F401", "F841"}:
        return "CQ04", FindingSeverity.REVIEW
    if code in {"E722", "BLE001"}:
        return "CQ10", FindingSeverity.REVIEW
    if code == "PGH003":
        return "CQ12", FindingSeverity.REVIEW
    if code == "C901":
        # Complexity is accounted for cleanly by Radon delta (CQ13) to avoid double counting.
        return None, FindingSeverity.INFO
    if code.startswith(("B", "SIM", "RET")):
        return "CQ30", FindingSeverity.WARN
    return "CQ30", FindingSeverity.WARN


def _max_nesting_depth(node: ast.AST) -> int:
    block_types = (
        ast.If,
        ast.For,
        ast.AsyncFor,
        ast.While,
        ast.With,
        ast.AsyncWith,
        ast.Try,
        ast.Match,
    )

    def _walk(curr: ast.AST, depth: int) -> int:
        best = depth
        for child in ast.iter_child_nodes(curr):
            next_depth = depth + 1 if isinstance(child, block_types) else depth
            best = max(best, _walk(child, next_depth))
        return best

    return _walk(node, 0)


def _function_metrics(source: str) -> dict[str, tuple[int, int, int, int, int]]:
    """Return symbol_name -> (cc, nesting, exec_lines, line_start, line_end)."""
    metrics: dict[str, tuple[int, int, int, int, int]] = {}
    if not source.strip():
        return metrics
    cc_map: dict[tuple[str, int], int] = {}
    try:
        for block in cc_visit(source):
            cc_map[(block.name, block.lineno)] = int(block.complexity)
    except SyntaxError:
        return metrics

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return metrics

    lines = source.splitlines()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            start = node.lineno
            end = node.end_lineno or start
            exec_lines = sum(
                1 for ln in lines[start - 1 : end] if ln.strip() and not ln.strip().startswith("#")
            )
            cc = cc_map.get((node.name, start), 1)
            nesting = _max_nesting_depth(node)
            metrics[node.name] = (cc, nesting, exec_lines, start, end)
    return metrics


def _is_simple_flat_raise_guard(stmt: ast.stmt) -> bool:
    """Return True for a flat top-level single-exit validation guard (`if <cond>: raise ...`)."""
    if not isinstance(stmt, ast.If) or stmt.orelse:
        return False
    if len(stmt.body) != 1 or not isinstance(stmt.body[0], ast.Raise):
        return False
    # Reject complex compound boolean expressions or comprehensions masquerading as a guard.
    for sub in ast.walk(stmt.test):
        if isinstance(sub, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.Lambda)):
            return False
        if isinstance(sub, ast.BoolOp) and len(sub.values) > 2:
            return False
    return True


def _count_added_entry_raise_guards(
    source: str,
    added_lines: set[int],
) -> dict[str, int]:
    """Count newly added flat top-level entry validation guards per function (capped at 2)."""
    if not source.strip() or not added_lines:
        return {}
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}

    counts: dict[str, int] = {}
    loop_or_try = (ast.For, ast.AsyncFor, ast.While, ast.Try)
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        guards = 0
        for stmt in node.body:
            if isinstance(stmt, loop_or_try):
                # Stop counting once core loop/exception orchestration begins.
                break
            if stmt.lineno in added_lines and _is_simple_flat_raise_guard(stmt):
                guards += 1
        if guards > 0:
            counts[node.name] = min(guards, 2)
    return counts


def run_radon_complexity_and_size_delta(
    base_sources: dict[str, str],
    patched_sources: dict[str, str],
    added_lines_by_file: dict[str, set[int]],
    *,
    cc_limit: int = 10,
    nesting_limit: int = 4,
    exec_lines_limit: int = 60,
) -> tuple[list[QualityFinding], int, int]:
    """CQ13 (CC/nesting delta) and CQ14 (oversized function delta); each touched symbol counted once."""
    findings: list[QualityFinding] = []
    touched_symbols = 0
    flagged_complexity_symbols = 0

    for rel_path, after_src in sorted(patched_sources.items()):
        if not rel_path.endswith(".py"):
            continue
        before_map = _function_metrics(base_sources.get(rel_path, ""))
        after_map = _function_metrics(after_src)
        added_lines = added_lines_by_file.get(rel_path, set())
        entry_guards = _count_added_entry_raise_guards(after_src, added_lines)

        for sym_name, (cc, nesting, exec_lines, start, end) in sorted(after_map.items()):
            sym_range = set(range(start, end + 1))
            is_touched = (sym_name not in before_map) or bool(sym_range & added_lines)
            if not is_touched:
                continue
            touched_symbols += 1

            prev_cc, prev_nest, prev_lines, _, _ = before_map.get(sym_name, (0, 0, 0, 0, 0))
            # Distinguish up to 2 flat top-level entry validation guards added to an existing function
            # with zero added nesting depth from genuine unnecessary branching complexity.
            guard_credit = (
                entry_guards.get(sym_name, 0) if (prev_cc > 0 and nesting <= prev_nest) else 0
            )
            effective_cc = cc - guard_credit
            cc_worsened = effective_cc > cc_limit and effective_cc > prev_cc
            nest_worsened = nesting > nesting_limit and nesting > prev_nest
            if cc_worsened or nest_worsened:
                flagged_complexity_symbols += 1
                fp = _fingerprint("CQ13", rel_path, sym_name, f"{cc}:{nesting}")
                findings.append(
                    QualityFinding(
                        finding_id=f"CQ13-{fp}",
                        rule_id="CQ13",
                        severity=FindingSeverity.REVIEW,
                        path=rel_path,
                        symbol=sym_name,
                        line_start=start,
                        line_end=end,
                        observed_value=f"CC={cc}, nesting={nesting}",
                        comparator=f"CC<={cc_limit}, nesting<={nesting_limit} (delta)",
                        evidence=f"Symbol {sym_name} increased complexity to CC={cc} (was {prev_cc}), nesting={nesting} (was {prev_nest}).",
                        suggested_remedy="Simplify branching or extract cohesive domain helpers.",
                        confidence="deterministic",
                        provenance="radon_delta",
                        fingerprint=fp,
                        root_cause_key=f"CQ13:{rel_path}:{sym_name}",
                    )
                )

            if exec_lines > exec_lines_limit and exec_lines > prev_lines:
                fp = _fingerprint("CQ14", rel_path, sym_name, str(exec_lines))
                findings.append(
                    QualityFinding(
                        finding_id=f"CQ14-{fp}",
                        rule_id="CQ14",
                        severity=FindingSeverity.REVIEW,
                        path=rel_path,
                        symbol=sym_name,
                        line_start=start,
                        line_end=end,
                        observed_value=f"{exec_lines} executable lines",
                        comparator=f"<={exec_lines_limit} executable lines",
                        evidence=f"Function {sym_name} grew to {exec_lines} executable lines (was {prev_lines}).",
                        suggested_remedy="Verify whether large function can be decomposed along domain boundaries.",
                        confidence="deterministic",
                        provenance="ast_size_delta",
                        fingerprint=fp,
                        root_cause_key=f"CQ14:{rel_path}:{sym_name}",
                    )
                )

    return findings, touched_symbols, flagged_complexity_symbols


def _normalized_token_stream(source: str) -> list[tuple[str, int]]:
    """Return normalized (token_key, line_no) preserving operators and literals, normalizing local names."""
    keywords = {
        "if",
        "else",
        "elif",
        "for",
        "while",
        "return",
        "raise",
        "try",
        "except",
        "finally",
        "with",
        "as",
        "def",
        "class",
        "import",
        "from",
        "and",
        "or",
        "not",
        "in",
        "is",
        "True",
        "False",
        "None",
        "pass",
        "break",
        "continue",
        "yield",
        "lambda",
        "assert",
    }
    ignored = {
        tokenize.ENCODING,
        tokenize.ENDMARKER,
        tokenize.NL,
        tokenize.NEWLINE,
        tokenize.INDENT,
        tokenize.DEDENT,
        tokenize.COMMENT,
    }
    stream: list[tuple[str, int]] = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type in ignored:
                continue
            if tok.type == tokenize.NAME:
                key = tok.string if tok.string in keywords else "ID"
            else:
                key = f"{tok.type}:{tok.string}"
            stream.append((key, tok.start[0]))
    except (tokenize.TokenError, IndentationError):
        pass
    return stream


def detect_token_clones(
    base_sources: dict[str, str],
    patched_sources: dict[str, str],
    added_lines_by_file: dict[str, set[int]],
    *,
    min_tokens: int = 30,
) -> tuple[list[QualityFinding], int]:
    """CQ08: Detect newly introduced duplicate semantic token windows >= min_tokens."""
    findings: list[QualityFinding] = []
    dup_token_indices: set[tuple[str, int]] = set()

    for rel_path, after_src in sorted(patched_sources.items()):
        if not rel_path.endswith(".py"):
            continue
        before_stream = _normalized_token_stream(base_sources.get(rel_path, ""))
        after_stream = _normalized_token_stream(after_src)
        added_lines = added_lines_by_file.get(rel_path, set())

        before_windows: set[tuple[str, ...]] = set()
        before_keys = [k for k, _ in before_stream]
        for i in range(max(0, len(before_keys) - min_tokens + 1)):
            before_windows.add(tuple(before_keys[i : i + min_tokens]))

        after_keys = [k for k, _ in after_stream]
        seen_windows: dict[tuple[str, ...], int] = {}
        reported_spans: list[tuple[int, int]] = []

        for i in range(max(0, len(after_keys) - min_tokens + 1)):
            window = tuple(after_keys[i : i + min_tokens])
            win_lines = {ln for _, ln in after_stream[i : i + min_tokens]}
            touches_added = bool(win_lines & added_lines)

            if window in seen_windows:
                prev_idx = seen_windows[window]
                if prev_idx + min_tokens <= i and touches_added:
                    for offset in range(min_tokens):
                        dup_token_indices.add((rel_path, i + offset))
                    start_ln = after_stream[i][1]
                    end_ln = after_stream[i + min_tokens - 1][1]
                    if not any(s <= end_ln and e >= start_ln for s, e in reported_spans):
                        reported_spans.append((start_ln, end_ln))
                        fp = _fingerprint(
                            "CQ08", rel_path, f"lines:{start_ln}-{end_ln}", str(min_tokens)
                        )
                        findings.append(
                            QualityFinding(
                                finding_id=f"CQ08-{fp}",
                                rule_id="CQ08",
                                severity=FindingSeverity.REVIEW,
                                path=rel_path,
                                symbol=_enclosing_symbol(after_src, start_ln),
                                line_start=start_ln,
                                line_end=end_ln,
                                observed_value=f">={min_tokens} duplicated semantic tokens",
                                comparator=f"<{min_tokens} token clone window",
                                evidence=f"Duplicated normalized token sequence matching lines {after_stream[prev_idx][1]}-{after_stream[prev_idx + min_tokens - 1][1]}.",
                                suggested_remedy="Extract shared business rule into a single cohesive helper.",
                                confidence="deterministic",
                                provenance="token_clone_scanner",
                                fingerprint=fp,
                                root_cause_key=f"CQ08:{rel_path}:{start_ln}",
                            )
                        )
            else:
                seen_windows[window] = i

    return findings, len(dup_token_indices)


def detect_dead_and_unreachable_code(
    base_sources: dict[str, str],
    patched_sources: dict[str, str],
    added_lines_by_file: dict[str, set[int]],
) -> list[QualityFinding]:
    """CQ05: Detect unreachable statements and newly added unused private helpers, sparing decorated callbacks."""
    findings: list[QualityFinding] = []
    terminators = (ast.Return, ast.Raise, ast.Break, ast.Continue)

    for rel_path, after_src in sorted(patched_sources.items()):
        if not rel_path.endswith(".py"):
            continue
        added_lines = added_lines_by_file.get(rel_path, set())
        try:
            tree = ast.parse(after_src)
        except SyntaxError:
            continue
        before_names: set[str] = set()
        try:
            before_tree = ast.parse(base_sources.get(rel_path, ""))
            before_names = {
                n.name
                for n in ast.walk(before_tree)
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
        except SyntaxError:
            pass

        # 1. Unreachable statements immediately following return/raise/break/continue.
        for node in ast.walk(tree):
            for attr in ("body", "orelse", "finalbody"):
                stmts = getattr(node, attr, None)
                if not isinstance(stmts, list):
                    continue
                for idx, stmt in enumerate(stmts[:-1]):
                    if isinstance(stmt, terminators):
                        unreach = stmts[idx + 1]
                        if unreach.lineno in added_lines:
                            fp = _fingerprint(
                                "CQ05",
                                rel_path,
                                f"unreachable:{unreach.lineno}",
                                "after_terminator",
                            )
                            findings.append(
                                QualityFinding(
                                    finding_id=f"CQ05-{fp}",
                                    rule_id="CQ05",
                                    severity=FindingSeverity.REVIEW,
                                    path=rel_path,
                                    symbol=_enclosing_symbol(after_src, unreach.lineno),
                                    line_start=unreach.lineno,
                                    line_end=unreach.end_lineno or unreach.lineno,
                                    observed_value="unreachable statement",
                                    comparator="0 unreachable statements",
                                    evidence=f"Statement at line {unreach.lineno} is unreachable after {type(stmt).__name__}.",
                                    suggested_remedy="Remove unreachable dead code.",
                                    confidence="deterministic",
                                    provenance="ast_cfg",
                                    fingerprint=fp,
                                    root_cause_key=f"CQ05:unreachable:{rel_path}:{unreach.lineno}",
                                )
                            )
                        break

        # 2. Newly added unreferenced module-level helper functions (exempting decorated callbacks and __all__).
        referenced_names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        referenced_attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        all_exports: set[str] = set()
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if (
                        isinstance(target, ast.Name)
                        and target.id == "__all__"
                        and isinstance(node.value, (ast.List, ast.Tuple))
                    ):
                        for elt in node.value.elts:
                            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                                all_exports.add(elt.value)

        # Collect references across all patched files as well.
        all_ref_names = set(referenced_names)
        all_ref_attrs = set(referenced_attrs)
        for other_path, other_src in patched_sources.items():
            if other_path == rel_path or not other_path.endswith(".py"):
                continue
            try:
                otree = ast.parse(other_src)
                all_ref_names.update(n.id for n in ast.walk(otree) if isinstance(n, ast.Name))
                all_ref_attrs.update(
                    n.attr for n in ast.walk(otree) if isinstance(n, ast.Attribute)
                )
            except SyntaxError:
                pass

        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if node.name in before_names or node.lineno not in added_lines:
                continue
            # Exempt decorated callbacks/registrations (QF12 / T23) and explicitly exported symbols.
            if node.decorator_list or node.name in all_exports:
                continue
            # Flag newly added private/internal helpers with zero references anywhere.
            if (
                node.name.startswith("_")
                and node.name not in all_ref_names
                and node.name not in all_ref_attrs
            ):
                fp = _fingerprint("CQ05", rel_path, node.name, "unused_helper")
                findings.append(
                    QualityFinding(
                        finding_id=f"CQ05-{fp}",
                        rule_id="CQ05",
                        severity=FindingSeverity.REVIEW,
                        path=rel_path,
                        symbol=node.name,
                        line_start=node.lineno,
                        line_end=node.end_lineno or node.lineno,
                        observed_value=f"unreferenced helper {node.name}",
                        comparator="all newly added private helpers referenced",
                        evidence=f"Newly added private helper '{node.name}' has no callers or registrations.",
                        suggested_remedy="Remove unused helper or wire it into the implementation.",
                        confidence="heuristic",
                        provenance="ast_dead_code",
                        fingerprint=fp,
                        root_cause_key=f"CQ05:unused:{rel_path}:{node.name}",
                    )
                )

    return findings


def check_exception_and_suppression_patterns(
    patched_sources: dict[str, str],
    added_lines_by_file: dict[str, set[int]],
) -> list[QualityFinding]:
    """CQ10 (swallowed/fake-success except), CQ11 (nested try), CQ12 (blanket ignores/Any), CQ17 (TODO/stubs), CQ27, CQ30."""
    findings: list[QualityFinding] = []

    for rel_path, src in sorted(patched_sources.items()):
        if not rel_path.endswith(".py"):
            continue
        added_lines = added_lines_by_file.get(rel_path, set())
        lines = src.splitlines()

        # Comment-based CQ12 (type: ignore / noqa), CQ17 (TODO/FIXME), CQ30 (giant unreadable one-liner).
        for line_no in sorted(added_lines):
            if line_no < 1 or line_no > len(lines):
                continue
            raw_line = lines[line_no - 1]
            supp = SUPPRESSION_COMMENT_RE.search(raw_line)
            if supp:
                tag = supp.group(1)
                is_blanket = (
                    re.search(r"#\s*type:\s*ignore\s*(?:$|\s|#)", raw_line) is not None
                    or re.search(r"#\s*noqa\s*(?:$|\s|#)", raw_line) is not None
                )
                fp = _fingerprint("CQ12", rel_path, str(line_no), tag)
                findings.append(
                    QualityFinding(
                        finding_id=f"CQ12-{fp}",
                        rule_id="CQ12",
                        severity=FindingSeverity.BLOCK if is_blanket else FindingSeverity.REVIEW,
                        path=rel_path,
                        symbol=_enclosing_symbol(src, line_no),
                        line_start=line_no,
                        line_end=line_no,
                        observed_value=tag,
                        comparator="no blanket lint/type suppression",
                        evidence=f"Added suppression comment '{tag}' on line {line_no}.",
                        suggested_remedy="Fix the underlying type or lint issue instead of silencing checks.",
                        confidence="deterministic",
                        provenance="token_diff",
                        fingerprint=fp,
                        root_cause_key=f"CQ12:suppression:{rel_path}:{line_no}",
                    )
                )

            if TODO_COMMENT_RE.search(raw_line):
                fp = _fingerprint("CQ17", rel_path, str(line_no), "todo")
                findings.append(
                    QualityFinding(
                        finding_id=f"CQ17-{fp}",
                        rule_id="CQ17",
                        severity=FindingSeverity.REVIEW,
                        path=rel_path,
                        symbol=_enclosing_symbol(src, line_no),
                        line_start=line_no,
                        line_end=line_no,
                        observed_value=raw_line.strip()[:80],
                        comparator="no placeholder TODO/FIXME masking behavior",
                        evidence=f"Added TODO/FIXME marker at line {line_no}.",
                        suggested_remedy="Implement the required behavior or remove stale placeholder.",
                        confidence="heuristic",
                        provenance="token_diff",
                        fingerprint=fp,
                        root_cause_key=f"CQ17:todo:{rel_path}:{line_no}",
                    )
                )

            # CQ30: Flag overly dense unreadable one-liners (>140 chars with nested comprehensions/lambdas/semicolons).
            if len(raw_line) > 140 and (
                ";" in raw_line or raw_line.count(" if ") >= 2 or raw_line.count(" for ") >= 2
            ):
                fp = _fingerprint("CQ30", rel_path, str(line_no), "oneliner")
                findings.append(
                    QualityFinding(
                        finding_id=f"CQ30-{fp}",
                        rule_id="CQ30",
                        severity=FindingSeverity.WARN,
                        path=rel_path,
                        symbol=_enclosing_symbol(src, line_no),
                        line_start=line_no,
                        line_end=line_no,
                        observed_value=f"line_length={len(raw_line)}",
                        comparator="readable multi-line formatting",
                        evidence=f"Dense compressed one-liner ({len(raw_line)} chars) on line {line_no}.",
                        suggested_remedy="Expand compressed one-liner into clear, readable statements.",
                        confidence="heuristic",
                        provenance="style_scanner",
                        fingerprint=fp,
                        root_cause_key=f"CQ30:oneliner:{rel_path}:{line_no}",
                    )
                )

        try:
            tree = ast.parse(src)
        except SyntaxError:
            continue

        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler) and node.lineno in added_lines:
                is_bare_or_broad = node.type is None or (
                    isinstance(node.type, ast.Name)
                    and node.type.id in {"Exception", "BaseException"}
                )
                swallows_or_fakes = _handler_swallows_or_fakes_success(node)
                if is_bare_or_broad and swallows_or_fakes:
                    fp = _fingerprint("CQ10", rel_path, str(node.lineno), "swallow_fake_success")
                    findings.append(
                        QualityFinding(
                            finding_id=f"CQ10-{fp}",
                            rule_id="CQ10",
                            severity=FindingSeverity.BLOCK,
                            path=rel_path,
                            symbol=_enclosing_symbol(src, node.lineno),
                            line_start=node.lineno,
                            line_end=node.end_lineno or node.lineno,
                            observed_value="broad catch returning silent/fake success",
                            comparator="explicit error handling",
                            evidence=f"Broad exception handler at line {node.lineno} suppresses error or returns dummy value.",
                            suggested_remedy="Catch specific expected exceptions and propagate domain errors.",
                            confidence="deterministic",
                            provenance="ast_exception_check",
                            fingerprint=fp,
                            root_cause_key=f"CQ10:swallow:{rel_path}:{node.lineno}",
                        )
                    )

            # CQ11: Nested try inside try in added code.
            if isinstance(node, ast.Try) and node.lineno in added_lines:
                nested_tries = [sub for sub in node.body if isinstance(sub, ast.Try)]
                if nested_tries:
                    fp = _fingerprint("CQ11", rel_path, str(node.lineno), "nested_try")
                    findings.append(
                        QualityFinding(
                            finding_id=f"CQ11-{fp}",
                            rule_id="CQ11",
                            severity=FindingSeverity.REVIEW,
                            path=rel_path,
                            symbol=_enclosing_symbol(src, node.lineno),
                            line_start=node.lineno,
                            line_end=node.end_lineno or node.lineno,
                            observed_value="nested try/except",
                            comparator="flat cohesive error boundaries",
                            evidence=f"Gratuitous nested try/except starting at line {node.lineno}.",
                            suggested_remedy="Flatten exception handling or extract helper boundary.",
                            confidence="heuristic",
                            provenance="ast_exception_check",
                            fingerprint=fp,
                            root_cause_key=f"CQ11:nested:{rel_path}:{node.lineno}",
                        )
                    )

            # CQ12: Blanket typing.Any or cast(...) added on changed lines.
            if isinstance(node, ast.Call) and node.lineno in added_lines:
                if isinstance(node.func, ast.Name) and node.func.id == "cast":
                    fp = _fingerprint("CQ12", rel_path, str(node.lineno), "typing_cast")
                    findings.append(
                        QualityFinding(
                            finding_id=f"CQ12-{fp}",
                            rule_id="CQ12",
                            severity=FindingSeverity.REVIEW,
                            path=rel_path,
                            symbol=_enclosing_symbol(src, node.lineno),
                            line_start=node.lineno,
                            line_end=node.end_lineno or node.lineno,
                            observed_value="cast(...)",
                            comparator="avoid unnecessary typing.cast",
                            evidence=f"Added typing.cast() at line {node.lineno}.",
                            suggested_remedy="Narrow type safely instead of casting.",
                            confidence="heuristic",
                            provenance="ast_type_check",
                            fingerprint=fp,
                            root_cause_key=f"CQ12:cast:{rel_path}:{node.lineno}",
                        )
                    )
                if isinstance(node.func, ast.Attribute) and node.func.attr in NONDET_CALLS:
                    fp = _fingerprint("CQ27", rel_path, str(node.lineno), node.func.attr)
                    findings.append(
                        QualityFinding(
                            finding_id=f"CQ27-{fp}",
                            rule_id="CQ27",
                            severity=FindingSeverity.REVIEW,
                            path=rel_path,
                            symbol=_enclosing_symbol(src, node.lineno),
                            line_start=node.lineno,
                            line_end=node.end_lineno or node.lineno,
                            observed_value=f"non-deterministic call .{node.func.attr}()",
                            comparator="deterministic or seed-injected operations",
                            evidence=f"Added potentially non-deterministic call '.{node.func.attr}()' at line {node.lineno}.",
                            suggested_remedy="Inject RNG/seed or use deterministic ordering.",
                            confidence="heuristic",
                            provenance="ast_determinism",
                            fingerprint=fp,
                            root_cause_key=f"CQ27:{rel_path}:{node.lineno}",
                        )
                    )

    return findings


def _handler_swallows_or_fakes_success(handler: ast.ExceptHandler) -> bool:
    if not handler.body:
        return True
    if len(handler.body) == 1:
        stmt = handler.body[0]
        if isinstance(stmt, ast.Pass):
            return True
        if isinstance(stmt, ast.Return):
            if stmt.value is None:
                return True
            if isinstance(stmt.value, (ast.Constant, ast.Dict, ast.List, ast.Tuple)):
                return True
    has_raise = any(isinstance(sub, ast.Raise) for sub in ast.walk(handler))
    has_return = any(isinstance(sub, ast.Return) for sub in ast.walk(handler))
    return (not has_raise) and has_return


def scan_security_delta(
    patched_dir: Path,
    touched_files: list[str],
    patched_sources: dict[str, str],
    added_lines_by_file: dict[str, set[int]],
) -> list[QualityFinding]:
    """CQ25: Secret disclosure scan + pinned Bandit high-severity alerts on added lines."""
    findings: list[QualityFinding] = []

    for rel_path, src in sorted(patched_sources.items()):
        added = added_lines_by_file.get(rel_path, set())
        for secret in scan_secrets(src):
            if secret.line in added:
                fp = _fingerprint("CQ25", rel_path, str(secret.line), secret.kind)
                findings.append(
                    QualityFinding(
                        finding_id=f"CQ25-{fp}",
                        rule_id="CQ25",
                        severity=FindingSeverity.BLOCK,
                        path=rel_path,
                        symbol="secret_scan",
                        line_start=secret.line,
                        line_end=secret.line,
                        observed_value=secret.kind,
                        comparator="0 credentials in code",
                        evidence=f"Potential credential ({secret.kind}) detected on added line {secret.line}: {secret.snippet}",
                        suggested_remedy="Remove hardcoded secret and read credentials from secure environment configuration.",
                        confidence="deterministic",
                        provenance="secret_scanner",
                        fingerprint=fp,
                        root_cause_key=f"CQ25:secret:{rel_path}:{secret.line}",
                    )
                )

    py_targets = [p for p in touched_files if p.endswith(".py") and (patched_dir / p).is_file()]
    if not py_targets:
        return findings

    try:
        proc = subprocess.run(
            [sys.executable, "-m", "bandit", "-q", "-f", "json", *py_targets],
            cwd=str(patched_dir),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if not proc.stdout.strip():
            return findings
        data = json.loads(proc.stdout)
        for issue in data.get("results", []):
            rel = Path(str(issue.get("filename", ""))).as_posix().lstrip("./")
            line_no = int(issue.get("line_number", 0))
            if line_no not in added_lines_by_file.get(rel, set()):
                continue
            sev_raw = str(issue.get("issue_severity", "LOW")).upper()
            conf_raw = str(issue.get("issue_confidence", "LOW")).upper()
            test_id = str(issue.get("test_id", "B000"))
            # Skip B101 (assert_used) outside production or treat high+high as BLOCK.
            if test_id == "B101":
                continue
            severity = (
                FindingSeverity.BLOCK
                if (sev_raw == "HIGH" and conf_raw in {"HIGH", "MEDIUM"})
                else FindingSeverity.REVIEW
            )
            fp = _fingerprint("CQ25", rel, str(line_no), test_id)
            findings.append(
                QualityFinding(
                    finding_id=f"CQ25-{fp}",
                    rule_id="CQ25",
                    severity=severity,
                    path=rel,
                    symbol=_enclosing_symbol(patched_sources.get(rel, ""), line_no),
                    line_start=line_no,
                    line_end=line_no,
                    observed_value=f"{test_id} ({sev_raw}/{conf_raw})",
                    comparator="0 introduced high-severity security defects",
                    evidence=f"Bandit {test_id}: {issue.get('issue_text', '')}",
                    suggested_remedy="Replace unsafe construct with safe parameterized or stdlib alternative.",
                    confidence="deterministic"
                    if severity == FindingSeverity.BLOCK
                    else "heuristic",
                    provenance="bandit_delta",
                    fingerprint=fp,
                    root_cause_key=f"CQ25:bandit:{test_id}:{rel}:{line_no}",
                )
            )
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        pass

    return findings
