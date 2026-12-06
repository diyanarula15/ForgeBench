"""Shared application control plane used by both CLI and FastAPI routes."""

from __future__ import annotations

import json
import os
import platform
import re
import sqlite3
import subprocess
import threading
import uuid
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from forgebench import __version__
from forgebench.config import AccessScope, Settings, load_settings
from forgebench.domain.canonical import canonical_json_str, sha256_json
from forgebench.domain.errors import ErrorCode, ForgeBenchError
from forgebench.domain.models import (
    ArtifactVisibility,
    EnvironmentSpec,
    ExecutionReport,
    FindingSeverity,
    HealthReport,
    IsolationMode,
    QualityFinding,
    RepositoryRecord,
    RequirementSpec,
    RunState,
    TaskCategory,
    TaskContract,
    utc_now_iso,
)
from forgebench.domain.policy import QualityPolicy, load_policy
from forgebench.evaluation.bundle import export_task_zip, rows_to_csv, rows_to_jsonl
from forgebench.evaluation.candidate import evaluate_candidate_patch, replay_frozen_task
from forgebench.evaluation.harbor import load_harbor_suite_report
from forgebench.evaluation.runner_client import RunnerClient
from forgebench.factory.pipeline import FactoryRunConfig, TaskFactoryPipeline
from forgebench.model_gateway import ModelClient
from forgebench.persistence.artifacts import ArtifactStore
from forgebench.persistence.db import Database
from forgebench.persistence.queue import EventLog, IdempotencyStore, JobQueue
from forgebench.quality.prose import scan_prose_for_file
from forgebench.quality.scoring import create_finding_waiver
from forgebench.repository.graph import RepositoryGraph, analyze_repository
from forgebench.repository.ingest import import_git_snapshot
from forgebench.repository.python_adapter import PythonRepositoryAdapter
from runner.protocol import ResourceLimits, check_docker_daemon

_ACTIVE_WORKERS_LOCK = threading.Lock()
_ACTIVE_LOCAL_WORKERS: set[str] = set()


class ApplicationService:
    """Single orchestration surface shared by CLI and HTTP API."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        auto_resume_queued: bool = True,
    ) -> None:
        self.settings = settings or load_settings()
        self.default_policy: QualityPolicy = load_policy(self.settings.policy_path)
        self.db = Database(self.settings.db_path)
        self.artifacts = ArtifactStore(self.settings.artifact_dir, self.db)
        self.jobs = JobQueue(self.db)
        self.events = EventLog(self.db)
        self.idempotency = IdempotencyStore(self.db)
        self.runner_client = RunnerClient(
            self.db,
            self.artifacts,
            default_mode=self.settings.runner_mode,
            docker_image=self.settings.docker_image,
        )
        self.model_client = ModelClient(
            mode=self.settings.model_mode,
            provider=self.settings.model_provider,
            model_name=self.settings.model_name,
            base_url=self.settings.model_base_url,
            api_key_env=self.settings.model_api_key_env,
        )
        self.python_adapter = PythonRepositoryAdapter()
        self.pipeline = TaskFactoryPipeline(
            db=self.db,
            artifacts=self.artifacts,
            events=self.events,
            runner_client=self.runner_client,
            model_client=self.model_client,
        )
        self._worker_id = f"worker-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        self._recovery_threads: list[threading.Thread] = []
        self.recover_stale_runs(auto_resume=auto_resume_queued)

    def recover_stale_runs(self, *, auto_resume: bool = True) -> list[dict[str, object]]:
        """Recover orphaned RUNNING jobs/runs (expired lease OR dead worker PID) and resume queued runs."""
        with _ACTIVE_WORKERS_LOCK:
            active_owners = set(_ACTIVE_LOCAL_WORKERS)
        recovered_jobs = self.jobs.recover_expired_leases(active_local_owners=active_owners)
        now = utc_now_iso()
        recovered_runs: list[dict[str, object]] = []
        with self.db.transaction() as conn:
            for item in recovered_jobs:
                rid = item.get("run_id")
                if not rid:
                    continue
                next_run_state = (
                    RunState.FAILED.value
                    if item["next_state"] == "FAILED"
                    else RunState.QUEUED.value
                )
                cur = conn.execute(
                    "UPDATE runs SET state = ?, updated_at = ? WHERE id = ? AND state = ?;",
                    (next_run_state, now, str(rid), RunState.RUNNING.value),
                )
                if cur.rowcount > 0:
                    recovered_runs.append(
                        {
                            "run_id": str(rid),
                            "job_id": item["id"],
                            "state": next_run_state,
                            "reason": item.get("reason", "lease_expired"),
                        }
                    )
            # Catch runs stuck in RUNNING with no active RUNNING job lease.
            orphans = conn.execute(
                """
                SELECT r.id,
                       EXISTS (
                         SELECT 1 FROM jobs j WHERE j.run_id = r.id AND j.state = 'QUEUED'
                       ) AS has_queued_job
                FROM runs r
                WHERE r.state = 'RUNNING'
                  AND NOT EXISTS (
                    SELECT 1 FROM jobs j WHERE j.run_id = r.id AND j.state = 'RUNNING'
                  );
                """
            ).fetchall()
            for row in orphans:
                rid = str(row["id"])
                target_state = (
                    RunState.QUEUED.value
                    if int(row["has_queued_job"]) > 0
                    else RunState.FAILED.value
                )
                conn.execute(
                    "UPDATE runs SET state = ?, updated_at = ? WHERE id = ?;",
                    (target_state, now, rid),
                )
                recovered_runs.append(
                    {"run_id": rid, "job_id": None, "state": target_state, "reason": "orphan_run"}
                )
        for rec in recovered_runs:
            self.events.append(
                str(rec["run_id"]),
                stage="recovery",
                status="recovered",
                message=f"Recovered orphaned run ({rec.get('reason', 'lease_expired')}) -> {rec['state']}",
                metadata=rec,
            )
        if auto_resume:
            self.resume_queued_runs(run_async=True)
        return recovered_runs

    def resume_queued_runs(self, *, run_async: bool = True) -> list[dict[str, object]]:
        """Claim and execute durable QUEUED factory_run jobs left after restart or requeue."""
        queued_jobs = self.jobs.list_queued_jobs(step="factory_run")
        dispatched: list[dict[str, object]] = []
        for job in queued_jobs:
            raw_rid = job.get("run_id")
            if not isinstance(raw_rid, str) or not raw_rid:
                continue
            rid: str = raw_rid
            job_id = str(job["id"])
            with self.db.read() as conn:
                run_row = conn.execute(
                    "SELECT state, config_json FROM runs WHERE id = ?;", (rid,)
                ).fetchone()
            if run_row is None or str(run_row["state"]) in {
                RunState.COMPLETED.value,
                RunState.CANCELLED.value,
                RunState.FAILED.value,
            }:
                continue
            try:
                config = FactoryRunConfig.model_validate_json(str(run_row["config_json"]))
            except (ValidationError, ValueError) as exc:
                self.jobs.fail(
                    job_id,
                    error_code=ErrorCode.CONFIG_INVALID.value,
                    error_message=f"Cannot resume queued run with invalid config_json: {exc}",
                )
                with self.db.transaction() as conn:
                    conn.execute(
                        "UPDATE runs SET state = ?, updated_at = ? WHERE id = ?;",
                        (RunState.FAILED.value, utc_now_iso(), rid),
                    )
                continue

            if run_async:

                def _run_bg(
                    r_id: str = rid, j_id: str = job_id, cfg: FactoryRunConfig = config
                ) -> None:
                    try:
                        self._execute_factory_job(run_id=r_id, job_id=j_id, config=cfg)
                    except (ForgeBenchError, OSError, sqlite3.Error, ValueError, RuntimeError):
                        # Failure is already persisted to jobs, runs, and events inside _execute_factory_job.
                        return

                thread = threading.Thread(
                    target=_run_bg, name=f"forge-resume-{rid[:8]}", daemon=True
                )
                self._recovery_threads.append(thread)
                thread.start()
                dispatched.append({"run_id": rid, "job_id": job_id, "dispatched": "async"})
            else:
                res = self._execute_factory_job(run_id=rid, job_id=job_id, config=config)
                dispatched.append(
                    {"run_id": rid, "job_id": job_id, "dispatched": "sync", "result": res}
                )
        return dispatched

    def wait_for_recovered_runs(self, *, timeout: float = 60.0) -> None:
        """Wait for any background recovery threads spawned on startup."""
        for thread in list(self._recovery_threads):
            thread.join(timeout=timeout)
        self._recovery_threads = [t for t in self._recovery_threads if t.is_alive()]

    # -------------------- Health & Policies --------------------

    def health(self) -> HealthReport:
        db_ok = self.db.ping()
        artifact_ok = self.settings.artifact_dir.is_dir()
        docker_ok = check_docker_daemon()
        runner_ok = (
            docker_ok if self.settings.runner_mode == IsolationMode.DOCKER_VM_ISOLATED else True
        )
        live_key = self.settings.has_live_model_key()
        remediation: list[str] = []
        if self.settings.runner_mode == IsolationMode.DOCKER_VM_ISOLATED and not docker_ok:
            remediation.append(
                "Start Docker/Colima VM or set FORGEBENCH_RUNNER_MODE=trusted_local_subprocess."
            )
        if self.settings.model_mode == "live" and not live_key:
            remediation.append(
                f"Set {self.settings.model_api_key_env} for live model calls or switch to recorded mode."
            )
        status_val: Literal["ok", "degraded"] = (
            "ok" if (db_ok and artifact_ok and runner_ok) else "degraded"
        )
        return HealthReport(
            status=status_val,
            version=__version__,
            python_version=platform.python_version(),
            db_ok=db_ok,
            artifact_dir=str(self.settings.artifact_dir),
            artifact_store_ok=artifact_ok,
            runner_mode=self.settings.runner_mode,
            runner_available=runner_ok,
            docker_available=docker_ok,
            model_mode=self.settings.model_mode,
            live_model_configured=live_key,
            default_policy_id=self.default_policy.policy_id,
            default_policy_hash=self.default_policy.policy_hash(),
            remediation=remediation,
        )

    def list_policies(self) -> list[dict[str, object]]:
        items: list[dict[str, object]] = []
        seen_ids: set[str] = set()
        candidates: list[Path] = [self.settings.policy_path]
        if self.settings.policies_dir.is_dir():
            candidates.extend(sorted(self.settings.policies_dir.glob("*.yaml")))
        for path in candidates:
            if not path.is_file():
                continue
            policy = load_policy(path)
            if policy.policy_id in seen_ids:
                continue
            seen_ids.add(policy.policy_id)
            items.append(
                {
                    "policy_id": policy.policy_id,
                    "policy_hash": policy.policy_hash(),
                    "path": str(path.relative_to(self.settings.workspace_root))
                    if path.is_relative_to(self.settings.workspace_root)
                    else str(path),
                    "policy": policy.model_dump(mode="json"),
                }
            )
        return items

    def get_policy(self, policy_path: Path | None = None) -> tuple[QualityPolicy, str]:
        policy = load_policy(policy_path) if policy_path else self.default_policy
        return policy, policy.policy_hash()

    def get_artifact(self, sha256: str, *, scope: AccessScope) -> tuple[dict[str, object], bytes]:
        meta = self.artifacts.get_metadata(sha256, scope=scope)
        content = self.artifacts.get_bytes(sha256, scope=scope)
        return meta.model_dump(mode="json"), content

    # -------------------- Repositories & AST Intelligence --------------------

    def import_repository(
        self,
        source: str,
        *,
        commit: str | None = None,
        allow_local_paths: bool = True,
        isolation_mode: IsolationMode | None = None,
    ) -> dict[str, object]:
        snapshot = import_git_snapshot(
            source,
            commit=commit,
            allowed_hosts=self.settings.allowed_https_hosts,
            max_import_bytes=self.settings.max_import_bytes,
            max_single_file_bytes=self.settings.max_single_file_bytes,
            allow_local_paths=allow_local_paths,
        )
        repo_id = str(uuid.uuid4())
        now = utc_now_iso()
        snap_meta = self.artifacts.put(
            snapshot.archive_bytes,
            artifact_type="repository_snapshot",
            visibility=ArtifactVisibility.PUBLIC,
            media_type="application/gzip",
        )
        effective_mode: IsolationMode
        if snapshot.source_kind == "https_allowlisted":
            if isolation_mode == IsolationMode.TRUSTED_LOCAL_SUBPROCESS:
                raise ForgeBenchError(
                    ErrorCode.FORBIDDEN_SCOPE,
                    "Remote HTTPS repository imports cannot run in trusted_local_subprocess; docker_vm_isolated is required.",
                    status_code=403,
                )
            effective_mode = isolation_mode or IsolationMode.DOCKER_VM_ISOLATED
        else:
            effective_mode = isolation_mode or self.settings.runner_mode
        limits = ResourceLimits(
            timeout_seconds=self.default_policy.budgets.execution_timeout_seconds,
            memory_mb=self.default_policy.budgets.execution_memory_mb,
            cpu_count=self.default_policy.budgets.execution_cpu_count,
            pid_limit=self.default_policy.budgets.execution_pid_limit,
            max_log_bytes=self.default_policy.budgets.max_log_bytes,
        )

        with self.runner_client.checkout_snapshot(snap_meta.sha256) as work_snapshot:
            inspection = self.python_adapter.inspect(work_snapshot)
            if not inspection.supported:
                record = RepositoryRecord(
                    id=repo_id,
                    name=snapshot.name,
                    canonical_source=snapshot.canonical_source,
                    source_kind=snapshot.source_kind,
                    commit_sha=snapshot.commit_sha,
                    tree_hash=snapshot.tree_hash,
                    license=inspection.license,
                    adapter=inspection.adapter_name,
                    source_roots=inspection.source_roots,
                    import_status="UNSUPPORTED",
                    snapshot_artifact_hash=snap_meta.sha256,
                    error_code=ErrorCode.UNSUPPORTED_REPOSITORY.value,
                    error_message=inspection.reason,
                    created_at=now,
                )
                self._insert_repository(record)
                return {
                    "repository": record.model_dump(mode="json"),
                    "environment": None,
                    "baseline": None,
                }

            repo_graph = analyze_repository(work_snapshot, inspection.source_roots)
            graph_meta = self.artifacts.put_json(
                repo_graph.model_dump(mode="json"),
                artifact_type="repository_graph",
                visibility=ArtifactVisibility.PUBLIC,
            )
            baseline_report, baseline_hash = self.python_adapter.baseline(
                snapshot_dir=work_snapshot,
                inspection=inspection,
                runner_client=self.runner_client,
                isolation_mode=effective_mode,
                docker_image=self.settings.docker_image,
                limits=limits,
            )
            env_spec = self.python_adapter.build_spec(
                repository_id=repo_id,
                inspection=inspection,
                isolation_mode=effective_mode,
                docker_image=self.settings.docker_image,
                limits=limits,
                baseline_report=baseline_report,
                baseline_report_hash=baseline_hash,
            )
            import_status: Literal["READY", "BASELINE_FAILED"] = (
                "READY" if env_spec.baseline_passed else "BASELINE_FAILED"
            )
            record = RepositoryRecord(
                id=repo_id,
                name=snapshot.name,
                canonical_source=snapshot.canonical_source,
                source_kind=snapshot.source_kind,
                commit_sha=snapshot.commit_sha,
                tree_hash=snapshot.tree_hash,
                license=inspection.license,
                adapter=inspection.adapter_name,
                source_roots=inspection.source_roots,
                import_status=import_status,
                env_id=env_spec.id,
                snapshot_artifact_hash=snap_meta.sha256,
                graph_artifact_hash=graph_meta.sha256,
                baseline_report_hash=baseline_hash,
                error_code=None if env_spec.baseline_passed else ErrorCode.BASELINE_FAILED.value,
                error_message=None
                if env_spec.baseline_passed
                else f"Baseline pytest failed (passed={baseline_report.passed_count}, failed={baseline_report.failed_count}, errors={baseline_report.error_count})",
                created_at=now,
            )
            self._insert_repository(record, env_spec=env_spec)
            return {
                "repository": record.model_dump(mode="json"),
                "environment": env_spec.model_dump(mode="json"),
                "baseline": baseline_report.model_dump(mode="json"),
            }

    def list_repositories(self, *, limit: int = 50, offset: int = 0) -> list[RepositoryRecord]:
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT * FROM repositories ORDER BY created_at DESC LIMIT ? OFFSET ?;",
                (limit, offset),
            ).fetchall()
        return [self._row_to_repo(row) for row in rows]

    def get_repository(self, repo_id: str) -> dict[str, object]:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM repositories WHERE id = ?;", (repo_id,)).fetchone()
            if row is None:
                raise ForgeBenchError(
                    ErrorCode.NOT_FOUND, f"Repository not found: {repo_id}", status_code=404
                )
            repo = self._row_to_repo(row)
            env_row = (
                conn.execute("SELECT * FROM environments WHERE id = ?;", (repo.env_id,)).fetchone()
                if repo.env_id
                else None
            )
        env = self._row_to_env(env_row) if env_row is not None else None
        baseline = (
            self.artifacts.get_json(repo.baseline_report_hash, scope=AccessScope.PUBLIC)
            if repo.baseline_report_hash
            else None
        )
        return {
            "repository": repo.model_dump(mode="json"),
            "environment": env.model_dump(mode="json") if env else None,
            "baseline": baseline,
        }

    def get_repository_graph(self, repo_id: str) -> RepositoryGraph:
        data = self.get_repository(repo_id)
        repo = data["repository"]
        assert isinstance(repo, dict)
        graph_hash = repo.get("graph_artifact_hash")
        if not isinstance(graph_hash, str) or not graph_hash:
            raise ForgeBenchError(
                ErrorCode.NOT_FOUND, f"Repository graph unavailable: {repo_id}", status_code=404
            )
        return RepositoryGraph.model_validate(
            self.artifacts.get_json(graph_hash, scope=AccessScope.PUBLIC)
        )

    # -------------------- Factory Runs & Live Events --------------------

    def create_factory_run(
        self,
        config: FactoryRunConfig,
        *,
        policy_path: Path | None = None,
        run_async: bool = False,
    ) -> dict[str, object]:
        repo_bundle = self.get_repository(config.repository_id)
        repo = repo_bundle["repository"]
        env_raw = repo_bundle["environment"]
        baseline_raw = repo_bundle["baseline"]
        assert isinstance(repo, dict)
        if (
            repo["import_status"] != "READY"
            or not isinstance(env_raw, dict)
            or not isinstance(baseline_raw, dict)
        ):
            raise ForgeBenchError(
                ErrorCode.BASELINE_FAILED,
                f"Cannot generate tasks for repository with status '{repo['import_status']}'",
                status_code=400,
                safe_details={
                    "repository_id": config.repository_id,
                    "import_status": repo["import_status"],
                },
            )

        policy, policy_hash = self.get_policy(policy_path)
        EnvironmentSpec.model_validate(env_raw)
        ExecutionReport.model_validate(baseline_raw)
        self.get_repository_graph(config.repository_id)

        run_id = str(uuid.uuid4())
        now = utc_now_iso()
        cfg_dict = config.model_dump(mode="json")
        cfg_hash = sha256_json(cfg_dict)

        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO runs (
                    id, repository_id, config_hash, config_json, policy_id, policy_hash,
                    state, budget_json, usage_json, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    run_id,
                    config.repository_id,
                    cfg_hash,
                    canonical_json_str(cfg_dict),
                    policy.policy_id,
                    policy_hash,
                    RunState.QUEUED.value,
                    canonical_json_str(
                        {
                            "max_tokens": config.max_tokens,
                            "max_cost_usd": config.max_cost_usd,
                            "max_calls": config.max_calls,
                        }
                    ),
                    canonical_json_str({"used_tokens": 0, "used_cost_usd": 0.0, "used_calls": 0}),
                    now,
                    now,
                ),
            )
        job_id = self.jobs.enqueue(step="factory_run", payload={"run_id": run_id}, run_id=run_id)
        self.events.append(run_id, stage="queued", status="queued", message="Factory run enqueued")

        if run_async:

            def _run_bg() -> None:
                try:
                    self._execute_factory_job(
                        run_id=run_id,
                        job_id=job_id,
                        config=config,
                        policy_path=policy_path,
                    )
                except (ForgeBenchError, OSError, sqlite3.Error, ValueError, RuntimeError):
                    return

            thread = threading.Thread(
                target=_run_bg, name=f"forge-worker-{run_id[:8]}", daemon=True
            )
            thread.start()
            return {
                "run_id": run_id,
                "job_id": job_id,
                "status_url": f"/v1/runs/{run_id}",
                "state": RunState.QUEUED.value,
            }

        result = self._execute_factory_job(
            run_id=run_id,
            job_id=job_id,
            config=config,
            policy_path=policy_path,
        )
        return {"job_id": job_id, "status_url": f"/v1/runs/{run_id}", **result}

    def _execute_factory_job(
        self,
        *,
        run_id: str,
        job_id: str,
        config: FactoryRunConfig,
        policy_path: Path | None = None,
    ) -> dict[str, object]:
        lease_seconds = 120
        claimed = self.jobs.claim_next(
            worker_id=self._worker_id, lease_seconds=lease_seconds, job_id=job_id
        )
        if claimed is None:
            return self.get_run(run_id)
        with _ACTIVE_WORKERS_LOCK:
            _ACTIVE_LOCAL_WORKERS.add(self._worker_id)
        stop_heartbeat = threading.Event()

        def _heartbeat() -> None:
            while not stop_heartbeat.wait(lease_seconds / 3.0):
                if not self.jobs.renew_lease(
                    job_id, worker_id=self._worker_id, lease_seconds=lease_seconds
                ):
                    break

        hb_thread = threading.Thread(target=_heartbeat, name=f"forge-hb-{run_id[:8]}", daemon=True)
        hb_thread.start()
        try:
            repo_bundle = self.get_repository(config.repository_id)
            repo = repo_bundle["repository"]
            env_raw = repo_bundle["environment"]
            baseline_raw = repo_bundle["baseline"]
            if (
                not isinstance(repo, dict)
                or repo.get("import_status") != "READY"
                or not isinstance(env_raw, dict)
                or not isinstance(baseline_raw, dict)
            ):
                raise ForgeBenchError(
                    ErrorCode.BASELINE_FAILED,
                    f"Repository {config.repository_id} is not READY for factory execution",
                    status_code=400,
                )
            policy, _ = self.get_policy(policy_path)
            env_spec = EnvironmentSpec.model_validate(env_raw)
            baseline_report = ExecutionReport.model_validate(baseline_raw)
            repo_graph = self.get_repository_graph(config.repository_id)
            res = self.pipeline.execute_run(
                run_id=run_id,
                config=config,
                repo_record=repo,
                env_spec=env_spec,
                repo_graph=repo_graph,
                baseline_report=baseline_report,
                policy=policy,
            )
            self.jobs.complete(job_id)
            return res
        except Exception as exc:
            self.jobs.fail(
                job_id, error_code=ErrorCode.INTERNAL_ERROR.value, error_message=str(exc)
            )
            with self.db.transaction() as conn:
                conn.execute(
                    "UPDATE runs SET state = ?, updated_at = ? WHERE id = ?;",
                    (RunState.FAILED.value, utc_now_iso(), run_id),
                )
            self.events.append(run_id, stage="error", status="failed", message=f"Run failed: {exc}")
            raise
        finally:
            stop_heartbeat.set()
            with _ACTIVE_WORKERS_LOCK:
                _ACTIVE_LOCAL_WORKERS.discard(self._worker_id)

    def list_runs(self, *, limit: int = 50, offset: int = 0) -> list[dict[str, object]]:
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT * FROM runs ORDER BY created_at DESC LIMIT ? OFFSET ?;",
                (limit, offset),
            ).fetchall()
        return [self._row_to_run(r) for r in rows]

    def get_run(self, run_id: str) -> dict[str, object]:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM runs WHERE id = ?;", (run_id,)).fetchone()
            if row is None:
                raise ForgeBenchError(
                    ErrorCode.NOT_FOUND, f"Run not found: {run_id}", status_code=404
                )
            task_rows = conn.execute(
                "SELECT id, version, family_id, category, difficulty_estimate, state, certificate_hash, comparator_tokens, repair_rounds, summary_json FROM tasks WHERE run_id = ? ORDER BY created_at ASC;",
                (run_id,),
            ).fetchall()
        run_data = self._row_to_run(row)
        run_data["tasks"] = [
            {
                "task_id": str(tr["id"]),
                "version": int(tr["version"]),
                "family_id": str(tr["family_id"]),
                "category": str(tr["category"]),
                "difficulty_estimate": str(tr["difficulty_estimate"]),
                "state": str(tr["state"]),
                "certificate_hash": tr["certificate_hash"],
                "comparator_tokens": tr["comparator_tokens"],
                "repair_rounds": int(tr["repair_rounds"]),
                "summary": json.loads(str(tr["summary_json"])),
            }
            for tr in task_rows
        ]
        return run_data

    def cancel_run(self, run_id: str) -> dict[str, object]:
        with self.db.transaction() as conn:
            row = conn.execute("SELECT state FROM runs WHERE id = ?;", (run_id,)).fetchone()
            if row is None:
                raise ForgeBenchError(
                    ErrorCode.NOT_FOUND, f"Run not found: {run_id}", status_code=404
                )
            conn.execute(
                "UPDATE runs SET cancel_requested = 1, state = CASE WHEN state IN ('QUEUED', 'RUNNING') THEN 'CANCELLED' ELSE state END, updated_at = ? WHERE id = ?;",
                (utc_now_iso(), run_id),
            )
        cancelled_jobs = self.jobs.cancel_for_run(run_id)
        self.events.append(
            run_id, stage="cancel", status="cancelled", message="Cancellation requested by operator"
        )
        return {"run_id": run_id, "cancel_requested": True, "cancelled_jobs": cancelled_jobs}

    def get_run_events(self, run_id: str, *, after_seq: int = 0) -> list[dict[str, object]]:
        self.get_run(run_id)
        return self.events.list_after(run_id, after_seq=after_seq)

    # -------------------- Tasks, Findings, Waivers --------------------

    def list_tasks(
        self,
        *,
        run_id: str | None = None,
        repository_id: str | None = None,
        state: str | None = None,
        category: str | None = None,
        family_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, object]]:
        with self.db.read() as conn:
            rows = conn.execute(
                """
                SELECT * FROM tasks
                WHERE (? IS NULL OR run_id = ?)
                  AND (? IS NULL OR repository_id = ?)
                  AND (? IS NULL OR state = ?)
                  AND (? IS NULL OR category = ?)
                  AND (? IS NULL OR family_id = ?)
                ORDER BY created_at DESC
                LIMIT ? OFFSET ?;
                """,
                (
                    run_id,
                    run_id,
                    repository_id,
                    repository_id,
                    state,
                    state,
                    category,
                    category,
                    family_id,
                    family_id,
                    limit,
                    offset,
                ),
            ).fetchall()
        return [self._row_to_task_summary(r) for r in rows]

    def get_task_version(
        self,
        task_id: str,
        version: int,
        *,
        scope: AccessScope,
    ) -> dict[str, object]:
        """Inspect task details, strictly filtering private holdout/reference/mutant artifacts in public scope."""
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT * FROM tasks WHERE id = ? AND version = ?;",
                (task_id, version),
            ).fetchone()
            if row is None:
                raise ForgeBenchError(
                    ErrorCode.NOT_FOUND, f"Task {task_id} v{version} not found", status_code=404
                )
            art_rows = conn.execute(
                "SELECT role, artifact_hash, metadata_json FROM task_artifacts WHERE task_id = ? AND task_version = ? ORDER BY rowid ASC;",
                (task_id, version),
            ).fetchall()
            finding_rows = conn.execute(
                "SELECT id, payload_json, disposition FROM quality_findings WHERE task_id = ? AND task_version = ? AND evaluation_id IS NULL;",
                (task_id, version),
            ).fetchall()
            mutant_rows = conn.execute(
                "SELECT payload_json FROM mutations WHERE task_id = ? AND task_version = ?;",
                (task_id, version),
            ).fetchall()
            waiver_rows = conn.execute(
                "SELECT * FROM waivers WHERE task_id = ? AND task_version = ?;",
                (task_id, version),
            ).fetchall()

        task_dict = self._row_to_task_summary(row)
        role_hashes: dict[str, str] = {}
        for ar in art_rows:
            role_hashes[str(ar["role"])] = str(ar["artifact_hash"])

        contract = (
            self.artifacts.get_json(role_hashes["contract"], scope=AccessScope.PUBLIC)
            if "contract" in role_hashes
            else None
        )
        statement = (
            self.artifacts.get_text(role_hashes["statement"], scope=AccessScope.PUBLIC)
            if "statement" in role_hashes
            else None
        )
        visible_tests = (
            self.artifacts.get_text(role_hashes["visible_tests"], scope=AccessScope.PUBLIC)
            if "visible_tests" in role_hashes
            else None
        )
        public_cert = (
            self.artifacts.get_json(role_hashes["public_certificate"], scope=AccessScope.PUBLIC)
            if "public_certificate" in role_hashes
            else None
        )

        # Public view ONLY receives public artifacts (T05 / T32 / T37).
        if scope == AccessScope.PUBLIC:
            summary_raw = task_dict.get("summary")
            safe_summary: dict[str, object] = {}
            if isinstance(summary_raw, dict):
                safe_summary = {
                    "gates": summary_raw.get("gates", []),
                    "comparator_tokens": summary_raw.get("comparator_tokens"),
                    "branch_coverage_percent": summary_raw.get("branch_coverage_percent"),
                }
            task_dict["summary"] = safe_summary
            return {
                "scope": "public",
                "task": task_dict,
                "contract": contract,
                "statement": statement,
                "visible_tests": visible_tests,
                "public_certificate": public_cert,
                "artifact_hashes": {
                    k: v
                    for k, v in role_hashes.items()
                    if k in {"contract", "statement", "visible_tests", "public_certificate"}
                },
            }

        # Operator view includes references, holdout, mutation arena, quality reports, provenance, certificate.
        findings: list[dict[str, object]] = []
        for fr in finding_rows:
            fobj = json.loads(str(fr["payload_json"]))
            fobj["db_finding_id"] = str(fr["id"])
            fobj["disposition"] = str(fr["disposition"])
            findings.append(fobj)

        return {
            "scope": "operator",
            "task": task_dict,
            "contract": contract,
            "statement": statement,
            "visible_tests": visible_tests,
            "holdout_tests": self.artifacts.get_text(
                role_hashes["holdout_tests"], scope=AccessScope.OPERATOR
            )
            if "holdout_tests" in role_hashes
            else None,
            "reference_a_patch": self.artifacts.get_text(
                role_hashes["reference_a_patch"], scope=AccessScope.OPERATOR
            )
            if "reference_a_patch" in role_hashes
            else None,
            "reference_b_patch": self.artifacts.get_text(
                role_hashes["reference_b_patch"], scope=AccessScope.OPERATOR
            )
            if "reference_b_patch" in role_hashes
            else None,
            "trace_matrix": self.artifacts.get_json(
                role_hashes["trace_matrix"], scope=AccessScope.OPERATOR
            )
            if "trace_matrix" in role_hashes
            else {},
            "quality_ref_a": self.artifacts.get_json(
                role_hashes["quality_ref_a"], scope=AccessScope.OPERATOR
            )
            if "quality_ref_a" in role_hashes
            else None,
            "quality_ref_b": self.artifacts.get_json(
                role_hashes["quality_ref_b"], scope=AccessScope.OPERATOR
            )
            if "quality_ref_b" in role_hashes
            else None,
            "mutants": [json.loads(str(mr["payload_json"])) for mr in mutant_rows],
            "findings": findings,
            "waivers": [dict(w) for w in waiver_rows],
            "certificate": self.artifacts.get_json(
                role_hashes["certificate"], scope=AccessScope.OPERATOR
            )
            if "certificate" in role_hashes
            else None,
            "provenance": self.artifacts.get_json(
                role_hashes["provenance"], scope=AccessScope.OPERATOR
            )
            if "provenance" in role_hashes
            else [],
            "artifact_hashes": role_hashes,
        }

    def waive_finding(
        self,
        *,
        task_id: str,
        task_version: int,
        finding_id: str,
        reason: str,
        owner: str,
        scope: AccessScope,
        evidence_hash: str | None = None,
    ) -> dict[str, object]:
        if scope != AccessScope.OPERATOR:
            raise ForgeBenchError(
                ErrorCode.FORBIDDEN_SCOPE,
                "Operator access required to record waivers",
                status_code=403,
            )
        return create_finding_waiver(
            db=self.db,
            policy=self.default_policy,
            task_id=task_id,
            task_version=task_version,
            finding_id=finding_id,
            reason=reason,
            owner=owner,
            evidence_hash=evidence_hash,
        )

    # -------------------- Candidate Evaluation, Replay & Export --------------------

    def evaluate_candidate(
        self,
        *,
        task_id: str,
        task_version: int,
        patch_text: str,
        candidate_label: str = "candidate",
        include_reduction: bool = False,
        run_performance: bool = True,
    ) -> dict[str, object]:
        details = self.get_task_version(task_id, task_version, scope=AccessScope.OPERATOR)
        task_info = details["task"]
        assert isinstance(task_info, dict)
        repo_bundle = self.get_repository(str(task_info["repository_id"]))
        repo = repo_bundle["repository"]
        env_raw = repo_bundle["environment"]
        assert isinstance(repo, dict) and isinstance(env_raw, dict)

        contract = TaskContract.model_validate(details["contract"])
        env_spec = EnvironmentSpec.model_validate(env_raw)
        summary = task_info.get("summary", {})
        assert isinstance(summary, dict)
        qa_path = str(summary.get("qa_test_path", "tests/test_generated.py"))
        holdout_path = str(summary.get("holdout_test_path", "tests/test_holdout.py"))
        ref_vols_raw = summary.get("reference_volumes", [])
        ref_vols = [int(v) for v in ref_vols_raw] if isinstance(ref_vols_raw, list) else []

        evaluation = evaluate_candidate_patch(
            task_id=task_id,
            task_version=task_version,
            candidate_label=candidate_label,
            patch_text=patch_text,
            snapshot_hash=str(repo["snapshot_artifact_hash"]),
            env_spec=env_spec,
            contract=contract,
            policy=self.default_policy,
            qa_test_path=qa_path,
            qa_test_code=str(details["visible_tests"] or ""),
            holdout_test_path=holdout_path,
            holdout_test_code=str(details["holdout_tests"] or ""),
            ref_a_patch=str(details["reference_a_patch"] or ""),
            reference_volumes=ref_vols,
            runner_client=self.runner_client,
            artifacts=self.artifacts,
            db=self.db,
            include_reduction=include_reduction,
            run_performance=run_performance,
        )
        return self.get_evaluation(evaluation.id, scope=AccessScope.OPERATOR)

    def list_evaluations(self, task_id: str, task_version: int) -> list[dict[str, object]]:
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT id, candidate_label, functional_status, quality_status, rankable, composite_score, applicability_mask_json, result_hash, created_at FROM evaluations WHERE task_id = ? AND task_version = ? ORDER BY created_at DESC;",
                (task_id, task_version),
            ).fetchall()
        items: list[dict[str, object]] = []
        for r in rows:
            result_hash = str(r["result_hash"])
            visible_passed: bool | None = None
            holdout_passed: bool | None = None
            visible_only_pass = False
            try:
                ev_payload = self.artifacts.get_json(result_hash, scope=AccessScope.PUBLIC)
                if isinstance(ev_payload.get("visible_passed"), bool):
                    visible_passed = bool(ev_payload["visible_passed"])
                if isinstance(ev_payload.get("holdout_passed"), bool):
                    holdout_passed = bool(ev_payload["holdout_passed"])
                visible_only_pass = bool(ev_payload.get("visible_only_pass", False))
            except ForgeBenchError:
                pass
            items.append(
                {
                    "id": str(r["id"]),
                    "candidate_label": str(r["candidate_label"]),
                    "functional_status": str(r["functional_status"]),
                    "quality_status": str(r["quality_status"]),
                    "visible_passed": visible_passed,
                    "holdout_passed": holdout_passed,
                    "visible_only_pass": visible_only_pass,
                    "rankable": bool(r["rankable"]),
                    "composite_score": r["composite_score"],
                    "applicability_mask": json.loads(str(r["applicability_mask_json"])),
                    "result_hash": result_hash,
                    "created_at": str(r["created_at"]),
                }
            )
        return items

    def get_evaluation(self, evaluation_id: str, *, scope: AccessScope) -> dict[str, object]:
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT result_hash FROM evaluations WHERE id = ?;", (evaluation_id,)
            ).fetchone()
        if row is None:
            raise ForgeBenchError(
                ErrorCode.NOT_FOUND, f"Evaluation not found: {evaluation_id}", status_code=404
            )
        ev = self.artifacts.get_json(str(row["result_hash"]), scope=AccessScope.PUBLIC)
        ev["result_hash"] = str(row["result_hash"])
        qhash = ev.get("quality_report_hash")
        quality_report = (
            self.artifacts.get_json(qhash, scope=AccessScope.PUBLIC)
            if isinstance(qhash, str) and qhash
            else None
        )
        if scope == AccessScope.PUBLIC:
            ev.pop("holdout_execution_hash", None)
            ev.pop("reduction_suggestions", None)
        return {"evaluation": ev, "quality_report": quality_report}

    def replay_task(self, *, task_id: str, task_version: int, runs: int = 5) -> dict[str, object]:
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT * FROM tasks WHERE id = ? AND version = ?;",
                (task_id, task_version),
            ).fetchone()
            if row is None:
                raise ForgeBenchError(
                    ErrorCode.NOT_FOUND,
                    f"Task {task_id} v{task_version} not found",
                    status_code=404,
                )
            art_rows = conn.execute(
                "SELECT role, artifact_hash FROM task_artifacts WHERE task_id = ? AND task_version = ? ORDER BY rowid ASC;",
                (task_id, task_version),
            ).fetchall()

        task_info = self._row_to_task_summary(row)
        repo_bundle = self.get_repository(str(task_info["repository_id"]))
        repo = repo_bundle["repository"]
        env_raw = repo_bundle["environment"]
        assert isinstance(repo, dict) and isinstance(env_raw, dict)
        summary = task_info.get("summary", {})
        assert isinstance(summary, dict)
        role_hashes = {str(ar["role"]): str(ar["artifact_hash"]) for ar in art_rows}

        # Verify contract hash safely before decoding so tampered blobs produce a structured replay report.
        contract_sha = role_hashes.get("contract", "")
        contract_ok, _ = self.artifacts.verify(contract_sha) if contract_sha else (False, "missing")
        contract_obj = (
            TaskContract.model_validate(
                self.artifacts.get_json(contract_sha, scope=AccessScope.OPERATOR)
            )
            if contract_ok
            else TaskContract(
                family_id=str(task_info["family_id"]),
                category=TaskCategory(str(task_info["category"])),
                base_commit=str(repo["commit_sha"]),
                objective=str(task_info["objective"]),
                allowed_paths=["placeholder.py"],
                requirements=[
                    RequirementSpec(
                        id="R01",
                        priority="mandatory",
                        behavior="Placeholder for tampered manifest report",
                        oracle="tampered",
                        evidence=["placeholder.py"],
                    )
                ],
                quality_policy=str(task_info["policy_hash"]),
            )
        )

        report, gate = replay_frozen_task(
            task_id=task_id,
            task_version=task_version,
            runs=runs,
            snapshot_hash=str(repo["snapshot_artifact_hash"]),
            role_hashes=role_hashes,
            env_spec=EnvironmentSpec.model_validate(env_raw),
            contract=contract_obj,
            policy=self.default_policy,
            qa_test_path=str(summary.get("qa_test_path", "tests/test_generated.py")),
            holdout_test_path=str(summary.get("holdout_test_path", "tests/test_holdout.py")),
            runner_client=self.runner_client,
            artifacts=self.artifacts,
            db=self.db,
            persist=True,
        )
        return {"replay": report.model_dump(mode="json"), "gate": gate.model_dump(mode="json")}

    def get_replay(self, replay_id: str) -> dict[str, object]:
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT result_hash FROM replays WHERE id = ?;", (replay_id,)
            ).fetchone()
        if row is None:
            raise ForgeBenchError(
                ErrorCode.NOT_FOUND, f"Replay not found: {replay_id}", status_code=404
            )
        return dict(self.artifacts.get_json(str(row["result_hash"]), scope=AccessScope.PUBLIC))

    def export_task_bundle(
        self,
        *,
        task_id: str,
        task_version: int,
        view: Literal["public", "operator"],
        scope: AccessScope,
    ) -> bytes:
        if view == "operator" and scope != AccessScope.OPERATOR:
            raise ForgeBenchError(
                ErrorCode.FORBIDDEN_SCOPE,
                "Operator access required for operator export",
                status_code=403,
            )
        details = self.get_task_version(task_id, task_version, scope=AccessScope.OPERATOR)
        task_info = details["task"]
        assert isinstance(task_info, dict)
        repo_bundle = self.get_repository(str(task_info["repository_id"]))
        repo = repo_bundle["repository"]
        env_raw = repo_bundle["environment"]
        assert isinstance(repo, dict) and isinstance(env_raw, dict)
        role_hashes_raw = details.get("artifact_hashes", {})
        assert isinstance(role_hashes_raw, dict)
        role_hashes = {str(k): str(v) for k, v in role_hashes_raw.items()}

        setup_md = (
            f"# Setup Instructions ({task_info['family_id']})\n\n"
            f"- Base commit: `{repo['commit_sha']}`\n"
            f"- Adapter: `{env_raw['adapter_version']}` (Python {env_raw['python_version']})\n"
            f"- Run baseline tests: `{' '.join(env_raw['test_argv'])}`\n"
            f"- Policy: `{task_info['policy_id']}` (`{task_info['policy_hash']}`)\n"
        )
        return export_task_zip(
            task_id=task_id,
            task_version=task_version,
            view=view,
            scope=scope,
            artifacts=self.artifacts,
            role_hashes=role_hashes,
            snapshot_hash=str(repo["snapshot_artifact_hash"]),
            setup_instructions=setup_md,
        )

    def export_dataset(
        self,
        *,
        fmt: Literal["jsonl", "csv"],
        view: Literal["public", "operator"],
        scope: AccessScope,
    ) -> str:
        if view == "operator" and scope != AccessScope.OPERATOR:
            raise ForgeBenchError(
                ErrorCode.FORBIDDEN_SCOPE,
                "Operator access required for operator dataset export",
                status_code=403,
            )
        tasks = self.list_tasks(limit=500)
        rows: list[dict[str, object]] = []
        for t in tasks:
            row: dict[str, object] = {
                "task_id": t["task_id"],
                "version": t["version"],
                "family_id": t["family_id"],
                "repository_id": t["repository_id"],
                "category": t["category"],
                "difficulty_estimate": t["difficulty_estimate"],
                "state": t["state"],
                "policy_id": t["policy_id"],
                "policy_hash": t["policy_hash"],
                "contract_hash": t["contract_hash"],
                "comparator_tokens": t["comparator_tokens"],
            }
            if view == "operator":
                row["certificate_hash"] = t["certificate_hash"]
                row["repair_rounds"] = t["repair_rounds"]
            rows.append(row)
        if fmt == "jsonl":
            return rows_to_jsonl(rows)
        fields = [
            "task_id",
            "version",
            "family_id",
            "repository_id",
            "category",
            "difficulty_estimate",
            "state",
            "policy_id",
            "policy_hash",
            "contract_hash",
            "comparator_tokens",
        ]
        if view == "operator":
            fields.extend(["certificate_hash", "repair_rounds"])
        return rows_to_csv(rows, fields)

    # -------------------- Experiments (E1-E5) --------------------

    def list_experiments(self, *, limit: int = 50) -> list[dict[str, object]]:
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT id, name, kind, config_hash, status, report_hash, created_at FROM experiments ORDER BY created_at DESC LIMIT ?;",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_experiment(self, experiment_id: str) -> dict[str, object]:
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT report_hash FROM experiments WHERE id = ?;", (experiment_id,)
            ).fetchone()
        if row is None:
            raise ForgeBenchError(
                ErrorCode.NOT_FOUND, f"Experiment not found: {experiment_id}", status_code=404
            )
        report = dict(self.artifacts.get_json(str(row["report_hash"]), scope=AccessScope.PUBLIC))
        report["report_hash"] = str(row["report_hash"])
        return report

    def run_experiment_from_config(self, config_dict: dict[str, object]) -> dict[str, object]:
        from forgebench.evaluation.experiments import ExperimentConfig, execute_experiment

        cfg = ExperimentConfig.model_validate(config_dict)
        return execute_experiment(self, cfg)

    def run_experiment_file(self, config_path: Path) -> dict[str, object]:
        from forgebench.evaluation.experiments import execute_experiment, load_experiment_config

        cfg = load_experiment_config(config_path)
        return execute_experiment(self, cfg)

    # -------------------- First-Party Quality Check --------------------

    def check_first_party_quality(
        self,
        *,
        base_ref: str | None = None,
        repo_root: Path | None = None,
    ) -> dict[str, object]:
        root = (repo_root or self.settings.workspace_root).resolve()
        policy = self.default_policy
        em_first = FindingSeverity(policy.prose.first_party_new_em_dash)
        em_cand = FindingSeverity(policy.prose.candidate_new_em_dash)
        banner_sev = FindingSeverity(policy.prose.decorative_banners)

        added_by_file: dict[str, set[int] | None] = {}
        if base_ref:
            diff_proc = subprocess.run(
                ["git", "-C", str(root), "diff", "--unified=0", base_ref, "--"],
                capture_output=True,
                text=True,
                check=False,
            )
            if diff_proc.returncode != 0:
                raise ForgeBenchError(
                    ErrorCode.INVALID_INPUT,
                    f"Unable to compute git diff against {base_ref}: {diff_proc.stderr.strip()}",
                    status_code=400,
                )
            added_by_file = _parse_added_line_numbers(diff_proc.stdout)
        else:
            for candidate_path in sorted(root.rglob("*")):
                if not candidate_path.is_file() or candidate_path.suffix.lower() not in {
                    ".py",
                    ".md",
                }:
                    continue
                rel = candidate_path.relative_to(root).as_posix()
                if rel.startswith((".git/", ".venv/", "frontend/node_modules/", ".forgebench/")):
                    continue
                added_by_file[rel] = None

        findings: list[QualityFinding] = []
        for rel_path, line_set in sorted(added_by_file.items()):
            full_path = root / rel_path
            if not full_path.is_file():
                continue
            try:
                content = full_path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            findings.extend(
                scan_prose_for_file(
                    rel_path,
                    content,
                    added_lines=line_set,
                    profile="first_party",
                    em_dash_severity_first_party=em_first,
                    em_dash_severity_candidate=em_cand,
                    banner_severity=banner_sev,
                )
            )

        has_block = any(item.severity == FindingSeverity.BLOCK for item in findings)
        return {
            "profile": "first_party",
            "base_ref": base_ref,
            "policy_id": policy.policy_id,
            "policy_hash": policy.policy_hash(),
            "status": "FAIL" if has_block else "PASS",
            "finding_count": len(findings),
            "findings": [item.model_dump(mode="json") for item in findings],
        }

    # -------------------- Internal Row Mappers --------------------

    def get_harbor_suite(self, *, scope: AccessScope = AccessScope.PUBLIC) -> dict[str, object]:
        """Return recorded Harbor v0.25.x generation results and scope-filtered task artifacts."""
        suite = load_harbor_suite_report(
            self.settings.workspace_root / "hackathon",
            include_operator_artifacts=(scope == AccessScope.OPERATOR),
        )
        if suite is None:
            return {"available": False, "scope": scope.value}
        return {"available": True, **suite}

    def _insert_repository(
        self,
        record: RepositoryRecord,
        *,
        env_spec: EnvironmentSpec | None = None,
    ) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO repositories (
                    id, name, canonical_source, source_kind, commit_sha, tree_hash,
                    license, adapter, source_roots_json, import_status, env_id,
                    snapshot_artifact_hash, graph_artifact_hash, baseline_report_hash,
                    error_code, error_message, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    record.id,
                    record.name,
                    record.canonical_source,
                    record.source_kind,
                    record.commit_sha,
                    record.tree_hash,
                    record.license,
                    record.adapter,
                    canonical_json_str(record.source_roots),
                    record.import_status,
                    record.env_id,
                    record.snapshot_artifact_hash,
                    record.graph_artifact_hash,
                    record.baseline_report_hash,
                    record.error_code,
                    record.error_message,
                    record.created_at,
                ),
            )
            if env_spec is not None:
                conn.execute(
                    """
                    INSERT INTO environments (
                        id, repository_id, adapter_version, python_version, platform,
                        image_digest, lock_hash, test_argv_json, isolation_mode,
                        assurance_label, limits_json, baseline_passed,
                        baseline_test_ids_json, baseline_report_hash, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        env_spec.id,
                        env_spec.repository_id,
                        env_spec.adapter_version,
                        env_spec.python_version,
                        env_spec.platform,
                        env_spec.image_digest,
                        env_spec.lock_hash,
                        canonical_json_str(env_spec.test_argv),
                        env_spec.isolation_mode.value,
                        env_spec.assurance_label,
                        canonical_json_str(env_spec.limits),
                        1 if env_spec.baseline_passed else 0,
                        canonical_json_str(env_spec.baseline_test_ids),
                        env_spec.baseline_report_hash,
                        env_spec.created_at,
                    ),
                )

    def _row_to_repo(self, r: sqlite3.Row) -> RepositoryRecord:
        return RepositoryRecord(
            id=str(r["id"]),
            name=str(r["name"]),
            canonical_source=str(r["canonical_source"]),
            source_kind=r["source_kind"],
            commit_sha=str(r["commit_sha"]),
            tree_hash=str(r["tree_hash"]),
            license=str(r["license"]),
            adapter=str(r["adapter"]),
            source_roots=json.loads(str(r["source_roots_json"])),
            import_status=r["import_status"],
            env_id=r["env_id"],
            snapshot_artifact_hash=r["snapshot_artifact_hash"],
            graph_artifact_hash=r["graph_artifact_hash"],
            baseline_report_hash=r["baseline_report_hash"],
            error_code=r["error_code"],
            error_message=r["error_message"],
            created_at=str(r["created_at"]),
        )

    def _row_to_env(self, r: sqlite3.Row) -> EnvironmentSpec:
        return EnvironmentSpec(
            id=str(r["id"]),
            repository_id=str(r["repository_id"]),
            adapter_version=str(r["adapter_version"]),
            python_version=str(r["python_version"]),
            platform=str(r["platform"]),
            image_digest=r["image_digest"],
            lock_hash=str(r["lock_hash"]),
            test_argv=json.loads(str(r["test_argv_json"])),
            isolation_mode=IsolationMode(str(r["isolation_mode"])),
            assurance_label=str(r["assurance_label"]),
            limits=json.loads(str(r["limits_json"])),
            baseline_passed=bool(r["baseline_passed"]),
            baseline_test_ids=json.loads(str(r["baseline_test_ids_json"])),
            baseline_report_hash=str(r["baseline_report_hash"]),
            created_at=str(r["created_at"]),
        )

    def _row_to_run(self, r: sqlite3.Row) -> dict[str, object]:
        return {
            "id": str(r["id"]),
            "repository_id": str(r["repository_id"]),
            "config_hash": str(r["config_hash"]),
            "config": json.loads(str(r["config_json"])),
            "policy_id": str(r["policy_id"]),
            "policy_hash": str(r["policy_hash"]),
            "state": str(r["state"]),
            "counts": {
                "attempted": int(r["attempted_count"]),
                "certified": int(r["certified_count"]),
                "rejected": int(r["rejected_count"]),
                "quarantined": int(r["quarantined_count"]),
                "infra_error": int(r["infra_error_count"]),
            },
            "budget": json.loads(str(r["budget_json"])),
            "usage": json.loads(str(r["usage_json"])),
            "cancel_requested": bool(r["cancel_requested"]),
            "created_at": str(r["created_at"]),
            "updated_at": str(r["updated_at"]),
        }

    def _row_to_task_summary(self, r: sqlite3.Row) -> dict[str, object]:
        return {
            "task_id": str(r["id"]),
            "version": int(r["version"]),
            "run_id": r["run_id"],
            "family_id": str(r["family_id"]),
            "repository_id": str(r["repository_id"]),
            "env_id": r["env_id"],
            "category": str(r["category"]),
            "difficulty_estimate": str(r["difficulty_estimate"]),
            "objective": str(r["objective"]),
            "contract_hash": str(r["contract_hash"]),
            "state": str(r["state"]),
            "assurance_level": str(r["assurance_level"]),
            "policy_id": str(r["policy_id"]),
            "policy_hash": str(r["policy_hash"]),
            "certificate_hash": r["certificate_hash"],
            "repair_rounds": int(r["repair_rounds"]),
            "comparator_tokens": r["comparator_tokens"],
            "summary": json.loads(str(r["summary_json"])),
            "created_at": str(r["created_at"]),
            "updated_at": str(r["updated_at"]),
        }


def _parse_added_line_numbers(diff_text: str) -> dict[str, set[int] | None]:
    result: dict[str, set[int] | None] = {}
    current_path: str | None = None
    hunk_re = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
    for line in diff_text.splitlines():
        if line.startswith("+++ b/"):
            current_path = line[6:].strip()
            result.setdefault(current_path, set())
        elif line.startswith("@@ ") and current_path is not None:
            match = hunk_re.match(line)
            if match:
                start = int(match.group(1))
                count = int(match.group(2)) if match.group(2) is not None else 1
                line_set = result[current_path]
                if line_set is not None and count > 0:
                    line_set.update(range(start, start + count))
    return result
