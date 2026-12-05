"""Shared application control plane used by both CLI and FastAPI routes."""

from __future__ import annotations

import json
import platform
import re
import sqlite3
import subprocess
import uuid
from pathlib import Path
from typing import Literal

from forgebench import __version__
from forgebench.config import AccessScope, Settings, load_settings
from forgebench.domain.canonical import canonical_json_str
from forgebench.domain.errors import ErrorCode, ForgeBenchError
from forgebench.domain.models import (
    ArtifactVisibility,
    EnvironmentSpec,
    FindingSeverity,
    HealthReport,
    IsolationMode,
    QualityFinding,
    RepositoryRecord,
    utc_now_iso,
)
from forgebench.domain.policy import QualityPolicy, load_policy
from forgebench.evaluation.runner_client import RunnerClient
from forgebench.persistence.artifacts import ArtifactStore
from forgebench.persistence.db import Database
from forgebench.persistence.queue import EventLog, IdempotencyStore, JobQueue
from forgebench.quality.prose import scan_prose_for_file
from forgebench.repository.graph import RepositoryGraph, analyze_repository
from forgebench.repository.ingest import import_git_snapshot
from forgebench.repository.python_adapter import PythonRepositoryAdapter
from runner.protocol import ResourceLimits, check_docker_daemon


class ApplicationService:
    """Single orchestration surface shared by CLI and HTTP API."""

    def __init__(self, settings: Settings | None = None) -> None:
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
        self.python_adapter = PythonRepositoryAdapter()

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

    # -------------------- Phase 1: Repository Ingestion & Baseline --------------------

    def import_repository(
        self,
        source: str,
        *,
        commit: str | None = None,
        allow_local_paths: bool = True,
        isolation_mode: IsolationMode | None = None,
    ) -> dict[str, object]:
        """Import a pinned Git snapshot, discover Python tests, and verify baseline execution."""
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
                    ErrorCode.NOT_FOUND,
                    f"Repository not found: {repo_id}",
                    status_code=404,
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
                ErrorCode.NOT_FOUND,
                f"Repository graph is unavailable for repository {repo_id}",
                status_code=404,
            )
        raw = self.artifacts.get_json(graph_hash, scope=AccessScope.PUBLIC)
        return RepositoryGraph.model_validate(raw)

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

    def check_first_party_quality(
        self,
        *,
        base_ref: str | None = None,
        repo_root: Path | None = None,
    ) -> dict[str, object]:
        """Run first-party prose/em-dash/banner scan on newly added lines relative to base_ref."""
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
                if not candidate_path.is_file():
                    continue
                if candidate_path.suffix.lower() not in {".py", ".md"}:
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
