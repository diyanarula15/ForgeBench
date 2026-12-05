"""Template rendering and Unicode-preserving summary formatting."""

from __future__ import annotations

import re

PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")


def render_template(template: str, variables: dict[str, object]) -> str:
    """Substitute {{ key }} placeholders strictly, raising KeyError for missing keys."""

    def _replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in variables:
            raise KeyError(f"Missing template variable: {name}")
        return str(variables[name])

    return PLACEHOLDER_RE.sub(_replace, template)


def format_summary_line(title: str, status: str, detail: str) -> str:
    """Format a user-facing summary preserving literal Unicode typography."""
    return f"{title} [{status}] \u2014 {detail}"
