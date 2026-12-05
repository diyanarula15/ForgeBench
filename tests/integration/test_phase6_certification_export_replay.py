"""Phase 6 acceptance tests: API/CLI E2E, public/operator zip leak check (T32/T37), tamper (T33), 5x replay (T34/T43/T44)."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from fixtures.materialize import materialize_fixture_repo
from forgebench.api.app import create_app
from forgebench.config import load_settings
from forgebench.evaluation.bundle import verify_bundle_zip
from forgebench.service import ApplicationService

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_t32_t33_t34_t36_t37_t43_t44_full_api_lifecycle_export_tamper_and_five_replays(
    tmp_path: Path,
) -> None:
    shop_dir, _ = materialize_fixture_repo(
        REPO_ROOT / "fixtures/repos/shop_api", tmp_path / "shop_e2e"
    )
    settings = load_settings(
        workspace_root=REPO_ROOT,
        data_dir=tmp_path / "data",
        operator_token="op-token-secure-42",
    )
    svc = ApplicationService(settings=settings)
    client = TestClient(create_app(service=svc))
    op_headers = {"X-ForgeBench-Operator-Token": "op-token-secure-42"}

    # 1. Import repository via API.
    imp_resp = client.post("/v1/repositories", json={"source": str(shop_dir)}, headers=op_headers)
    assert imp_resp.status_code == 202
    repo_id = imp_resp.json()["repository"]["id"]

    # 2. Run factory via API (with idempotency key).
    run_resp = client.post(
        "/v1/runs",
        json={
            "repository_id": repo_id,
            "count": 1,
            "categories": ["feature"],
            "seed": 42,
            "replay_runs": 1,
        },
        headers={**op_headers, "Idempotency-Key": "run-e2e-1"},
    )
    assert run_resp.status_code == 202
    run_id = run_resp.json()["run_id"]
    task_id = run_resp.json()["tasks"][0]["task_id"]
    assert run_resp.json()["tasks"][0]["state"] == "CERTIFIED"

    # T36: Live events polling + SSE sequence resume after=seq.
    ev_all = client.get(f"/v1/runs/{run_id}/events?after=0&format=json")
    assert ev_all.status_code == 200
    items = ev_all.json()["items"]
    assert len(items) >= 3
    mid_seq = items[1]["seq"]
    ev_resume = client.get(f"/v1/runs/{run_id}/events?after={mid_seq}&format=json")
    assert all(e["seq"] > mid_seq for e in ev_resume.json()["items"])
    sse_resp = client.get(f"/v1/runs/{run_id}/events?after=0&format=sse")
    assert sse_resp.status_code == 200
    assert "text/event-stream" in sse_resp.headers["content-type"]
    assert "data:" in sse_resp.text

    # T37: Public caller denied operator export and private artifacts (403, no data leak).
    denied_export = client.get(f"/v1/tasks/{task_id}/versions/1/export?view=operator")
    assert denied_export.status_code == 403
    assert "holdout" not in denied_export.text.lower()

    # T32: Public export succeeds without auth, passes manifest verification, and leaks zero holdout/reference files!
    pub_zip_resp = client.get(f"/v1/tasks/{task_id}/versions/1/export?view=public")
    assert pub_zip_resp.status_code == 200
    ok_pub, pub_errs = verify_bundle_zip(pub_zip_resp.content)
    assert ok_pub and not pub_errs
    with zipfile.ZipFile(io.BytesIO(pub_zip_resp.content)) as zf:
        names = set(zf.namelist())
        assert "contract.json" in names
        assert "PROBLEM_STATEMENT.md" in names
        assert "tests/visible_tests.py" in names
        assert "manifest.json" in names
        assert not any("holdout" in n or "reference_a" in n or "reference_b" in n for n in names)

    # Operator export includes references, holdout, certificate, and passes manifest verification.
    op_zip_resp = client.get(
        f"/v1/tasks/{task_id}/versions/1/export?view=operator", headers=op_headers
    )
    assert op_zip_resp.status_code == 200
    ok_op, op_errs = verify_bundle_zip(op_zip_resp.content)
    assert ok_op and not op_errs
    with zipfile.ZipFile(io.BytesIO(op_zip_resp.content)) as zf:
        op_names = set(zf.namelist())
        assert "operator/holdout_tests.py" in op_names
        assert "operator/reference_a.diff" in op_names
        assert "operator/certificate.json" in op_names

    # T33 (zip): Tampering with a file inside exported zip fails verification!
    tampered_buf = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(pub_zip_resp.content), "r") as zin,
        zipfile.ZipFile(tampered_buf, "w") as zout,
    ):
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "PROBLEM_STATEMENT.md":
                data = data + b"\nTAMPERED\n"
            zout.writestr(item, data)
    ok_tamp, tamp_errs = verify_bundle_zip(tampered_buf.getvalue())
    assert not ok_tamp and any("Hash mismatch" in e for e in tamp_errs)

    # T34 & T44: Five clean offline replays with ZERO model credentials match canonical outcome hash!
    replay_resp = client.post(f"/v1/tasks/{task_id}/versions/1/replays", json={"runs": 5})
    assert replay_resp.status_code == 202
    replay_data = replay_resp.json()["replay"]
    assert replay_data["manifest_verified"] is True
    assert replay_data["normalized_match"] is True
    assert len(replay_data["runs"]) == 5
    assert len({r["canonical_outcome_hash"] for r in replay_data["runs"]}) == 1

    # T33 (artifact store): Tamper with frozen visible_tests blob on disk -> replay blocks BEFORE executing!
    task_op = client.get(f"/v1/tasks/{task_id}/versions/1", headers=op_headers).json()
    vis_sha = task_op["artifact_hashes"]["visible_tests"]
    meta = svc.artifacts.get_metadata(
        vis_sha, scope=svc.settings.resolve_scope("op-token-secure-42")
    )
    blob_path = svc.settings.artifact_dir / meta.storage_key
    blob_path.write_bytes(b"corrupted post publication")

    tampered_replay = client.post(f"/v1/tasks/{task_id}/versions/1/replays", json={"runs": 2})
    assert tampered_replay.status_code == 202
    tr = tampered_replay.json()["replay"]
    assert tr["manifest_verified"] is False
    assert tr["runs"] == []
    assert any("visible_tests" in err for err in tr["manifest_errors"])
