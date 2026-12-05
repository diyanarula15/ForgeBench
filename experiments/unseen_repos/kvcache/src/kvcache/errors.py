"""Cache domain errors."""

from __future__ import annotations


class CacheError(Exception):
    """Raised on invalid cache configuration, key, or codec input."""
