"""Log record aggregation and word frequency utilities."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable

from textkit.parser import LogRecord

WORD_RE = re.compile(r"[a-zA-Z0-9_]+")


def count_by_level(records: Iterable[LogRecord]) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for record in records:
        counts[record.level] += 1
    return dict(sorted(counts.items()))


def top_terms(texts: Iterable[str], limit: int = 5) -> list[tuple[str, int]]:
    if limit <= 0:
        return []
    counts: Counter[str] = Counter()
    for text in texts:
        for word in WORD_RE.findall(text.lower()):
            counts[word] += 1
    return sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))[:limit]
