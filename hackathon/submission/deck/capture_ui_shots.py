"""Capture fresh 2x Retina screenshots of the live ForgeBench UI for the Pitch Deck."""

from __future__ import annotations

import socket
import tempfile
import threading
import time
from pathlib import Path

import uvicorn
from fastapi.staticfiles import StaticFiles
from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIST = REPO_ROOT / "frontend" / "dist"
OUT_DIR = Path(__file__).resolve().parent / "shots"


def _find_chromium() -> str | None:
    cache_root = Path.home() / "Library" / "Caches" / "ms-playwright"
    if not cache_root.is_dir():
        return None
    for cand in sorted(
        cache_root.glob(
            "chromium-*/chrome-*/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
        ),
        reverse=True,
    ):
        if cand.is_file():
            return str(cand)
    return None


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="fb_shots_") as tmp:
        from forgebench.api.app import create_app
        from forgebench.config import load_settings

        settings = load_settings(
            workspace_root=REPO_ROOT,
            data_dir=Path(tmp) / "data",
        )
        app = create_app(settings=settings)
        app.mount("/", StaticFiles(directory=str(FRONTEND_DIST), html=True), name="spa")

        port = _free_port()
        server = uvicorn.Server(
            uvicorn.Config(app=app, host="127.0.0.1", port=port, log_level="warning")
        )
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        deadline = time.monotonic() + 15.0
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)

        url = f"http://127.0.0.1:{port}/"
        try:
            with sync_playwright() as p:
                exe = _find_chromium()
                kwargs: dict[str, object] = {"headless": True}
                if exe:
                    kwargs["executable_path"] = exe
                browser = p.chromium.launch(**kwargs)
                ctx = browser.new_context(
                    viewport={"width": 1440, "height": 900},
                    device_scale_factor=2,
                )
                page = ctx.new_page()
                page.goto(url, wait_until="networkidle")
                page.wait_for_timeout(700)

                page.get_by_role("button", name="Pause", exact=True).click()
                page.get_by_role("button", name="Repo", exact=True).click()
                page.wait_for_timeout(500)
                page.screenshot(path=str(OUT_DIR / "forge-step1-intake.png"))

                page.get_by_role("button", name="Read", exact=True).click()
                page.get_by_role("button", name="Play", exact=True).click()
                page.wait_for_timeout(2100)
                page.get_by_role("button", name="Pause", exact=True).click()
                page.screenshot(path=str(OUT_DIR / "forge-step3-read.png"))

                page.get_by_role("button", name="Grade", exact=True).click()
                page.wait_for_timeout(3400)
                page.screenshot(path=str(OUT_DIR / "forge-step5-grade.png"))

                page.get_by_role("button", name="Report card", exact=True).click()
                page.wait_for_timeout(2800)
                page.get_by_role("button", name="Model B", exact=True).click()
                page.wait_for_timeout(3400)
                page.screenshot(path=str(OUT_DIR / "report-card-model-b.png"), full_page=True)

                page.get_by_role("button", name="The class", exact=True).click()
                page.wait_for_timeout(1200)
                page.screenshot(path=str(OUT_DIR / "class-works.png"))

                # Current live Control Plane Overview (shows trusted_local_subprocess + live Harbor suite card).
                page.get_by_role("button", name="Control plane", exact=True).click()
                page.wait_for_timeout(1000)
                page.screenshot(path=str(OUT_DIR / "control-plane-overview.png"))

                browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=5.0)
    print("Captured fresh UI screenshots:", sorted(p.name for p in OUT_DIR.glob("*.png")))


if __name__ == "__main__":
    main()
