"""Content-addressed artifact store with atomic fsync writes and visibility enforcement."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from forgebench.config import AccessScope
from forgebench.domain.canonical import canonical_json_bytes, sha256_bytes, sha256_file
from forgebench.domain.errors import ErrorCode, ForgeBenchError
from forgebench.domain.models import ArtifactMetadata, ArtifactVisibility, utc_now_iso
from forgebench.persistence.db import Database


class ArtifactStore:
    """Content-addressed blob storage backed by atomic filesystem writes and SQLite metadata."""

    def __init__(self, root_dir: Path, db: Database) -> None:
        self.root_dir = root_dir
        self.db = db
        self.root_dir.mkdir(parents=True, exist_ok=True)

    def _storage_key(self, digest: str) -> str:
        return f"{digest[:2]}/{digest[2:4]}/{digest}"

    def _blob_path(self, storage_key: str) -> Path:
        resolved = (self.root_dir / storage_key).resolve()
        if not resolved.is_relative_to(self.root_dir.resolve()):
            raise ForgeBenchError(
                ErrorCode.UNSAFE_PATH,
                "Artifact storage key escapes artifact root",
                status_code=500,
            )
        return resolved

    def put(
        self,
        data: bytes,
        *,
        artifact_type: str,
        visibility: ArtifactVisibility = ArtifactVisibility.OPERATOR,
        media_type: str = "application/octet-stream",
    ) -> ArtifactMetadata:
        """Hash bytes, write atomically with fsync, then persist metadata."""
        digest = sha256_bytes(data)
        storage_key = self._storage_key(digest)
        target = self._blob_path(storage_key)
        target.parent.mkdir(parents=True, exist_ok=True)

        if not target.exists():
            fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", dir=str(target.parent))
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(data)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp_path, target)
            except Exception:
                tmp_path.unlink(missing_ok=True)
                raise

        now = utc_now_iso()
        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT sha256, artifact_type, storage_key, byte_size, visibility, media_type, created_at FROM artifacts WHERE sha256 = ?;",
                (digest,),
            ).fetchone()
            if existing is not None:
                # Never downgrade a stricter visibility if the same content already exists.
                existing_vis = ArtifactVisibility(existing["visibility"])
                effective_vis = _stricter_visibility(existing_vis, visibility)
                if effective_vis != existing_vis:
                    conn.execute(
                        "UPDATE artifacts SET visibility = ? WHERE sha256 = ?;",
                        (effective_vis.value, digest),
                    )
                return ArtifactMetadata(
                    sha256=str(existing["sha256"]),
                    artifact_type=str(existing["artifact_type"]),
                    storage_key=str(existing["storage_key"]),
                    byte_size=int(existing["byte_size"]),
                    visibility=effective_vis,
                    media_type=str(existing["media_type"]),
                    created_at=str(existing["created_at"]),
                )

            conn.execute(
                """
                INSERT INTO artifacts (sha256, artifact_type, storage_key, byte_size, visibility, media_type, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?);
                """,
                (digest, artifact_type, storage_key, len(data), visibility.value, media_type, now),
            )
        return ArtifactMetadata(
            sha256=digest,
            artifact_type=artifact_type,
            storage_key=storage_key,
            byte_size=len(data),
            visibility=visibility,
            media_type=media_type,
            created_at=now,
        )

    def put_json(
        self,
        payload: Any,
        *,
        artifact_type: str,
        visibility: ArtifactVisibility = ArtifactVisibility.OPERATOR,
    ) -> ArtifactMetadata:
        """Canonically serialize payload to UTF-8 JSON and store it."""
        return self.put(
            canonical_json_bytes(payload),
            artifact_type=artifact_type,
            visibility=visibility,
            media_type="application/json",
        )

    def put_text(
        self,
        text: str,
        *,
        artifact_type: str,
        visibility: ArtifactVisibility = ArtifactVisibility.OPERATOR,
        media_type: str = "text/plain; charset=utf-8",
    ) -> ArtifactMetadata:
        return self.put(
            text.encode("utf-8"),
            artifact_type=artifact_type,
            visibility=visibility,
            media_type=media_type,
        )

    def get_metadata(self, digest: str, *, scope: AccessScope) -> ArtifactMetadata:
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT sha256, artifact_type, storage_key, byte_size, visibility, media_type, created_at FROM artifacts WHERE sha256 = ?;",
                (digest,),
            ).fetchone()
        if row is None:
            raise ForgeBenchError(
                ErrorCode.NOT_FOUND,
                f"Artifact not found: {digest}",
                status_code=404,
            )
        visibility = ArtifactVisibility(row["visibility"])
        self._check_access(visibility, scope)
        return ArtifactMetadata(
            sha256=str(row["sha256"]),
            artifact_type=str(row["artifact_type"]),
            storage_key=str(row["storage_key"]),
            byte_size=int(row["byte_size"]),
            visibility=visibility,
            media_type=str(row["media_type"]),
            created_at=str(row["created_at"]),
        )

    def get_bytes(self, digest: str, *, scope: AccessScope) -> bytes:
        meta = self.get_metadata(digest, scope=scope)
        path = self._blob_path(meta.storage_key)
        if not path.is_file():
            raise ForgeBenchError(
                ErrorCode.ARTIFACT_CORRUPTED,
                f"Artifact blob missing on disk: {digest}",
                status_code=500,
                safe_details={"sha256": digest},
            )
        data = path.read_bytes()
        actual = sha256_bytes(data)
        if actual != digest:
            raise ForgeBenchError(
                ErrorCode.ARTIFACT_CORRUPTED,
                f"Artifact integrity check failed for {digest}",
                status_code=500,
                safe_details={"expected": digest, "actual": actual},
            )
        return data

    def get_text(self, digest: str, *, scope: AccessScope) -> str:
        return self.get_bytes(digest, scope=scope).decode("utf-8")

    def get_json(self, digest: str, *, scope: AccessScope) -> Any:
        return json.loads(self.get_text(digest, scope=scope))

    def verify(self, digest: str) -> tuple[bool, str]:
        """Verify stored blob exists and matches its SHA-256 digest."""
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT storage_key, byte_size FROM artifacts WHERE sha256 = ?;",
                (digest,),
            ).fetchone()
        if row is None:
            return False, "metadata_missing"
        path = self._blob_path(str(row["storage_key"]))
        if not path.is_file():
            return False, "blob_missing"
        if path.stat().st_size != int(row["byte_size"]):
            return False, "size_mismatch"
        actual = sha256_file(path)
        if actual != digest:
            return False, f"hash_mismatch:{actual}"
        return True, "ok"

    def verify_all(self) -> tuple[int, list[dict[str, str]]]:
        """Verify every registered artifact in the store."""
        with self.db.read() as conn:
            rows = conn.execute("SELECT sha256 FROM artifacts;").fetchall()
        failures: list[dict[str, str]] = []
        for row in rows:
            digest = str(row["sha256"])
            ok, reason = self.verify(digest)
            if not ok:
                failures.append({"sha256": digest, "reason": reason})
        return len(rows), failures

    def _check_access(self, visibility: ArtifactVisibility, scope: AccessScope) -> None:
        if scope == AccessScope.PUBLIC and visibility != ArtifactVisibility.PUBLIC:
            raise ForgeBenchError(
                ErrorCode.FORBIDDEN_SCOPE,
                "Operator access is required to read private artifacts",
                status_code=403,
            )


def _stricter_visibility(
    left: ArtifactVisibility,
    right: ArtifactVisibility,
) -> ArtifactVisibility:
    order = {
        ArtifactVisibility.PUBLIC: 0,
        ArtifactVisibility.OPERATOR: 1,
        ArtifactVisibility.PRIVATE_HOLDOUT: 2,
    }
    return left if order[left] >= order[right] else right
