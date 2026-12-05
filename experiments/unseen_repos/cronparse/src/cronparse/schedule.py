"""Cron schedule matching and next-occurrence search."""

from __future__ import annotations

from datetime import datetime, timedelta

from cronparse.parser import CronSpec, parse_cron


def matches_datetime(spec: CronSpec, dt: datetime) -> bool:
    """Return True when dt matches all five fields of spec (Sunday=0..Saturday=6)."""
    cron_weekday = (dt.weekday() + 1) % 7
    return (
        dt.minute in spec.minutes
        and dt.hour in spec.hours
        and dt.day in spec.days
        and dt.month in spec.months
        and cron_weekday in spec.weekdays
    )


def next_run(expression: str, after: datetime, *, max_minutes: int = 525600) -> datetime:
    """Find the earliest minute strictly after `after` matching `expression`."""
    spec = parse_cron(expression)
    cursor = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
    for _ in range(max_minutes):
        if matches_datetime(spec, cursor):
            return cursor
        cursor += timedelta(minutes=1)
    raise ValueError(f"No matching timestamp within {max_minutes} minutes")
