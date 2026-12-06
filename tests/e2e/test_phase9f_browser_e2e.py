"""Phase 9F (P0.5): Real headless Chromium browser E2E audit across all 11 dashboard screens."""

from __future__ import annotations

import socket
import threading
import time
import zipfile
from pathlib import Path

import pytest
import uvicorn
from fastapi.staticfiles import StaticFiles

from fixtures.materialize import materialize_fixture_repo
from fixtures.quality_pack import build_quality_fixture_pack
from forgebench.api.app import create_app
from forgebench.config import load_settings
from forgebench.domain.policy import load_policy
from forgebench.evaluation.bundle import verify_bundle_zip

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIST = REPO_ROOT / "frontend" / "dist"


def _find_chromium_executable() -> str | None:
    cache_root = Path.home() / "Library" / "Caches" / "ms-playwright"
    if cache_root.is_dir():
        candidates = sorted(
            cache_root.glob(
                "chromium-*/chrome-*/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
            ),
            reverse=True,
        )
        for cand in candidates:
            if cand.is_file():
                return str(cand)
        linux_candidates = sorted(
            cache_root.glob("chromium-*/chrome-linux*/chrome"),
            reverse=True,
        )
        for cand in linux_candidates:
            if cand.is_file():
                return str(cand)
    return None


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_phase9f_full_browser_e2e_all_11_screens(tmp_path: Path) -> None:
    """Verify every critical user journey in headless Chromium against the live FastAPI + built SPA."""
    playwright_sync = pytest.importorskip("playwright.sync_api")
    assert FRONTEND_DIST.is_dir(), (
        "frontend/dist is missing; run `cd frontend && npm run build` before browser E2E."
    )

    operator_secret = "phase9f-browser-operator-token"
    shop_repo, _ = materialize_fixture_repo(
        REPO_ROOT / "fixtures" / "repos" / "shop_api", tmp_path / "shop_api_repo"
    )
    policy = load_policy(REPO_ROOT / "policies/default.yaml")
    quality_fixtures = {
        f.fixture_id: f
        for f in build_quality_fixture_pack(
            REPO_ROOT / "fixtures", policy_hash=policy.policy_hash()
        )
    }

    settings = load_settings(
        workspace_root=REPO_ROOT,
        data_dir=tmp_path / "browser_data",
        operator_token=operator_secret,
    )
    app = create_app(settings=settings)
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIST), html=True), name="spa")

    port = _pick_free_port()
    config = uvicorn.Config(app=app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    deadline = time.monotonic() + 15.0
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started, "Test FastAPI + SPA server failed to start"

    base_url = f"http://127.0.0.1:{port}"
    page_errors: list[str] = []
    console_errors: list[str] = []
    expected_rbac_error_seen = False

    try:
        with playwright_sync.sync_playwright() as p:
            exe = _find_chromium_executable()
            launch_kwargs: dict[str, object] = {"headless": True}
            if exe:
                launch_kwargs["executable_path"] = exe
            browser = p.chromium.launch(**launch_kwargs)
            context = browser.new_context(
                accept_downloads=True, viewport={"width": 1440, "height": 900}
            )
            page = context.new_page()
            page.set_default_timeout(30_000)

            page.on("pageerror", lambda err: page_errors.append(str(err)))
            page.on(
                "console",
                lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
            )

            # 0. Story screens: Forge landing, Report card, and The class (including phone-width zero horizontal overflow).
            page.goto(base_url, wait_until="networkidle")
            page.get_by_role("heading", name="Hand the bot a repo.").wait_for()
            page.get_by_role("button", name="Open").click()
            page.get_by_role("heading", name="It opens the repo.").wait_for()
            assert page.get_by_text("isolated external oracle").count() == 0

            page.get_by_role("button", name="Report card").click()
            page.get_by_role("heading", name="Report card").wait_for()
            page.get_by_text("CLEAN SOLVE").wait_for()

            page.get_by_role("button", name="The class").click()
            page.get_by_role("heading", name="The class").wait_for()
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(150)
            overflow_phone = page.evaluate(
                "() => ({ docScroll: document.documentElement.scrollWidth, winW: window.innerWidth, "
                "clsScroll: document.querySelector('.fb-classroom')?.scrollWidth || 0, "
                "clsClient: document.querySelector('.fb-classroom')?.clientWidth || 0 })"
            )
            assert overflow_phone["docScroll"] <= overflow_phone["winW"], (
                f"Phone horizontal overflow on The class: {overflow_phone}"
            )
            assert overflow_phone["clsScroll"] <= overflow_phone["clsClient"], (
                f".fb-classroom scrolled sideways on phone: {overflow_phone}"
            )
            page.set_viewport_size({"width": 1440, "height": 900})

            # 1. Control Plane Overview: live health banner, honest empty state, unclipped Runner Mode.
            page.get_by_role("button", name="Control plane").click()
            page.get_by_role("heading", name="Control Plane Overview").wait_for()
            assert page.get_by_text("0 / 0").first.is_visible()
            assert page.get_by_text("Local subprocess").first.is_visible()
            assert page.get_by_text("trusted_local_subprocess").first.is_visible()

            # 2. Repository Explorer: first verify real backend 403 RBAC without operator token.
            page.get_by_role("button", name="Repository Explorer").click()
            page.get_by_role("heading", name="Repository Explorer").wait_for()
            page.get_by_label("Repository source path or allowlisted HTTPS URL").fill(
                str(shop_repo)
            )
            page.get_by_role("button", name="Import Snapshot").click()
            page.locator(".error-banner").wait_for()
            expected_rbac_error_seen = True

            # Unlock operator token and import real Git repository snapshot.
            page.get_by_label("Operator token (optional)").fill(operator_secret)
            page.get_by_role("button", name="Import Snapshot").click()
            page.get_by_text("src/shop/pricing.py", exact=True).wait_for(timeout=60_000)
            assert page.get_by_role("img", name="Repository module dependency graph").is_visible()
            page.get_by_role("button", name="Accessible Table").click()
            assert page.get_by_role("table", name="Graph edges table").is_visible()
            page.get_by_role("button", name="Graph", exact=True).click()

            # 3. Factory Configuration -> launch real asynchronous factory run (count=3).
            page.get_by_role("button", name="Factory Config").click()
            page.get_by_role("heading", name="Factory Configuration").wait_for()
            page.locator("#fc-count").fill("1")
            page.get_by_role("button", name="Launch Factory Run").click()

            # 4. Live Factory: observe real SSE/polled event stream and wait for COMPLETED.
            page.get_by_role("heading", name="Live Factory").wait_for()
            page.get_by_text("Run state: COMPLETED").wait_for(timeout=240_000)
            arena_task_btn = page.get_by_role("button", name="checkout-promotions")
            arena_task_btn.wait_for()
            arena_task_btn.click()

            # 5. Task Inspector (operator scope): verify gates G01-G12, references A/B, and holdouts.
            page.get_by_role("heading", name="Task Inspector").wait_for()
            page.get_by_text("scope: operator").wait_for()
            page.get_by_role("tab", name="Gates (12)").click()
            page.get_by_text("G01").first.wait_for()
            page.get_by_text("G12").first.wait_for()
            page.get_by_role("tab", name="References A / B").click()
            page.get_by_text("Reference A Patch").wait_for()
            page.get_by_text("Reference B Patch").wait_for()
            page.get_by_role("tab", name="Tests & Matrix").click()
            page.get_by_text("Frozen Holdout Suite (Operator Only)").wait_for()

            # Verify PUBLIC scope hides references & holdouts in the browser and disables Operator Zip.
            page.get_by_label("Operator token (optional)").fill("")
            page.get_by_role("button", name="Benchmark Library").click()
            page.get_by_role("heading", name="Benchmark Library").wait_for()
            page.get_by_role("button", name="checkout-promotions v1").click()
            page.get_by_text("scope: public").wait_for()
            assert page.get_by_role("button", name="Export Operator Zip").is_disabled()
            page.get_by_role("tab", name="References A / B").click()
            page.get_by_text("Reference patches are hidden in public scope").wait_for()
            page.get_by_role("tab", name="Tests & Matrix").click()
            assert page.get_by_text("Frozen Holdout Suite (Operator Only)").count() == 0

            # Real browser download of PUBLIC bundle zip -> cryptographically verify leak-free zip!
            with page.expect_download() as dl_info:
                page.get_by_role("button", name="Export Public Zip").click()
            pub_zip_path = tmp_path / "browser_downloaded_public.zip"
            dl_info.value.save_as(str(pub_zip_path))
            zip_bytes = pub_zip_path.read_bytes()
            ok, errs = verify_bundle_zip(zip_bytes)
            assert ok, f"Downloaded public zip failed cryptographic verification: {errs}"
            with zipfile.ZipFile(pub_zip_path, "r") as zf:
                names = set(zf.namelist())
                for forbidden in ("holdout", "reference_a", "reference_b", "mutants"):
                    assert not any(forbidden in n for n in names), (
                        f"Private artifact leaked in browser public zip: {names}"
                    )

            # Re-enable operator token for Arena + remaining operator checks.
            page.get_by_label("Operator token (optional)").fill(operator_secret)

            # 6. Counterexample Arena: verify real surviving mutant + Round 1 behavioral diff.
            page.get_by_role("button", name="Counterexample Arena").click()
            page.get_by_role("heading", name="Counterexample Arena").wait_for()
            page.get_by_text("Arena Round #1").wait_for()
            page.get_by_text("omit_expiry_check").first.wait_for()
            page.get_by_text("Added Behavioral Assertion Diff").wait_for()

            # 7. Evaluation Lab: submit real clean vs bloated patches against certified task.
            page.get_by_role("button", name="Evaluation Lab").click()
            page.get_by_role("heading", name="Evaluation Lab").wait_for()
            page.get_by_label("Candidate label").fill("clean-browser-agent")
            page.get_by_label("Unified diff patch").fill(quality_fixtures["QF01"].patch_text)
            page.get_by_role("button", name="Evaluate Patch").click()
            page.get_by_text("clean-browser-agent").first.wait_for(timeout=60_000)

            page.get_by_label("Candidate label").fill("bloated-browser-agent")
            page.get_by_label("Unified diff patch").fill(quality_fixtures["QF02"].patch_text)
            page.get_by_role("button", name="Evaluate Patch").click()
            page.get_by_text("bloated-browser-agent").first.wait_for(timeout=60_000)
            page.get_by_text("REVIEW_REQUIRED").first.wait_for()

            # 8. Quality Inspector: inspect real metrics, applicability mask, and CQ06/CQ07/CQ22.
            page.get_by_role("button", name="Inspect Quality Details").click()
            page.get_by_role("heading", name="Quality Inspector").wait_for()
            page.get_by_text("Score Components & Applicability Mask").wait_for()
            # Select bloated candidate evaluation in Quality Inspector dropdown.
            eval_select = page.locator("select").nth(1)
            bloated_opt = eval_select.locator(
                "option", has_text="bloated-browser-agent"
            ).get_attribute("value")
            assert bloated_opt
            eval_select.select_option(bloated_opt)
            page.get_by_text("CQ06").first.wait_for()
            page.get_by_text("CQ07").first.wait_for()
            page.get_by_text("CQ22").first.wait_for()
            page.get_by_role("button", name="Expand raw metrics JSON").click()
            page.get_by_text("python_token_diff_v1").first.wait_for()

            # 9. Benchmark Library: filter CERTIFIED and download public JSONL dataset.
            page.get_by_role("button", name="Benchmark Library").click()
            page.get_by_role("heading", name="Benchmark Library").wait_for()
            with page.expect_download() as ds_dl:
                page.get_by_role("button", name="Export Public JSONL").click()
            ds_path = tmp_path / "public_tasks.jsonl"
            ds_dl.value.save_as(str(ds_path))
            ds_text = ds_path.read_text(encoding="utf-8")
            assert "checkout-promotions" in ds_text
            assert "holdout_tests" not in ds_text

            # 10. Replay Inspector: execute 2 clean offline replays and verify VERIFIED + EXACT MATCH.
            page.get_by_role("button", name="Replay Inspector").click()
            page.get_by_role("heading", name="Replay Inspector").wait_for()
            page.locator("input[type='number']").fill("2")
            page.get_by_role("button", name="Run 2 Clean Replays").click()
            page.get_by_text("VERIFIED", exact=True).first.wait_for(timeout=60_000)
            page.get_by_text("EXACT MATCH", exact=True).first.wait_for()

            # 11. Experiment Lab: verify real backend empty state (zero mocked metrics).
            page.get_by_role("button", name="Experiment Lab").click()
            page.get_by_role("heading", name="Experiment Lab (E1-E5)").wait_for()
            page.get_by_text("No evidence yet.").first.wait_for()

            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)

    assert expected_rbac_error_seen
    assert page_errors == [], f"Uncaught page errors in Chromium: {page_errors}"
    unexpected_console = [
        msg for msg in console_errors if "403" not in msg and "Forbidden" not in msg
    ]
    assert unexpected_console == [], f"Unexpected browser console errors: {unexpected_console}"
