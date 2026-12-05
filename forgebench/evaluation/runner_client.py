"""Typed client bridging ApplicationService/Evaluator and the RestrictedRunner boundary."""

from __future__ import annotations

import io
import tarfile
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from forgebench.config import AccessScope
from forgebench.domain.canonical import canonical_json_str
from forgebench.domain.errors import ErrorCode, ForgeBenchError
from forgebench.domain.models import ArtifactVisibility, ExecutionReport, IsolationMode, utc_now_iso
from forgebench.persistence.artifacts import ArtifactStore
from forgebench.persistence.db import Database
from runner.executor import RestrictedRunner
from runner.protocol import ExecutionRequest, ResourceLimits


class RunnerClient:
    """Persists execution reports and manages ephemeral snapshot extraction."""

    def __init__(
        self,
        db: Database,
        artifacts: ArtifactStore,
        *,
        default_mode: IsolationMode = IsolationMode.TRUSTED_LOCAL_SUBPROCESS,
        docker_image: str = "python:3.12-slim",
    ) -> None:
        self.db = db
        self.artifacts = artifacts
        self.runner = RestrictedRunner()
        self.default_mode = default_mode
        self.docker_image = docker_image

    @contextmanager
    def checkout_snapshot(self, snapshot_artifact_hash: str) -> Iterator[Path]:
        """Extract an immutable tarball snapshot artifact into an isolated temporary directory."""
        raw_tar = self.artifacts.get_bytes(snapshot_artifact_hash, scope=AccessScope.OPERATOR)
        tmp_dir = Path(tempfile.mkdtemp(prefix="forgebench_snap_"))
        try:
            with tarfile.open(fileobj=io.BytesIO(raw_tar), mode="r:gz") as archive:
                for member in archive.getmembers():
                    if member.name.startswith("/") or ".." in Path(member.name).parts:
                        raise ForgeBenchError(
                            ErrorCode.UNSAFE_PATH,
                            f"Unsafe archive entry in snapshot: {member.name}",
                            status_code=500,
                        )
                    if member.issym() or member.islnk() or not (member.isfile() or member.isdir()):
                        raise ForgeBenchError(
                            ErrorCode.UNSAFE_PATH,
                            f"Special or symlink entry rejected in snapshot archive: {member.name}",
                            status_code=500,
                        )
                archive.extractall(path=tmp_dir, filter="data")
            yield tmp_dir
        finally:
            import shutil

            shutil.rmtree(tmp_dir, ignore_errors=True)

    def run_and_record(
        self,
        request: ExecutionRequest,
        *,
        role: str,
        task_id: str | None = None,
        task_version: int | None = None,
        visibility: ArtifactVisibility = ArtifactVisibility.OPERATOR,
    ) -> tuple[ExecutionReport, str]:
        """Execute a bounded test request and persist its immutable report artifact."""
        report = self.runner.execute(request)
        meta = self.artifacts.put_json(
            report.model_dump(mode="json"),
            artifact_type=f"execution_report:{role}",
            visibility=visibility,
        )
        outcome = (
            "INFRA_ERROR"
            if report.infra_error
            else (
                "PASS"
                if (report.exit_code == 0 and report.failed_count == 0 and report.error_count == 0)
                else "FAIL"
            )
        )
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO executions (
                    id, task_id, task_version, role, patch_hash, suite_hash, env_id,
                    isolation_mode, seed, limits_json, outcome, report_hash, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    report.execution_id,
                    task_id,
                    task_version,
                    role,
                    request.patch_hash,
                    request.suite_hash,
                    request.env_id,
                    report.isolation_mode.value,
                    request.seed,
                    canonical_json_str(request.limits.model_dump(mode="json")),
                    outcome,
                    meta.sha256,
                    utc_now_iso(),
                ),
            )
        return report, meta.sha256

    def default_limits(
        self, *, timeout_seconds: int = 120, memory_mb: int = 2048
    ) -> ResourceLimits:
        return ResourceLimits(timeout_seconds=timeout_seconds, memory_mb=memory_mb)
