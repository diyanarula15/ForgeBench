"""Baseline test suite for textkit."""

from __future__ import annotations

import pytest

from textkit.formatter import format_summary_line, render_template
from textkit.parser import LogParseError, parse_kv_line, parse_log_lines
from textkit.stats import count_by_level, top_terms


def test_parse_kv_and_lines() -> None:
    rec = parse_kv_line('level=info msg="server started" port=8000')
    assert rec.level == "INFO"
    assert rec.message == "server started"
    assert rec.fields == {"port": "8000"}

    records = parse_log_lines('level=info msg="ok"\n\nlevel=error msg="failed" code=500\n')
    assert count_by_level(records) == {"ERROR": 1, "INFO": 1}


def test_parse_errors() -> None:
    with pytest.raises(LogParseError):
        parse_kv_line("not_kv_pair")
    with pytest.raises(LogParseError):
        parse_kv_line("level=info")


def test_template_and_unicode_summary() -> None:
    assert render_template("Hello {{ name }}!", {"name": "Forge"}) == "Hello Forge!"
    with pytest.raises(KeyError):
        render_template("Hello {{ missing }}!", {})
    assert format_summary_line("Build", "OK", "all checks passed") == "Build [OK] \u2014 all checks passed"


def test_top_terms_deterministic_tiebreak() -> None:
    assert top_terms(["beta alpha beta", "alpha gamma"], limit=3) == [
        ("alpha", 2),
        ("beta", 2),
        ("gamma", 1),
    ]
