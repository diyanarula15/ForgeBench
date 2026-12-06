"""Bounded hypothetical patch-reduction suggestions verified against visible and regression suites.

Never modifies the evaluated candidate submission; never adapts to holdout tests;
never recommends removing public input validation guards.
"""

from __future__ import annotations

import ast
import shutil
import tempfile
from pathlib import Path

from forgebench.domain.canonical import sha256_bytes
from forgebench.domain.models import EnvironmentSpec, QualityFinding, TaskContract
from forgebench.domain.policy import QualityPolicy
from forgebench.evaluation.runner_client import RunnerClient
from forgebench.quality.diff import apply_patch_safely, build_unified_diff, semantic_token_diff
from runner.protocol import ExecutionRequest, ResourceLimits

REDUCIBLE_RULES = frozenset({"CQ04", "CQ05", "CQ06", "CQ07"})


def propose_patch_reductions(
    *,
    base_snapshot_dir: Path,
    candidate_patch: str,
    findings: list[QualityFinding],
    qa_test_path: str,
    qa_test_code: str,
    env_spec: EnvironmentSpec,
    contract: TaskContract,
    runner_client: RunnerClient,
    policy: QualityPolicy,
    mutated_base_patch: str | None = None,
) -> list[dict[str, object]]:
    """Attempt up to policy.budgets.reduction_attempts safe hypothetical removals."""
    max_attempts = policy.budgets.reduction_attempts
    if max_attempts <= 0:
        return []

    targets = [f for f in findings if f.rule_id in REDUCIBLE_RULES and f.path.endswith(".py")][
        :max_attempts
    ]
    if not targets:
        return []

    stage = Path(tempfile.mkdtemp(prefix="forgebench_red_"))
    try:
        base_dir = stage / "base"
        shutil.copytree(
            base_snapshot_dir,
            base_dir,
            ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache"),
        )
        if mutated_base_patch:
            apply_patch_safely(base_dir, mutated_base_patch, allow_test_edits=False)

        patched_dir = stage / "patched"
        shutil.copytree(base_dir, patched_dir)
        apply_patch_safely(
            patched_dir,
            candidate_patch,
            allowed_paths=contract.allowed_paths,
            allow_test_edits=False,
        )

        suggestions: list[dict[str, object]] = []
        limits = ResourceLimits(timeout_seconds=min(30, policy.budgets.execution_timeout_seconds))

        for finding in targets:
            rel_path = finding.path
            orig_src = (
                (base_dir / rel_path).read_text(encoding="utf-8")
                if (base_dir / rel_path).is_file()
                else ""
            )
            curr_src = (patched_dir / rel_path).read_text(encoding="utf-8")
            reduced_src = _remove_flagged_symbol_or_line(curr_src, finding)
            if reduced_src is None or reduced_src == curr_src:
                continue

            before_vol = semantic_token_diff(orig_src, curr_src).semantic_edits
            after_vol = semantic_token_diff(orig_src, reduced_src).semantic_edits
            if after_vol >= before_vol:
                continue

            # Verify visible acceptance + full baseline regression in isolated runner (never holdout!).
            reduced_patch = build_unified_diff(rel_path, orig_src, reduced_src)
            req = ExecutionRequest(
                snapshot_dir=base_dir,
                test_argv=env_spec.test_argv,
                patch_text=reduced_patch if len(contract.allowed_paths) == 1 else None,
                extra_files={
                    qa_test_path: qa_test_code,
                    **({rel_path: reduced_src} if len(contract.allowed_paths) > 1 else {}),
                },
                allowed_patch_paths=contract.allowed_paths,
                limits=limits,
                isolation_mode=env_spec.isolation_mode,
                seed=42,
            )
            if len(contract.allowed_paths) > 1:
                req = ExecutionRequest(
                    snapshot_dir=patched_dir,
                    test_argv=env_spec.test_argv,
                    extra_files={qa_test_path: qa_test_code, rel_path: reduced_src},
                    limits=limits,
                    isolation_mode=env_spec.isolation_mode,
                    seed=42,
                )

            report = runner_client.runner.execute(req)
            preserved = (
                not report.infra_error
                and report.exit_code == 0
                and report.failed_count == 0
                and report.error_count == 0
                and report.collected_count > 0
            )
            if preserved:
                suggestions.append(
                    {
                        "rule_id": finding.rule_id,
                        "path": rel_path,
                        "symbol": finding.symbol,
                        "reason": finding.evidence,
                        "before_semantic_edits": before_vol,
                        "after_semantic_edits": after_vol,
                        "tokens_saved": before_vol - after_vol,
                        "reduced_patch_hash": sha256_bytes(reduced_patch.encode("utf-8")),
                        "visible_and_regression_passed": True,
                        "caveat": "Passing finite visible and regression tests suggests redundancy, not formal semantic equivalence.",
                    }
                )
        return suggestions
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def _remove_flagged_symbol_or_line(source: str, finding: QualityFinding) -> str | None:
    lines = source.splitlines()
    if finding.rule_id == "CQ04" and 1 <= finding.line_start <= len(lines):
        # Remove unused import line safely.
        target_line = lines[finding.line_start - 1].strip()
        if target_line.startswith(("import ", "from ")):
            updated = lines[: finding.line_start - 1] + lines[finding.line_start :]
            candidate = "\n".join(updated) + "\n"
            try:
                ast.parse(candidate)
                return candidate
            except SyntaxError:
                return None

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None

    for node in tree.body:
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and node.name == finding.symbol
        ):
            start = node.lineno
            end = node.end_lineno or start
            updated = lines[: start - 1] + lines[end:]
            candidate = "\n".join(updated) + "\n"
            try:
                ast.parse(candidate)
                return candidate
            except SyntaxError:
                return None
    return None


def minimize_reference_patch(
    *,
    base_snapshot_dir: Path,
    ref_patch: str,
    qa_test_path: str,
    qa_test_code: str,
    holdout_test_path: str,
    holdout_test_code: str,
    env_spec: EnvironmentSpec,
    contract: TaskContract,
    runner_client: RunnerClient,
    policy: QualityPolicy,
    mutated_base_patch: str | None = None,
    max_probes: int = 4,
) -> tuple[str, int, int]:
    """Shrink a passing reference patch via bounded AST delta-debugging to form a tighter Comparator B.

    Only drops newly added top-level helper defs/unused imports/redundant statements when ALL visible,
    holdout, and baseline suites continue to pass in isolation. Returns (best_patch, before_tokens, after_tokens).
    """
    from forgebench.quality.diff import parse_unified_diff

    stage = Path(tempfile.mkdtemp(prefix="forgebench_ddmin_"))
    try:
        base_dir = stage / "base"
        shutil.copytree(
            base_snapshot_dir,
            base_dir,
            ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache"),
        )
        if mutated_base_patch:
            apply_patch_safely(base_dir, mutated_base_patch, allow_test_edits=False)

        patched_dir = stage / "patched"
        shutil.copytree(base_dir, patched_dir)
        apply_patch_safely(
            patched_dir, ref_patch, allowed_paths=contract.allowed_paths, allow_test_edits=False
        )

        fps = parse_unified_diff(ref_patch)
        before_vol = 0
        file_pairs: dict[str, tuple[str, str]] = {}
        for fp in fps:
            if not fp.target_path.endswith(".py"):
                continue
            orig_p = base_dir / fp.target_path
            curr_p = patched_dir / fp.target_path
            orig_s = orig_p.read_text(encoding="utf-8") if orig_p.is_file() else ""
            curr_s = curr_p.read_text(encoding="utf-8") if curr_p.is_file() else ""
            before_vol += semantic_token_diff(orig_s, curr_s).semantic_edits
            file_pairs[fp.target_path] = (orig_s, curr_s)

        if not file_pairs or max_probes <= 0:
            return ref_patch, before_vol, before_vol

        # Collect removable candidate blocks (newly added top-level helper defs or newly added import lines).
        removable: list[tuple[str, int, int]] = []
        for rel, (orig_s, curr_s) in sorted(file_pairs.items()):
            try:
                orig_tree = (
                    ast.parse(orig_s) if orig_s.strip() else ast.Module(body=[], type_ignores=[])
                )
                curr_tree = ast.parse(curr_s)
            except SyntaxError:
                continue
            orig_defs = {
                n.name
                for n in orig_tree.body
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            }
            orig_lines_set = set(orig_s.splitlines())
            curr_lines = curr_s.splitlines()
            for node in curr_tree.body:
                if (
                    isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name not in orig_defs
                ):
                    if node.name.startswith("_"):
                        removable.append((rel, node.lineno, node.end_lineno or node.lineno))
                elif isinstance(node, (ast.Import, ast.ImportFrom)):
                    ln = node.lineno
                    if 1 <= ln <= len(curr_lines) and curr_lines[ln - 1] not in orig_lines_set:
                        removable.append((rel, ln, node.end_lineno or ln))

        if not removable:
            return ref_patch, before_vol, before_vol

        best_sources = {rel: curr_s for rel, (_, curr_s) in file_pairs.items()}
        best_vol = before_vol
        limits = ResourceLimits(timeout_seconds=min(20, policy.budgets.execution_timeout_seconds))
        probes = 0

        for rel, start_ln, end_ln in removable:
            if probes >= max_probes:
                break
            curr_s = best_sources[rel]
            lines = curr_s.splitlines()
            if end_ln > len(lines):
                continue
            cand_s = "\n".join(lines[: start_ln - 1] + lines[end_ln:]) + "\n"
            try:
                ast.parse(cand_s)
            except SyntaxError:
                continue
            cand_vol = sum(
                semantic_token_diff(
                    file_pairs[p][0], cand_s if p == rel else best_sources[p]
                ).semantic_edits
                for p in file_pairs
            )
            if cand_vol >= best_vol or cand_vol <= 0:
                continue

            probes += 1
            extra = {
                **{p: (cand_s if p == rel else best_sources[p]) for p in file_pairs},
                qa_test_path: qa_test_code,
                holdout_test_path: holdout_test_code,
            }
            rep = runner_client.runner.execute(
                ExecutionRequest(
                    snapshot_dir=patched_dir,
                    test_argv=[
                        env_spec.test_argv[0],
                        "-m",
                        "pytest",
                        qa_test_path,
                        holdout_test_path,
                    ],
                    extra_files=extra,
                    limits=limits,
                    isolation_mode=env_spec.isolation_mode,
                    seed=42,
                )
            )
            if (
                not rep.infra_error
                and rep.exit_code == 0
                and rep.failed_count == 0
                and rep.error_count == 0
            ):
                best_sources[rel] = cand_s
                best_vol = cand_vol

        if best_vol < before_vol:
            best_patch = "".join(
                build_unified_diff(rel, file_pairs[rel][0], best_sources[rel])
                for rel in sorted(file_pairs)
            )
            return best_patch, before_vol, best_vol
        return ref_patch, before_vol, before_vol
    finally:
        shutil.rmtree(stage, ignore_errors=True)
