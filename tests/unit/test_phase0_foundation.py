"""Phase 0 acceptance tests: policy, config, canonical hashing, SQLite, CAS artifacts, prose, API/CLI."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from forgebench.api.app import create_app
from forgebench.cli import main as cli_main
from forgebench.config import AccessScope, load_settings
from forgebench.domain.canonical import canonical_json_bytes, sha256_json
from forgebench.domain.errors import ErrorCode, ForgeBenchError
from forgebench.domain.models import ArtifactVisibility, FindingSeverity
from forgebench.domain.policy import load_policy
from forgebench.domain.redaction import redact_text, scan_secrets
from forgebench.persistence.artifacts import ArtifactStore
from forgebench.persistence.db import Database
from forgebench.persistence.queue import EventLog, IdempotencyStore, JobQueue
from forgebench.quality.prose import scan_prose_for_file
from forgebench.service import ApplicationService

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_policy_matches_root_and_hashes_deterministically(tmp_path: Path) -> None:
    root_policy = load_policy(REPO_ROOT / "quality_policy.yaml")
    default_policy = load_policy(REPO_ROOT / "policies" / "default.yaml")
    assert root_policy.policy_hash() == default_policy.policy_hash()
    assert root_policy.policy_id == "forgebench-pilot-v1"

    bad_policy = tmp_path / "bad.yaml"
    bad_policy.write_text("schema_version: 99\npolicy_id: bad\n", encoding="utf-8")
    with pytest.raises(ForgeBenchError) as exc_info:
        load_policy(bad_policy)
    assert exc_info.value.code == ErrorCode.POLICY_INVALID


def test_canonical_json_determinism_and_nan_rejection() -> None:
    a = {"b": 2, "a": [1, {"z": True, "y": False}]}
    b = {"a": [1, {"y": False, "z": True}], "b": 2}
    assert canonical_json_bytes(a) == canonical_json_bytes(b)
    assert sha256_json(a) == sha256_json(b)
    with pytest.raises(ValueError):
        canonical_json_bytes({"bad": math.nan})


def test_missing_or_invalid_config_fails_clearly(tmp_path: Path) -> None:
    with pytest.raises(ForgeBenchError) as exc_info:
        load_settings(
            workspace_root=REPO_ROOT,
            data_dir=tmp_path / "data",
            policy_path=tmp_path / "does_not_exist.yaml",
        )
    assert exc_info.value.code == ErrorCode.CONFIG_INVALID

    with pytest.raises(ForgeBenchError) as mode_err:
        load_settings(
            workspace_root=REPO_ROOT,
            data_dir=tmp_path / "data",
            model_mode="invalid_mode",
        )
    assert mode_err.value.code == ErrorCode.CONFIG_INVALID


def test_artifact_store_atomic_integrity_and_visibility(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.sqlite3")
    store = ArtifactStore(tmp_path / "artifacts", db)

    pub = store.put_json(
        {"hello": "world"}, artifact_type="manifest", visibility=ArtifactVisibility.PUBLIC
    )
    priv = store.put_text(
        "secret holdout test",
        artifact_type="holdout",
        visibility=ArtifactVisibility.PRIVATE_HOLDOUT,
    )

    assert store.get_json(pub.sha256, scope=AccessScope.PUBLIC) == {"hello": "world"}
    assert store.get_text(priv.sha256, scope=AccessScope.OPERATOR) == "secret holdout test"

    with pytest.raises(ForgeBenchError) as forbidden:
        store.get_bytes(priv.sha256, scope=AccessScope.PUBLIC)
    assert forbidden.value.code == ErrorCode.FORBIDDEN_SCOPE
    assert forbidden.value.status_code == 403

    ok, reason = store.verify(pub.sha256)
    assert ok and reason == "ok"

    # Tamper with stored blob bytes and ensure verification and reads catch it.
    blob_path = tmp_path / "artifacts" / pub.storage_key
    blob_path.write_bytes(b"tampered")
    ok_after, reason_after = store.verify(pub.sha256)
    assert (
        not ok_after
        and reason_after in {"size_mismatch", "hash_mismatch"}
        or reason_after.startswith("hash_mismatch")
    )
    with pytest.raises(ForgeBenchError) as corrupt:
        store.get_bytes(pub.sha256, scope=AccessScope.PUBLIC)
    assert corrupt.value.code == ErrorCode.ARTIFACT_CORRUPTED


def test_queue_events_redaction_and_idempotency(tmp_path: Path) -> None:
    db = Database(tmp_path / "queue.sqlite3")
    # Re-applying migrations is idempotent.
    assert db.apply_migrations() == []

    # Seed minimal repo + run rows to satisfy foreign keys.
    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO repositories (id, name, canonical_source, source_kind, commit_sha, tree_hash,
                                      license, adapter, source_roots_json, import_status, created_at)
            VALUES ('r1', 'shop', '/tmp/shop', 'local_git', 'abc1234', 'tree1', 'MIT', 'python', '["src"]', 'READY', '2026-01-01T00:00:00Z');
            """
        )
        conn.execute(
            """
            INSERT INTO runs (id, repository_id, config_hash, config_json, policy_id, policy_hash,
                              state, budget_json, usage_json, created_at, updated_at)
            VALUES ('run1', 'r1', 'cfg', '{}', 'p1', 'ph', 'QUEUED', '{}', '{}', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            """
        )

    queue = JobQueue(db)
    j1 = queue.enqueue(step="import", payload={"x": 1}, run_id="run1", idempotency_key="k1")
    j1_dup = queue.enqueue(step="import", payload={"x": 1}, run_id="run1", idempotency_key="k1")
    assert j1 == j1_dup

    claimed = queue.claim_next(worker_id="w1", lease_seconds=60)
    assert claimed is not None and claimed["id"] == j1
    queue.complete(j1)
    assert queue.claim_next(worker_id="w1") is None

    events = EventLog(db)
    e1 = events.append(
        "run1",
        stage="init",
        status="ok",
        message="token leak check sk-proj-abcdefghijklmnopqrstuvwxyz123456",
        metadata={"api_key": "super-secret-value"},
    )
    e2 = events.append("run1", stage="next", status="ok", message="done")
    assert e1["seq"] == 1 and e2["seq"] == 2
    assert "sk-proj-" not in str(e1["message"])
    assert e1["metadata"] == {"api_key": "[REDACTED_SECRET]"}
    assert len(events.list_after("run1", after_seq=1)) == 1

    idem = IdempotencyStore(db)
    idem.save(
        scope="runs",
        key="req-1",
        payload={"count": 3},
        status_code=202,
        response={"run_id": "run1"},
    )
    hit = idem.lookup(scope="runs", key="req-1", payload={"count": 3})
    assert hit == (202, {"run_id": "run1"})
    with pytest.raises(ForgeBenchError) as conflict:
        idem.lookup(scope="runs", key="req-1", payload={"count": 9})
    assert conflict.value.code == ErrorCode.IDEMPOTENCY_CONFLICT
    assert conflict.value.status_code == 409


def test_prose_scanner_distinguishes_comments_vs_literals() -> None:
    source = (
        '"""Module doc \u2014 should trigger."""\n'
        'LABEL = "Runtime literal \u2014 must be preserved"\n'
        "# Comment \u2014 should trigger\n"
        "def f() -> str:\n"
        '    return "Hello \u2014 world"\n'
    )
    first_party = scan_prose_for_file(
        "forgebench/sample.py", source, added_lines={1, 2, 3, 4, 5}, profile="first_party"
    )
    assert len(first_party) == 2
    assert all(f.rule_id == "CQ20" and f.severity == FindingSeverity.BLOCK for f in first_party)
    assert {f.line_start for f in first_party} == {1, 3}

    candidate = scan_prose_for_file("src/app.py", source, added_lines={3}, profile="candidate")
    assert len(candidate) == 1
    assert candidate[0].severity == FindingSeverity.WARN

    # Excluded fixtures path produces zero findings.
    assert (
        scan_prose_for_file(
            "fixtures/repos/textkit/src/formatter.py",
            source,
            added_lines=None,
            profile="first_party",
        )
        == []
    )

    # Markdown fenced and inline code are excluded; normal prose is checked.
    md = "```python\n# code \u2014 ok\n```\nInline `\u2014` ok\n> Quoted \u2014 ok\nNew prose \u2014 flagged\n"
    md_findings = scan_prose_for_file("docs/guide.md", md, added_lines=None, profile="first_party")
    assert len(md_findings) == 1
    assert md_findings[0].line_start == 6


def test_secret_scanner_and_redaction() -> None:
    text = "api_key='my_super_secret_token_999' and AKIAIOSFODNN7EXAMPLE"
    matches = scan_secrets(text)
    assert len(matches) >= 2
    redacted = redact_text(text)
    assert "my_super_secret_token_999" not in redacted
    assert "AKIAIOSFODNN7EXAMPLE" not in redacted


def test_api_health_policies_and_scoped_artifacts(tmp_path: Path) -> None:
    settings = load_settings(
        workspace_root=REPO_ROOT,
        data_dir=tmp_path / "data",
        operator_token="test-op-token-12345",
    )
    svc = ApplicationService(settings=settings)
    pub = svc.artifacts.put_json(
        {"k": "v"}, artifact_type="public_test", visibility=ArtifactVisibility.PUBLIC
    )
    priv = svc.artifacts.put_text(
        "private", artifact_type="holdout", visibility=ArtifactVisibility.PRIVATE_HOLDOUT
    )

    client = TestClient(create_app(service=svc))
    health = client.get("/v1/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    policies = client.get("/v1/policies")
    assert policies.status_code == 200
    assert policies.json()["items"][0]["policy_id"] == "forgebench-pilot-v1"

    assert client.get(f"/v1/artifacts/{pub.sha256}").status_code == 200
    assert client.get(f"/v1/artifacts/{priv.sha256}").status_code == 403
    op_resp = client.get(
        f"/v1/artifacts/{priv.sha256}",
        headers={"X-ForgeBench-Operator-Token": "test-op-token-12345"},
    )
    assert op_resp.status_code == 200
    assert op_resp.text == "private"


def test_cli_health_policy_and_first_party_check(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rc = cli_main(["--data-dir", str(tmp_path / "cli_data"), "health"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "ok"

    rc_p = cli_main(["--data-dir", str(tmp_path / "cli_data"), "policy", "inspect"])
    assert rc_p == 0
    pol = json.loads(capsys.readouterr().out)
    assert pol["policy_id"] == "forgebench-pilot-v1"
