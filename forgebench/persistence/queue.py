"""Persistent SQLite job queue with lease recovery, monotonic event log, and idempotency."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from forgebench.domain.canonical import canonical_json_str, sha256_json
from forgebench.domain.errors import ErrorCode, ForgeBenchError
from forgebench.domain.models import utc_now_iso
from forgebench.domain.redaction import redact_mapping, redact_text
from forgebench.persistence.db import Database


class EventLog:
    """Monotonic per-run event journal supporting SSE resume and polling."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def append(
        self,
        run_id: str,
        *,
        stage: str,
        status: str,
        message: str,
        metadata: dict[str, object] | None = None,
    ) -> dict[str, object]:
        now = utc_now_iso()
        safe_message = redact_text(message)
        safe_meta = redact_mapping(metadata or {})
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) AS max_seq FROM events WHERE run_id = ?;",
                (run_id,),
            ).fetchone()
            next_seq = int(row["max_seq"]) + 1 if row else 1
            conn.execute(
                """
                INSERT INTO events (run_id, seq, stage, status, message, metadata_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?);
                """,
                (run_id, next_seq, stage, status, safe_message, canonical_json_str(safe_meta), now),
            )
        return {
            "run_id": run_id,
            "seq": next_seq,
            "stage": stage,
            "status": status,
            "message": safe_message,
            "metadata": safe_meta,
            "created_at": now,
        }

    def list_after(
        self, run_id: str, *, after_seq: int = 0, limit: int = 200
    ) -> list[dict[str, object]]:
        with self.db.read() as conn:
            rows = conn.execute(
                """
                SELECT run_id, seq, stage, status, message, metadata_json, created_at
                FROM events
                WHERE run_id = ? AND seq > ?
                ORDER BY seq ASC
                LIMIT ?;
                """,
                (run_id, after_seq, limit),
            ).fetchall()
        return [
            {
                "run_id": str(row["run_id"]),
                "seq": int(row["seq"]),
                "stage": str(row["stage"]),
                "status": str(row["status"]),
                "message": str(row["message"]),
                "metadata": json.loads(str(row["metadata_json"])),
                "created_at": str(row["created_at"]),
            }
            for row in rows
        ]


class JobQueue:
    """SQLite-backed durable job queue with worker leases and crash recovery."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def enqueue(
        self,
        *,
        step: str,
        payload: dict[str, object],
        run_id: str | None = None,
        task_id: str | None = None,
        task_version: int | None = None,
        max_attempts: int = 2,
        idempotency_key: str | None = None,
    ) -> str:
        job_id = str(uuid.uuid4())
        now = utc_now_iso()
        with self.db.transaction() as conn:
            if idempotency_key:
                existing = conn.execute(
                    "SELECT id FROM jobs WHERE idempotency_key = ?;",
                    (idempotency_key,),
                ).fetchone()
                if existing is not None:
                    return str(existing["id"])
            conn.execute(
                """
                INSERT INTO jobs (
                    id, run_id, task_id, task_version, step, payload_json,
                    attempt, max_attempts, state, idempotency_key, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 0, ?, 'QUEUED', ?, ?, ?);
                """,
                (
                    job_id,
                    run_id,
                    task_id,
                    task_version,
                    step,
                    canonical_json_str(payload),
                    max_attempts,
                    idempotency_key,
                    now,
                    now,
                ),
            )
        return job_id

    def claim_next(self, *, worker_id: str, lease_seconds: int = 120) -> dict[str, Any] | None:
        now_dt = datetime.now(UTC)
        now = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        lease_until = (now_dt + timedelta(seconds=lease_seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.db.transaction() as conn:
            # Recover expired leases first so a crashed worker does not stall jobs.
            conn.execute(
                """
                UPDATE jobs
                SET state = CASE WHEN attempt >= max_attempts THEN 'FAILED' ELSE 'QUEUED' END,
                    lease_owner = NULL,
                    lease_until = NULL,
                    error_code = CASE WHEN attempt >= max_attempts THEN 'LEASE_EXPIRED' ELSE error_code END,
                    updated_at = ?
                WHERE state = 'RUNNING' AND lease_until IS NOT NULL AND lease_until < ?;
                """,
                (now, now),
            )
            row = conn.execute(
                """
                SELECT id, run_id, task_id, task_version, step, payload_json, attempt, max_attempts
                FROM jobs
                WHERE state = 'QUEUED'
                ORDER BY created_at ASC
                LIMIT 1;
                """
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                """
                UPDATE jobs
                SET state = 'RUNNING', attempt = attempt + 1, lease_owner = ?, lease_until = ?, updated_at = ?
                WHERE id = ? AND state = 'QUEUED';
                """,
                (worker_id, lease_until, now, row["id"]),
            )
            return {
                "id": str(row["id"]),
                "run_id": row["run_id"],
                "task_id": row["task_id"],
                "task_version": row["task_version"],
                "step": str(row["step"]),
                "payload": json.loads(str(row["payload_json"])),
                "attempt": int(row["attempt"]) + 1,
                "max_attempts": int(row["max_attempts"]),
            }

    def complete(self, job_id: str) -> None:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE jobs SET state = 'COMPLETED', lease_owner = NULL, lease_until = NULL, updated_at = ? WHERE id = ?;",
                (now, job_id),
            )

    def fail(self, job_id: str, *, error_code: str, error_message: str) -> None:
        now = utc_now_iso()
        safe_msg = redact_text(error_message)
        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE jobs
                SET state = 'FAILED', lease_owner = NULL, lease_until = NULL,
                    error_code = ?, error_message = ?, updated_at = ?
                WHERE id = ?;
                """,
                (error_code, safe_msg, now, job_id),
            )

    def cancel_for_run(self, run_id: str) -> int:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            cursor = conn.execute(
                """
                UPDATE jobs
                SET state = 'CANCELLED', lease_owner = NULL, lease_until = NULL, updated_at = ?
                WHERE run_id = ? AND state IN ('QUEUED', 'RUNNING');
                """,
                (now, run_id),
            )
            return cursor.rowcount


class IdempotencyStore:
    """Enforces idempotent POST endpoints and rejects conflicting bodies with 409."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def lookup(
        self, *, scope: str, key: str, payload: dict[str, object]
    ) -> tuple[int, dict[str, object]] | None:
        req_hash = sha256_json(payload)
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT request_hash, status_code, response_json FROM idempotency_keys WHERE scope = ? AND key = ?;",
                (scope, key),
            ).fetchone()
        if row is None:
            return None
        if str(row["request_hash"]) != req_hash:
            raise ForgeBenchError(
                ErrorCode.IDEMPOTENCY_CONFLICT,
                "Idempotency key was already used with a different request body",
                status_code=409,
                safe_details={"scope": scope, "key": key},
            )
        return int(row["status_code"]), json.loads(str(row["response_json"]))

    def save(
        self,
        *,
        scope: str,
        key: str,
        payload: dict[str, object],
        status_code: int,
        response: dict[str, object],
    ) -> None:
        req_hash = sha256_json(payload)
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO idempotency_keys (scope, key, request_hash, status_code, response_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?);
                """,
                (scope, key, req_hash, status_code, canonical_json_str(response), utc_now_iso()),
            )
