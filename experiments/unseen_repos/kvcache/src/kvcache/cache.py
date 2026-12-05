"""Bounded LRU cache with optional per-key TTL expiration."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

from kvcache.errors import CacheError


@dataclass
class _Entry:
    value: str
    expires_at: float | None


class TTLLRUCache:
    """Deterministic bounded LRU cache with injectable monotonic clock."""

    def __init__(self, max_size: int = 128, *, clock: Callable[[], float] | None = None) -> None:
        if max_size <= 0:
            raise CacheError("max_size must be positive")
        self.max_size = max_size
        self._clock: Callable[[], float] = clock or (lambda: 0.0)
        self._items: OrderedDict[str, _Entry] = OrderedDict()

    def set(self, key: str, value: str, *, ttl_seconds: float | None = None) -> None:
        if not key:
            raise CacheError("Cache key must not be empty")
        if ttl_seconds is not None and ttl_seconds <= 0:
            raise CacheError("ttl_seconds must be positive")
        exp = (self._clock() + ttl_seconds) if ttl_seconds is not None else None
        if key in self._items:
            self._items.move_to_end(key)
        self._items[key] = _Entry(value=value, expires_at=exp)
        while len(self._items) > self.max_size:
            self._items.popitem(last=False)

    def get(self, key: str) -> str | None:
        entry = self._items.get(key)
        if entry is None:
            return None
        if entry.expires_at is not None and self._clock() >= entry.expires_at:
            del self._items[key]
            return None
        self._items.move_to_end(key)
        return entry.value

    def delete(self, key: str) -> bool:
        return self._items.pop(key, None) is not None

    def size(self) -> int:
        return len(self._items)
