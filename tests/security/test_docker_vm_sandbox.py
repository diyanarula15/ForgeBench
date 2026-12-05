"""Full real Docker-in-VM sandbox security verification (Phase 9B / P0.2)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from fixtures.materialize import materialize_fixture_repo
from forgebench.domain.errors import ErrorCode, ForgeBenchError
from forgebench.domain.models import IsolationMode
from runner.executor import RestrictedRunner
from runner.protocol import ExecutionRequest, ResourceLimits, check_docker_daemon

REPO_ROOT = Path(__file__).resolve().parents[2]


def _require_docker() -> None:
    if not check_docker_daemon():
        pytest.skip("Docker/Colima VM daemon is not running in this environment")
    probe = subprocess.run(
        ["docker", "image", "inspect", "forgebench-runner:py312"],
        capture_output=True,
        text=True,
        check=False,
    )
    if probe.returncode != 0:
        pytest.skip("Runner image forgebench-runner:py312 is not built")


def _active_runner_containers() -> list[str]:
    proc = subprocess.run(
        ["docker", "ps", "-aq", "--filter", "label=forgebench=runner"],
        capture_output=True,
        text=True,
        check=True,
    )
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def test_docker_vm_baseline_execution_passes_in_sandbox(tmp_path: Path) -> None:
    _require_docker()
    repo_dir, _ = materialize_fixture_repo(
        REPO_ROOT / "fixtures/repos/shop_api", tmp_path / "shop_baseline"
    )
    runner = RestrictedRunner()
    report = runner.execute(
        ExecutionRequest(
            snapshot_dir=repo_dir,
            test_argv=[sys.executable, "-m", "pytest", "tests"],
            isolation_mode=IsolationMode.DOCKER_VM_ISOLATED,
            limits=ResourceLimits(timeout_seconds=30, memory_mb=512, pid_limit=64),
        )
    )
    assert report.isolation_mode == IsolationMode.DOCKER_VM_ISOLATED
    assert report.assurance_label == "docker_vm_sandboxed"
    assert report.exit_code == 0
    assert report.passed_count >= 5
    assert report.failed_count == 0
    assert _active_runner_containers() == []


def test_docker_vm_blocks_network_and_runs_unprivileged_with_no_caps(tmp_path: Path) -> None:
    _require_docker()
    repo_dir, _ = materialize_fixture_repo(
        REPO_ROOT / "fixtures/repos/shop_api", tmp_path / "shop_net"
    )
    runner = RestrictedRunner()
    probe = (
        "import os, socket\n"
        "def test_network_and_privilege_isolation():\n"
        "    assert os.getuid() == 65534\n"
        "    assert os.geteuid() == 65534\n"
        "    status = open('/proc/self/status').read()\n"
        "    assert 'NoNewPrivs:\\t1' in status\n"
        "    assert 'CapEff:\\t0000000000000000' in status\n"
        "    for host, port in (('1.1.1.1', 80), ('8.8.8.8', 53)):\n"
        "        try:\n"
        "            socket.create_connection((host, port), timeout=1)\n"
        "            raise AssertionError('network must be unreachable')\n"
        "        except OSError:\n"
        "            pass\n"
    )
    report = runner.execute(
        ExecutionRequest(
            snapshot_dir=repo_dir,
            test_argv=[sys.executable, "-m", "pytest", "tests/test_net_priv.py"],
            extra_files={"tests/test_net_priv.py": probe},
            isolation_mode=IsolationMode.DOCKER_VM_ISOLATED,
            limits=ResourceLimits(timeout_seconds=30, memory_mb=256, pid_limit=64),
        )
    )
    assert report.exit_code == 0, report.stdout_excerpt + report.stderr_excerpt
    assert report.passed_count == 1
    assert _active_runner_containers() == []


def test_docker_vm_enforces_readonly_rootfs_and_host_isolation(tmp_path: Path) -> None:
    _require_docker()
    repo_dir, _ = materialize_fixture_repo(
        REPO_ROOT / "fixtures/repos/shop_api", tmp_path / "shop_fs"
    )
    runner = RestrictedRunner()
    probe = (
        "import os\n"
        "from pathlib import Path\n"
        "def test_filesystem_isolation():\n"
        "    for forbidden in ('/etc/pwned', '/pwned', '/work/src/shop/injected.py'):\n"
        "        try:\n"
        "            Path(forbidden).write_text('x')\n"
        "            raise AssertionError(f'must not write {forbidden}')\n"
        "        except OSError:\n"
        "            pass\n"
        "    assert not Path('/Users').exists()\n"
        "    # /tmp is writable tmpfs, but noexec prevents executing dropped binaries.\n"
        "    tmp_script = Path('/tmp/probe.sh')\n"
        "    tmp_script.write_text('#!/bin/sh\\necho hi\\n')\n"
        "    os.chmod(tmp_script, 0o755)\n"
        "    try:\n"
        "        os.execv(str(tmp_script), [str(tmp_script)])\n"
        "    except PermissionError:\n"
        "        pass\n"
    )
    report = runner.execute(
        ExecutionRequest(
            snapshot_dir=repo_dir,
            test_argv=[sys.executable, "-m", "pytest", "tests/test_fs_iso.py"],
            extra_files={"tests/test_fs_iso.py": probe},
            isolation_mode=IsolationMode.DOCKER_VM_ISOLATED,
            limits=ResourceLimits(timeout_seconds=30, memory_mb=256, pid_limit=64),
        )
    )
    assert report.exit_code == 0, report.stdout_excerpt + report.stderr_excerpt
    assert report.passed_count == 1


def test_docker_vm_strips_host_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _require_docker()
    monkeypatch.setenv("OPENAI_API_KEY", "sk-live-secret-never-leak-1234567890")
    monkeypatch.setenv("FORGEBENCH_MODEL_API_KEY", "fb-secret-key-987654321")
    monkeypatch.setenv("FORGEBENCH_OPERATOR_TOKEN", "op-secret-token-abcdef")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws-secret-value-xyz")

    repo_dir, _ = materialize_fixture_repo(
        REPO_ROOT / "fixtures/repos/shop_api", tmp_path / "shop_creds"
    )
    runner = RestrictedRunner()
    probe = (
        "import os\n"
        "def test_no_host_secrets_visible():\n"
        "    for key in ('OPENAI_API_KEY', 'FORGEBENCH_MODEL_API_KEY', 'FORGEBENCH_OPERATOR_TOKEN', 'AWS_SECRET_ACCESS_KEY'):\n"
        "        assert key not in os.environ\n"
        "    all_vals = ' '.join(os.environ.values())\n"
        "    assert 'never-leak' not in all_vals\n"
        "    assert 'op-secret' not in all_vals\n"
    )
    report = runner.execute(
        ExecutionRequest(
            snapshot_dir=repo_dir,
            test_argv=[sys.executable, "-m", "pytest", "tests/test_creds.py"],
            extra_files={"tests/test_creds.py": probe},
            isolation_mode=IsolationMode.DOCKER_VM_ISOLATED,
            limits=ResourceLimits(timeout_seconds=30, memory_mb=256, pid_limit=64),
        )
    )
    assert report.exit_code == 0, report.stdout_excerpt + report.stderr_excerpt
    assert report.passed_count == 1
    assert "never-leak" not in report.stdout_excerpt
    assert "op-secret" not in report.stderr_excerpt


def test_docker_vm_timeout_kills_and_cleans_up_container(tmp_path: Path) -> None:
    _require_docker()
    repo_dir, _ = materialize_fixture_repo(
        REPO_ROOT / "fixtures/repos/shop_api", tmp_path / "shop_timeout"
    )
    runner = RestrictedRunner()
    hang = "import time\ndef test_hang():\n    time.sleep(30)\n"
    report = runner.execute(
        ExecutionRequest(
            snapshot_dir=repo_dir,
            test_argv=[sys.executable, "-m", "pytest", "tests/test_hang.py"],
            extra_files={"tests/test_hang.py": hang},
            isolation_mode=IsolationMode.DOCKER_VM_ISOLATED,
            limits=ResourceLimits(timeout_seconds=3, memory_mb=256, pid_limit=64),
        )
    )
    assert report.timed_out is True
    assert report.infra_error is True
    assert report.error_code == ErrorCode.EXECUTION_TIMEOUT.value
    # Verify container was forcibly removed from Docker daemon (zero leaked processes).
    assert _active_runner_containers() == []


def test_docker_vm_enforces_pid_memory_and_log_limits(tmp_path: Path) -> None:
    _require_docker()
    repo_dir, _ = materialize_fixture_repo(
        REPO_ROOT / "fixtures/repos/shop_api", tmp_path / "shop_limits"
    )
    runner = RestrictedRunner()

    # 1. PID limit blocks fork bomb cleanly.
    fork_probe = (
        "import os\n"
        "def test_fork_limit_blocks():\n"
        "    pids = []\n"
        "    hit_limit = False\n"
        "    for _ in range(80):\n"
        "        try:\n"
        "            pid = os.fork()\n"
        "        except OSError:\n"
        "            hit_limit = True\n"
        "            break\n"
        "        if pid == 0:\n"
        "            import time; time.sleep(2); os._exit(0)\n"
        "        pids.append(pid)\n"
        "    for pid in pids:\n"
        "        os.waitpid(pid, 0)\n"
        "    assert hit_limit is True\n"
    )
    fork_rep = runner.execute(
        ExecutionRequest(
            snapshot_dir=repo_dir,
            test_argv=[sys.executable, "-m", "pytest", "tests/test_fork.py"],
            extra_files={"tests/test_fork.py": fork_probe},
            isolation_mode=IsolationMode.DOCKER_VM_ISOLATED,
            limits=ResourceLimits(timeout_seconds=20, memory_mb=256, pid_limit=24),
        )
    )
    assert fork_rep.exit_code == 0, fork_rep.stdout_excerpt + fork_rep.stderr_excerpt
    assert fork_rep.passed_count == 1

    # 2. Memory limit kills allocation bomb (OOM kill exit 137) without harming host.
    oom_probe = "def test_oom():\n    buf = bytearray(256 * 1024 * 1024)\n    assert len(buf) > 0\n"
    oom_rep = runner.execute(
        ExecutionRequest(
            snapshot_dir=repo_dir,
            test_argv=[sys.executable, "-m", "pytest", "tests/test_oom.py"],
            extra_files={"tests/test_oom.py": oom_probe},
            isolation_mode=IsolationMode.DOCKER_VM_ISOLATED,
            limits=ResourceLimits(timeout_seconds=20, memory_mb=96, pid_limit=32),
        )
    )
    assert oom_rep.exit_code != 0
    assert _active_runner_containers() == []

    # 3. Output log cap truncates massive stdout safely.
    log_probe = "def test_log_flood():\n    print('X' * 50000)\n    assert False\n"
    log_rep = runner.execute(
        ExecutionRequest(
            snapshot_dir=repo_dir,
            test_argv=[sys.executable, "-m", "pytest", "-s", "tests/test_log.py"],
            extra_files={"tests/test_log.py": log_probe},
            isolation_mode=IsolationMode.DOCKER_VM_ISOLATED,
            limits=ResourceLimits(
                timeout_seconds=20, memory_mb=256, pid_limit=32, max_log_bytes=4096
            ),
        )
    )
    assert len(log_rep.stdout_excerpt.encode("utf-8")) <= 4300
    assert _active_runner_containers() == []


def test_docker_vm_rejects_evaluator_test_tampering_before_run(tmp_path: Path) -> None:
    _require_docker()
    repo_dir, _ = materialize_fixture_repo(
        REPO_ROOT / "fixtures/repos/shop_api", tmp_path / "shop_tamper"
    )
    runner = RestrictedRunner()
    bad_patch = (
        "diff --git a/tests/test_pricing.py b/tests/test_pricing.py\n"
        "--- a/tests/test_pricing.py\n"
        "+++ b/tests/test_pricing.py\n"
        "@@ -1,1 +1,1 @@\n"
        "-assert True\n"
        "+assert 1 == 1\n"
    )
    with pytest.raises(ForgeBenchError) as exc_info:
        runner.execute(
            ExecutionRequest(
                snapshot_dir=repo_dir,
                test_argv=[sys.executable, "-m", "pytest", "tests"],
                patch_text=bad_patch,
                isolation_mode=IsolationMode.DOCKER_VM_ISOLATED,
            )
        )
    assert exc_info.value.code == ErrorCode.UNSAFE_PATCH
    assert _active_runner_containers() == []


def test_docker_vm_rejects_symlink_escape_and_isolates_holdout_files(tmp_path: Path) -> None:
    _require_docker()
    repo_dir, _ = materialize_fixture_repo(
        REPO_ROOT / "fixtures/repos/shop_api", tmp_path / "shop_iso"
    )
    runner = RestrictedRunner()

    # 1. Symlink/path traversal patch rejected before starting Docker container.
    traversal_patch = (
        "diff --git a/../escape.py b/../escape.py\n"
        "--- /dev/null\n"
        "+++ b/../escape.py\n"
        "@@ -0,0 +1,1 @@\n"
        "+print('escape')\n"
    )
    with pytest.raises(ForgeBenchError) as exc_info:
        runner.execute(
            ExecutionRequest(
                snapshot_dir=repo_dir,
                test_argv=[sys.executable, "-m", "pytest", "tests"],
                patch_text=traversal_patch,
                isolation_mode=IsolationMode.DOCKER_VM_ISOLATED,
            )
        )
    assert exc_info.value.code in {ErrorCode.UNSAFE_PATH, ErrorCode.UNSAFE_PATCH}

    # 2. Separate container visible run never exposes private holdout files on disk.
    visible_probe = (
        "from pathlib import Path\n"
        "def test_holdout_absent_from_visible_container():\n"
        "    all_files = [str(p) for p in Path('/work').rglob('*.py')]\n"
        "    assert all('holdout' not in p for p in all_files)\n"
    )
    rep = runner.execute(
        ExecutionRequest(
            snapshot_dir=repo_dir,
            test_argv=[sys.executable, "-m", "pytest", "tests/test_vis_only.py"],
            extra_files={"tests/test_vis_only.py": visible_probe},
            isolation_mode=IsolationMode.DOCKER_VM_ISOLATED,
            limits=ResourceLimits(timeout_seconds=30, memory_mb=256, pid_limit=64),
        )
    )
    assert rep.exit_code == 0, rep.stdout_excerpt + rep.stderr_excerpt
    assert rep.passed_count == 1
    assert _active_runner_containers() == []
