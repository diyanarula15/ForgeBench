from __future__ import annotations

import pytest
from kvcache.cache import TTLLRUCache
from kvcache.codec import decode_pairs, encode_pairs
from kvcache.errors import CacheError


def test_lru_eviction_and_ttl_expiry() -> None:
    now = [100.0]
    cache = TTLLRUCache(max_size=2, clock=lambda: now[0])
    cache.set("a", "1", ttl_seconds=10.0)
    cache.set("b", "2")
    assert cache.get("a") == "1"
    cache.set("c", "3")  # evicts 'b'
    assert cache.get("b") is None
    assert cache.get("c") == "3"
    now[0] = 110.0
    assert cache.get("a") is None


def test_codec_roundtrip_and_invalid_input() -> None:
    raw = encode_pairs({"k2": "v2", "k1": "v1"})
    assert decode_pairs(raw) == {"k1": "v1", "k2": "v2"}
    with pytest.raises(CacheError):
        decode_pairs("[1, 2]")
