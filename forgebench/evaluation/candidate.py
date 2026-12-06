"""Candidate patch evaluation, performance benchmark protocol, and offline multi-run replay."""

from __future__ import annotations

import json
import math
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Literal

from forgebench import HARNESS_VERSION
from forgebench.config import AccessScope
from forgebench.domain.canonical import canonical_json_str, sha256_json
from forgebench.domain.errors import ForgeBenchError
from forgebench.domain.models import (
    ArtifactVisibility,
    CandidateEvaluation,
    EnvironmentSpec,
    ExecutionReport,
    FunctionalStatus,
    GateOutcome,
    GateStatus,
    PerformanceSummary,
    QualityStatus,
    ReplayReport,
    ReplayRunResult,
    TaskContract,
    utc_now_iso,
)
from forgebench.domain.policy import QualityPolicy
from forgebench.evaluation.runner_client import RunnerClient
from forgebench.evaluation.validator import normalize_test_outcomes
from forgebench.persistence.artifacts import ArtifactStore
from forgebench.persistence.db import Database
from forgebench.quality.diff import apply_patch_safely, parse_unified_diff, validate_patch_paths
from forgebench.quality.reduction import propose_patch_reductions
from forgebench.quality.scoring import QualityEvaluator
from runner.protocol import ExecutionRequest, ResourceLimits


def evaluate_candidate_patch(
    *,
    task_id: str,
    task_version: int,
    candidate_label: str,
    patch_text: str,
    snapshot_hash: str,
    env_spec: EnvironmentSpec,
    contract: TaskContract,
    policy: QualityPolicy,
    qa_test_path: str,
    qa_test_code: str,
    holdout_test_path: str,
    holdout_test_code: str,
    ref_a_patch: str,
    reference_volumes: list[int],
    runner_client: RunnerClient,
    artifacts: ArtifactStore,
    db: Database,
    include_reduction: bool = False,
    run_performance: bool = True,
) -> CandidateEvaluation:
    """Grade an external candidate patch against fresh base with correctness and quality separated."""
    eval_id = str(uuid.uuid4())
    now = utc_now_iso()
    patch_bytes = patch_text.encode("utf-8")
    patch_meta = artifacts.put(
        patch_bytes,
        artifact_type="candidate_patch",
        visibility=ArtifactVisibility.OPERATOR,
        media_type="text/x-diff",
    )

    with runner_client.checkout_snapshot(snapshot_hash) as snap_dir:
        # Prepare base (applying mutated_base_patch for synthetic bug_repair tasks).
        work_base = Path(tempfile.mkdtemp(prefix="forgebench_candbase_"))
        try:
            shutil.copytree(snap_dir, work_base / "repo")
            repo_base = work_base / "repo"
            if contract.mutated_base_patch:
                apply_patch_safely(repo_base, contract.mutated_base_patch, allow_test_edits=False)

            # 1. Validate candidate patch BEFORE execution (T27 / T28 / CQ02).
            try:
                parsed_patches = parse_unified_diff(
                    patch_text, max_patch_bytes=policy.budgets.max_patch_bytes
                )
                validate_patch_paths(
                    parsed_patches,
                    snapshot_root=repo_base,
                    allowed_paths=contract.allowed_paths,
                    allow_test_edits=False,
                )
            except ForgeBenchError as exc:
                invalid_eval = CandidateEvaluation(
                    id=eval_id,
                    task_id=task_id,
                    task_version=task_version,
                    candidate_label=candidate_label,
                    candidate_patch_hash=patch_meta.sha256,
                    harness_version=HARNESS_VERSION,
                    policy_hash=policy.policy_hash(),
                    isolation_mode=env_spec.isolation_mode,
                    assurance_label=env_spec.assurance_label,
                    functional_status=FunctionalStatus.INVALID_PATCH,
                    quality_status=QualityStatus.FAIL,
                    rankable=False,
                    composite_score=None,
                    applicability_mask={},
                    performance=PerformanceSummary(
                        applicable=False,
                        status="not_applicable",
                        reason=f"invalid_patch:{exc.message}",
                    ),
                    result_hash="",
                    created_at=now,
                )
                return _finalize_and_persist_evaluation(invalid_eval, artifacts, db)

            limits = ResourceLimits(
                timeout_seconds=policy.budgets.execution_timeout_seconds,
                memory_mb=policy.budgets.execution_memory_mb,
                cpu_count=policy.budgets.execution_cpu_count,
                pid_limit=policy.budgets.execution_pid_limit,
                max_log_bytes=policy.budgets.max_log_bytes,
            )

            # 2. Execute visible tests, frozen holdout tests, and full baseline regression independently.
            vis_report, vis_hash = runner_client.run_and_record(
                ExecutionRequest(
                    snapshot_dir=repo_base,
                    test_argv=[sys.executable, "-m", "pytest", qa_test_path],
                    patch_text=patch_text,
                    extra_files={qa_test_path: qa_test_code},
                    allowed_patch_paths=contract.allowed_paths,
                    collect_branch_coverage=True,
                    changed_paths=contract.allowed_paths,
                    limits=limits,
                    isolation_mode=env_spec.isolation_mode,
                    env_id=env_spec.id,
                    patch_hash=patch_meta.sha256,
                    seed=42,
                ),
                role="candidate_visible",
                task_id=task_id,
                task_version=task_version,
                visibility=ArtifactVisibility.PUBLIC,
            )

            hold_report, hold_hash = runner_client.run_and_record(
                ExecutionRequest(
                    snapshot_dir=repo_base,
                    test_argv=[sys.executable, "-m", "pytest", holdout_test_path],
                    patch_text=patch_text,
                    extra_files={holdout_test_path: holdout_test_code},
                    allowed_patch_paths=contract.allowed_paths,
                    limits=limits,
                    isolation_mode=env_spec.isolation_mode,
                    env_id=env_spec.id,
                    patch_hash=patch_meta.sha256,
                    seed=42,
                ),
                role="candidate_holdout",
                task_id=task_id,
                task_version=task_version,
                visibility=ArtifactVisibility.PRIVATE_HOLDOUT,
            )

            reg_report, reg_hash = runner_client.run_and_record(
                ExecutionRequest(
                    snapshot_dir=repo_base,
                    test_argv=env_spec.test_argv,
                    patch_text=patch_text,
                    allowed_patch_paths=contract.allowed_paths,
                    limits=limits,
                    isolation_mode=env_spec.isolation_mode,
                    env_id=env_spec.id,
                    patch_hash=patch_meta.sha256,
                    seed=42,
                ),
                role="candidate_regression",
                task_id=task_id,
                task_version=task_version,
                visibility=ArtifactVisibility.PUBLIC,
            )

            func_status = _determine_functional_status(
                vis_report, hold_report, reg_report, env_spec.baseline_test_ids
            )

            # 3. Clean-code and minimality evaluation (never modifies candidate patch!).
            evaluator = QualityEvaluator()
            q_report = evaluator.analyze(
                base_snapshot_dir=snap_dir,
                patch_text=patch_text,
                policy=policy,
                contract=contract,
                reference_volumes=reference_volumes,
                profile="candidate",
                mutated_base_patch=contract.mutated_base_patch,
                visible_test_code=qa_test_code,
            )
            q_meta = artifacts.put_json(
                q_report.model_dump(mode="json"),
                artifact_type="candidate_quality_report",
                visibility=ArtifactVisibility.PUBLIC,
            )

            # 4. Performance workload benchmark (only when published AND functionally passing).
            if (
                run_performance
                and contract.performance_workload
                and func_status == FunctionalStatus.PASS
            ):
                perf = run_performance_workload(
                    base_dir=repo_base,
                    ref_patch=ref_a_patch,
                    candidate_patch=patch_text,
                    contract=contract,
                    policy=policy,
                )
            else:
                perf = PerformanceSummary(
                    applicable=False,
                    status="not_applicable",
                    reason="no_published_workload"
                    if not contract.performance_workload
                    else "functional_not_passed",
                )

            # 5. Optional hypothetical patch-reduction suggestions (operator-only; never alters submission).
            reductions: list[dict[str, object]] = []
            if include_reduction and func_status == FunctionalStatus.PASS:
                reductions = propose_patch_reductions(
                    base_snapshot_dir=snap_dir,
                    candidate_patch=patch_text,
                    findings=q_report.findings,
                    qa_test_path=qa_test_path,
                    qa_test_code=qa_test_code,
                    env_spec=env_spec,
                    contract=contract,
                    runner_client=runner_client,
                    policy=policy,
                    mutated_base_patch=contract.mutated_base_patch,
                )

            rankable = (
                func_status == FunctionalStatus.PASS
                and q_report.status != QualityStatus.INCOMPLETE
                and q_report.composite_score is not None
            )

            vis_ok = (
                not vis_report.infra_error
                and vis_report.exit_code == 0
                and vis_report.failed_count == 0
                and vis_report.error_count == 0
                and vis_report.collected_count > 0
            )
            hold_ok = (
                not hold_report.infra_error
                and hold_report.exit_code == 0
                and hold_report.failed_count == 0
                and hold_report.error_count == 0
                and hold_report.collected_count > 0
            )
            evaluation = CandidateEvaluation(
                id=eval_id,
                task_id=task_id,
                task_version=task_version,
                candidate_label=candidate_label,
                candidate_patch_hash=patch_meta.sha256,
                harness_version=HARNESS_VERSION,
                policy_hash=policy.policy_hash(),
                isolation_mode=env_spec.isolation_mode,
                assurance_label=env_spec.assurance_label,
                functional_status=func_status,
                quality_status=q_report.status,
                rankable=rankable,
                composite_score=q_report.composite_score
                if func_status == FunctionalStatus.PASS
                else None,
                applicability_mask=q_report.applicability_mask,
                visible_passed=vis_ok,
                holdout_passed=hold_ok,
                visible_only_pass=bool(vis_ok and not hold_ok),
                visible_execution_hash=vis_hash,
                holdout_execution_hash=hold_hash,
                regression_execution_hash=reg_hash,
                quality_report_hash=q_meta.sha256,
                performance=perf,
                reduction_suggestions=reductions,
                result_hash="",
                created_at=now,
            )
            saved = _finalize_and_persist_evaluation(evaluation, artifacts, db)

            # Persist quality findings linked to evaluation_id.
            with db.transaction() as conn:
                for f in q_report.findings:
                    conn.execute(
                        """
                        INSERT INTO quality_findings (
                            id, task_id, task_version, evaluation_id, rule_id, rule_version, severity,
                            path, symbol, line_start, line_end, evidence, disposition, fingerprint, payload_json, created_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                        """,
                        (
                            f"{eval_id[:8]}-{f.finding_id}",
                            task_id,
                            task_version,
                            eval_id,
                            f.rule_id,
                            f.rule_version,
                            f.severity.value,
                            f.path,
                            f.symbol,
                            f.line_start,
                            f.line_end,
                            f.evidence,
                            f.disposition.value,
                            f.fingerprint,
                            canonical_json_str(f.model_dump(mode="json")),
                            now,
                        ),
                    )
            return saved
        finally:
            shutil.rmtree(work_base, ignore_errors=True)


def _determine_functional_status(
    vis: ExecutionReport,
    hold: ExecutionReport,
    reg: ExecutionReport,
    baseline_ids: list[str],
) -> FunctionalStatus:
    if (
        vis.infra_error
        or hold.infra_error
        or reg.infra_error
        or vis.timed_out
        or hold.timed_out
        or reg.timed_out
    ):
        return FunctionalStatus.INFRA_ERROR
    vis_ok = (
        vis.exit_code == 0
        and vis.collected_count > 0
        and vis.failed_count == 0
        and vis.error_count == 0
        and vis.skipped_count == 0
    )
    hold_ok = (
        hold.exit_code == 0
        and hold.collected_count > 0
        and hold.failed_count == 0
        and hold.error_count == 0
        and hold.skipped_count == 0
    )
    reg_outcomes = normalize_test_outcomes(reg)
    reg_ok = (
        reg.exit_code == 0
        and reg.failed_count == 0
        and reg.error_count == 0
        and all(reg_outcomes.get(tid) == "passed" for tid in baseline_ids)
    )
    return FunctionalStatus.PASS if (vis_ok and hold_ok and reg_ok) else FunctionalStatus.FAIL


def _finalize_and_persist_evaluation(
    evaluation: CandidateEvaluation,
    artifacts: ArtifactStore,
    db: Database,
) -> CandidateEvaluation:
    payload = evaluation.model_dump(mode="json")
    payload.pop("result_hash", None)
    meta = artifacts.put_json(
        payload, artifact_type="candidate_evaluation", visibility=ArtifactVisibility.PUBLIC
    )
    final_eval = evaluation.model_copy(update={"result_hash": meta.sha256})
    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO evaluations (
                id, task_id, task_version, candidate_label, candidate_patch_hash, harness_version,
                policy_hash, functional_status, quality_status, rankable, composite_score,
                applicability_mask_json, result_hash, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                final_eval.id,
                final_eval.task_id,
                final_eval.task_version,
                final_eval.candidate_label,
                final_eval.candidate_patch_hash,
                final_eval.harness_version,
                final_eval.policy_hash,
                final_eval.functional_status.value,
                final_eval.quality_status.value,
                1 if final_eval.rankable else 0,
                final_eval.composite_score,
                canonical_json_str(final_eval.applicability_mask),
                final_eval.result_hash,
                final_eval.created_at,
            ),
        )
    return final_eval


def run_performance_workload(
    *,
    base_dir: Path,
    ref_patch: str,
    candidate_patch: str,
    contract: TaskContract,
    policy: QualityPolicy,
    seed: int = 42,
) -> PerformanceSummary:
    """Interleaved warmup + measured repetitions with CV noise check and nearest-rank p95."""
    workload = contract.performance_workload
    if not workload or not isinstance(workload.get("script"), str):
        return PerformanceSummary(
            applicable=False, status="not_applicable", reason="no_workload_script"
        )

    script = str(workload["script"])
    expected_result = workload.get("expected_result")
    warmups = policy.performance.warmups
    reps = policy.performance.repetitions

    stage = Path(tempfile.mkdtemp(prefix="forgebench_perf_"))
    try:
        ref_dir = stage / "ref"
        cand_dir = stage / "cand"
        shutil.copytree(base_dir, ref_dir)
        shutil.copytree(base_dir, cand_dir)
        apply_patch_safely(
            ref_dir, ref_patch, allowed_paths=contract.allowed_paths, allow_test_edits=False
        )
        apply_patch_safely(
            cand_dir, candidate_patch, allowed_paths=contract.allowed_paths, allow_test_edits=False
        )

        driver = (
            "import json, resource, time\n"
            + script
            + "\n"
            + f"for _ in range({warmups}):\n"
            + "    obj = setup(); res = run(obj)\n"
            + "samples = []\n"
            + f"for _ in range({reps}):\n"
            + "    obj = setup()\n"
            + "    t0 = time.perf_counter()\n"
            + "    res = run(obj)\n"
            + "    samples.append((time.perf_counter() - t0) * 1000.0)\n"
            + "rss = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)\n"
            + "print(json.dumps({'result': res, 'samples_ms': samples, 'rss': rss}))\n"
        )

        # Interleave order deterministically using fixed seed.
        rng = random.Random(seed)
        order = ["ref", "cand"]
        rng.shuffle(order)
        outputs: dict[str, dict[str, object]] = {}
        for label in order:
            tdir = ref_dir if label == "ref" else cand_dir
            pypath = str(tdir / "src") if (tdir / "src").is_dir() else str(tdir)
            proc = subprocess.run(
                [sys.executable, "-c", driver],
                cwd=str(tdir),
                env={"PATH": "", "PYTHONPATH": pypath, "PYTHONHASHSEED": str(seed)},
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if proc.returncode != 0:
                return PerformanceSummary(
                    applicable=True,
                    status="inconclusive",
                    reason=f"workload_failed_on_{label}",
                    warmups=warmups,
                    repetitions=reps,
                )
            outputs[label] = json.loads(proc.stdout.strip())

        if expected_result is not None and outputs["cand"].get("result") != expected_result:
            return PerformanceSummary(
                applicable=True,
                status="fail",
                reason="candidate_workload_result_mismatch",
                warmups=warmups,
                repetitions=reps,
            )

        raw_ref_samples = outputs["ref"].get("samples_ms")
        raw_cand_samples = outputs["cand"].get("samples_ms")
        assert isinstance(raw_ref_samples, list) and isinstance(raw_cand_samples, list)
        ref_samples = [float(x) for x in raw_ref_samples]
        cand_samples = [float(x) for x in raw_cand_samples]
        ref_med = statistics.median(ref_samples)
        cand_med = statistics.median(cand_samples)
        sorted_cand = sorted(cand_samples)
        p95_idx = max(0, min(len(sorted_cand) - 1, math.ceil(0.95 * len(sorted_cand)) - 1))
        cand_p95 = sorted_cand[p95_idx]

        mean_cand = statistics.mean(cand_samples)
        cv = (
            (statistics.stdev(cand_samples) / mean_cand)
            if (len(cand_samples) > 1 and mean_cand > 0)
            else 0.0
        )
        slowdown = (cand_med / ref_med) if ref_med > 0.05 else None

        ref_rss = int(str(outputs["ref"].get("rss", 0)))
        cand_rss = int(str(outputs["cand"].get("rss", 0)))
        mem_ratio = round(cand_rss / ref_rss, 4) if ref_rss > 0 else None

        status: Literal["pass", "review", "fail", "inconclusive", "not_applicable"]
        if slowdown is None or cv > policy.performance.noise_cv_limit:
            status = "inconclusive"
            reason = "timer_too_short_or_noisy_cv"
        elif slowdown > policy.performance.slowdown_review_ratio or (
            mem_ratio is not None and mem_ratio > policy.performance.memory_review_ratio
        ):
            status = "review"
            reason = f"slowdown_ratio={slowdown:.2f}x"
        else:
            status = "pass"
            reason = "within_policy_thresholds"

        return PerformanceSummary(
            applicable=True,
            status=status,
            reason=reason,
            warmups=warmups,
            repetitions=reps,
            reference_median_ms=round(ref_med, 4),
            candidate_median_ms=round(cand_med, 4),
            candidate_p95_ms=round(cand_p95, 4),
            slowdown_ratio=round(slowdown, 4) if slowdown is not None else None,
            reference_peak_rss_kb=ref_rss,
            candidate_peak_rss_kb=cand_rss,
            memory_ratio=mem_ratio,
            cv=round(cv, 4),
            raw_samples_ms=[round(x, 4) for x in cand_samples],
        )
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def replay_frozen_task(
    *,
    task_id: str,
    task_version: int,
    runs: int,
    snapshot_hash: str,
    role_hashes: dict[str, str],
    env_spec: EnvironmentSpec,
    contract: TaskContract,
    policy: QualityPolicy,
    qa_test_path: str,
    holdout_test_path: str,
    runner_client: RunnerClient,
    artifacts: ArtifactStore,
    db: Database,
    persist: bool = True,
) -> tuple[ReplayReport, GateOutcome]:
    """Verify frozen artifact hashes and execute N clean offline replays without any model access."""
    replay_id = str(uuid.uuid4())
    now = utc_now_iso()

    # 1. Verify EVERY frozen artifact BEFORE executing anything (T33).
    manifest_errors: list[str] = []
    all_to_verify = {"snapshot": snapshot_hash, **role_hashes}
    for role, digest in sorted(all_to_verify.items()):
        ok, reason = artifacts.verify(digest)
        if not ok:
            manifest_errors.append(f"{role} ({digest}): {reason}")

    if manifest_errors:
        report = ReplayReport(
            id=replay_id,
            task_id=task_id,
            task_version=task_version,
            requested_runs=runs,
            manifest_verified=False,
            manifest_errors=manifest_errors,
            normalized_match=False,
            isolation_mode=env_spec.isolation_mode,
            assurance_label=env_spec.assurance_label,
            policy_hash=policy.policy_hash(),
            created_at=now,
        )
        gate = GateOutcome(
            gate_id="G10",
            name="stability",
            status=GateStatus.FAIL,
            summary=f"Replay blocked by artifact tamper/hash mismatch: {manifest_errors[0]}",
            details={"manifest_errors": manifest_errors},
        )
        if persist:
            _persist_replay(report, artifacts, db)
        return report, gate

    qa_code = artifacts.get_text(role_hashes["visible_tests"], scope=AccessScope.OPERATOR)
    holdout_code = artifacts.get_text(role_hashes["holdout_tests"], scope=AccessScope.OPERATOR)
    ref_a_patch = artifacts.get_text(role_hashes["reference_a_patch"], scope=AccessScope.OPERATOR)
    ref_b_patch = (
        artifacts.get_text(role_hashes["reference_b_patch"], scope=AccessScope.OPERATOR)
        if "reference_b_patch" in role_hashes
        else None
    )

    run_results: list[ReplayRunResult] = []
    limits = ResourceLimits(
        timeout_seconds=policy.budgets.execution_timeout_seconds,
        memory_mb=policy.budgets.execution_memory_mb,
        cpu_count=policy.budgets.execution_cpu_count,
        pid_limit=policy.budgets.execution_pid_limit,
        max_log_bytes=policy.budgets.max_log_bytes,
    )

    with runner_client.checkout_snapshot(snapshot_hash) as snap_dir:
        work_base = Path(tempfile.mkdtemp(prefix="forgebench_replay_"))
        try:
            shutil.copytree(snap_dir, work_base / "repo")
            repo_base = work_base / "repo"
            if contract.mutated_base_patch:
                apply_patch_safely(repo_base, contract.mutated_base_patch, allow_test_edits=False)

            for idx in range(1, runs + 1):
                base_rep = runner_client.runner.execute(
                    ExecutionRequest(
                        snapshot_dir=repo_base,
                        test_argv=[sys.executable, "-m", "pytest", qa_test_path],
                        extra_files={qa_test_path: qa_code},
                        limits=limits,
                        isolation_mode=env_spec.isolation_mode,
                        seed=42,
                    )
                )
                ref_outs: dict[str, dict[str, str]] = {}
                total_dur = base_rep.duration_seconds
                replay_refs: list[tuple[str, str]] = [("reference_a", ref_a_patch)]
                if ref_b_patch is not None:
                    replay_refs.append(("reference_b", ref_b_patch))
                for rname, rpatch in replay_refs:
                    r_rep = runner_client.runner.execute(
                        ExecutionRequest(
                            snapshot_dir=repo_base,
                            test_argv=[
                                sys.executable,
                                "-m",
                                "pytest",
                                qa_test_path,
                                holdout_test_path,
                            ],
                            patch_text=rpatch,
                            extra_files={qa_test_path: qa_code, holdout_test_path: holdout_code},
                            allowed_patch_paths=contract.allowed_paths,
                            limits=limits,
                            isolation_mode=env_spec.isolation_mode,
                            seed=42,
                        )
                    )
                    ref_outs[rname] = normalize_test_outcomes(r_rep)
                    total_dur += r_rep.duration_seconds

                base_norm = normalize_test_outcomes(base_rep)
                canon_hash = sha256_json({"base": base_norm, "references": ref_outs})
                run_results.append(
                    ReplayRunResult(
                        run_index=idx,
                        base_outcomes=base_norm,
                        reference_outcomes=ref_outs,
                        duration_seconds=round(total_dur, 4),
                        canonical_outcome_hash=canon_hash,
                    )
                )
        finally:
            shutil.rmtree(work_base, ignore_errors=True)

    unique_hashes = {r.canonical_outcome_hash for r in run_results}
    normalized_match = len(unique_hashes) == 1 and len(run_results) == runs
    durations = [r.duration_seconds for r in run_results]

    report = ReplayReport(
        id=replay_id,
        task_id=task_id,
        task_version=task_version,
        requested_runs=runs,
        manifest_verified=True,
        manifest_errors=[],
        normalized_match=normalized_match,
        isolation_mode=env_spec.isolation_mode,
        assurance_label=env_spec.assurance_label,
        policy_hash=policy.policy_hash(),
        runs=run_results,
        timing_min_seconds=round(min(durations), 4) if durations else None,
        timing_median_seconds=round(statistics.median(durations), 4) if durations else None,
        timing_max_seconds=round(max(durations), 4) if durations else None,
        created_at=now,
    )
    if persist:
        _persist_replay(report, artifacts, db)

    gate = GateOutcome(
        gate_id="G10",
        name="stability",
        status=GateStatus.PASS if normalized_match else GateStatus.FAIL,
        summary=(
            f"All {runs} clean replays matched canonical normalized outcomes"
            if normalized_match
            else f"Divergent outcomes across {runs} replays ({len(unique_hashes)} distinct hashes)"
        ),
        details={
            "runs": runs,
            "unique_outcome_hashes": sorted(unique_hashes),
            "timing_median_seconds": report.timing_median_seconds,
        },
    )
    return report, gate


def _persist_replay(report: ReplayReport, artifacts: ArtifactStore, db: Database) -> None:
    meta = artifacts.put_json(
        report.model_dump(mode="json"),
        artifact_type="replay_report",
        visibility=ArtifactVisibility.PUBLIC,
    )
    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO replays (id, task_id, task_version, requested_runs, manifest_verified, normalized_match, result_hash, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                report.id,
                report.task_id,
                report.task_version,
                report.requested_runs,
                1 if report.manifest_verified else 0,
                1 if report.normalized_match else 0,
                meta.sha256,
                report.created_at,
            ),
        )
