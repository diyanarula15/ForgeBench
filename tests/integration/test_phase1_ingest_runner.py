"""Phase 1 integration tests: deterministic repo import, baseline execution, and API idempotency."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fixtures.materialize import materialize_fixture_repo
from forgebench.api.app import create_app
from forgebench.cli import main as cli_main
from forgebench.config import load_settings
from forgebench.service import ApplicationService
from runner.executor import RestrictedRunner
from runner.protocol import ExecutionRequest, ResourceLimits

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_t01_pinned_repo_import_reproduces_identically(tmp_path: Path) -> None:
    repo_dir, pinned_sha = materialize_fixture_repo(
        REPO_ROOT / "fixtures/repos/shop_api", tmp_path / "shop_git"
    )
    settings = load_settings(workspace_root=REPO_ROOT, data_dir=tmp_path / "data")
    svc = ApplicationService(settings=settings)

    first = svc.import_repository(str(repo_dir))
    second = svc.import_repository(str(repo_dir))

    r1 = first["repository"]
    r2 = second["repository"]
    e1 = first["environment"]
    e2 = second["environment"]
    assert isinstance(r1, dict) and isinstance(r2, dict)
    assert isinstance(e1, dict) and isinstance(e2, dict)

    assert r1["import_status"] == "READY"
    assert r1["commit_sha"] == pinned_sha
    assert r1["commit_sha"] == r2["commit_sha"]
    assert r1["tree_hash"] == r2["tree_hash"]
    assert r1["snapshot_artifact_hash"] == r2["snapshot_artifact_hash"]
    assert e1["lock_hash"] == e2["lock_hash"]
    assert e1["baseline_passed"] is True
    assert e1["baseline_test_ids"] == e2["baseline_test_ids"]
    assert len(e1["baseline_test_ids"]) == 5


def test_t02_failing_baseline_is_blocked_explicitly(tmp_path: Path) -> None:
    broken_dir, _ = materialize_fixture_repo(
        REPO_ROOT / "fixtures/repos/broken_baseline", tmp_path / "broken_git"
    )
    settings = load_settings(workspace_root=REPO_ROOT, data_dir=tmp_path / "data")
    svc = ApplicationService(settings=settings)

    res = svc.import_repository(str(broken_dir))
    repo = res["repository"]
    env = res["environment"]
    assert isinstance(repo, dict) and isinstance(env, dict)
    assert repo["import_status"] == "BASELINE_FAILED"
    assert repo["error_code"] == "BASELINE_FAILED"
    assert env["baseline_passed"] is False


def test_unsupported_language_repo_preserved_with_clear_reason(tmp_path: Path) -> None:
    rust_dir, _ = materialize_fixture_repo(
        REPO_ROOT / "fixtures/repos/unsupported_lang", tmp_path / "rust_git"
    )
    settings = load_settings(workspace_root=REPO_ROOT, data_dir=tmp_path / "data")
    svc = ApplicationService(settings=settings)

    res = svc.import_repository(str(rust_dir))
    repo = res["repository"]
    assert isinstance(repo, dict)
    assert repo["import_status"] == "UNSUPPORTED"
    assert repo["error_code"] == "UNSUPPORTED_REPOSITORY"
    assert res["environment"] is None


def test_api_import_requires_operator_for_local_path_and_enforces_idempotency(
    tmp_path: Path,
) -> None:
    repo_dir, _ = materialize_fixture_repo(
        REPO_ROOT / "fixtures/repos/taskflow", tmp_path / "tf_git"
    )
    settings = load_settings(
        workspace_root=REPO_ROOT,
        data_dir=tmp_path / "data",
        operator_token="op-secret-xyz",
    )
    svc = ApplicationService(settings=settings)
    client = TestClient(create_app(service=svc))

    # Public client cannot import arbitrary local paths.
    denied = client.post("/v1/repositories", json={"source": str(repo_dir)})
    assert denied.status_code == 403
    assert denied.json()["code"] == "FORBIDDEN_SCOPE"

    headers = {"X-ForgeBench-Operator-Token": "op-secret-xyz", "Idempotency-Key": "import-tf-1"}
    created = client.post("/v1/repositories", json={"source": str(repo_dir)}, headers=headers)
    assert created.status_code == 202
    repo_id = created.json()["repository"]["id"]

    # Same idempotency key + same body returns cached response.
    replay = client.post("/v1/repositories", json={"source": str(repo_dir)}, headers=headers)
    assert replay.status_code == 202
    assert replay.json()["repository"]["id"] == repo_id

    # Same idempotency key + different body returns 409 conflict.
    conflict = client.post(
        "/v1/repositories",
        json={"source": str(repo_dir), "commit": "nonexistent"},
        headers=headers,
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"

    fetched = client.get(f"/v1/repositories/{repo_id}")
    assert fetched.status_code == 200
    assert fetched.json()["repository"]["import_status"] == "READY"


def test_cli_repo_add_and_branch_coverage(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo_dir, _ = materialize_fixture_repo(
        REPO_ROOT / "fixtures/repos/textkit", tmp_path / "tk_git"
    )
    rc = cli_main(["--data-dir", str(tmp_path / "cli_data"), "repo", "add", str(repo_dir)])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["repository"]["import_status"] == "READY"

    runner = RestrictedRunner()
    report = runner.execute(
        ExecutionRequest(
            snapshot_dir=repo_dir,
            test_argv=[sys.executable, "-m", "pytest", "tests"],
            collect_branch_coverage=True,
            changed_paths=["src/textkit/parser.py"],
            limits=ResourceLimits(timeout_seconds=30),
        )
    )
    assert report.exit_code == 0
    assert report.passed_count == 4
    assert report.branch_coverage_percent is not None and report.branch_coverage_percent > 50.0
    assert report.changed_branch_coverage_percent is not None
