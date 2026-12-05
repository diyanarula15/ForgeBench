"""Deterministic AST + semantic mutation engine, eligibility classification, and Counterexample Arena."""

from __future__ import annotations

import ast
import io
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


def generate_ast_structural_mutants(
    patched_snapshot_dir: Path,
    ref_patch_text: str,
    contract: TaskContract,
    *,
    max_mutants: int = 12,
) -> list[MutantCandidate]:
    """Generate deterministic AST boundary/operator mutants strictly on lines added by Reference A."""
    file_patches = parse_unified_diff(ref_patch_text)
    default_req = contract.requirements[0].id
    mutants: list[MutantCandidate] = []
    seen_sources: set[tuple[str, str]] = set()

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

        # Apply deterministic token-accurate structural mutations on added lines (never inside strings/comments).
        token_swaps: dict[tuple[int, str], tuple[str, str]] = {
            (tokenize.OP, ">="): ("boundary_gte_gt", ">"),
            (tokenize.OP, "<="): ("boundary_lte_lt", "<"),
            (tokenize.OP, ">"): ("boundary_gt_gte", ">="),
            (tokenize.OP, "<"): ("boundary_lt_lte", "<="),
            (tokenize.OP, "=="): ("eq_to_neq", "!="),
            (tokenize.NAME, "and"): ("bool_and_or", "or"),
            (tokenize.OP, "+"): ("arith_add_sub", "-"),
        }

        try:
            tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
        except (tokenize.TokenError, IndentationError):
            continue

        for tok in tokens:
            line_no = tok.start[0]
            if line_no not in added_lines or line_no < 1 or line_no > len(lines):
                continue
            if tok.start[0] != tok.end[0]:
                continue
            swap = token_swaps.get((tok.type, tok.string))
            if swap is None:
                continue
            op_name, repl_tok = swap
            orig_line = lines[line_no - 1]
            stripped = orig_line.strip()
            if not stripped or stripped.startswith(
                ("#", "def ", "class ", "import ", "from ", '"""', "'''")
            ):
                continue
            col_start = tok.start[1]
            col_end = tok.end[1]
            new_line = orig_line[:col_start] + repl_tok + orig_line[col_end:]
            mutated_lines = list(lines)
            mutated_lines[line_no - 1] = new_line
            mutated_src = "\n".join(mutated_lines) + "\n"
            if (rel_path, mutated_src) in seen_sources:
                continue
            try:
                ast.parse(mutated_src)
            except SyntaxError:
                continue
            seen_sources.add((rel_path, mutated_src))
            mutants.append(
                MutantCandidate(
                    operator_kind="structural",
                    operator_name=op_name,
                    requirement_id=default_req,
                    critical=False,
                    path=rel_path,
                    line_start=line_no,
                    description=f"AST mutation on {rel_path}:{line_no}: {tok.string} -> {repl_tok}",
                    mutated_source=mutated_src,
                    witness_summary=f"Structural operator {op_name} alters branch/calculation on line {line_no}.",
                )
            )
            if len(mutants) >= max_mutants:
                return mutants
    return mutants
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
            )
        )
    return candidates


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
        structural_cands = generate_ast_structural_mutants(
            patched_dir,
            ref_a_patch,
            contract,
            max_mutants=min(remaining_budget, 3),
        )
        all_candidates = semantic_cands + structural_cands

        records: list[MutantRecord] = []
        candidate_map: dict[str, MutantCandidate] = {}
        limits = ResourceLimits(
            timeout_seconds=min(10, policy.budgets.execution_timeout_seconds),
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
                    status=status,
                    eligible=eligible,
                    witness_summary=cand.witness_summary,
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
        test_argv=env_spec.test_argv,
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
    """Enforce G08 mutation score >=0.90, >=min_eligible_mutants, and zero surviving/unresolved critical mutants."""
    summary = summarize_mutation_records(records)
    elig_raw = summary["eligible"]
    eligible = int(elig_raw) if isinstance(elig_raw, int) else 0
    score_raw = summary["mutation_score"]
    score = float(score_raw) if isinstance(score_raw, (int, float)) else None
    crit_surv = summary["critical_survived"]
    crit_inc = summary["critical_inconclusive"]
    assert isinstance(crit_surv, list) and isinstance(crit_inc, list)

    reasons: list[str] = []
    if eligible < policy.certification.min_eligible_mutants:
        reasons.append(
            f"Eligible mutants {eligible} < minimum {policy.certification.min_eligible_mutants}"
        )
    if score is None or score < policy.certification.min_mutation_score:
        reasons.append(
            f"Mutation score {score} < required {policy.certification.min_mutation_score}"
        )
    if policy.certification.require_all_critical_mutants_killed and crit_surv:
        reasons.append(f"{len(crit_surv)} critical eligible mutant(s) survived")
    if not policy.certification.allow_unresolved_critical_mutants and crit_inc:
        reasons.append(f"{len(crit_inc)} critical mutant(s) inconclusive")

    passed = not reasons
    return GateOutcome(
        gate_id="G08",
        name="strength",
        status=GateStatus.PASS if passed else GateStatus.FAIL,
        summary=(
            f"Mutation score {summary['killed']}/{eligible} ({score}) with all critical mutants killed"
            if passed
            else "; ".join(reasons)
        ),
        details=summary,
    )


def _persist_mutants(
    db: Database,
    task_id: str,
    task_version: int,
    records: list[MutantRecord],
) -> None:
    now = utc_now_iso()
    with db.transaction() as conn:
        conn.execute(
            "DELETE FROM mutations WHERE task_id = ? AND task_version = ?;",
            (task_id, task_version),
        )
        for m in records:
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
                    m.id,
                    task_id,
                    task_version,
                    m.operator_kind,
                    m.operator_name,
                    m.requirement_id,
                    1 if m.critical else 0,
                    m.patch_hash,
                    m.status.value,
                    1 if m.eligible else 0,
                    m.witness_summary,
                    canonical_json_str(m.killing_tests),
                    canonical_json_str(m.model_dump(mode="json")),
                    now,
                ),
            )
