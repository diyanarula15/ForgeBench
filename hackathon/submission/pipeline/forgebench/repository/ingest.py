"""Safe Git snapshot ingestion with URL allowlisting, hook blocking, and deterministic archiving."""

from __future__ import annotations

import gzip
import io
import os
import shutil
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from forgebench.domain.canonical import sha256_bytes, sha256_json
from forgebench.domain.errors import ErrorCode, ForgeBenchError
from forgebench.quality.diff import ensure_safe_directory_tree

SAFE_GIT_CONFIG = [
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "core.symlinks=false",
    "-c",
    "submodule.recurse=false",
    "-c",
    "protocol.file.allow=never",
]


@dataclass(frozen=True)
class IngestedSnapshot:
    name: str
    canonical_source: str
    source_kind: Literal["local_git", "git_bundle", "https_allowlisted"]
    commit_sha: str
    tree_hash: str
    archive_bytes: bytes
    file_count: int
    total_bytes: int


def validate_https_source(url: str, *, allowed_hosts: tuple[str, ...]) -> str:
    """Validate an HTTPS repository URL against host allowlist and reject credentials."""
    parsed = urlparse(url.strip())
    if parsed.scheme != "https":
        raise ForgeBenchError(
            ErrorCode.INVALID_INPUT,
            f"Only allowlisted HTTPS URLs are permitted for remote imports (got scheme '{parsed.scheme}')",
            status_code=400,
        )
    if parsed.username or parsed.password or "@" in (parsed.netloc or ""):
        raise ForgeBenchError(
            ErrorCode.INVALID_INPUT,
            "Embedded credentials in repository URLs are forbidden",
            status_code=400,
        )
    host = (parsed.hostname or "").lower()
    if host not in {h.lower() for h in allowed_hosts}:
        raise ForgeBenchError(
            ErrorCode.INVALID_INPUT,
            f"Repository host '{host}' is not in the allowed HTTPS host list",
            status_code=400,
            safe_details={"host": host, "allowed_hosts": list(allowed_hosts)},
        )
    if not parsed.path or parsed.path == "/":
        raise ForgeBenchError(
            ErrorCode.INVALID_INPUT, "Repository URL path is empty", status_code=400
        )
    return f"https://{host}{parsed.path}"


def compute_deterministic_tree_hash(root: Path) -> str:
    """Hash sorted relative POSIX paths and raw file contents deterministically."""
    entries: list[list[str]] = []
    resolved = root.resolve()
    for path in sorted(resolved.rglob("*")):
        if ".git" in path.parts or "__pycache__" in path.parts or ".pytest_cache" in path.parts:
            continue
        if path.is_file() and not path.is_symlink():
            rel = path.relative_to(resolved).as_posix()
            entries.append([rel, sha256_bytes(path.read_bytes())])
    return sha256_json(entries)


def create_deterministic_tar_gz(root: Path) -> bytes:
    """Create a reproducible gzipped tar archive (fixed mtime, sorted entries, zero .git)."""
    buf = io.BytesIO()
    resolved = root.resolve()
    with (
        gzip.GzipFile(filename="", mode="wb", fileobj=buf, mtime=0) as gz,
        tarfile.open(fileobj=gz, mode="w") as tar,
    ):
        for path in sorted(resolved.rglob("*")):
            if ".git" in path.parts or "__pycache__" in path.parts or ".pytest_cache" in path.parts:
                continue
            if path.is_symlink() or not path.is_file():
                continue
            rel = path.relative_to(resolved).as_posix()
            data = path.read_bytes()
            info = tarfile.TarInfo(name=rel)
            info.size = len(data)
            info.mtime = 0
            info.mode = 0o644
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def import_git_snapshot(
    source: str,
    *,
    commit: str | None = None,
    allowed_hosts: tuple[str, ...],
    max_import_bytes: int,
    max_single_file_bytes: int,
    allow_local_paths: bool = True,
) -> IngestedSnapshot:
    """Safely clone/checkout a pinned commit from local Git, git bundle, or allowlisted HTTPS."""
    trimmed = source.strip()
    if not trimmed:
        raise ForgeBenchError(
            ErrorCode.INVALID_INPUT, "Repository source must not be empty", status_code=400
        )

    is_url = "://" in trimmed
    tmp_dir = Path(tempfile.mkdtemp(prefix="forgebench_ingest_"))
    checkout_dir = tmp_dir / "repo"

    try:
        source_kind: Literal["local_git", "git_bundle", "https_allowlisted"]
        canonical_source: str
        repo_name: str

        if is_url:
            canonical_source = validate_https_source(trimmed, allowed_hosts=allowed_hosts)
            source_kind = "https_allowlisted"
            repo_name = Path(urlparse(canonical_source).path).stem or "remote-repo"
            _run_safe_git(
                ["clone", "--no-checkout", "--depth=50", canonical_source, str(checkout_dir)]
            )
        else:
            if not allow_local_paths:
                raise ForgeBenchError(
                    ErrorCode.FORBIDDEN_SCOPE,
                    "Local filesystem repository imports require operator scope or CLI",
                    status_code=403,
                )
            local_path = Path(trimmed).expanduser().resolve()
            if not local_path.exists():
                raise ForgeBenchError(
                    ErrorCode.NOT_FOUND,
                    f"Local repository path does not exist: {trimmed}",
                    status_code=404,
                )
            canonical_source = str(local_path)
            if local_path.is_file() and local_path.suffix == ".bundle":
                source_kind = "git_bundle"
                repo_name = local_path.stem
                _run_safe_git(
                    ["clone", "--no-checkout", str(local_path), str(checkout_dir)],
                    allow_file_protocol=True,
                )
            elif (local_path / ".git").exists():
                source_kind = "local_git"
                repo_name = local_path.name
                _run_safe_git(
                    ["clone", "--no-checkout", "--no-local", str(local_path), str(checkout_dir)],
                    allow_file_protocol=True,
                )
            else:
                raise ForgeBenchError(
                    ErrorCode.UNSUPPORTED_REPOSITORY,
                    "Local path must be a Git repository (.git) or .bundle file so a commit can be pinned",
                    status_code=400,
                    safe_details={"path": str(local_path)},
                )

        target_ref = commit.strip() if commit else "HEAD"
        rev_proc = _run_safe_git(
            ["-C", str(checkout_dir), "rev-parse", "--verify", f"{target_ref}^{{commit}}"]
        )
        pinned_sha = rev_proc.stdout.strip()

        _run_safe_git(["-C", str(checkout_dir), "checkout", "--force", pinned_sha])

        # Validate tree safety before archiving: no escaping symlinks, special files, or size bombs.
        file_count, total_bytes = ensure_safe_directory_tree(
            checkout_dir,
            max_total_bytes=max_import_bytes,
            max_file_bytes=max_single_file_bytes,
        )
        tree_hash = compute_deterministic_tree_hash(checkout_dir)
        archive_bytes = create_deterministic_tar_gz(checkout_dir)

        return IngestedSnapshot(
            name=repo_name,
            canonical_source=canonical_source,
            source_kind=source_kind,
            commit_sha=pinned_sha,
            tree_hash=tree_hash,
            archive_bytes=archive_bytes,
            file_count=file_count,
            total_bytes=total_bytes,
        )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _run_safe_git(
    args: list[str], *, allow_file_protocol: bool = False
) -> subprocess.CompletedProcess[str]:
    cfg = [
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "core.symlinks=false",
        "-c",
        "submodule.recurse=false",
        "-c",
        f"protocol.file.allow={'always' if allow_file_protocol else 'never'}",
        "-c",
        "filter.lfs.clean=false",
        "-c",
        "filter.lfs.smudge=false",
    ]
    with tempfile.TemporaryDirectory(prefix="forgebench-git-home-") as git_home:
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "GIT_TERMINAL_PROMPT": "0",
            "HOME": git_home,
        }
        proc = subprocess.run(
            ["git", *cfg, *args],
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
            check=False,
        )
    if proc.returncode != 0:
        raise ForgeBenchError(
            ErrorCode.INVALID_INPUT,
            f"Git operation failed: {proc.stderr.strip()[:400]}",
            status_code=400,
        )
    return proc
