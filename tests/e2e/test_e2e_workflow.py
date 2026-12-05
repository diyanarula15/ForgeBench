"""End-to-end CLI and Experiment Lab workflow tests (T43, T44, E2, E4, E5)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from fixtures.materialize import materialize_fixture_repo
from fixtures.quality_pack import build_quality_fixture_pack
from forgebench.cli import main as cli_main
from forgebench.domain.policy import load_policy
from forgebench.evaluation.bundle import verify_bundle_zip

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_t43_complete_cli_end_to_end_demo_flow(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Exercise the entire PRODUCT_REQUIREMENTS.md demo script via CLI commands only."""
    shop_dir, _ = materialize_fixture_repo(
        REPO_ROOT / "fixtures/repos/shop_api", tmp_path / "shop_cli"
    )
    data_dir = tmp_path / "cli_data"

    # 1. Import repository
    assert cli_main(["--data-dir", str(data_dir), "repo", "add", str(shop_dir)]) == 0
    imp = json.loads(capsys.readouterr().out)
    repo_id = imp["repository"]["id"]

    # 2. Inspect AST graph
    assert cli_main(["--data-dir", str(data_dir), "repo", "graph", repo_id]) == 0
    graph = json.loads(capsys.readouterr().out)
    assert graph["graph_hash"]

    # 3. Generate checkout-promotions task (with Arena killing expired-code mutant)
    assert (
        cli_main(
            [
                "--data-dir",
                str(data_dir),
                "generate",
                "--repo",
                repo_id,
                "--count",
                "1",
                "--category",
                "feature",
                "--seed",
                "42",
                "--replay-runs",
                "1",
            ]
        )
        == 0
    )
    gen = json.loads(capsys.readouterr().out)
    task = gen["tasks"][0]
    task_id = task["task_id"]
    assert task["state"] == "CERTIFIED"
    assert task["arena_rounds"] == 1

    # 4. Inspect public vs operator views
    assert (
        cli_main(
            [
                "--data-dir",
                str(data_dir),
                "task",
                "inspect",
                task_id,
                "--version",
                "1",
                "--view",
                "public",
            ]
        )
        == 0
    )
    pub_view = json.loads(capsys.readouterr().out)
    assert "holdout_tests" not in pub_view
    assert "reference_a_patch" not in pub_view

    # 5. Evaluate clean minimal vs bloated patch
    policy = load_policy(REPO_ROOT / "policies/default.yaml")
    fixtures = {
        f.fixture_id: f
        for f in build_quality_fixture_pack(
            REPO_ROOT / "fixtures", policy_hash=policy.policy_hash()
        )
    }
    clean_patch_file = tmp_path / "clean.diff"
    bloated_patch_file = tmp_path / "bloated.diff"
    clean_patch_file.write_text(fixtures["QF01"].patch_text, encoding="utf-8")
    bloated_patch_file.write_text(fixtures["QF02"].patch_text, encoding="utf-8")

    assert (
        cli_main(
            [
                "--data-dir",
                str(data_dir),
                "evaluate",
                task_id,
                "--version",
                "1",
                "--patch",
                str(clean_patch_file),
                "--label",
                "clean",
            ]
        )
        == 0
    )
    clean_ev = json.loads(capsys.readouterr().out)
    assert clean_ev["evaluation"]["functional_status"] == "PASS"
    assert clean_ev["evaluation"]["quality_status"] == "PASS"

    assert (
        cli_main(
            [
                "--data-dir",
                str(data_dir),
                "evaluate",
                task_id,
                "--version",
                "1",
                "--patch",
                str(bloated_patch_file),
                "--label",
                "bloated",
                "--reduce",
            ]
        )
        == 0
    )
    bloated_ev = json.loads(capsys.readouterr().out)
    assert bloated_ev["evaluation"]["functional_status"] == "PASS"
    assert bloated_ev["evaluation"]["quality_status"] == "REVIEW_REQUIRED"
    assert bloated_ev["evaluation"]["composite_score"] < clean_ev["evaluation"]["composite_score"]

    # 6. Export public zip and verify manifest & zero leaks
    pub_zip = tmp_path / "public.zip"
    assert (
        cli_main(
            [
                "--data-dir",
                str(data_dir),
                "export",
                task_id,
                "--version",
                "1",
                "--view",
                "public",
                "--out",
                str(pub_zip),
            ]
        )
        == 0
    )
    capsys.readouterr()
    ok, errs = verify_bundle_zip(pub_zip.read_bytes())
    assert ok and not errs
    with zipfile.ZipFile(pub_zip) as zf:
        assert not any("holdout" in name for name in zf.namelist())

    # 7. Replay 5 times offline with zero model credentials
    assert (
        cli_main(["--data-dir", str(data_dir), "replay", task_id, "--version", "1", "--runs", "5"])
        == 0
    )
    rep = json.loads(capsys.readouterr().out)["replay"]
    assert rep["manifest_verified"] is True
    assert rep["normalized_match"] is True
    assert len(rep["runs"]) == 5
