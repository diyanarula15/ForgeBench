"""Deterministic key-value wire encoding helpers."""

from __future__ import annotations

import json

from kvcache.errors import CacheError


def encode_pairs(pairs: dict[str, str]) -> str:
    """Encode string key-value dictionary into canonical sorted JSON."""
    return json.dumps(dict(sorted(pairs.items())), sort_keys=True)


def decode_pairs(raw: str) -> dict[str, str]:
    """Decode JSON object of string key-value pairs."""
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise CacheError(f"Invalid cache JSON payload: {exc}") from exc
    if not isinstance(parsed, dict):
        raise CacheError("Cache payload must be a JSON object")
    out: dict[str, str] = {}
    for k, v in parsed.items():
        if not isinstance(k, str) or not isinstance(v, str):
            raise CacheError("Cache keys and values must be strings")
        out[k] = v
    return out
