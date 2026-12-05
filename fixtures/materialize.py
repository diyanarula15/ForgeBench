"""Materialize deterministic pinned Git repositories from fixtures/repos/*."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

FIXED_GIT_ENV = {
    "GIT_AUTHOR_NAME": "ForgeBench Fixture",
    "GIT_AUTHOR_EMAIL": "fixtures@forgebench.local",
    "GIT_COMMITTER_NAME": "ForgeBench Fixture",
    "GIT_COMMITTER_EMAIL": "fixtures@forgebench.local",
    "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
    "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
}


def materialize_fixture_repo(fixture_src: Path, target_dir: Path) -> tuple[Path, str]:
    """Copy a fixture tree into target_dir and initialize a deterministic Git commit."""
    if target_dir.exists():
        shutil.rmtree(target_dir)
    shutil.copytree(
        fixture_src,
        target_dir,
        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.pyc"),
    )
    env = {**os.environ, **FIXED_GIT_ENV}
    subprocess.run(
        ["git", "-C", str(target_dir), "init", "-b", "main"],
        env=env,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(target_dir), "add", "."], env=env, check=True, capture_output=True
    )
    subprocess.run(
        [
            "git",
            "-C",
            str(target_dir),
            "commit",
            "-m",
            f"Initial pinned snapshot: {fixture_src.name}",
        ],
        env=env,
        check=True,
        capture_output=True,
    )
    sha = subprocess.run(
        ["git", "-C", str(target_dir), "rev-parse", "HEAD"],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    return target_dir, sha
