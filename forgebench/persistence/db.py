"""SQLite WAL connection management and versioned schema migrations."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from forgebench.domain.models import utc_now_iso

MIGRATION_V1_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS repositories (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    canonical_source TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    commit_sha TEXT NOT NULL,
    tree_hash TEXT NOT NULL,
    license TEXT NOT NULL,
    adapter TEXT NOT NULL,
    source_roots_json TEXT NOT NULL,
    import_status TEXT NOT NULL,
    env_id TEXT,
    snapshot_artifact_hash TEXT,
    graph_artifact_hash TEXT,
    baseline_report_hash TEXT,
    error_code TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS environments (
    id TEXT PRIMARY KEY,
    repository_id TEXT NOT NULL REFERENCES repositories(id) ON DELETE CASCADE,
    adapter_version TEXT NOT NULL,
    python_version TEXT NOT NULL,
    platform TEXT NOT NULL,
    image_digest TEXT,
    lock_hash TEXT NOT NULL,
    test_argv_json TEXT NOT NULL,
    isolation_mode TEXT NOT NULL,
    assurance_label TEXT NOT NULL,
    limits_json TEXT NOT NULL,
    baseline_passed INTEGER NOT NULL,
    baseline_test_ids_json TEXT NOT NULL,
    baseline_report_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    repository_id TEXT NOT NULL REFERENCES repositories(id) ON DELETE CASCADE,
    config_hash TEXT NOT NULL,
    config_json TEXT NOT NULL,
    policy_id TEXT NOT NULL,
    policy_hash TEXT NOT NULL,
    state TEXT NOT NULL,
    attempted_count INTEGER NOT NULL DEFAULT 0,
    certified_count INTEGER NOT NULL DEFAULT 0,
    rejected_count INTEGER NOT NULL DEFAULT 0,
    quarantined_count INTEGER NOT NULL DEFAULT 0,
    infra_error_count INTEGER NOT NULL DEFAULT 0,
    budget_json TEXT NOT NULL,
    usage_json TEXT NOT NULL,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    lease_owner TEXT,
    lease_until TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    run_id TEXT REFERENCES runs(id) ON DELETE CASCADE,
    task_id TEXT,
    task_version INTEGER,
    step TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    attempt INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 2,
    state TEXT NOT NULL,
    lease_owner TEXT,
    lease_until TEXT,
    idempotency_key TEXT UNIQUE,
    error_code TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT NOT NULL,
    version INTEGER NOT NULL,
    run_id TEXT REFERENCES runs(id) ON DELETE SET NULL,
    family_id TEXT NOT NULL,
    repository_id TEXT NOT NULL REFERENCES repositories(id) ON DELETE CASCADE,
    env_id TEXT REFERENCES environments(id) ON DELETE SET NULL,
    category TEXT NOT NULL,
    difficulty_estimate TEXT NOT NULL,
    objective TEXT NOT NULL,
    contract_hash TEXT NOT NULL,
    state TEXT NOT NULL,
    assurance_level TEXT NOT NULL DEFAULT 'lower_assurance_trusted_local',
    policy_id TEXT NOT NULL,
    policy_hash TEXT NOT NULL,
    certificate_hash TEXT,
    repair_rounds INTEGER NOT NULL DEFAULT 0,
    comparator_tokens INTEGER,
    summary_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (id, version)
);

CREATE TABLE IF NOT EXISTS artifacts (
    sha256 TEXT PRIMARY KEY,
    artifact_type TEXT NOT NULL,
    storage_key TEXT NOT NULL,
    byte_size INTEGER NOT NULL,
    visibility TEXT NOT NULL,
    media_type TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS task_artifacts (
    task_id TEXT NOT NULL,
    task_version INTEGER NOT NULL,
    role TEXT NOT NULL,
    artifact_hash TEXT NOT NULL REFERENCES artifacts(sha256) ON DELETE RESTRICT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    PRIMARY KEY (task_id, task_version, role, artifact_hash),
    FOREIGN KEY (task_id, task_version) REFERENCES tasks(id, version) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS executions (
    id TEXT PRIMARY KEY,
    task_id TEXT,
    task_version INTEGER,
    role TEXT NOT NULL,
    patch_hash TEXT,
    suite_hash TEXT,
    env_id TEXT REFERENCES environments(id) ON DELETE SET NULL,
    isolation_mode TEXT NOT NULL,
    seed INTEGER NOT NULL,
    limits_json TEXT NOT NULL,
    outcome TEXT NOT NULL,
    report_hash TEXT NOT NULL REFERENCES artifacts(sha256) ON DELETE RESTRICT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (task_id, task_version) REFERENCES tasks(id, version) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS evaluations (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    task_version INTEGER NOT NULL,
    candidate_label TEXT NOT NULL,
    candidate_patch_hash TEXT NOT NULL,
    harness_version TEXT NOT NULL,
    policy_hash TEXT NOT NULL,
    functional_status TEXT NOT NULL,
    quality_status TEXT NOT NULL,
    rankable INTEGER NOT NULL,
    composite_score REAL,
    applicability_mask_json TEXT NOT NULL,
    result_hash TEXT NOT NULL REFERENCES artifacts(sha256) ON DELETE RESTRICT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (task_id, task_version) REFERENCES tasks(id, version) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS quality_findings (
    id TEXT PRIMARY KEY,
    task_id TEXT,
    task_version INTEGER,
    evaluation_id TEXT REFERENCES evaluations(id) ON DELETE CASCADE,
    rule_id TEXT NOT NULL,
    rule_version TEXT NOT NULL,
    severity TEXT NOT NULL,
    path TEXT NOT NULL,
    symbol TEXT NOT NULL,
    line_start INTEGER NOT NULL,
    line_end INTEGER NOT NULL,
    evidence TEXT NOT NULL,
    disposition TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (task_id, task_version) REFERENCES tasks(id, version) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS waivers (
    id TEXT PRIMARY KEY,
    finding_id TEXT NOT NULL REFERENCES quality_findings(id) ON DELETE CASCADE,
    task_id TEXT NOT NULL,
    task_version INTEGER NOT NULL,
    rule_id TEXT NOT NULL,
    path TEXT NOT NULL,
    symbol TEXT NOT NULL,
    reason TEXT NOT NULL,
    owner TEXT NOT NULL,
    evidence_hash TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (task_id, task_version) REFERENCES tasks(id, version) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS mutations (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    task_version INTEGER NOT NULL,
    operator_kind TEXT NOT NULL,
    operator_name TEXT NOT NULL,
    requirement_id TEXT NOT NULL,
    critical INTEGER NOT NULL,
    patch_hash TEXT NOT NULL,
    status TEXT NOT NULL,
    eligible INTEGER NOT NULL,
    witness_summary TEXT NOT NULL,
    killing_tests_json TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (task_id, task_version) REFERENCES tasks(id, version) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS replays (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    task_version INTEGER NOT NULL,
    requested_runs INTEGER NOT NULL,
    manifest_verified INTEGER NOT NULL,
    normalized_match INTEGER NOT NULL,
    result_hash TEXT NOT NULL REFERENCES artifacts(sha256) ON DELETE RESTRICT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (task_id, task_version) REFERENCES tasks(id, version) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS experiments (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    status TEXT NOT NULL,
    report_hash TEXT NOT NULL REFERENCES artifacts(sha256) ON DELETE RESTRICT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    stage TEXT NOT NULL,
    status TEXT NOT NULL,
    message TEXT NOT NULL,
    metadata_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE IF NOT EXISTS idempotency_keys (
    scope TEXT NOT NULL,
    key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    response_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (scope, key)
);

CREATE INDEX IF NOT EXISTS idx_tasks_run_state ON tasks(run_id, state);
CREATE INDEX IF NOT EXISTS idx_tasks_family ON tasks(family_id);
CREATE INDEX IF NOT EXISTS idx_jobs_state_lease ON jobs(state, lease_until);
CREATE INDEX IF NOT EXISTS idx_findings_task ON quality_findings(task_id, task_version);
CREATE INDEX IF NOT EXISTS idx_mutations_task ON mutations(task_id, task_version);
CREATE INDEX IF NOT EXISTS idx_evaluations_task ON evaluations(task_id, task_version);
"""

MIGRATIONS: tuple[tuple[int, str], ...] = ((1, MIGRATION_V1_SQL),)


class Database:
    """SQLite database handle with WAL journal mode and strict foreign keys."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.apply_migrations()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        return conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            yield conn
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise
        finally:
            conn.close()

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()

    def apply_migrations(self) -> list[int]:
        applied_now: list[int] = []
        with self.transaction() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);"
            )
            rows = conn.execute("SELECT version FROM schema_migrations;").fetchall()
            already = {int(row["version"]) for row in rows}
            for version, sql in MIGRATIONS:
                if version in already:
                    continue
                for statement in sql.split(";"):
                    stmt = statement.strip()
                    if stmt:
                        conn.execute(stmt + ";")
                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?);",
                    (version, utc_now_iso()),
                )
                applied_now.append(version)
        return applied_now

    def ping(self) -> bool:
        with self.read() as conn:
            row = conn.execute("SELECT 1 AS ok;").fetchone()
            return bool(row and row["ok"] == 1)
