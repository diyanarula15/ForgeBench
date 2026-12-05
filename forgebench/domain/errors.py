"""Structured application error hierarchy and stable error codes."""

from __future__ import annotations

from enum import StrEnum


class ErrorCode(StrEnum):
    CONFIG_INVALID = "CONFIG_INVALID"
    POLICY_INVALID = "POLICY_INVALID"
    NOT_FOUND = "NOT_FOUND"
    CONFLICT = "CONFLICT"
    IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"
    FORBIDDEN_SCOPE = "FORBIDDEN_SCOPE"
    INVALID_INPUT = "INVALID_INPUT"
    UNSAFE_PATH = "UNSAFE_PATH"
    UNSAFE_PATCH = "UNSAFE_PATCH"
    UNSUPPORTED_REPOSITORY = "UNSUPPORTED_REPOSITORY"
    BASELINE_FAILED = "BASELINE_FAILED"
    RUNNER_UNAVAILABLE = "RUNNER_UNAVAILABLE"
    EXECUTION_TIMEOUT = "EXECUTION_TIMEOUT"
    EXECUTION_FAILED = "EXECUTION_FAILED"
    ARTIFACT_CORRUPTED = "ARTIFACT_CORRUPTED"
    MODEL_NOT_CONFIGURED = "MODEL_NOT_CONFIGURED"
    MODEL_SCHEMA_INVALID = "MODEL_SCHEMA_INVALID"
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"
    GATE_FAILED = "GATE_FAILED"
    STATE_TRANSITION_INVALID = "STATE_TRANSITION_INVALID"
    REPLAY_TAMPERED = "REPLAY_TAMPERED"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class ForgeBenchError(Exception):
    """Typed domain exception carrying an HTTP status and safe public details."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        status_code: int = 400,
        safe_details: dict[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.safe_details: dict[str, object] = safe_details or {}

    def to_response_body(self, request_id: str) -> dict[str, object]:
        return {
            "code": self.code.value,
            "message": self.message,
            "safe_details": self.safe_details,
            "request_id": request_id,
        }
