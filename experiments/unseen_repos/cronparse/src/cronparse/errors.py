"""Cron parsing errors."""

from __future__ import annotations


class CronParseError(ValueError):
    """Raised when a cron expression violates syntax or range constraints."""
