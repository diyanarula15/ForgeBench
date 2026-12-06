"""Secret detection and redaction for logs, model prompts, exports, and CQ25."""

from __future__ import annotations

import re
from dataclasses import dataclass

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("openai_or_sk_key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_\-]{20,}\b")),
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}\b")),
    ("private_key_block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    (
        "generic_secret_assignment",
        re.compile(
            r"(?i)\b(?:api_key|apikey|secret_key|access_token|auth_token|password|passwd|operator_token)\s*[:=]\s*['\"][^'\"\s]{8,}['\"]"
        ),
    ),
    (
        "bearer_header",
        re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{16,}\b"),
    ),
)

REDACTED_PLACEHOLDER = "[REDACTED_SECRET]"


@dataclass(frozen=True)
class SecretMatch:
    kind: str
    line: int
    snippet: str


def scan_secrets(text: str) -> list[SecretMatch]:
    """Identify potential secret disclosures without echoing the full secret value."""
    matches: list[SecretMatch] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        for kind, pattern in SECRET_PATTERNS:
            found = pattern.search(line)
            if found:
                raw = found.group(0)
                prefix = raw[:6] if len(raw) > 8 else "***"
                matches.append(
                    SecretMatch(kind=kind, line=line_no, snippet=f"{prefix}...[REDACTED]")
                )
    return matches


def redact_text(text: str) -> str:
    """Replace matched secrets in text with a deterministic placeholder."""
    redacted = text
    for _, pattern in SECRET_PATTERNS:
        redacted = pattern.sub(REDACTED_PLACEHOLDER, redacted)
    return redacted


def redact_mapping(payload: dict[str, object]) -> dict[str, object]:
    """Recursively redact sensitive strings in metadata dictionaries."""
    result: dict[str, object] = {}
    for key, value in payload.items():
        lowered = key.lower()
        if any(
            token in lowered for token in ("secret", "token", "password", "api_key", "credential")
        ):
            result[key] = REDACTED_PLACEHOLDER
        elif isinstance(value, str):
            result[key] = redact_text(value)
        elif isinstance(value, dict):
            result[key] = redact_mapping(value)
        elif isinstance(value, list):
            result[key] = [
                redact_text(item)
                if isinstance(item, str)
                else (redact_mapping(item) if isinstance(item, dict) else item)
                for item in value
            ]
        else:
            result[key] = value
    return result
