"""Explicit unit tests for T35 (budget exhaustion, cancel, expired lease recovery) and T38 (missing/noisy perf)."""

from __future__ import annotations

from pathlib import Path

import pytest

from forgebench.domain.errors import ErrorCode, ForgeBenchError
from forgebench.domain.models import TaskCategory, TaskContract
from forgebench.domain.policy import load_policy
from forgebench.evaluation.candidate import run_performance_workload
from forgebench.model_gateway import ModelBudget
from forgebench.persistence.db import Database
from forgebench.persistence.queue import JobQueue

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_t35_budget_exhaustion_and_expired_lease_recovery(tmp_path: Path) -> None:
    # 1. Budget ceiling stops generation cleanly with BUDGET_EXHAUSTED.
    budget = ModelBudget(max_tokens=500, max_cost_usd=1.0, max_calls=2)
    budget.consume(200, 100, 0.1)
    with pytest.raises(ForgeBenchError) as exc_info:
        budget.consume(300, 100, 0.1)
    assert exc_info.value.code == ErrorCode.BUDGET_EXHAUSTED

    # 2. Expired RUNNING job lease is automatically recovered to QUEUED for retry, and FAILED after max_attempts.
    db = Database(tmp_path / "lease.sqlite3")
    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO repositories (id, name, canonical_source, source_kind, commit_sha, tree_hash,
                                      license, adapter, source_roots_json, import_status, created_at)
            VALUES ('r1', 'shop', '/tmp/s', 'local_git', 'abc1234', 't1', 'MIT', 'python', '["src"]', 'READY', '2026-01-01T00:00:00Z');
            """
        )
        conn.execute(
            """
            INSERT INTO runs (id, repository_id, config_hash, config_json, policy_id, policy_hash,
                              state, budget_json, usage_json, created_at, updated_at)
            VALUES ('run1', 'r1', 'c', '{}', 'p', 'ph', 'RUNNING', '{}', '{}', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            """
        )
    queue = JobQueue(db)
    jid = queue.enqueue(step="validate", payload={"k": 1}, run_id="run1", max_attempts=2)
    first = queue.claim_next(worker_id="w-crashed", lease_seconds=60)
    assert first is not None and first["id"] == jid and first["attempt"] == 1

    # Simulate crashed worker whose lease expired in the past.
    with db.transaction() as conn:
        conn.execute(
            "UPDATE jobs SET lease_until = '2020-01-01T00:00:00Z' WHERE id = ?;",
            (jid,),
        )

    recovered = queue.claim_next(worker_id="w-healthy", lease_seconds=60)
    assert recovered is not None and recovered["id"] == jid and recovered["attempt"] == 2

    # Cancel terminates remaining jobs cleanly.
    cancelled_count = queue.cancel_for_run("run1")
    assert cancelled_count == 1
    assert queue.claim_next(worker_id="w-healthy") is None


def test_t38_missing_performance_workload_reports_not_applicable_never_zero(tmp_path: Path) -> None:
    policy = load_policy(REPO_ROOT / "policies/default.yaml")
    contract = TaskContract(
        family_id="no-perf",
        category=TaskCategory.FEATURE,
        base_commit="abcdef1",
        objective="Task without performance workload",
        allowed_paths=["src/a.py"],
        requirements=[
            {
                "id": "R01",
                "priority": "mandatory",
                "behavior": "Compute value cleanly without perf workload.",
                "oracle": "return value",
                "evidence": ["src/a.py:f"],
            }
        ],
        quality_policy=policy.policy_hash(),
    )
    summary = run_performance_workload(
        base_dir=tmp_path,
        ref_patch="",
        candidate_patch="",
        contract=contract,
        policy=policy,
    )
    assert summary.applicable is False
    assert summary.status == "not_applicable"
    assert summary.slowdown_ratio is None
    assert summary.candidate_median_ms is None


def test_experiment_csv_and_jsonl_export(tmp_path: Path) -> None:
    import csv
    import json

    from forgebench.evaluation.experiments import write_experiment_exports

    sample_report: dict[str, object] = {
        "id": "exp-test-1",
        "kind": "E4",
        "results": {
            "candidates": [
                {"agent": "clean", "clean_solve": True, "composite_score": 96.5},
                {"agent": "bloated", "clean_solve": False, "composite_score": 68.0},
            ]
        },
    }
    exported = write_experiment_exports(sample_report, tmp_path / "out")
    assert Path(exported["json"]).is_file()
    lines = Path(exported["jsonl"]).read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0])["agent"] == "clean"
    with Path(exported["csv"]).open(encoding="utf-8") as cf:
        rows = list(csv.DictReader(cf))
    assert len(rows) == 2
    assert rows[1]["agent"] == "bloated"
