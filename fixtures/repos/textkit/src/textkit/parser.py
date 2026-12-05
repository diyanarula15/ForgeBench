"""Structured key=value log parser."""

from __future__ import annotations

import shlex
from dataclasses import dataclass, field


class LogParseError(ValueError):
    """Raised when a structured log line cannot be parsed."""


@dataclass(frozen=True)
class LogRecord:
    level: str
    message: str
    fields: dict[str, str] = field(default_factory=dict)


def parse_kv_line(line: str) -> LogRecord:
    """Parse a space-delimited key=value line requiring level and msg fields."""
    stripped = line.strip()
    if not stripped:
        raise LogParseError("Log line must not be empty")
    try:
        tokens = shlex.split(stripped)
    except ValueError as exc:
        raise LogParseError(f"Malformed quoting: {exc}") from exc

    parsed: dict[str, str] = {}
    for token in tokens:
        if "=" not in token:
            raise LogParseError(f"Expected key=value token, got: {token}")
        key, value = token.split("=", 1)
        if not key:
            raise LogParseError("Empty key in log line")
        parsed[key] = value

    if "level" not in parsed or "msg" not in parsed:
        raise LogParseError("Log line must contain level and msg keys")

    level = parsed.pop("level").upper()
    message = parsed.pop("msg")
    return LogRecord(level=level, message=message, fields=parsed)


def parse_log_lines(text: str) -> list[LogRecord]:
    """Parse newline-separated log lines, skipping blank lines."""
    records: list[LogRecord] = []
    for raw in text.splitlines():
        if not raw.strip():
            continue
        records.append(parse_kv_line(raw))
    return records
