"""Deterministic task-factory state machine orchestrating Phases 3-6 (G01-G12 + Counterexample Arena)."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import uuid
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from forgebench.domain.canonical import canonical_json_str, sha256_bytes
from forgebench.domain.errors import ErrorCode, ForgeBenchError
from forgebench.domain.models import (
    ALLOWED_TASK_TRANSITIONS,
    ArtifactVisibility,
    DifficultyEstimate,
    EnvironmentSpec,
    ExecutionReport,
    GateOutcome,
    GateStatus,
    QualityReport,
    RunState,
    TaskCategory,
    TaskContract,
    TaskState,
    utc_now_iso,
)
from forgebench.domain.policy import QualityPolicy
from forgebench.evaluation.bundle import build_task_certificate, check_g12_integrity
from forgebench.evaluation.candidate import replay_frozen_task
from forgebench.evaluation.mutation import (
    check_g08_strength,
    evaluate_mutants,
    summarize_mutation_records,
)
from forgebench.evaluation.runner_client import RunnerClient
from forgebench.evaluation.validator import (
    check_g01_environment,
    check_g02_baseline,
    check_g03_necessity,
    check_g04_solvability,
    check_g05_regression,
    check_g06_fairness,
    check_g07_traceability,
)
from forgebench.factory.contracts import (
    compile_problem_statement,
    compute_contract_hash,
    validate_contract_against_graph,
)
from forgebench.factory.diversity import (
    TaskFingerprint,
    check_g11_diversity,
    compute_task_fingerprint,
)
from forgebench.factory.opportunities import Opportunity, select_opportunities
from forgebench.model_gateway import (
    AdversaryOutput,
    AuditorOutput,
    ModelBudget,
    ModelClient,
    ModelProvenance,
    PatchOutput,
    TestSuiteOutput,
)
from forgebench.persistence.artifacts import ArtifactStore
from forgebench.persistence.db import Database
from forgebench.persistence.queue import EventLog
from forgebench.quality.diff import (
    apply_patch_safely,
    build_unified_diff,
    classify_path,
    parse_unified_diff,
    semantic_token_diff,
)
from forgebench.quality.scoring import QualityEvaluator, check_g09_quality
from forgebench.repository.graph import RepositoryGraph
from runner.protocol import ExecutionRequest, ResourceLimits


class FactoryRunConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository_id: str
    count: int = Field(default=6, ge=1, le=50)
    categories: list[TaskCategory] = Field(default_factory=list)
    difficulty_filter: DifficultyEstimate | None = None
    seed: int = 42
    max_tokens: int = Field(default=250_000, ge=500)
    max_cost_usd: float = Field(default=10.0, ge=0.0)
    max_calls: int = Field(default=300, ge=1)
    replay_runs: int | None = Field(default=None, ge=1, le=20)
    # Explicit E1/E3 ablation switches (all enabled in standard production mode).
    enable_reference_b: bool = True
    enable_mutation: bool = True
    enable_arena: bool = True
    enable_traceability: bool = True
    enable_holdout: bool = True
    enable_quality: bool = True
    enable_diversity: bool = True


class TaskFactoryPipeline:
    """Executes deterministic state transitions for every proposed task in a factory run."""

    def __init__(
        self,
        *,
        db: Database,
        artifacts: ArtifactStore,
        events: EventLog,
        runner_client: RunnerClient,
        model_client: ModelClient,
    ) -> None:
        self.db = db
        self.artifacts = artifacts
        self.events = events
        self.runner_client = runner_client
        self.model_client = model_client
        self.quality_evaluator = QualityEvaluator()

    def execute_run(
        self,
        *,
        run_id: str,
        config: FactoryRunConfig,
        repo_record: dict[str, object],
        env_spec: EnvironmentSpec,
        repo_graph: RepositoryGraph,
        baseline_report: ExecutionReport,
        policy: QualityPolicy,
    ) -> dict[str, object]:
        """Run the full task factory pipeline synchronously and persist every artifact/event."""
        now = utc_now_iso()
        self._update_run_state(run_id, RunState.RUNNING)
        self.events.append(
            run_id,
            stage="run_start",
            status="running",
            message=f"Starting factory run for {repo_record['name']} (count={config.count}, seed={config.seed})",
            metadata={"policy_id": policy.policy_id, "model_mode": self.model_client.mode},
        )

        budget = ModelBudget(
            max_tokens=config.max_tokens,
            max_cost_usd=config.max_cost_usd,
            max_calls=config.max_calls,
        )
        opportunities = select_opportunities(
            repo_graph,
            count=config.count,
            categories=config.categories or None,
            seed=config.seed,
            use_recorded_catalog=self.model_client.mode == "recorded",
        )

        snapshot_hash = str(repo_record["snapshot_artifact_hash"])
        base_commit = str(repo_record["commit_sha"])
        policy_hash = policy.policy_hash()
        corpus_fps = self._load_existing_fingerprints(str(repo_record["id"]))

        counts = {
            "attempted": 0,
            "certified": 0,
            "rejected": 0,
            "quarantined": 0,
            "infra_error": 0,
            "cancelled": 0,
        }
        task_summaries: list[dict[str, object]] = []

        with self.runner_client.checkout_snapshot(snapshot_hash) as snap_dir:
            for opp in opportunities:
                if self._is_cancel_requested(run_id):
                    counts["cancelled"] += 1
                    self.events.append(
                        run_id,
                        stage="cancelled",
                        status="cancelled",
                        message=f"Run cancelled before processing {opp.opportunity_id}",
                    )
                    break

                counts["attempted"] += 1
                summary = self._process_opportunity(
                    run_id=run_id,
                    opp=opp,
                    config=config,
                    repo_record=repo_record,
                    env_spec=env_spec,
                    repo_graph=repo_graph,
                    baseline_report=baseline_report,
                    snapshot_dir=snap_dir,
                    snapshot_hash=snapshot_hash,
                    base_commit=base_commit,
                    policy=policy,
                    policy_hash=policy_hash,
                    budget=budget,
                    corpus_fps=corpus_fps,
                )
                task_summaries.append(summary)
                final_state = TaskState(str(summary["state"]))
                if final_state == TaskState.CERTIFIED:
                    counts["certified"] += 1
                    fp_data = summary.get("fingerprint")
                    if isinstance(fp_data, dict):
                        corpus_fps.append(TaskFingerprint.model_validate(fp_data))
                elif final_state == TaskState.REJECTED:
                    counts["rejected"] += 1
                elif final_state == TaskState.QUARANTINED:
                    counts["quarantined"] += 1
                elif final_state == TaskState.CANCELLED:
                    counts["cancelled"] += 1
                else:
                    counts["infra_error"] += 1

                self._update_run_counts(run_id, counts, budget)

        final_run_state = (
            RunState.CANCELLED if self._is_cancel_requested(run_id) else RunState.COMPLETED
        )
        self._update_run_state(run_id, final_run_state)
        self.events.append(
            run_id,
            stage="run_complete",
            status=final_run_state.value.lower(),
            message=(
                f"Factory run {final_run_state.value}: attempted={counts['attempted']}, "
                f"certified={counts['certified']}, rejected={counts['rejected']}, "
                f"quarantined={counts['quarantined']}, infra_error={counts['infra_error']}"
            ),
            metadata={
                "counts": counts,
                "used_tokens": budget.used_tokens,
                "used_calls": budget.used_calls,
            },
        )
        return {
            "run_id": run_id,
            "state": final_run_state.value,
            "counts": counts,
            "budget_usage": budget.model_dump(mode="json"),
            "tasks": task_summaries,
            "completed_at": now,
        }

    def _process_opportunity(
        self,
        *,
        run_id: str,
        opp: Opportunity,
        config: FactoryRunConfig,
        repo_record: dict[str, object],
        env_spec: EnvironmentSpec,
        repo_graph: RepositoryGraph,
        baseline_report: ExecutionReport,
        snapshot_dir: Path,
        snapshot_hash: str,
        base_commit: str,
        policy: QualityPolicy,
        policy_hash: str,
        budget: ModelBudget,
        corpus_fps: list[TaskFingerprint],
    ) -> dict[str, object]:
        task_id = str(uuid.uuid4())
        task_version = 1
        repo_id = str(repo_record["id"])
        provenance_log: list[ModelProvenance] = []
        role_hashes: dict[str, str] = {}
        arena_history: list[dict[str, object]] = []
        current_state = TaskState.BASELINE_VERIFIED

        self.events.append(
            run_id,
            stage="propose",
            status="running",
            message=f"Proposing contract for opportunity {opp.opportunity_id}",
            metadata={"task_id": task_id, "category": opp.category.value},
        )

        # Stage 1: Architect proposes contract from evidence graph and target source files.
        target_sources = {
            rel: (snapshot_dir / rel).read_text(encoding="utf-8", errors="replace")[:12000]
            for rel in opp.target_paths
            if (snapshot_dir / rel).is_file()
        }
        public_symbols = [
            f"{sym.path}:{sym.qualified_name}"
            for sym in repo_graph.symbols
            if sym.kind in {"function", "method", "class"} and not sym.is_test and sym.is_public
        ][:80]
        existing_test_examples = {
            rel: (snapshot_dir / rel).read_text(encoding="utf-8", errors="replace")[:4000]
            for rel in sorted(
                f for f in repo_graph.files if f.startswith("tests/") and f.endswith(".py")
            )[:2]
            if (snapshot_dir / rel).is_file()
        }
        try:
            arch_res = self.model_client.generate(
                role="architect",
                schema=TaskContract,
                allowed_context={
                    "opportunity_id": opp.opportunity_id,
                    "opportunity": opp.model_dump(mode="json"),
                    "graph_summary": {
                        "files": repo_graph.files[:40],
                        "public_symbols": public_symbols,
                        "graph_hash": repo_graph.graph_hash,
                    },
                    "target_sources": target_sources,
                    "conventions": repo_graph.conventions.model_dump(mode="json"),
                    "base_commit": base_commit,
                    "policy_hash": policy_hash,
                    "snapshot_dir": snapshot_dir,
                },
                budget=budget,
                request_id=f"{task_id}:architect",
                seed=config.seed,
            )
            provenance_log.append(arch_res.provenance)
            contract = arch_res.output
        except ForgeBenchError as exc:
            term = (
                TaskState.QUARANTINED
                if exc.code == ErrorCode.BUDGET_EXHAUSTED
                else TaskState.INFRA_ERROR
            )
            self._insert_task_row(
                task_id=task_id,
                task_version=task_version,
                run_id=run_id,
                family_id=opp.family_hint,
                repo_id=repo_id,
                env_spec=env_spec,
                category=opp.category.value,
                difficulty=opp.difficulty_estimate.value,
                objective=opp.rationale,
                contract_hash="unfrozen",
                state=term,
                policy=policy,
                summary={"error_code": exc.code.value, "error_message": exc.message},
            )
            return {
                "task_id": task_id,
                "version": task_version,
                "family_id": opp.family_hint,
                "state": term.value,
                "reason": exc.message,
            }

        contract_hash = compute_contract_hash(contract)
        contract_meta = self.artifacts.put_json(
            contract.model_dump(mode="json"),
            artifact_type="contract",
            visibility=ArtifactVisibility.PUBLIC,
        )
        statement_text = compile_problem_statement(contract)
        stmt_meta = self.artifacts.put_text(
            statement_text,
            artifact_type="statement",
            visibility=ArtifactVisibility.PUBLIC,
            media_type="text/markdown; charset=utf-8",
        )
        role_hashes["contract"] = contract_meta.sha256
        role_hashes["statement"] = stmt_meta.sha256

        current_state = self._advance_state(current_state, TaskState.PROPOSED)
        self._insert_task_row(
            task_id=task_id,
            task_version=task_version,
            run_id=run_id,
            family_id=contract.family_id,
            repo_id=repo_id,
            env_spec=env_spec,
            category=contract.category.value,
            difficulty=contract.difficulty_estimate.value,
            objective=contract.objective,
            contract_hash=contract_hash,
            state=current_state,
            policy=policy,
            summary={"opportunity_id": opp.opportunity_id},
        )
        self._link_task_artifact(task_id, task_version, "contract", contract_meta.sha256)
        self._link_task_artifact(task_id, task_version, "statement", stmt_meta.sha256)

        # Validate contract against actual AST graph (T03).
        validation = validate_contract_against_graph(contract, repo_graph)
        if not validation.valid:
            current_state = self._transition_db(
                task_id,
                task_version,
                current_state,
                TaskState.REJECTED,
                summary={"reason": "contract_evidence_invalid", "errors": validation.errors},
            )
            self.events.append(
                run_id,
                stage="contract_validation",
                status="rejected",
                message=f"Rejected {contract.family_id}: {validation.errors[0]}",
                metadata={"task_id": task_id, "errors": validation.errors},
            )
            return {
                "task_id": task_id,
                "version": task_version,
                "family_id": contract.family_id,
                "state": current_state.value,
                "reason": "; ".join(validation.errors),
            }

        # Check diversity prefilter (G11) before burning generation budget.
        cand_fp = compute_task_fingerprint(task_id, contract)
        g11 = (
            check_g11_diversity(cand_fp, corpus_fps, policy)
            if config.enable_diversity
            else GateOutcome(
                gate_id="G11",
                name="diversity",
                status=GateStatus.NOT_APPLICABLE,
                summary="Disabled by ablation",
            )
        )
        if g11.status == GateStatus.FAIL:
            current_state = self._transition_db(
                task_id,
                task_version,
                current_state,
                TaskState.REJECTED,
                summary={"reason": "duplicate_detected", "g11": g11.model_dump(mode="json")},
            )
            self.events.append(
                run_id,
                stage="diversity",
                status="rejected",
                message=f"Rejected duplicate {contract.family_id}: {g11.summary}",
                metadata={"task_id": task_id},
            )
            return {
                "task_id": task_id,
                "version": task_version,
                "family_id": contract.family_id,
                "state": current_state.value,
                "reason": g11.summary,
            }

        # Freeze contract!
        current_state = self._transition_db(
            task_id, task_version, current_state, TaskState.CONTRACT_FROZEN
        )

        # Stage 2: Independent role-separated artifact generation (Ref A, Ref B, QA, Holdout QA).
        try:
            allowed_sources = {
                p: (snapshot_dir / p).read_text(encoding="utf-8", errors="replace")
                for p in contract.allowed_paths
                if (snapshot_dir / p).is_file()
            }
            ref_a_res = self.model_client.generate(
                role="reference_a",
                schema=PatchOutput,
                allowed_context={
                    "opportunity_id": opp.opportunity_id,
                    "contract": contract.model_dump(mode="json"),
                    "statement": statement_text,
                    "allowed_sources": allowed_sources,
                    "base_commit": base_commit,
                    "policy_hash": policy_hash,
                    "snapshot_dir": snapshot_dir,
                },
                budget=budget,
                request_id=f"{task_id}:ref_a",
                seed=config.seed,
            )
            provenance_log.append(ref_a_res.provenance)
            ref_a_patch = ref_a_res.output.patch_text

            ref_b_patch: str | None = None
            if config.enable_reference_b:
                ref_b_res = self.model_client.generate(
                    role="reference_b",
                    schema=PatchOutput,
                    allowed_context={
                        "opportunity_id": opp.opportunity_id,
                        "contract": contract.model_dump(mode="json"),
                        "statement": statement_text,
                        "allowed_sources": allowed_sources,
                        "base_commit": base_commit,
                        "policy_hash": policy_hash,
                        "snapshot_dir": snapshot_dir,
                    },
                    budget=budget,
                    request_id=f"{task_id}:ref_b",
                    seed=config.seed + 101,
                )
                provenance_log.append(ref_b_res.provenance)
                ref_b_patch = ref_b_res.output.patch_text

            qa_res = self.model_client.generate(
                role="qa_author",
                schema=TestSuiteOutput,
                allowed_context={
                    "opportunity_id": opp.opportunity_id,
                    "contract": contract.model_dump(mode="json"),
                    "statement": statement_text,
                    "test_conventions": repo_graph.conventions.model_dump(mode="json"),
                    "existing_test_examples": existing_test_examples,
                    "base_commit": base_commit,
                    "policy_hash": policy_hash,
                    "snapshot_dir": snapshot_dir,
                },
                budget=budget,
                request_id=f"{task_id}:qa_v0",
                seed=config.seed + 202,
            )
            provenance_log.append(qa_res.provenance)
            qa_test_path = qa_res.output.test_path
            qa_test_code = qa_res.output.test_code
            trace_matrix = qa_res.output.trace_matrix

            holdout_res = self.model_client.generate(
                role="holdout_qa",
                schema=TestSuiteOutput,
                allowed_context={
                    "opportunity_id": opp.opportunity_id,
                    "contract": contract.model_dump(mode="json"),
                    "statement": statement_text,
                    "existing_test_examples": existing_test_examples,
                    "base_commit": base_commit,
                    "policy_hash": policy_hash,
                    "snapshot_dir": snapshot_dir,
                },
                budget=budget,
                request_id=f"{task_id}:holdout",
                seed=config.seed + 303,
            )
            provenance_log.append(holdout_res.provenance)
            holdout_test_path = holdout_res.output.test_path
            holdout_test_code = holdout_res.output.test_code

        except ForgeBenchError as exc:
            term = (
                TaskState.QUARANTINED
                if exc.code == ErrorCode.BUDGET_EXHAUSTED
                else TaskState.INFRA_ERROR
            )
            current_state = self._transition_db(
                task_id,
                task_version,
                current_state,
                term,
                summary={"error_code": exc.code.value, "reason": exc.message},
            )
            return {
                "task_id": task_id,
                "version": task_version,
                "family_id": contract.family_id,
                "state": current_state.value,
                "reason": exc.message,
            }

        # Freeze Holdout QA artifact BEFORE any validation/repair!
        holdout_meta = self.artifacts.put_text(
            holdout_test_code,
            artifact_type="holdout_tests",
            visibility=ArtifactVisibility.PRIVATE_HOLDOUT,
            media_type="text/x-python",
        )
        ref_a_meta = self.artifacts.put_text(
            ref_a_patch,
            artifact_type="reference_a_patch",
            visibility=ArtifactVisibility.OPERATOR,
            media_type="text/x-diff",
        )
        role_hashes["holdout_tests"] = holdout_meta.sha256
        role_hashes["reference_a_patch"] = ref_a_meta.sha256
        self._link_task_artifact(
            task_id, task_version, "holdout_tests", holdout_meta.sha256, {"path": holdout_test_path}
        )
        self._link_task_artifact(task_id, task_version, "reference_a_patch", ref_a_meta.sha256)

        if ref_b_patch is not None:
            ref_b_meta = self.artifacts.put_text(
                ref_b_patch,
                artifact_type="reference_b_patch",
                visibility=ArtifactVisibility.OPERATOR,
                media_type="text/x-diff",
            )
            role_hashes["reference_b_patch"] = ref_b_meta.sha256
            self._link_task_artifact(task_id, task_version, "reference_b_patch", ref_b_meta.sha256)

        current_state = self._transition_db(
            task_id, task_version, current_state, TaskState.ARTIFACTS_GENERATED
        )
        current_state = self._transition_db(
            task_id, task_version, current_state, TaskState.VALIDATING
        )

        # Stage 3: Prepare working base (apply mutated_base_patch for synthetic bug_repair tasks).
        work_root = Path(tempfile.mkdtemp(prefix="forgebench_pipe_"))
        try:
            repo_base = work_root / "repo"
            shutil.copytree(snapshot_dir, repo_base)
            if contract.mutated_base_patch:
                apply_patch_safely(repo_base, contract.mutated_base_patch, allow_test_edits=False)

            limits = ResourceLimits(
                timeout_seconds=min(60, policy.budgets.execution_timeout_seconds),
                memory_mb=policy.budgets.execution_memory_mb,
                cpu_count=policy.budgets.execution_cpu_count,
                pid_limit=policy.budgets.execution_pid_limit,
                max_log_bytes=policy.budgets.max_log_bytes,
            )

            # Adversary proposes semantic defect mutants against Reference A + visible tests.
            semantic_proposals = []
            if config.enable_mutation:
                adv_res = self.model_client.generate(
                    role="adversary",
                    schema=AdversaryOutput,
                    allowed_context={
                        "opportunity_id": opp.opportunity_id,
                        "contract": contract.model_dump(mode="json"),
                        "reference_a_patch": ref_a_patch,
                        "qa_test_code": qa_test_code,
                        "base_commit": base_commit,
                        "policy_hash": policy_hash,
                        "snapshot_dir": snapshot_dir,
                    },
                    budget=budget,
                    request_id=f"{task_id}:adversary",
                    seed=config.seed + 404,
                )
                provenance_log.append(adv_res.provenance)
                semantic_proposals = adv_res.output.mutants

            repair_round = 0
            max_repairs = policy.budgets.repair_rounds_per_task
            gates: list[GateOutcome] = []
            mutation_summary: dict[str, object] = {
                "killed": 0,
                "survived": 0,
                "eligible": 0,
                "mutation_score": None,
                "excluded": {"invalid": 0, "equivalent": 0, "inconclusive": 0},
            }
            ref_quality_reports: dict[str, tuple[QualityReport, str]] = {}
            ref_volumes: list[int] = []

            while True:
                vis_meta = self.artifacts.put_text(
                    qa_test_code,
                    artifact_type="visible_tests",
                    visibility=ArtifactVisibility.PUBLIC,
                    media_type="text/x-python",
                )
                trace_meta = self.artifacts.put_json(
                    trace_matrix,
                    artifact_type="trace_matrix",
                    visibility=ArtifactVisibility.OPERATOR,
                )
                role_hashes["visible_tests"] = vis_meta.sha256
                role_hashes["trace_matrix"] = trace_meta.sha256
                self._link_task_artifact(
                    task_id,
                    task_version,
                    "visible_tests",
                    vis_meta.sha256,
                    {"path": qa_test_path, "round": repair_round},
                )
                self._link_task_artifact(
                    task_id,
                    task_version,
                    "trace_matrix",
                    trace_meta.sha256,
                    {"round": repair_round},
                )

                g01 = check_g01_environment(env_spec)
                g02 = check_g02_baseline(env_spec, baseline_report)

                # G03: Unchanged base (or mutated bug base) must fail new acceptance tests meaningfully.
                base_new_rep, base_new_hash = self.runner_client.run_and_record(
                    ExecutionRequest(
                        snapshot_dir=repo_base,
                        test_argv=[sys.executable, "-m", "pytest", qa_test_path],
                        extra_files={qa_test_path: qa_test_code},
                        limits=limits,
                        isolation_mode=env_spec.isolation_mode,
                        env_id=env_spec.id,
                        suite_hash=vis_meta.sha256,
                        seed=config.seed,
                    ),
                    role="base_on_new_suite",
                    task_id=task_id,
                    task_version=task_version,
                    visibility=ArtifactVisibility.PUBLIC,
                )
                g03 = check_g03_necessity(base_new_rep, base_new_hash, contract)

                # G04 & G05: Run Reference A (and Reference B if enabled) on visible, holdout, and baseline regression.
                active_refs: dict[str, str] = {"reference_a": ref_a_patch}
                if ref_b_patch is not None:
                    active_refs["reference_b"] = ref_b_patch

                ref_results: dict[str, dict[str, tuple[ExecutionReport, str]]] = {}
                ref_reg_results: dict[str, tuple[ExecutionReport, str]] = {}
                holdout_failed = False

                for rname, rpatch in active_refs.items():
                    rpatch_hash = sha256_bytes(rpatch.encode("utf-8"))
                    vis_rep, vhash = self.runner_client.run_and_record(
                        ExecutionRequest(
                            snapshot_dir=repo_base,
                            test_argv=[sys.executable, "-m", "pytest", qa_test_path],
                            patch_text=rpatch,
                            extra_files={qa_test_path: qa_test_code},
                            allowed_patch_paths=contract.allowed_paths,
                            collect_branch_coverage=True,
                            changed_paths=contract.allowed_paths,
                            limits=limits,
                            isolation_mode=env_spec.isolation_mode,
                            env_id=env_spec.id,
                            patch_hash=rpatch_hash,
                            suite_hash=vis_meta.sha256,
                            seed=config.seed,
                        ),
                        role=f"{rname}_visible",
                        task_id=task_id,
                        task_version=task_version,
                        visibility=ArtifactVisibility.OPERATOR,
                    )
                    hold_rep, hhash = self.runner_client.run_and_record(
                        ExecutionRequest(
                            snapshot_dir=repo_base,
                            test_argv=[sys.executable, "-m", "pytest", holdout_test_path],
                            patch_text=rpatch,
                            extra_files={holdout_test_path: holdout_test_code},
                            allowed_patch_paths=contract.allowed_paths,
                            limits=limits,
                            isolation_mode=env_spec.isolation_mode,
                            env_id=env_spec.id,
                            patch_hash=rpatch_hash,
                            suite_hash=holdout_meta.sha256,
                            seed=config.seed,
                        ),
                        role=f"{rname}_holdout",
                        task_id=task_id,
                        task_version=task_version,
                        visibility=ArtifactVisibility.PRIVATE_HOLDOUT,
                    )
                    reg_rep, reghash = self.runner_client.run_and_record(
                        ExecutionRequest(
                            snapshot_dir=repo_base,
                            test_argv=env_spec.test_argv,
                            patch_text=rpatch,
                            allowed_patch_paths=contract.allowed_paths,
                            limits=limits,
                            isolation_mode=env_spec.isolation_mode,
                            env_id=env_spec.id,
                            patch_hash=rpatch_hash,
                            seed=config.seed,
                        ),
                        role=f"{rname}_regression",
                        task_id=task_id,
                        task_version=task_version,
                        visibility=ArtifactVisibility.OPERATOR,
                    )
                    ref_results[rname] = {"visible": (vis_rep, vhash), "holdout": (hold_rep, hhash)}
                    ref_reg_results[rname] = (reg_rep, reghash)
                    if config.enable_holdout and (
                        hold_rep.exit_code != 0
                        or hold_rep.failed_count > 0
                        or hold_rep.error_count > 0
                    ):
                        holdout_failed = True

                # T13: If frozen holdout fails, QUARANTINE immediately (never repair against holdout!).
                if holdout_failed:
                    g04_fail = check_g04_solvability(ref_results, policy)
                    current_state = self._transition_db(
                        task_id,
                        task_version,
                        current_state,
                        TaskState.QUARANTINED,
                        summary={
                            "opportunity_id": opp.opportunity_id,
                            "reason": "holdout_failed_quarantined",
                            "gates": [
                                g01.model_dump(mode="json"),
                                g02.model_dump(mode="json"),
                                g03.model_dump(mode="json"),
                                g04_fail.model_dump(mode="json"),
                            ],
                            "qa_test_path": qa_test_path,
                            "holdout_test_path": holdout_test_path,
                        },
                    )
                    self.events.append(
                        run_id,
                        stage="holdout",
                        status="quarantined",
                        message=f"Quarantined {contract.family_id}: frozen holdout failed (no holdout-driven repair permitted)",
                        metadata={"task_id": task_id},
                    )
                    return {
                        "task_id": task_id,
                        "version": task_version,
                        "family_id": contract.family_id,
                        "state": current_state.value,
                        "reason": "Frozen holdout suite failed on reference implementation; quarantined.",
                    }

                effective_policy = (
                    policy
                    if (config.enable_reference_b and config.enable_holdout)
                    else policy.model_copy(
                        update={
                            "certification": policy.certification.model_copy(
                                update={
                                    "min_independent_references": 2
                                    if config.enable_reference_b
                                    else 1,
                                    "require_holdout_pass": config.enable_holdout,
                                }
                            )
                        }
                    )
                )
                g04 = check_g04_solvability(ref_results, effective_policy)
                g05 = check_g05_regression(env_spec.baseline_test_ids, ref_reg_results)
                g06 = (
                    check_g06_fairness(qa_test_code, ref_a_patch, ref_b_patch or "", contract)
                    if config.enable_reference_b
                    else GateOutcome(
                        gate_id="G06",
                        name="fairness",
                        status=GateStatus.NOT_APPLICABLE,
                        summary="Reference B disabled",
                    )
                )
                ref_a_vis_rep, ref_a_vis_hash = ref_results["reference_a"]["visible"]
                g07 = (
                    check_g07_traceability(
                        contract, qa_test_code, trace_matrix, ref_a_vis_rep, ref_a_vis_hash
                    )
                    if config.enable_traceability
                    else GateOutcome(
                        gate_id="G07",
                        name="traceability",
                        status=GateStatus.NOT_APPLICABLE,
                        summary="Disabled by ablation",
                    )
                )

                # G08: Mutation evaluation + Counterexample Arena bounded repair loop.
                if config.enable_mutation:
                    mutants, cand_map = evaluate_mutants(
                        task_id=task_id,
                        task_version=task_version,
                        base_snapshot_dir=snapshot_dir,
                        ref_a_patch=ref_a_patch,
                        qa_test_path=qa_test_path,
                        qa_test_code=qa_test_code,
                        env_spec=env_spec,
                        contract=contract,
                        semantic_proposals=semantic_proposals,
                        runner_client=self.runner_client,
                        policy=policy,
                        db=self.db,
                        mutated_base_patch=contract.mutated_base_patch,
                    )
                    mutation_summary = summarize_mutation_records(mutants)
                    g08 = check_g08_strength(mutants, policy)
                    mut_meta = self.artifacts.put_json(
                        {
                            "summary": mutation_summary,
                            "mutants": [m.model_dump(mode="json") for m in mutants],
                        },
                        artifact_type="mutation_report",
                        visibility=ArtifactVisibility.OPERATOR,
                    )
                    role_hashes["mutation_report"] = mut_meta.sha256
                    self._link_task_artifact(
                        task_id,
                        task_version,
                        "mutation_report",
                        mut_meta.sha256,
                        {"round": repair_round},
                    )

                    # Counterexample Arena: if critical or eligible mutant survived and repair budget remains, strengthen QA!
                    survivors = [m for m in mutants if m.status.value == "SURVIVED" and m.eligible]
                    survivors.sort(key=lambda m: (not m.critical, m.id))
                    if (
                        g08.status == GateStatus.FAIL
                        and survivors
                        and config.enable_arena
                        and repair_round < max_repairs
                    ):
                        target_surv = survivors[0]
                        cand_obj = cand_map.get(target_surv.id)
                        # In live mode, dynamically synthesize a new regression test for ANY surviving mutant;
                        # in recorded mode, trigger when the deterministic fixture carries a repair addition.
                        can_repair = (self.model_client.mode == "live") or bool(
                            cand_obj and cand_obj.repair_test_addition
                        )
                        if can_repair:
                            current_state = self._transition_db(
                                task_id, task_version, current_state, TaskState.REPAIRING
                            )
                            repair_round += 1
                            before_code = qa_test_code
                            witness_payload: dict[str, object] = {
                                "mutant_id": target_surv.id,
                                "operator_kind": target_surv.operator_kind,
                                "operator_name": target_surv.operator_name,
                                "requirement_id": target_surv.requirement_id,
                                "path": target_surv.path,
                                "line_start": target_surv.line_start,
                                "description": target_surv.description,
                                "witness": target_surv.witness_summary,
                            }
                            if cand_obj and cand_obj.repair_test_addition:
                                witness_payload["repair_test_addition"] = (
                                    cand_obj.repair_test_addition
                                )
                            repaired_qa = self.model_client.generate(
                                role="qa_author",
                                schema=TestSuiteOutput,
                                allowed_context={
                                    "opportunity_id": opp.opportunity_id,
                                    "contract": contract.model_dump(mode="json"),
                                    "statement": statement_text,
                                    "test_conventions": repo_graph.conventions.model_dump(
                                        mode="json"
                                    ),
                                    "existing_test_examples": existing_test_examples,
                                    "current_qa_test_code": qa_test_code,
                                    "current_trace_matrix": trace_matrix,
                                    "base_commit": base_commit,
                                    "policy_hash": policy_hash,
                                    "snapshot_dir": snapshot_dir,
                                    "repair_witness": witness_payload,
                                },
                                budget=budget,
                                request_id=f"{task_id}:arena_r{repair_round}",
                                seed=config.seed + 500 + repair_round,
                            )
                            provenance_log.append(repaired_qa.provenance)
                            qa_test_code = repaired_qa.output.test_code
                            trace_matrix = repaired_qa.output.trace_matrix
                            test_diff = build_unified_diff(qa_test_path, before_code, qa_test_code)
                            arena_history.append(
                                {
                                    "round": repair_round,
                                    "surviving_mutant_id": target_surv.id,
                                    "operator_name": target_surv.operator_name,
                                    "requirement_id": target_surv.requirement_id,
                                    "witness": target_surv.witness_summary,
                                    "before_mutation_summary": mutation_summary,
                                    "added_test_diff": test_diff,
                                }
                            )
                            self.events.append(
                                run_id,
                                stage="counterexample_arena",
                                status="repairing",
                                message=f"Arena round {repair_round} strengthened tests for surviving mutant '{target_surv.operator_name}' ({target_surv.requirement_id})",
                                metadata={"task_id": task_id, "round": repair_round},
                            )
                            current_state = self._transition_db(
                                task_id, task_version, current_state, TaskState.VALIDATING
                            )
                            with self.db.transaction() as conn:
                                conn.execute(
                                    "UPDATE tasks SET repair_rounds = ? WHERE id = ? AND version = ?;",
                                    (repair_round, task_id, task_version),
                                )
                            continue
                else:
                    g08 = GateOutcome(
                        gate_id="G08",
                        name="strength",
                        status=GateStatus.NOT_APPLICABLE,
                        summary="Disabled by ablation",
                    )

                # Update last Arena round's after_mutation_summary if repair occurred.
                if arena_history:
                    arena_history[-1]["after_mutation_summary"] = mutation_summary

                # G09: Clean-code and minimality evaluation on references (frozen comparator B).
                cov_raw = g07.details.get("coverage_ratio")
                mandatory_cov = float(cov_raw) if isinstance(cov_raw, (int, float)) else 1.0
                ms_raw = mutation_summary.get("mutation_score")
                mut_score_val = float(ms_raw) if isinstance(ms_raw, (int, float)) else None
                # Compute reference production semantic edit volumes fast to form comparator B.
                ref_volumes = [
                    _compute_patch_production_volume(repo_base, rpatch, contract.allowed_paths)
                    for rpatch in active_refs.values()
                ]

                ref_quality_reports = {}
                for rname, rpatch in active_refs.items():
                    qrep = self.quality_evaluator.analyze(
                        base_snapshot_dir=snapshot_dir,
                        patch_text=rpatch,
                        policy=policy,
                        contract=contract,
                        reference_volumes=ref_volumes,
                        profile="reference",
                        mandatory_trace_ratio=mandatory_cov,
                        eligible_mutation_kill_ratio=mut_score_val,
                        mutated_base_patch=contract.mutated_base_patch,
                    )
                    qmeta = self.artifacts.put_json(
                        qrep.model_dump(mode="json"),
                        artifact_type=f"quality_{rname}",
                        visibility=ArtifactVisibility.OPERATOR,
                    )
                    role_key = "quality_ref_a" if rname == "reference_a" else "quality_ref_b"
                    role_hashes[role_key] = qmeta.sha256
                    self._link_task_artifact(task_id, task_version, role_key, qmeta.sha256)
                    ref_quality_reports[rname] = (qrep, qmeta.sha256)

                g09 = (
                    check_g09_quality(ref_quality_reports, policy)
                    if config.enable_quality
                    else GateOutcome(
                        gate_id="G09",
                        name="quality",
                        status=GateStatus.NOT_APPLICABLE,
                        summary="Disabled by ablation",
                    )
                )

                # Auditor session records independent provenance check.
                aud_res = self.model_client.generate(
                    role="auditor",
                    schema=AuditorOutput,
                    allowed_context={
                        "opportunity_id": opp.opportunity_id,
                        "contract": contract.model_dump(mode="json"),
                        "reference_a_patch": ref_a_patch,
                        "reference_b_patch": ref_b_patch or "",
                        "qa_test_code": qa_test_code,
                        "findings": [
                            f.model_dump(mode="json")
                            for f in ref_quality_reports["reference_a"][0].findings
                        ],
                        "base_commit": base_commit,
                        "policy_hash": policy_hash,
                    },
                    budget=budget,
                    request_id=f"{task_id}:auditor",
                    seed=config.seed + 606,
                )
                provenance_log.append(aud_res.provenance)

                prov_meta = self.artifacts.put_json(
                    [p.model_dump(mode="json") for p in provenance_log],
                    artifact_type="provenance",
                    visibility=ArtifactVisibility.OPERATOR,
                )
                role_hashes["provenance"] = prov_meta.sha256
                self._link_task_artifact(task_id, task_version, "provenance", prov_meta.sha256)

                # G10: Multi-run clean replay stability check (only if prior functional/mutation gates pass).
                prior_ok = all(
                    g.status in {GateStatus.PASS, GateStatus.NOT_APPLICABLE}
                    for g in (g01, g02, g03, g04, g05, g06, g07, g08, g09)
                )
                replay_count = (
                    config.replay_runs
                    if config.replay_runs is not None
                    else policy.certification.clean_replay_runs
                )
                if prior_ok and ref_b_patch is not None:
                    _, g10 = replay_frozen_task(
                        task_id=task_id,
                        task_version=task_version,
                        runs=replay_count,
                        snapshot_hash=snapshot_hash,
                        role_hashes=role_hashes,
                        env_spec=env_spec,
                        contract=contract,
                        policy=policy,
                        qa_test_path=qa_test_path,
                        holdout_test_path=holdout_test_path,
                        runner_client=self.runner_client,
                        artifacts=self.artifacts,
                        db=self.db,
                        persist=True,
                    )
                elif prior_ok:
                    g10 = GateOutcome(
                        gate_id="G10",
                        name="stability",
                        status=GateStatus.PASS,
                        summary="Single-reference ablation mode stability skipped",
                    )
                else:
                    g10 = GateOutcome(
                        gate_id="G10",
                        name="stability",
                        status=GateStatus.NOT_APPLICABLE,
                        summary="Skipped because prerequisite validation gate failed",
                    )

                # G12: Artifact integrity, no secret leaks, holdout boundary verified.
                g12 = check_g12_integrity(
                    artifacts=self.artifacts,
                    artifact_hashes=role_hashes,
                    holdout_hash=role_hashes.get("holdout_tests"),
                )

                gates = [g01, g02, g03, g04, g05, g06, g07, g08, g09, g10, g11, g12]
                break

            # Publish immutable TaskCertificate and finalize task state!
            cert = build_task_certificate(
                task_id=task_id,
                task_version=task_version,
                family_id=contract.family_id,
                repository_id=repo_id,
                base_commit=base_commit,
                policy_id=policy.policy_id,
                policy_hash=policy_hash,
                assurance_level=env_spec.assurance_label,
                isolation_mode=env_spec.isolation_mode,
                gates=gates,
                mandatory_coverage=mandatory_cov,
                mutation_summary=mutation_summary,
                reference_volumes=ref_volumes,
                artifact_hashes=role_hashes,
            )
            cert_meta = self.artifacts.put_json(
                cert.model_dump(mode="json"),
                artifact_type="certificate",
                visibility=ArtifactVisibility.OPERATOR,
            )
            role_hashes["certificate"] = cert_meta.sha256
            self._link_task_artifact(task_id, task_version, "certificate", cert_meta.sha256)

            # Public certificate summary strips operator-only artifact hashes!
            public_cert_payload = {
                "task_id": cert.task_id,
                "task_version": cert.task_version,
                "family_id": cert.family_id,
                "base_commit": cert.base_commit,
                "policy_id": cert.policy_id,
                "policy_hash": cert.policy_hash,
                "assurance_level": cert.assurance_level,
                "certified": cert.certified,
                "mandatory_requirement_coverage": cert.mandatory_requirement_coverage,
                "mutation_killed": cert.mutation_killed,
                "mutation_eligible": cert.mutation_eligible,
                "mutation_score": cert.mutation_score,
                "reference_comparator_tokens": cert.reference_comparator_tokens,
                "limitations": cert.limitations,
                "issued_at": cert.issued_at,
            }
            pub_cert_meta = self.artifacts.put_json(
                public_cert_payload,
                artifact_type="public_certificate",
                visibility=ArtifactVisibility.PUBLIC,
            )
            role_hashes["public_certificate"] = pub_cert_meta.sha256
            self._link_task_artifact(
                task_id, task_version, "public_certificate", pub_cert_meta.sha256
            )

            final_state = TaskState.CERTIFIED if cert.certified else TaskState.REJECTED
            summary_payload: dict[str, object] = {
                "opportunity_id": opp.opportunity_id,
                "qa_test_path": qa_test_path,
                "holdout_test_path": holdout_test_path,
                "gates": [g.model_dump(mode="json") for g in gates],
                "mutation_summary": mutation_summary,
                "arena_history": arena_history,
                "reference_volumes": ref_volumes,
                "comparator_tokens": min(ref_volumes) if ref_volumes else None,
                "fingerprint": cand_fp.model_dump(mode="json"),
                "branch_coverage_percent": ref_results["reference_a"]["visible"][
                    0
                ].changed_branch_coverage_percent,
            }
            current_state = self._transition_db(
                task_id,
                task_version,
                current_state,
                final_state,
                certificate_hash=cert_meta.sha256 if cert.certified else None,
                comparator_tokens=min(ref_volumes) if ref_volumes else None,
                summary=summary_payload,
            )

            # Persist reference quality findings for operator inspection & waiver workflow.
            now_f = utc_now_iso()
            with self.db.transaction() as conn:
                for ref_label, (qrep, _) in ref_quality_reports.items():
                    for f in qrep.findings:
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO quality_findings (
                                id, task_id, task_version, evaluation_id, rule_id, rule_version, severity,
                                path, symbol, line_start, line_end, evidence, disposition, fingerprint, payload_json, created_at
                            )
                            VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                            """,
                            (
                                f"{task_id[:8]}-{ref_label}-{f.finding_id}",
                                task_id,
                                task_version,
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
                                now_f,
                            ),
                        )

            self.events.append(
                run_id,
                stage="task_finalized",
                status=final_state.value.lower(),
                message=f"Task {contract.family_id} finalized as {final_state.value}",
                metadata={
                    "task_id": task_id,
                    "version": task_version,
                    "certified": cert.certified,
                    "mutation_score": mutation_summary.get("mutation_score"),
                    "arena_rounds": len(arena_history),
                },
            )
            return {
                "task_id": task_id,
                "version": task_version,
                "family_id": contract.family_id,
                "category": contract.category.value,
                "state": final_state.value,
                "certified": cert.certified,
                "certificate_hash": cert_meta.sha256 if cert.certified else None,
                "mutation_summary": mutation_summary,
                "arena_rounds": len(arena_history),
                "comparator_tokens": min(ref_volumes) if ref_volumes else None,
                "fingerprint": cand_fp.model_dump(mode="json"),
            }
        finally:
            shutil.rmtree(work_root, ignore_errors=True)

    def _advance_state(self, current: TaskState, target: TaskState) -> TaskState:
        if target not in ALLOWED_TASK_TRANSITIONS[current]:
            raise ForgeBenchError(
                ErrorCode.STATE_TRANSITION_INVALID,
                f"Invalid task state transition: {current.value} -> {target.value}",
                status_code=409,
            )
        return target

    def _transition_db(
        self,
        task_id: str,
        task_version: int,
        expected_state: TaskState,
        target_state: TaskState,
        *,
        certificate_hash: str | None = None,
        comparator_tokens: int | None = None,
        summary: dict[str, object] | None = None,
    ) -> TaskState:
        self._advance_state(expected_state, target_state)
        now = utc_now_iso()
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE tasks
                SET state = ?,
                    certificate_hash = COALESCE(?, certificate_hash),
                    comparator_tokens = COALESCE(?, comparator_tokens),
                    summary_json = COALESCE(?, summary_json),
                    updated_at = ?
                WHERE id = ? AND version = ? AND state = ?;
                """,
                (
                    target_state.value,
                    certificate_hash,
                    comparator_tokens,
                    canonical_json_str(summary) if summary is not None else None,
                    now,
                    task_id,
                    task_version,
                    expected_state.value,
                ),
            )
            if cur.rowcount != 1:
                raise ForgeBenchError(
                    ErrorCode.STATE_TRANSITION_INVALID,
                    f"Compare-and-set transition failed for {task_id} v{task_version} ({expected_state} -> {target_state})",
                    status_code=409,
                )
        return target_state

    def _insert_task_row(
        self,
        *,
        task_id: str,
        task_version: int,
        run_id: str,
        family_id: str,
        repo_id: str,
        env_spec: EnvironmentSpec,
        category: str,
        difficulty: str,
        objective: str,
        contract_hash: str,
        state: TaskState,
        policy: QualityPolicy,
        summary: dict[str, object],
    ) -> None:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO tasks (
                    id, version, run_id, family_id, repository_id, env_id, category,
                    difficulty_estimate, objective, contract_hash, state, assurance_level,
                    policy_id, policy_hash, summary_json, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    task_id,
                    task_version,
                    run_id,
                    family_id,
                    repo_id,
                    env_spec.id,
                    category,
                    difficulty,
                    objective,
                    contract_hash,
                    state.value,
                    env_spec.assurance_label,
                    policy.policy_id,
                    policy.policy_hash(),
                    canonical_json_str(summary),
                    now,
                    now,
                ),
            )

    def _link_task_artifact(
        self,
        task_id: str,
        task_version: int,
        role: str,
        artifact_hash: str,
        metadata: dict[str, object] | None = None,
    ) -> None:
        with self.db.transaction() as conn:
            # Keep a single active artifact hash per (task_id, task_version, role); prior Arena rounds stay in CAS + arena_history.
            conn.execute(
                "DELETE FROM task_artifacts WHERE task_id = ? AND task_version = ? AND role = ?;",
                (task_id, task_version, role),
            )
            conn.execute(
                """
                INSERT OR REPLACE INTO task_artifacts (task_id, task_version, role, artifact_hash, metadata_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?);
                """,
                (
                    task_id,
                    task_version,
                    role,
                    artifact_hash,
                    canonical_json_str(metadata or {}),
                    utc_now_iso(),
                ),
            )

    def _load_existing_fingerprints(self, repository_id: str) -> list[TaskFingerprint]:
        fps: list[TaskFingerprint] = []
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT summary_json FROM tasks WHERE repository_id = ? AND state = 'CERTIFIED';",
                (repository_id,),
            ).fetchall()
        for row in rows:
            summary = json.loads(str(row["summary_json"]))
            fp = summary.get("fingerprint")
            if isinstance(fp, dict):
                fps.append(TaskFingerprint.model_validate(fp))
        return fps

    def _is_cancel_requested(self, run_id: str) -> bool:
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT cancel_requested FROM runs WHERE id = ?;", (run_id,)
            ).fetchone()
        return bool(row and row["cancel_requested"])

    def _update_run_state(self, run_id: str, state: RunState) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE runs SET state = ?, updated_at = ? WHERE id = ?;",
                (state.value, utc_now_iso(), run_id),
            )

    def _update_run_counts(self, run_id: str, counts: dict[str, int], budget: ModelBudget) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE runs
                SET attempted_count = ?, certified_count = ?, rejected_count = ?,
                    quarantined_count = ?, infra_error_count = ?, usage_json = ?, updated_at = ?
                WHERE id = ?;
                """,
                (
                    counts["attempted"],
                    counts["certified"],
                    counts["rejected"],
                    counts["quarantined"],
                    counts["infra_error"],
                    canonical_json_str(budget.model_dump(mode="json")),
                    utc_now_iso(),
                    run_id,
                ),
            )


def _compute_patch_production_volume(
    repo_base: Path,
    patch_text: str,
    allowed_paths: list[str],
) -> int:
    stage = Path(tempfile.mkdtemp(prefix="forgebench_vol_"))
    try:
        work = stage / "repo"
        shutil.copytree(repo_base, work)
        apply_patch_safely(work, patch_text, allowed_paths=allowed_paths, allow_test_edits=False)
        total = 0
        for fp in parse_unified_diff(patch_text):
            rel = fp.target_path
            if classify_path(rel) != "production":
                continue
            b_src = (
                (repo_base / rel).read_text(encoding="utf-8") if (repo_base / rel).is_file() else ""
            )
            a_src = (work / rel).read_text(encoding="utf-8") if (work / rel).is_file() else ""
            total += semantic_token_diff(b_src, a_src, is_python=rel.endswith(".py")).semantic_edits
        return total
    finally:
        shutil.rmtree(stage, ignore_errors=True)
