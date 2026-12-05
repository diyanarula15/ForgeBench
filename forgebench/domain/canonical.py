"""Deterministic canonical JSON serialization and SHA-256 content hashing."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel

CANONICAL_VERSION = "canonical_json_v1"


def _normalize_value(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {
            str(k): _normalize_value(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))
        }
    if isinstance(value, (list, tuple)):
        return [_normalize_value(item) for item in value]
    if isinstance(value, set):
        return sorted(_normalize_value(item) for item in value)
    return value


def canonical_json_str(payload: Any) -> str:
    """Serialize payload to deterministic compact UTF-8 JSON without NaN."""
    normalized = _normalize_value(payload)
    return json.dumps(
        normalized,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def canonical_json_bytes(payload: Any) -> bytes:
    """Serialize payload to canonical UTF-8 bytes."""
    return canonical_json_str(payload).encode("utf-8")


def sha256_bytes(data: bytes) -> str:
    """Return lowercase hex SHA-256 digest of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def sha256_json(payload: Any) -> str:
    """Return SHA-256 digest of canonically serialized JSON."""
    return sha256_bytes(canonical_json_bytes(payload))


def sha256_file(path: Path) -> str:
    """Stream-hash a file without loading all bytes into memory."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()
