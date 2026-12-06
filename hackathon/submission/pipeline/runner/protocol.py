"""Frozen runner contract, resource limits, and sandbox availability checks."""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

from forgebench.domain.models import ExecutionReport, IsolationMode


class ResourceLimits(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timeout_seconds: int = Field(default=120, ge=1, le=1800)
    memory_mb: int = Field(default=2048, ge=64, le=16384)
    cpu_count: int = Field(default=2, ge=1, le=16)
    pid_limit: int = Field(default=128, ge=16, le=2048)
    max_log_bytes: int = Field(default=2 * 1024 * 1024, ge=4096)


class ExecutionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snapshot_dir: Path
    test_argv: list[str]
    patch_text: str | None = None
    extra_files: dict[str, str] = Field(default_factory=dict)
    allowed_patch_paths: list[str] | None = None
    collect_branch_coverage: bool = False
    changed_paths: list[str] = Field(default_factory=list)
    limits: ResourceLimits = Field(default_factory=ResourceLimits)
    seed: int = 42
    isolation_mode: IsolationMode = IsolationMode.TRUSTED_LOCAL_SUBPROCESS
    docker_image: str = "forgebench-runner:py312"
    env_id: str | None = None
    patch_hash: str | None = None
    suite_hash: str | None = None
    external_oracle_script: str | None = None


class RunnerProtocol(Protocol):
    """Restricted test execution boundary; never accepts arbitrary shell strings."""

    def health_check(self) -> tuple[bool, str]: ...

    def execute(self, request: ExecutionRequest) -> ExecutionReport: ...


def check_docker_daemon() -> bool:
    """Return True if Docker CLI is present and the daemon responds to docker info."""
    if shutil.which("docker") is None:
        return False
    for attempt in range(2):
        try:
            proc = subprocess.run(
                ["docker", "info", "--format", "{{.ServerVersion}}"],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if proc.returncode == 0 and bool(proc.stdout.strip()):
                return True
        except (OSError, subprocess.SubprocessError):
            pass
        if attempt == 0:
            time.sleep(1.0)
    return False
