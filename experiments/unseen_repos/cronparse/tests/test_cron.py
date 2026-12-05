from __future__ import annotations

from datetime import UTC, datetime

import pytest
from cronparse.errors import CronParseError
from cronparse.parser import parse_cron
from cronparse.schedule import matches_datetime, next_run


def test_parse_and_next_run_every_15_minutes() -> None:
    spec = parse_cron("*/15 9-17 * * 1-5")
    assert spec.minutes == frozenset({0, 15, 30, 45})
    monday = datetime(2026, 6, 1, 9, 10, tzinfo=UTC)
    assert matches_datetime(spec, datetime(2026, 6, 1, 9, 15, tzinfo=UTC)) is True
    assert next_run("*/15 9-17 * * 1-5", monday) == datetime(2026, 6, 1, 9, 15, tzinfo=UTC)


def test_invalid_cron_rejected() -> None:
    with pytest.raises(CronParseError):
        parse_cron("* * *")
    with pytest.raises(CronParseError):
        parse_cron("60 * * * *")
