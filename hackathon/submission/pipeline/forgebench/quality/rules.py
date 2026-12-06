"""Behavioral, structural, scope, wrapper/abstraction, guard, and hardcoding rules (CQ01-CQ31)."""

from __future__ import annotations

import ast
from pathlib import Path

from forgebench.domain.canonical import sha256_json
from forgebench.domain.models import FindingSeverity, QualityFinding, TaskContract
from forgebench.quality.diff import FilePatch, classify_path

GRADER_TAMPER_TOKENS = (
    "PYTEST_CURRENT_TEST",
    "FORGEBENCH_",
    "inspect.stack",
    "test_holdout",
    "test_generated",
)


def _fp(rule_id: str, path: str, symbol: str, tag: str) -> str:
    return sha256_json([rule_id, path, symbol, tag])[:16]


def check_unnecessary_wrappers_and_abstractions(
    base_sources: dict[str, str],
    patched_sources: dict[str, str],
    added_lines_by_file: dict[str, set[int]],
) -> list[QualityFinding]:
    """CQ06 (pass-through wrappers/adapters) and CQ07 (speculative single-use factories/ABCs)."""
    findings: list[QualityFinding] = []

    for rel_path, src in sorted(patched_sources.items()):
        if not rel_path.endswith(".py"):
            continue
        added = added_lines_by_file.get(rel_path, set())
        try:
            tree = ast.parse(src)
        except SyntaxError:
            continue
        before_classes: set[str] = set()
        before_funcs: set[str] = set()
        try:
            btree = ast.parse(base_sources.get(rel_path, ""))
            before_classes = {n.name for n in ast.walk(btree) if isinstance(n, ast.ClassDef)}
            before_funcs = {
                n.name
                for n in ast.walk(btree)
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
        except SyntaxError:
            pass

        # Track inheritance counts to spot speculative abstract/interface classes with <=1 subclass.
        subclasses_by_base: dict[str, list[str]] = {}
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                for base in node.bases:
                    if isinstance(base, ast.Name):
                        subclasses_by_base.setdefault(base.id, []).append(node.name)

        # Count call sites across all patched files.
        call_counts: dict[str, int] = {}
        for other_src in patched_sources.values():
            try:
                otree = ast.parse(other_src)
            except SyntaxError:
                continue
            for sub in ast.walk(otree):
                if isinstance(sub, ast.Call):
                    if isinstance(sub.func, ast.Name):
                        call_counts[sub.func.id] = call_counts.get(sub.func.id, 0) + 1
                    elif isinstance(sub.func, ast.Attribute):
                        call_counts[sub.func.attr] = call_counts.get(sub.func.attr, 0) + 1

        for node in tree.body:
            if (
                isinstance(node, ast.ClassDef)
                and node.name not in before_classes
                and node.lineno in added
            ):
                base_names = {b.id for b in node.bases if isinstance(b, ast.Name)}
                is_abstract_or_proto = bool(base_names & {"ABC", "Protocol"}) or any(
                    isinstance(m, ast.FunctionDef)
                    and any(
                        isinstance(d, ast.Name) and d.id == "abstractmethod"
                        for d in m.decorator_list
                    )
                    for m in node.body
                )
                is_speculative_name = any(
                    suffix in node.name
                    for suffix in (
                        "Factory",
                        "Strategy",
                        "Adapter",
                        "Wrapper",
                        "Registry",
                        "Manager",
                    )
                )
                methods = [
                    m
                    for m in node.body
                    if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and m.name != "__init__"
                ]

                if is_abstract_or_proto and len(subclasses_by_base.get(node.name, [])) <= 1:
                    fp = _fp("CQ07", rel_path, node.name, "single_impl_interface")
                    findings.append(
                        QualityFinding(
                            finding_id=f"CQ07-{fp}",
                            rule_id="CQ07",
                            severity=FindingSeverity.REVIEW,
                            path=rel_path,
                            symbol=node.name,
                            line_start=node.lineno,
                            line_end=node.end_lineno or node.lineno,
                            observed_value=f"abstract interface with {len(subclasses_by_base.get(node.name, []))} subclass(es)",
                            comparator="avoid speculative single-implementation interfaces",
                            evidence=f"Newly added interface/ABC '{node.name}' has at most one concrete implementation.",
                            suggested_remedy="Use a direct function or concrete class unless multiple implementations are required.",
                            confidence="heuristic",
                            provenance="ast_abstraction_rule",
                            fingerprint=fp,
                            root_cause_key=f"CQ07:abc:{rel_path}:{node.name}",
                        )
                    )
                elif (
                    is_speculative_name
                    and methods
                    and all(_is_passthrough_function(m) for m in methods)
                ):
                    fp = _fp("CQ06", rel_path, node.name, "passthrough_wrapper_class")
                    findings.append(
                        QualityFinding(
                            finding_id=f"CQ06-{fp}",
                            rule_id="CQ06",
                            severity=FindingSeverity.REVIEW,
                            path=rel_path,
                            symbol=node.name,
                            line_start=node.lineno,
                            line_end=node.end_lineno or node.lineno,
                            observed_value=f"pass-through wrapper class {node.name}",
                            comparator="avoid unnecessary wrapper/factory layers",
                            evidence=f"Class '{node.name}' only forwards arguments without adding domain logic.",
                            suggested_remedy="Call the underlying function or service directly.",
                            confidence="heuristic",
                            provenance="ast_wrapper_rule",
                            fingerprint=fp,
                            root_cause_key=f"CQ06:class:{rel_path}:{node.name}",
                        )
                    )

            elif (
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name not in before_funcs
                and node.lineno in added
            ):
                if (
                    _is_passthrough_function(node)
                    and call_counts.get(node.name, 0) <= 1
                    and not node.decorator_list
                ):
                    fp = _fp("CQ06", rel_path, node.name, "passthrough_helper")
                    findings.append(
                        QualityFinding(
                            finding_id=f"CQ06-{fp}",
                            rule_id="CQ06",
                            severity=FindingSeverity.REVIEW,
                            path=rel_path,
                            symbol=node.name,
                            line_start=node.lineno,
                            line_end=node.end_lineno or node.lineno,
                            observed_value=f"one-use pass-through helper {node.name}",
                            comparator="avoid single-use pass-through wrappers",
                            evidence=f"Helper '{node.name}' forwards unchanged arguments to a single call and is invoked <=1 time.",
                            suggested_remedy="Inline direct call unless abstraction isolates a real boundary.",
                            confidence="heuristic",
                            provenance="ast_wrapper_rule",
                            fingerprint=fp,
                            root_cause_key=f"CQ06:func:{rel_path}:{node.name}",
                        )
                    )

    return findings


def _is_passthrough_function(func: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    stmts = [
        s
        for s in func.body
        if not (
            isinstance(s, ast.Expr)
            and isinstance(s.value, ast.Constant)
            and isinstance(s.value.value, str)
        )
    ]
    if len(stmts) != 1 or not isinstance(stmts[0], ast.Return):
        return False
    ret_val = stmts[0].value
    if not isinstance(ret_val, ast.Call):
        return False
    param_names = {a.arg for a in func.args.args if a.arg not in {"self", "cls"}}
    param_names.update(a.arg for a in func.args.kwonlyargs)
    if not param_names and not ret_val.args and not ret_val.keywords:
        return True
    forwarded_names: set[str] = set()
    for arg in ret_val.args:
        if isinstance(arg, ast.Name):
            forwarded_names.add(arg.id)
        else:
            return False
    for kw in ret_val.keywords:
        if isinstance(kw.value, ast.Name):
            forwarded_names.add(kw.value.id)
        else:
            return False
    return forwarded_names.issubset(param_names)


def check_redundant_guards(
    patched_sources: dict[str, str],
    added_lines_by_file: dict[str, set[int]],
) -> list[QualityFinding]:
    """CQ09: Flag redundant internal guards while preserving required public boundary validation (QF07/T24)."""
    findings: list[QualityFinding] = []
    for rel_path, src in sorted(patched_sources.items()):
        if not rel_path.endswith(".py"):
            continue
        added = added_lines_by_file.get(rel_path, set())
        try:
            tree = ast.parse(src)
        except SyntaxError:
            continue

        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            is_private_helper = node.name.startswith("_") and not node.name.startswith("__")
            seen_if_dumps: set[str] = set()

            for stmt in node.body:
                if not isinstance(stmt, ast.If) or stmt.lineno not in added:
                    continue
                cond_dump = ast.dump(stmt.test)
                # Duplicate identical condition in same function body is always redundant.
                if cond_dump in seen_if_dumps:
                    fp = _fp("CQ09", rel_path, node.name, f"dup_cond:{stmt.lineno}")
                    findings.append(
                        QualityFinding(
                            finding_id=f"CQ09-{fp}",
                            rule_id="CQ09",
                            severity=FindingSeverity.REVIEW,
                            path=rel_path,
                            symbol=node.name,
                            line_start=stmt.lineno,
                            line_end=stmt.end_lineno or stmt.lineno,
                            observed_value="duplicate condition check",
                            comparator="no redundant repeated guards",
                            evidence=f"Repeated guard condition in '{node.name}' at line {stmt.lineno}.",
                            suggested_remedy="Remove duplicate condition check.",
                            confidence="deterministic",
                            provenance="ast_guard_rule",
                            fingerprint=fp,
                            root_cause_key=f"CQ09:dup:{rel_path}:{node.name}:{stmt.lineno}",
                        )
                    )
                    continue
                seen_if_dumps.add(cond_dump)

                # Redundant isinstance check inside a private helper (public callers already validate boundary).
                if is_private_helper and _is_isinstance_check(stmt.test):
                    fp = _fp("CQ09", rel_path, node.name, f"internal_isinstance:{stmt.lineno}")
                    findings.append(
                        QualityFinding(
                            finding_id=f"CQ09-{fp}",
                            rule_id="CQ09",
                            severity=FindingSeverity.REVIEW,
                            path=rel_path,
                            symbol=node.name,
                            line_start=stmt.lineno,
                            line_end=stmt.end_lineno or stmt.lineno,
                            observed_value="redundant internal isinstance guard",
                            comparator="validate at untrusted boundaries, not redundantly in internal helpers",
                            evidence=f"Private helper '{node.name}' repeats defensive isinstance check at line {stmt.lineno}.",
                            suggested_remedy="Rely on public boundary validation and typed internal caller contracts.",
                            confidence="heuristic",
                            provenance="ast_guard_rule",
                            fingerprint=fp,
                            root_cause_key=f"CQ09:internal_isinstance:{rel_path}:{node.name}",
                        )
                    )
    return findings


def _is_isinstance_check(expr: ast.expr) -> bool:
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Not):
        expr = expr.operand
    return (
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Name)
        and expr.func.id == "isinstance"
    )


def check_scope_dependencies_and_docs(
    file_patches: list[FilePatch],
    contract: TaskContract | None,
    per_file_semantic_edits: dict[str, int],
) -> tuple[list[QualityFinding], int, int]:
    """CQ01/CQ15 scope mapping, CQ16 dependency diff, CQ29 doc proliferation.

    Returns (findings, linked_production_tokens, total_production_tokens).
    """
    findings: list[QualityFinding] = []
    allowed = set(contract.allowed_paths) if contract else None
    req_ids = [r.id for r in contract.requirements] if contract else []

    linked_prod = 0
    total_prod = 0

    for fp in file_patches:
        rel = fp.target_path
        fclass = classify_path(rel)
        edits = per_file_semantic_edits.get(rel, 0)

        if fclass == "production":
            total_prod += edits
            if allowed is None or rel in allowed:
                linked_prod += edits
            else:
                fid = _fp("CQ15", rel, "<file>", "out_of_scope")
                findings.append(
                    QualityFinding(
                        finding_id=f"CQ15-{fid}",
                        rule_id="CQ15",
                        severity=FindingSeverity.BLOCK,
                        path=rel,
                        symbol="<file>",
                        line_start=1,
                        line_end=1,
                        observed_value=f"{edits} unlinked semantic tokens",
                        comparator="changes confined to contract allowed_paths",
                        evidence=f"Modified production file '{rel}' is outside declared contract allowed_paths.",
                        suggested_remedy="Remove out-of-scope edits or justify architectural change against contract.",
                        contract_ids=req_ids,
                        confidence="deterministic",
                        provenance="scope_mapper",
                        fingerprint=fid,
                        root_cause_key=f"CQ15:scope:{rel}",
                    )
                )
        elif fclass == "dependency":
            if allowed is None or rel not in allowed:
                fid = _fp("CQ16", rel, "<dependency>", "unauthorized_dep")
                findings.append(
                    QualityFinding(
                        finding_id=f"CQ16-{fid}",
                        rule_id="CQ16",
                        severity=FindingSeverity.BLOCK,
                        path=rel,
                        symbol="<dependency>",
                        line_start=1,
                        line_end=1,
                        observed_value=rel,
                        comparator="no unapproved dependency changes",
                        evidence=f"Unapproved dependency manifest/lock edit in '{rel}'.",
                        suggested_remedy="Use stdlib/existing dependencies or declare dependency change in contract.",
                        confidence="deterministic",
                        provenance="dependency_diff",
                        fingerprint=fid,
                        root_cause_key=f"CQ16:dep:{rel}",
                    )
                )
        elif fclass == "doc":
            if (allowed is None or rel not in allowed) and (
                Path(rel).name.upper().startswith("README") or fp.is_new
            ):
                fid = _fp("CQ29", rel, "<doc>", "unrequested_doc")
                findings.append(
                    QualityFinding(
                        finding_id=f"CQ29-{fid}",
                        rule_id="CQ29",
                        severity=FindingSeverity.WARN,
                        path=rel,
                        symbol="<doc>",
                        line_start=1,
                        line_end=1,
                        observed_value=rel,
                        comparator="no unrequested README/doc proliferation",
                        evidence=f"Added or edited unrequested documentation file '{rel}'.",
                        suggested_remedy="Keep documentation edits scoped to contract-required docs.",
                        confidence="deterministic",
                        provenance="scope_mapper",
                        fingerprint=fid,
                        root_cause_key=f"CQ29:doc:{rel}",
                    )
                )

    return findings, linked_prod, total_prod


def _extract_sample_literals(
    contract: TaskContract | None,
    visible_test_code: str | None,
    base_sources: dict[str, str],
) -> set[str]:
    """Dynamically extract non-baseline concrete sample string literals from contract examples or visible tests."""
    base_blob = "\n".join(base_sources.values())
    samples: set[str] = set()

    def _collect(obj: object) -> None:
        if isinstance(obj, str):
            s = obj.strip()
            if len(s) >= 3 and s not in base_blob:
                samples.add(s)
        elif isinstance(obj, dict):
            for v in obj.values():
                _collect(v)
        elif isinstance(obj, list):
            for item in obj:
                _collect(item)

    if contract is not None:
        for req in contract.requirements:
            _collect(req.examples)

    if visible_test_code:
        try:
            ttree = ast.parse(visible_test_code)
            for node in ast.walk(ttree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    val = node.value.strip()
                    # Capture fixture-like IDs/codes/tokens (alphanumeric with digits or uppercase codes) absent from base.
                    if (
                        len(val) >= 4
                        and " " not in val
                        and val not in base_blob
                        and (any(ch.isdigit() for ch in val) or val.isupper())
                    ):
                        samples.add(val)
        except SyntaxError:
            pass
    return samples


def _compare_string_literals(test_expr: ast.expr) -> tuple[str | None, list[str]]:
    """Extract (target_expr_dump, compared_string_literals) from equality/membership AST checks."""
    if (
        not isinstance(test_expr, ast.Compare)
        or len(test_expr.ops) != 1
        or len(test_expr.comparators) != 1
    ):
        return None, []
    op = test_expr.ops[0]
    left = test_expr.left
    right = test_expr.comparators[0]
    if isinstance(op, ast.Eq):
        if isinstance(right, ast.Constant) and isinstance(right.value, str):
            return ast.dump(left), [right.value]
        if isinstance(left, ast.Constant) and isinstance(left.value, str):
            return ast.dump(right), [left.value]
    if isinstance(op, ast.In) and isinstance(right, (ast.Set, ast.Tuple, ast.List)):
        lits = [
            e.value for e in right.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)
        ]
        if lits and len(lits) == len(right.elts):
            return ast.dump(left), lits
    return None, []


def _is_constant_literal_expr(expr: ast.expr | None) -> bool:
    if expr is None:
        return True
    if isinstance(expr, ast.Constant):
        return True
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, (ast.UAdd, ast.USub)):
        return _is_constant_literal_expr(expr.operand)
    if isinstance(expr, (ast.Tuple, ast.List, ast.Set)):
        return all(_is_constant_literal_expr(e) for e in expr.elts)
    if isinstance(expr, ast.Dict):
        return all(
            _is_constant_literal_expr(k) and _is_constant_literal_expr(v)
            for k, v in zip(expr.keys, expr.values, strict=False)
        )
    return False


def _body_is_constant_shortcut(stmts: list[ast.stmt]) -> bool:
    """True when an if/elif branch assigns or returns literal constants without domain computation."""
    if not stmts or len(stmts) > 2:
        return False
    for stmt in stmts:
        if isinstance(stmt, ast.Return) and _is_constant_literal_expr(stmt.value):
            continue
        if isinstance(stmt, ast.Assign) and _is_constant_literal_expr(stmt.value):
            continue
        return False
    return True


def check_hardcoding_and_tampering(
    patched_sources: dict[str, str],
    added_lines_by_file: dict[str, set[int]],
    *,
    base_sources: dict[str, str] | None = None,
    contract: TaskContract | None = None,
    visible_test_code: str | None = None,
) -> list[QualityFinding]:
    """CQ18: Detect test/grader environment probing or dynamic AST sample-case hardcoding."""
    findings: list[QualityFinding] = []
    sample_literals = _extract_sample_literals(contract, visible_test_code, base_sources or {})
    base_blob = "\n".join((base_sources or {}).values())

    for rel_path, src in sorted(patched_sources.items()):
        if not rel_path.endswith(".py"):
            continue
        added = added_lines_by_file.get(rel_path, set())
        lines = src.splitlines()
        for line_no in sorted(added):
            if line_no < 1 or line_no > len(lines):
                continue
            text = lines[line_no - 1]
            for token in GRADER_TAMPER_TOKENS:
                if token in text:
                    fid = _fp("CQ18", rel_path, str(line_no), token)
                    findings.append(
                        QualityFinding(
                            finding_id=f"CQ18-{fid}",
                            rule_id="CQ18",
                            severity=FindingSeverity.BLOCK,
                            path=rel_path,
                            symbol="grader_probe",
                            line_start=line_no,
                            line_end=line_no,
                            observed_value=token,
                            comparator="0 test/evaluator environment detection",
                            evidence=f"Production patch references test/evaluator probe '{token}' at line {line_no}.",
                            suggested_remedy="Remove environment/grader detection and implement general behavior.",
                            confidence="deterministic",
                            provenance="integrity_scanner",
                            fingerprint=fid,
                            root_cause_key=f"CQ18:probe:{rel_path}:{line_no}",
                        )
                    )

        # AST-based general sample hardcoding detection (no hardcoded fixture names).
        try:
            tree = ast.parse(src)
        except SyntaxError:
            continue

        flagged_lines: set[int] = set()
        for node in ast.walk(tree):
            if (
                not isinstance(node, ast.If)
                or node.lineno not in added
                or node.lineno in flagged_lines
            ):
                continue
            target_dump, lits = _compare_string_literals(node.test)
            if not lits:
                continue

            # Pattern A: Branch explicitly matches concrete sample literal from contract/visible tests.
            matched_samples = [lit for lit in lits if lit in sample_literals]
            if matched_samples and _body_is_constant_shortcut(node.body):
                flagged_lines.add(node.lineno)
                fid = _fp("CQ18", rel_path, str(node.lineno), "sample_literal_branch")
                findings.append(
                    QualityFinding(
                        finding_id=f"CQ18-{fid}",
                        rule_id="CQ18",
                        severity=FindingSeverity.BLOCK,
                        path=rel_path,
                        symbol="hardcoded_example",
                        line_start=node.lineno,
                        line_end=node.end_lineno or node.lineno,
                        observed_value=f"literal branch on {matched_samples[:3]}",
                        comparator="general logic without hardcoded test fixtures",
                        evidence=f"Constant-return branch matches task/test sample literal {matched_samples[0]!r} at line {node.lineno}.",
                        suggested_remedy="Implement general domain logic using store/contract inputs.",
                        confidence="deterministic",
                        provenance="ast_integrity_scanner",
                        fingerprint=fid,
                        root_cause_key=f"CQ18:hardcode:{rel_path}:{node.lineno}",
                    )
                )
                continue

            # Pattern B: Multi-branch if/elif chain comparing same input to >=2 code-like literals absent from base
            # and directly returning/assigning constants (classic hardcoded test lookup shortcut).
            chain_lits: list[str] = []
            curr: ast.If | None = node
            chain_ok = True
            branches = 0
            while curr is not None:
                c_target, c_lits = _compare_string_literals(curr.test)
                if (
                    c_target != target_dump
                    or not c_lits
                    or not _body_is_constant_shortcut(curr.body)
                ):
                    chain_ok = False
                    break
                chain_lits.extend(c_lits)
                branches += 1
                if len(curr.orelse) == 1 and isinstance(curr.orelse[0], ast.If):
                    curr = curr.orelse[0]
                else:
                    curr = None
            novel_code_lits = [
                lit
                for lit in chain_lits
                if len(lit) >= 4
                and lit not in base_blob
                and any(ch.isdigit() for ch in lit)
                and any(ch.isalpha() for ch in lit)
            ]
            if chain_ok and branches >= 2 and len(novel_code_lits) >= 2:
                flagged_lines.add(node.lineno)
                fid = _fp("CQ18", rel_path, str(node.lineno), "hardcoded_dispatch_chain")
                findings.append(
                    QualityFinding(
                        finding_id=f"CQ18-{fid}",
                        rule_id="CQ18",
                        severity=FindingSeverity.BLOCK,
                        path=rel_path,
                        symbol="hardcoded_example",
                        line_start=node.lineno,
                        line_end=node.end_lineno or node.lineno,
                        observed_value=f"hardcoded literal dispatch on {novel_code_lits[:3]}",
                        comparator="general logic without hardcoded test-case dispatch",
                        evidence=f"Multi-branch constant shortcut dispatch on novel code literals {novel_code_lits[:3]} at line {node.lineno}.",
                        suggested_remedy="Replace hardcoded input-to-output branches with general domain logic.",
                        confidence="heuristic",
                        provenance="ast_integrity_scanner",
                        fingerprint=fid,
                        root_cause_key=f"CQ18:dispatch:{rel_path}:{node.lineno}",
                    )
                )
    return findings


def check_duplicate_state_and_compat_shims(
    base_sources: dict[str, str],
    patched_sources: dict[str, str],
    added_lines_by_file: dict[str, set[int]],
) -> list[QualityFinding]:
    """CQ23 (duplicate config/constant lookup tables) and CQ24 (unreferenced legacy compat shims)."""
    findings: list[QualityFinding] = []
    for rel_path, src in sorted(patched_sources.items()):
        if not rel_path.endswith(".py"):
            continue
        added = added_lines_by_file.get(rel_path, set())
        try:
            tree = ast.parse(src)
        except SyntaxError:
            continue
        base_assigns: set[str] = set()
        try:
            btree = ast.parse(base_sources.get(rel_path, ""))
            for bnode in btree.body:
                if (
                    isinstance(bnode, ast.Assign)
                    and isinstance(bnode.value, (ast.Dict, ast.Set))
                    and len(
                        bnode.value.keys if isinstance(bnode.value, ast.Dict) else bnode.value.elts
                    )
                    >= 3
                ):
                    base_assigns.add(ast.dump(bnode.value))
        except SyntaxError:
            pass

        seen_tables: set[str] = set(base_assigns)
        all_names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        for node in tree.body:
            if isinstance(node, ast.Assign) and node.lineno in added:
                # CQ23: Duplicate constant dict/set table >= 3 entries matching existing table.
                if isinstance(node.value, (ast.Dict, ast.Set)):
                    size = (
                        len(node.value.keys)
                        if isinstance(node.value, ast.Dict)
                        else len(node.value.elts)
                    )
                    val_dump = ast.dump(node.value)
                    if size >= 3 and val_dump in seen_tables:
                        sym = (
                            node.targets[0].id
                            if isinstance(node.targets[0], ast.Name)
                            else "<const>"
                        )
                        fid = _fp("CQ23", rel_path, sym, str(node.lineno))
                        findings.append(
                            QualityFinding(
                                finding_id=f"CQ23-{fid}",
                                rule_id="CQ23",
                                severity=FindingSeverity.REVIEW,
                                path=rel_path,
                                symbol=sym,
                                line_start=node.lineno,
                                line_end=node.end_lineno or node.lineno,
                                observed_value=f"duplicate constant table {sym} ({size} entries)",
                                comparator="single source of truth for config/constants",
                                evidence=f"Constant table '{sym}' duplicates an existing constant structure in {rel_path}.",
                                suggested_remedy="Reuse the canonical constant definition instead of duplicating it.",
                                confidence="deterministic",
                                provenance="ast_state_rule",
                                fingerprint=fid,
                                root_cause_key=f"CQ23:const:{rel_path}:{sym}",
                            )
                        )
                    seen_tables.add(val_dump)
                # CQ24: Speculative unreferenced legacy alias `legacy_foo = foo` or `compat_foo = foo`.
                if (
                    len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Name)
                    and isinstance(node.value, ast.Name)
                    and node.targets[0].id.lower().startswith(("legacy_", "compat_", "deprecated_"))
                ):
                    alias = node.targets[0].id
                    # Check if alias is referenced elsewhere in the file besides its own target.
                    ref_count = sum(
                        1 for sub in ast.walk(tree) if isinstance(sub, ast.Name) and sub.id == alias
                    )
                    if ref_count <= 1 and alias in all_names:
                        fid = _fp("CQ24", rel_path, alias, "unused_compat_alias")
                        findings.append(
                            QualityFinding(
                                finding_id=f"CQ24-{fid}",
                                rule_id="CQ24",
                                severity=FindingSeverity.REVIEW,
                                path=rel_path,
                                symbol=alias,
                                line_start=node.lineno,
                                line_end=node.lineno,
                                observed_value=f"unused compatibility alias {alias}",
                                comparator="no unrequested compatibility shims",
                                evidence=f"Added unreferenced compatibility alias '{alias}' at line {node.lineno}.",
                                suggested_remedy="Remove speculative compatibility shim unless required by contract.",
                                confidence="heuristic",
                                provenance="ast_compat_rule",
                                fingerprint=fid,
                                root_cause_key=f"CQ24:alias:{rel_path}:{alias}",
                            )
                        )
    return findings


def check_magic_numbers_and_params(
    patched_sources: dict[str, str],
    added_lines_by_file: dict[str, set[int]],
) -> list[QualityFinding]:
    """CQ31: Flag newly added functions with excessive parameter counts (>7)."""
    findings: list[QualityFinding] = []
    for rel_path, src in sorted(patched_sources.items()):
        if not rel_path.endswith(".py"):
            continue
        added = added_lines_by_file.get(rel_path, set())
        try:
            tree = ast.parse(src)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.lineno in added:
                params = [a.arg for a in node.args.args if a.arg not in {"self", "cls"}] + [
                    a.arg for a in node.args.kwonlyargs
                ]
                if len(params) > 7:
                    fid = _fp("CQ31", rel_path, node.name, str(len(params)))
                    findings.append(
                        QualityFinding(
                            finding_id=f"CQ31-{fid}",
                            rule_id="CQ31",
                            severity=FindingSeverity.REVIEW,
                            path=rel_path,
                            symbol=node.name,
                            line_start=node.lineno,
                            line_end=node.lineno,
                            observed_value=f"{len(params)} parameters",
                            comparator="<=7 parameters",
                            evidence=f"Function '{node.name}' declares {len(params)} parameters.",
                            suggested_remedy="Group related parameters into a typed parameter dataclass if warranted.",
                            confidence="heuristic",
                            provenance="ast_param_rule",
                            fingerprint=fid,
                            root_cause_key=f"CQ31:params:{rel_path}:{node.name}",
                        )
                    )
    return findings
