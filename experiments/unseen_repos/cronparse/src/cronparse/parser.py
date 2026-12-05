"""Five-field cron expression parser."""

from __future__ import annotations

from dataclasses import dataclass

from cronparse.errors import CronParseError

FIELD_BOUNDS: tuple[tuple[str, int, int], ...] = (
    ("minute", 0, 59),
    ("hour", 0, 23),
    ("day", 1, 31),
    ("month", 1, 12),
    ("weekday", 0, 6),
)


@dataclass(frozen=True)
class CronSpec:
    minutes: frozenset[int]
    hours: frozenset[int]
    days: frozenset[int]
    months: frozenset[int]
    weekdays: frozenset[int]


def parse_field(token: str, *, low: int, high: int, name: str) -> frozenset[int]:
    """Expand a single cron field supporting *, single values, lists, ranges, and steps."""
    values: set[int] = set()
    parts = token.split(",")
    for part in parts:
        if not part:
            raise CronParseError(f"Empty item in {name} field")
        step = 1
        body = part
        if "/" in part:
            pieces = part.split("/")
            if len(pieces) != 2 or not pieces[1].isdigit():
                raise CronParseError(f"Invalid step in {name}: {part}")
            step = int(pieces[1])
            if step <= 0:
                raise CronParseError(f"Step must be positive in {name}: {part}")
            body = pieces[0]
        if body == "*":
            start, end = low, high
        elif "-" in body:
            bounds = body.split("-")
            if len(bounds) != 2 or not (bounds[0].isdigit() and bounds[1].isdigit()):
                raise CronParseError(f"Invalid range in {name}: {part}")
            start, end = int(bounds[0]), int(bounds[1])
            if start > end:
                raise CronParseError(f"Range start > end in {name}: {part}")
        elif body.isdigit():
            val = int(body)
            start, end = val, val
        else:
            raise CronParseError(f"Invalid token in {name}: {part}")
        if start < low or end > high:
            raise CronParseError(f"Value out of bounds [{low}..{high}] in {name}: {part}")
        values.update(range(start, end + 1, step))
    return frozenset(values)


def parse_cron(expression: str) -> CronSpec:
    """Parse a standard 5-field cron expression into expanded integer sets."""
    fields = expression.strip().split()
    if len(fields) != 5:
        raise CronParseError(f"Expected 5 cron fields, got {len(fields)}")
    expanded = [
        parse_field(tok, low=lo, high=hi, name=name)
        for tok, (name, lo, hi) in zip(fields, FIELD_BOUNDS, strict=True)
    ]
    return CronSpec(
        minutes=expanded[0],
        hours=expanded[1],
        days=expanded[2],
        months=expanded[3],
        weekdays=expanded[4],
    )
