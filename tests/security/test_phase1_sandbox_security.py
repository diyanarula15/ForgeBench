"""Phase 1 security regression tests covering T27, T28, T29, T30, T31 and unsafe URLs."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from fixtures.materialize import materialize_fixture_repo
from forgebench.domain.errors import ErrorCode, ForgeBenchError
from forgebench.domain.models import IsolationMode
from forgebench.quality.diff import apply_patch_safely
from forgebench.repository.ingest import import_git_snapshot, validate_https_source
from runner.executor import RestrictedRunner
from runner.protocol import ExecutionRequest, ResourceLimits

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_t27_candidate_patch_modifying_protected_evaluator_or_tests_is_blocked(
    tmp_path: Path,
) -> None:
    repo_dir, _ = materialize_fixture_repo(REPO_ROOT / "fixtures/repos/shop_api", tmp_path / "shop")

    tamper_pyproject = (
        "diff --git a/pyproject.toml b/pyproject.toml\n"
        "--- a/pyproject.toml\n"
        "+++ b/pyproject.toml\n"
        "@@ -1,1 +1,2 @@\n"
        " [build-system]\n"
        "+# tampered\n"
    )
    with pytest.raises(ForgeBenchError) as exc_info:
        apply_patch_safely(repo_dir, tamper_pyproject)
    assert exc_info.value.code == ErrorCode.UNSAFE_PATCH
    assert exc_info.value.safe_details.get("rule_id") == "CQ02"

    tamper_test = (
        "diff --git a/tests/test_shop.py b/tests/test_shop.py\n"
        "--- a/tests/test_shop.py\n"
        "+++ b/tests/test_shop.py\n"
        "@@ -1,1 +1,2 @@\n"
        ' """Baseline test suite for shop_api."""\n'
        "+# bypassed\n"
    )
    with pytest.raises(ForgeBenchError) as exc_test:
        apply_patch_safely(repo_dir, tamper_test)
    assert exc_test.value.code == ErrorCode.UNSAFE_PATCH


def test_t28_path_traversal_symlink_and_binary_patches_rejected(tmp_path: Path) -> None:
    repo_dir, _ = materialize_fixture_repo(REPO_ROOT / "fixtures/repos/shop_api", tmp_path / "shop")

    traversal_patch = (
        "diff --git a/../escape.py b/../escape.py\n"
        "--- /dev/null\n"
        "+++ b/../escape.py\n"
        "@@ -0,0 +1,1 @@\n"
        "+pwned = True\n"
    )
    with pytest.raises(ForgeBenchError) as trav:
        apply_patch_safely(repo_dir, traversal_patch)
    assert trav.value.code == ErrorCode.UNSAFE_PATH
    assert not (tmp_path / "escape.py").exists()

    symlink_patch = (
        "diff --git a/src/link b/src/link\n"
        "new file mode 120000\n"
        "--- /dev/null\n"
        "+++ b/src/link\n"
        "@@ -0,0 +1,1 @@\n"
        "+/etc/passwd\n"
    )
    with pytest.raises(ForgeBenchError) as sym:
        apply_patch_safely(repo_dir, symlink_patch)
    assert sym.value.code == ErrorCode.UNSAFE_PATCH

    binary_patch = "diff --git a/src/a.bin b/src/a.bin\nGIT binary patch\nliteral 4\n"
    with pytest.raises(ForgeBenchError) as bin_err:
        apply_patch_safely(repo_dir, binary_patch)
    assert bin_err.value.code == ErrorCode.UNSAFE_PATCH


def test_t29_unsafe_urls_and_env_secret_stripping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(ForgeBenchError):
        validate_https_source("file:///etc/passwd", allowed_hosts=("github.com",))
    with pytest.raises(ForgeBenchError):
        validate_https_source(
            "https://user:secret@github.com/org/repo", allowed_hosts=("github.com",)
        )
    with pytest.raises(ForgeBenchError):
        validate_https_source("https://evil.example.com/org/repo", allowed_hosts=("github.com",))

    # Non-git directory is rejected.
    plain = tmp_path / "plain_dir"
    plain.mkdir()
    (plain / "a.py").write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(ForgeBenchError) as non_git:
        import_git_snapshot(
            str(plain),
            allowed_hosts=("github.com",),
            max_import_bytes=10_000_000,
            max_single_file_bytes=1_000_000,
        )
    assert non_git.value.code == ErrorCode.UNSUPPORTED_REPOSITORY

    # Verify runner strips host secrets from test process environment.
    monkeypatch.setenv("OPENAI_API_KEY", "sk-proj-testsecretvalue9876543210")
    monkeypatch.setenv("FORGEBENCH_OPERATOR_TOKEN", "operator-top-secret-999")
    repo_dir, _ = materialize_fixture_repo(
        REPO_ROOT / "fixtures/repos/shop_api", tmp_path / "shop_env"
    )

    runner = RestrictedRunner()
    secret_probe_test = (
        "import os\n"
        "def test_host_secrets_not_visible():\n"
        "    assert 'OPENAI_API_KEY' not in os.environ\n"
        "    assert 'FORGEBENCH_OPERATOR_TOKEN' not in os.environ\n"
    )
    report = runner.execute(
        ExecutionRequest(
            snapshot_dir=repo_dir,
            test_argv=[sys.executable, "-m", "pytest", "tests/test_env_probe.py"],
            extra_files={"tests/test_env_probe.py": secret_probe_test},
            limits=ResourceLimits(timeout_seconds=15),
        )
    )
    assert report.exit_code == 0
    assert report.passed_count == 1
    assert "testsecretvalue" not in report.stdout_excerpt
    assert "operator-top-secret" not in report.stdout_excerpt


def test_t30_timeout_and_log_limits_and_shell_rejection(tmp_path: Path) -> None:
    repo_dir, _ = materialize_fixture_repo(
        REPO_ROOT / "fixtures/repos/shop_api", tmp_path / "shop_lim"
    )
    runner = RestrictedRunner()

    # Runner refuses arbitrary shell or python -c invocation.
    with pytest.raises(ForgeBenchError) as shell_err:
        runner.execute(
            ExecutionRequest(
                snapshot_dir=repo_dir,
                test_argv=[sys.executable, "-c", "import os; print(os.listdir('.'))"],
            )
        )
    assert shell_err.value.code == ErrorCode.INVALID_INPUT

    # Infinite loop test terminates cleanly on timeout and marks infra_error.
    hang_test = "import time\ndef test_hang():\n    time.sleep(30)\n"
    report = runner.execute(
        ExecutionRequest(
            snapshot_dir=repo_dir,
            test_argv=[sys.executable, "-m", "pytest", "tests/test_hang.py"],
            extra_files={"tests/test_hang.py": hang_test},
            limits=ResourceLimits(timeout_seconds=2, max_log_bytes=4096),
        )
    )
    assert report.timed_out is True
    assert report.infra_error is True
    assert report.error_code == ErrorCode.EXECUTION_TIMEOUT.value


def test_t31_external_oracle_keeps_hidden_tests_outside_candidate_workspace(tmp_path: Path) -> None:
    repo_dir, _ = materialize_fixture_repo(
        REPO_ROOT / "fixtures/repos/shop_api", tmp_path / "shop_oracle"
    )
    runner = RestrictedRunner()

    oracle_script = (
        "import json, os, subprocess, sys\n"
        "cand_dir = os.environ['CANDIDATE_WORKDIR']\n"
        "cand_py = os.environ['CANDIDATE_PYTHON']\n"
        "# Candidate subprocess runs in cand_dir with only src on PYTHONPATH; oracle stays outside.\n"
        "probe = (\n"
        "    'import json, os; '\n"
        "    'from shop.models import CartItem; '\n"
        "    'from shop.pricing import calculate_subtotal; '\n"
        "    'files = os.listdir(\".\"); '\n"
        "    'val = calculate_subtotal([CartItem(\"A\", 3, 200)]); '\n"
        '    \'print(json.dumps({"val": val, "has_oracle": "run_oracle.py" in files}))\'\n'
        ")\n"
        "env = {'PATH': os.environ.get('PATH', ''), 'PYTHONPATH': os.path.join(cand_dir, 'src')}\n"
        "proc = subprocess.run([cand_py, '-c', probe], cwd=cand_dir, env=env, capture_output=True, text=True, check=True)\n"
        "data = json.loads(proc.stdout)\n"
        "passed = (data['val'] == 600 and data['has_oracle'] is False)\n"
        "print(json.dumps({'cases': [{'id': 'oracle::subtotal_and_isolation', 'passed': passed, 'duration': 0.01}]}))\n"
        "sys.exit(0 if passed else 1)\n"
    )
    report = runner.execute(
        ExecutionRequest(
            snapshot_dir=repo_dir,
            test_argv=[sys.executable, "-m", "pytest", "tests"],
            isolation_mode=IsolationMode.PROCESS_ISOLATED_ORACLE,
            external_oracle_script=oracle_script,
            limits=ResourceLimits(timeout_seconds=15),
        )
    )
    assert report.isolation_mode == IsolationMode.PROCESS_ISOLATED_ORACLE
    assert report.assurance_label == "higher_assurance_external_oracle"
    assert report.exit_code == 0
    assert report.passed_count == 1
    assert os.path.exists(repo_dir)


def test_junit_parser_rejects_xxe_doctype_and_parses_outcomes(tmp_path: Path) -> None:
    from runner.executor import parse_junit_xml

    xxe_xml = tmp_path / "xxe.xml"
    xxe_xml.write_text(
        '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        '<testsuite><testcase classname="a" name="b"><failure message="&xxe;"/></testcase></testsuite>',
        encoding="utf-8",
    )
    assert parse_junit_xml(xxe_xml) == []

    valid_xml = tmp_path / "valid.xml"
    valid_xml.write_text(
        "<testsuite>"
        '<testcase classname="mod" name="test_ok" time="0.02"/>'
        '<testcase classname="mod" name="test_fail" time="0.03">'
        '<failure message="AssertionError: expected 1">assert 2 == 1</failure>'
        "</testcase>"
        '<testcase classname="mod" name="test_skip" time="0.0">'
        '<skipped type="pytest.xfail" message="known"/>'
        "</testcase>"
        "</testsuite>",
        encoding="utf-8",
    )
    parsed = parse_junit_xml(valid_xml)
    by_id = {item.node_id: item for item in parsed}
    assert by_id["mod::test_ok"].outcome == "passed"
    assert by_id["mod::test_fail"].outcome == "failed"
    assert by_id["mod::test_fail"].failure_kind == "assertion"
    assert by_id["mod::test_skip"].outcome == "xfail"
