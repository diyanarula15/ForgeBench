"""Docker-in-VM sandbox verification test (runs when Colima/Docker daemon is active)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from fixtures.materialize import materialize_fixture_repo
from forgebench.domain.models import IsolationMode
from runner.executor import RestrictedRunner
from runner.protocol import ExecutionRequest, ResourceLimits, check_docker_daemon

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_docker_vm_isolated_blocks_network_and_runs_unprivileged(tmp_path: Path) -> None:
    if not check_docker_daemon():
        pytest.skip("Docker/Colima VM daemon is not running in this environment")

    repo_dir, _ = materialize_fixture_repo(
        REPO_ROOT / "fixtures/repos/shop_api", tmp_path / "shop_docker"
    )
    runner = RestrictedRunner()
    net_probe = (
        "import os, socket\n"
        "def test_network_blocked_and_unprivileged():\n"
        "    assert os.geteuid() != 0\n"
        "    try:\n"
        "        socket.create_connection(('1.1.1.1', 80), timeout=1)\n"
        "        assert False, 'network should be disabled'\n"
        "    except OSError:\n"
        "        assert True\n"
    )
    report = runner.execute(
        ExecutionRequest(
            snapshot_dir=repo_dir,
            test_argv=[sys.executable, "-m", "pytest", "tests/test_net_probe.py"],
            extra_files={"tests/test_net_probe.py": net_probe},
            isolation_mode=IsolationMode.DOCKER_VM_ISOLATED,
            limits=ResourceLimits(timeout_seconds=30, memory_mb=512, pid_limit=64),
        )
    )
    assert report.isolation_mode == IsolationMode.DOCKER_VM_ISOLATED
    assert report.assurance_label == "docker_vm_sandboxed"
    if report.infra_error and "pytest" in report.stderr_excerpt.lower():
        pytest.skip(
            "Base python:3.12-slim image lacks preinstalled pytest; build runner Dockerfile image first."
        )
    assert report.exit_code == 0
    assert report.passed_count == 1
