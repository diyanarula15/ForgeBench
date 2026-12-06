"""Behavioral unit tests verifying all audit remediations and algorithmic upgrades."""

from __future__ import annotations

import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from forgebench.config import load_settings
from forgebench.domain.errors import ErrorCode, ForgeBenchError
from forgebench.domain.models import (
    DifficultyEstimate,
    EnvironmentSpec,
    ExecutionReport,
    GateStatus,
    IsolationMode,
    MutantRecord,
    MutantStatus,
    RequirementSpec,
    RunState,
    TaskCategory,
    TaskContract,
    TestCaseOutcome,
    utc_now_iso,
)
from forgebench.domain.policy import load_policy
from forgebench.evaluation.calibration import create_identifier_renamed_repo, fit_irt_calibration
from forgebench.evaluation.mutation import (
    _probe_surviving_mutant_differential,
    generate_ast_structural_mutants,
)
from forgebench.evaluation.runner_client import RunnerClient
from forgebench.evaluation.validator import check_g06_fairness, check_g07_traceability
from forgebench.factory.diversity import (
    check_g11_diversity,
    compute_task_fingerprint,
    compute_vendi_score,
)
from forgebench.factory.opportunities import select_opportunities
from forgebench.factory.pipeline import _resolve_live_agreement_voting
from forgebench.model_gateway import (
    AuditorOutput,
    FileEdit,
    ModelBudget,
    ModelClient,
    TestSuiteOutput,
    _compile_file_edits_to_diff,
)
from forgebench.persistence.artifacts import ArtifactStore
from forgebench.persistence.db import Database
from forgebench.repository.graph import analyze_repository, extract_symbol_scoped_source
from forgebench.service import ApplicationService
from runner.protocol import ResourceLimits

REPO_ROOT = Path(__file__).resolve().parents[2]


def _sample_contract(
    *,
    family_id: str = "checkout-promotions",
    objective: str = "Apply promotion codes during checkout and reject expired codes.",
    behavior: str = "Valid promotion code reduces cart subtotal and rejects expired codes during checkout.",
    oracle: str = "checkout_total",
    allowed_paths: list[str] | None = None,
    evidence: list[str] | None = None,
) -> TaskContract:
    return TaskContract(
        family_id=family_id,
        category=TaskCategory.FEATURE,
        difficulty_estimate=DifficultyEstimate.MEDIUM,
        base_commit="0" * 40,
        quality_policy="forgebench-pilot-v1",
        objective=objective,
        allowed_paths=allowed_paths or ["src/shop/pricing.py", "src/shop/checkout.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior=behavior,
                oracle=oracle,
                evidence=evidence or ["src/shop/pricing.py:calculate_total"],
            )
        ],
    )


def test_g11_catches_reworded_behavioral_dna_duplicate_and_vendi_score_measures_diversity() -> None:
    policy = load_policy(REPO_ROOT / "policies/default.yaml")
    ref_patch = (
        "--- a/src/shop/pricing.py\n"
        "+++ b/src/shop/pricing.py\n"
        "@@ -10,1 +10,5 @@\n"
        "+def calculate_total(subtotal, code=None):\n"
        "+    if code and code.expired:\n"
        "+        raise ValueError('expired')\n"
        "+    return subtotal - (subtotal // 10 if code else 0)\n"
    )
    orig = _sample_contract()
    fp_orig = compute_task_fingerprint("t1", orig, reference_patch=ref_patch)

    # 1. Reworded duplicate with the SAME family_id is caught pre-reference.
    same_fam = _sample_contract(
        family_id="checkout-promotions",
        objective="Apply arbitrary rebate keys during sale and decline stale keys.",
        behavior="Active rebate key lowers cart amount and declines stale keys.",
        oracle="sale_net_amount",
    )
    g11_same = check_g11_diversity(compute_task_fingerprint("t2", same_fam), [fp_orig], policy)
    assert g11_same.status == GateStatus.FAIL

    # 2. Completely different English vocabulary AND brand-new family_id is caught by Behavioral Task DNA
    #    (AST diff shape + touched line buckets) without any hardcoded synonym list.
    reworded_new_fam = _sample_contract(
        family_id="loyalty-token-markdown-v9",
        objective="Honor seasonal loyalty tokens at register and block stale tokens.",
        behavior="Active loyalty token trims invoice balance and blocks stale tokens.",
        oracle="register_net_balance",
    )
    fp_reworded_dna = compute_task_fingerprint("t3", reworded_new_fam, reference_patch=ref_patch)
    g11_dna = check_g11_diversity(fp_reworded_dna, [fp_orig], policy)
    assert g11_dna.status == GateStatus.FAIL

    # 3. Genuinely distinct task on the SAME symbol with different patch DNA passes cleanly.
    same_sym_distinct_patch = (
        "--- a/src/shop/pricing.py\n"
        "+++ b/src/shop/pricing.py\n"
        "@@ -80,1 +80,3 @@\n"
        "+def round_tax(cents):\n"
        "+    return (cents + 50) // 100\n"
    )
    same_sym_distinct = _sample_contract(
        family_id="tax-rounding-rule",
        objective="Round regional VAT cents to nearest whole dollar in calculate_total.",
        behavior="Regional VAT rounds half-up to integer dollar boundaries.",
        oracle="tax_rounded_cents",
    )
    fp_same_sym_distinct = compute_task_fingerprint(
        "t4", same_sym_distinct, reference_patch=same_sym_distinct_patch
    )
    assert check_g11_diversity(fp_same_sym_distinct, [fp_orig], policy).status == GateStatus.PASS

    # 4. Different category/module passes and yields higher Vendi Score than a behavioral clone.
    distinct = TaskContract(
        family_id="inventory-restock-audit",
        category=TaskCategory.PERSISTENCE,
        difficulty_estimate=DifficultyEstimate.MEDIUM,
        base_commit="0" * 40,
        quality_policy="forgebench-pilot-v1",
        objective="Persist restock ledger snapshots in sqlite store.",
        allowed_paths=["src/shop/store.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior="Serialize inventory ledger to deterministic JSON.",
                oracle="store.export_ledger",
                evidence=["src/shop/store.py:InventoryStore"],
            )
        ],
    )
    fp_distinct = compute_task_fingerprint("t5", distinct)
    assert check_g11_diversity(fp_distinct, [fp_orig], policy).status == GateStatus.PASS

    vs_distinct = compute_vendi_score([fp_orig, fp_distinct])
    vs_dup = compute_vendi_score([fp_orig, fp_reworded_dna])
    assert float(str(vs_distinct["vendi_score"])) > float(str(vs_dup["vendi_score"]))


def test_g06_rejects_alpha_renamed_reference_b_but_accepts_structural_diversity() -> None:
    contract = _sample_contract()
    ref_a = (
        "--- a/src/shop/pricing.py\n"
        "+++ b/src/shop/pricing.py\n"
        "@@ -1,1 +1,4 @@\n"
        "+def apply_discount(subtotal, pct):\n"
        "+    reduction = (subtotal * pct) // 100\n"
        "+    return subtotal - reduction\n"
    )
    ref_b_renamed = (
        "--- a/src/shop/pricing.py\n"
        "+++ b/src/shop/pricing.py\n"
        "@@ -1,1 +1,4 @@\n"
        "+def apply_discount(amount, rate):\n"
        "+    cut = (amount * rate) // 100\n"
        "+    return amount - cut\n"
    )
    ref_b_structural = (
        "--- a/src/shop/pricing.py\n"
        "+++ b/src/shop/pricing.py\n"
        "@@ -1,1 +1,5 @@\n"
        "+def apply_discount(subtotal, pct):\n"
        "+    if pct <= 0:\n"
        "+        return subtotal\n"
        "+    return subtotal - int(subtotal * (pct / 100.0))\n"
    )
    g06_iso = check_g06_fairness(
        "def test_ok():\n    assert True\n", ref_a, ref_b_renamed, contract
    )
    assert g06_iso.status == GateStatus.FAIL
    assert g06_iso.details.get("ast_isomorphic") is True

    g06_diff = check_g06_fairness(
        "def test_ok():\n    assert True\n", ref_a, ref_b_structural, contract
    )
    assert g06_diff.status == GateStatus.PASS


def test_model_client_precall_budget_honest_cost_retry_after_ambiguous_edit_and_ast_filter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Pre-call budget blocks BEFORE sending HTTP request.
    called = {"count": 0}

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            called["count"] += 1
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            if called["count"] == 1:
                self.send_response(429)
                self.send_header("Retry-After", "0.05")
                self.end_headers()
                self.wfile.write(b'{"error":"rate_limit"}')
                return
            body = json.dumps(
                {
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {"approved": True, "notes": ["ok"], "recommended_removals": []}
                                )
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 20},
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            return None

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv("TEST_REMED_KEY", "ephemeral-tok")
        client = ModelClient(
            mode="live",
            provider="openai_compatible",
            model_name="m1",
            base_url=f"http://127.0.0.1:{port}/v1",
            api_key_env="TEST_REMED_KEY",
        )
        # Tiny budget rejected BEFORE any HTTP call.
        exhausted = ModelBudget(max_tokens=100, max_cost_usd=1.0, max_calls=1, used_calls=1)
        with pytest.raises(ForgeBenchError) as exc_b:
            client.generate(
                role="auditor",
                schema=AuditorOutput,
                allowed_context={"opportunity_id": "op-1"},
                budget=exhausted,
                request_id="req-budget",
            )
        assert exc_b.value.code == ErrorCode.BUDGET_EXHAUSTED
        assert called["count"] == 0

        # Retry-After honored & missing provider cost reported honestly as unavailable ($0.0, not fabricated).
        res = client.generate(
            role="auditor",
            schema=AuditorOutput,
            allowed_context={"opportunity_id": "op-1"},
            budget=ModelBudget(max_tokens=5000, max_cost_usd=1.0, max_calls=5),
            request_id="req-retry-after",
        )
        assert res.provenance.retry_count == 1
        assert res.provenance.cost_source == "unavailable"
        assert res.provenance.estimated_cost_usd == 0.0
    finally:
        server.shutdown()
        server.server_close()

    # 2. Ambiguous old_text fails closed instead of replacing first occurrence silently.
    (tmp_path / "dup.py").write_text("x = 1\ny = 2\nx = 1\n", encoding="utf-8")
    with pytest.raises(ForgeBenchError) as amb_exc:
        _compile_file_edits_to_diff(
            tmp_path, [FileEdit(path="dup.py", old_text="x = 1", new_text="x = 9")]
        )
    assert amb_exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    assert "ambiguous" in amb_exc.value.message.lower()

    # 3. AST test safety filter allows benign test string literals ("rm -rf") but blocks os.system().
    rec_client = ModelClient(mode="recorded")
    ok_suite = rec_client.validate_untrusted_output(
        {
            "test_path": "tests/test_cli.py",
            "test_code": 'def test_sanitizes_cmd():\n    cmd = "rm -rf /tmp/demo"\n    assert cmd.startswith("rm")\n',
            "trace_matrix": {"R01": ["test_sanitizes_cmd"]},
        },
        schema=TestSuiteOutput,
    )
    assert ok_suite.test_path == "tests/test_cli.py"

    with pytest.raises(ForgeBenchError) as bad_suite:
        rec_client.validate_untrusted_output(
            {
                "test_path": "tests/test_evil.py",
                "test_code": 'import os\ndef test_evil():\n    os.system("id")\n',
                "trace_matrix": {"R01": ["test_evil"]},
            },
            schema=TestSuiteOutput,
        )
    assert bad_suite.value.code == ErrorCode.MODEL_SCHEMA_INVALID

    # 4. Recorded auditor actually inspects blocking findings & identical refs instead of blindly approving.
    aud_bad = rec_client.generate(
        role="auditor",
        schema=AuditorOutput,
        allowed_context={
            "opportunity_id": "op-1",
            "reference_a_patch": "same",
            "reference_b_patch": "same",
            "findings": [{"rule_id": "CQ25", "severity": "block"}],
        },
        budget=ModelBudget(),
        request_id="req-aud-bad",
    )
    assert aud_bad.output.approved is False
    assert aud_bad.provenance.tokens_in != 400


def test_safe_default_sandbox_https_docker_enforcement_and_stale_run_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fixtures.materialize import materialize_fixture_repo
    from forgebench.api.app import CreateRunBody
    from forgebench.cli import build_parser
    from forgebench.evaluation.bundle import build_task_certificate
    from forgebench.factory.pipeline import FactoryRunConfig
    from runner.executor import RestrictedRunner
    from runner.protocol import ExecutionRequest

    monkeypatch.delenv("FORGEBENCH_RUNNER_MODE", raising=False)
    s_rec = load_settings(workspace_root=REPO_ROOT, data_dir=tmp_path / "d1", model_mode="recorded")
    assert s_rec.runner_mode == IsolationMode.TRUSTED_LOCAL_SUBPROCESS
    s_live = load_settings(workspace_root=REPO_ROOT, data_dir=tmp_path / "d2", model_mode="live")
    assert s_live.runner_mode == IsolationMode.DOCKER_VM_ISOLATED

    # Refuses to mislabel plain pytest execution as process_isolated_oracle when no external_oracle_script is set.
    with pytest.raises(ForgeBenchError) as oracle_exc:
        RestrictedRunner().execute(
            ExecutionRequest(
                snapshot_dir=tmp_path,
                test_argv=[str(REPO_ROOT / ".venv/bin/python"), "-m", "pytest"],
                isolation_mode=IsolationMode.PROCESS_ISOLATED_ORACLE,
            )
        )
    assert oracle_exc.value.code == ErrorCode.INVALID_INPUT

    # Lower-assurance certificate limitation warning ALWAYS fires for lower_assurance_trusted_local.
    cert = build_task_certificate(
        task_id="t-warn",
        task_version=1,
        family_id="demo",
        repository_id="r1",
        base_commit="0" * 40,
        policy_id="forgebench-pilot-v1",
        policy_hash="0" * 64,
        assurance_level="lower_assurance_trusted_local",
        isolation_mode=IsolationMode.TRUSTED_LOCAL_SUBPROCESS,
        gates=[],
        mandatory_coverage=1.0,
        mutation_summary={},
        reference_volumes=[10],
        artifact_hashes={},
    )
    assert any("lower_assurance_trusted_local" in item for item in cert.limitations)

    # CLI and API both expose concurrency cleanly.
    assert (
        build_parser().parse_args(["generate", "--repo", "r1", "--concurrency", "3"]).concurrency
        == 3
    )
    assert CreateRunBody(repository_id="r1", concurrency=3).concurrency == 3

    # Case 1: Exhausted attempt (2/2) + expired lease recovers to FAILED.
    svc = ApplicationService(settings=s_rec)
    shop_dir, _ = materialize_fixture_repo(
        REPO_ROOT / "fixtures/repos/shop_api", tmp_path / "shop_recovery"
    )
    imp = svc.import_repository(str(shop_dir))
    repo_dict = imp["repository"]
    assert isinstance(repo_dict, dict)
    repo_id = str(repo_dict["id"])
    now = utc_now_iso()
    with svc.db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO runs (
                id, repository_id, config_json, config_hash, policy_id, policy_hash, state,
                budget_json, usage_json, created_at, updated_at
            ) VALUES ('run-stuck', ?, '{}', 'cfghash', 'p1', 'h1', ?, '{}', '{}', ?, ?);
            """,
            (repo_id, RunState.RUNNING.value, now, now),
        )
        conn.execute(
            """
            INSERT INTO jobs (
                id, run_id, step, payload_json, attempt, max_attempts,
                state, lease_owner, lease_until, created_at, updated_at
            ) VALUES ('job-stuck', 'run-stuck', 'factory_run', '{}', 2, 2, 'RUNNING', 'dead-worker', '2020-01-01T00:00:00Z', ?, ?);
            """,
            (now, now),
        )

    recovered = svc.recover_stale_runs(auto_resume=False)
    assert any(
        r["run_id"] == "run-stuck" and r["state"] == RunState.FAILED.value for r in recovered
    )
    assert svc.get_run("run-stuck")["state"] == RunState.FAILED.value

    # Case 2: Interrupted 1st-attempt run (attempt=1, max_attempts=2) with a DEAD worker PID
    #         STILL WITHIN ITS 2-MINUTE LEASE ('2099-01-01T00:00:00Z') is immediately recovered on
    #         server restart, picked up from QUEUED, and executed to COMPLETED!
    resume_cfg = FactoryRunConfig(
        repository_id=repo_id,
        count=1,
        categories=[TaskCategory.FEATURE],
        seed=42,
        replay_runs=1,
        enable_mutation=False,
        enable_quality=False,
    )
    with svc.db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO runs (
                id, repository_id, config_json, config_hash, policy_id, policy_hash, state,
                budget_json, usage_json, created_at, updated_at
            ) VALUES ('run-resume', ?, ?, 'cfghash2', 'forgebench-pilot-v1', 'h2', ?, '{}', '{}', ?, ?);
            """,
            (repo_id, resume_cfg.model_dump_json(), RunState.RUNNING.value, now, now),
        )
        conn.execute(
            """
            INSERT INTO jobs (
                id, run_id, step, payload_json, attempt, max_attempts,
                state, lease_owner, lease_until, created_at, updated_at
            ) VALUES (
                'job-resume', 'run-resume', 'factory_run', '{"run_id":"run-resume"}',
                1, 2, 'RUNNING', 'worker-999999-deadbeef', '2099-01-01T00:00:00Z', ?, ?
            );
            """,
            (now, now),
        )

    restarted_svc = ApplicationService(settings=s_rec)
    restarted_svc.wait_for_recovered_runs(timeout=90.0)
    resumed_run = restarted_svc.get_run("run-resume")
    assert resumed_run["state"] == RunState.COMPLETED.value
    with restarted_svc.db.read() as conn:
        jrow = conn.execute("SELECT state, attempt FROM jobs WHERE id = 'job-resume';").fetchone()
    assert jrow is not None
    assert str(jrow["state"]) == "COMPLETED"
    assert int(jrow["attempt"]) == 2


def test_symbol_scoped_source_preserves_middle_of_large_file(tmp_path: Path) -> None:
    lines = ["import math\n"]
    for i in range(120):
        lines.append(f"def helper_{i}(x: int) -> int:\n    return x + {i}\n\n")
    target_block = "def middle_target(value: int) -> int:\n    if value < 0:\n        return 0\n    return value * 2\n\n"
    lines.append(target_block)
    for i in range(120, 240):
        lines.append(f"def helper_{i}(x: int) -> int:\n    return x + {i}\n\n")
    big_src = "".join(lines)
    assert len(big_src) > 10000

    excerpt = extract_symbol_scoped_source(big_src, ["pkg/mod.py:middle_target"], max_chars=4000)
    assert "def middle_target(value: int) -> int:" in excerpt
    assert "return value * 2" in excerpt
    (tmp_path / "mod.py").write_text(big_src, encoding="utf-8")
    diff = _compile_file_edits_to_diff(
        tmp_path,
        [FileEdit(path="mod.py", old_text="    return value * 2", new_text="    return value * 3")],
    )
    assert "+    return value * 3" in diff


def test_git_history_and_static_gap_opportunity_discovery_is_seed_sensitive(tmp_path: Path) -> None:
    repo = tmp_path / "realrepo"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "benchmark").mkdir(parents=True)
    (repo / "benchmark" / "bench.py").write_text(
        "def run_bench(iters: int) -> int:\n    total = 0\n    for i in range(iters):\n        total += i\n    return total\n\n",
        encoding="utf-8",
    )
    (repo / "src" / "codec.py").write_text(
        "def encode_record(val: str) -> str:\n    # TODO: support escape sequences\n    return val.strip()\n\n"
        "def compute_score(items: list[int], scale: int) -> int:\n"
        "    total = 0\n    for x in items:\n        if x > 0:\n            total += x * scale\n"
        "        elif x < 0:\n            total -= x\n    return total\n\n"
        "def pending_feature(x: int) -> int:\n    raise NotImplementedError('pending')\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_codec.py").write_text(
        "from src.codec import encode_record\ndef test_encode():\n    assert encode_record(' hi ') == 'hi'\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "dev@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Dev"], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-q", "-m", "fix edge whitespace bug in encode_record"],
        check=True,
    )

    graph = analyze_repository(repo, ["src"])
    opps_a = select_opportunities(
        graph, count=5, seed=11, use_recorded_catalog=False, snapshot_dir=repo
    )
    opps_b = select_opportunities(
        graph, count=5, seed=99, use_recorded_catalog=False, snapshot_dir=repo
    )
    ids_a = [o.opportunity_id for o in opps_a]
    assert any(oid.startswith(("git-", "gap-")) for oid in ids_a)
    assert any("notimpl" in oid or "todo" in oid or "asym" in oid or "git-" in oid for oid in ids_a)
    assert [o.opportunity_id for o in opps_a] != [o.opportunity_id for o in opps_b]
    assert all("benchmark/" not in p for o in opps_a for p in o.target_paths)


def test_codet_agreement_voting_prunes_noisy_holdout_but_quarantines_ambiguity() -> None:
    contract = _sample_contract()
    ref_a = "--- a/m.py\n+++ b/m.py\n@@ -1 +1 @@\n-return 0\n+return x + 1\n"
    ref_b = "--- a/m.py\n+++ b/m.py\n@@ -1 +1 @@\n-return 0\n+val = x\n+return val + 1 if val >= 0 else 1\n"
    holdout_code = (
        "def test_h1():\n    assert True\n\n"
        "def test_h2():\n    assert True\n\n"
        "def test_h_noisy():\n    assert False\n"
    )
    ok_vis = ExecutionReport(
        execution_id="v1",
        isolation_mode=IsolationMode.PROCESS_ISOLATED_ORACLE,
        assurance_label="ok",
        exit_code=0,
        duration_seconds=0.1,
        collected_count=1,
        passed_count=1,
        failed_count=0,
        skipped_count=0,
        error_count=0,
        test_outcomes=[TestCaseOutcome(node_id="t.py::test_v1", outcome="passed")],
    )
    reg_ok = ok_vis
    # Case 1: Both distinct refs pass h1 & h2, both fail noisy h3 -> prune h3 cleanly.
    hold_unanimous_noisy = ExecutionReport(
        execution_id="h1",
        isolation_mode=IsolationMode.PROCESS_ISOLATED_ORACLE,
        assurance_label="ok",
        exit_code=1,
        duration_seconds=0.1,
        collected_count=3,
        passed_count=2,
        failed_count=1,
        skipped_count=0,
        error_count=0,
        test_outcomes=[
            TestCaseOutcome(node_id="h.py::test_h1", outcome="passed"),
            TestCaseOutcome(node_id="h.py::test_h2", outcome="passed"),
            TestCaseOutcome(
                node_id="h.py::test_h_noisy",
                outcome="failed",
                message="AssertionError: Regex pattern did not match. Expected regex: 'Invalid statement'",
            ),
        ],
    )
    sel, pruned, dropped, info = _resolve_live_agreement_voting(
        candidate_refs={"reference_a": ref_a, "reference_b": ref_b},
        ref_results={
            "reference_a": {"visible": (ok_vis, "v"), "holdout": (hold_unanimous_noisy, "h")},
            "reference_b": {"visible": (ok_vis, "v"), "holdout": (hold_unanimous_noisy, "h")},
        },
        ref_reg_results={"reference_a": (reg_ok, "r"), "reference_b": (reg_ok, "r")},
        holdout_test_code=holdout_code,
        qa_test_code="def test_v1():\n    assert True\n",
        contract=contract,
        baseline_test_ids=["t.py::test_v1"],
    )
    assert sel == ["reference_a", "reference_b"]
    assert dropped == ["test_h_noisy"]
    assert pruned is not None and "test_h_noisy" not in pruned and "test_h1" in pruned

    # Case 2: Ref A passes h_noisy while Ref B fails h_noisy -> genuine ambiguity -> QUARANTINE.
    hold_all_pass = ExecutionReport(
        execution_id="h2",
        isolation_mode=IsolationMode.PROCESS_ISOLATED_ORACLE,
        assurance_label="ok",
        exit_code=0,
        duration_seconds=0.1,
        collected_count=3,
        passed_count=3,
        failed_count=0,
        skipped_count=0,
        error_count=0,
        test_outcomes=[
            TestCaseOutcome(node_id="h.py::test_h1", outcome="passed"),
            TestCaseOutcome(node_id="h.py::test_h2", outcome="passed"),
            TestCaseOutcome(node_id="h.py::test_h_noisy", outcome="passed"),
        ],
    )
    sel2, pruned2, dropped2, info2 = _resolve_live_agreement_voting(
        candidate_refs={"reference_a": ref_a, "reference_b": ref_b},
        ref_results={
            "reference_a": {"visible": (ok_vis, "v"), "holdout": (hold_all_pass, "h")},
            "reference_b": {"visible": (ok_vis, "v"), "holdout": (hold_unanimous_noisy, "h")},
        },
        ref_reg_results={"reference_a": (reg_ok, "r"), "reference_b": (reg_ok, "r")},
        holdout_test_code=holdout_code,
        qa_test_code="def test_v1():\n    assert True\n",
        contract=contract,
        baseline_test_ids=["t.py::test_v1"],
    )
    assert sel2 == []
    assert info2["decision"] == "quarantined_reference_disagreement"
    justs = info.get("pruning_justifications")
    assert isinstance(justs, list) and len(justs) == 1
    assert justs[0]["test_name"] == "test_h_noisy"

    # Case 3: Both refs fail a legitimate behavioral assertion (shared bug, NOT brittle regex) -> MUST NOT PRUNE!
    hold_shared_bug = ExecutionReport(
        execution_id="h3",
        isolation_mode=IsolationMode.PROCESS_ISOLATED_ORACLE,
        assurance_label="ok",
        exit_code=1,
        duration_seconds=0.1,
        collected_count=3,
        passed_count=2,
        failed_count=1,
        skipped_count=0,
        error_count=0,
        test_outcomes=[
            TestCaseOutcome(node_id="h.py::test_h1", outcome="passed"),
            TestCaseOutcome(node_id="h.py::test_h2", outcome="passed"),
            TestCaseOutcome(
                node_id="h.py::test_h_noisy",
                outcome="failed",
                message="AssertionError: assert 90 == 85",
            ),
        ],
    )
    sel3, pruned3, dropped3, info3 = _resolve_live_agreement_voting(
        candidate_refs={"reference_a": ref_a, "reference_b": ref_b},
        ref_results={
            "reference_a": {"visible": (ok_vis, "v"), "holdout": (hold_shared_bug, "h")},
            "reference_b": {"visible": (ok_vis, "v"), "holdout": (hold_shared_bug, "h")},
        },
        ref_reg_results={"reference_a": (reg_ok, "r"), "reference_b": (reg_ok, "r")},
        holdout_test_code=holdout_code,
        qa_test_code="def test_v1():\n    assert True\n",
        contract=contract,
        baseline_test_ids=["t.py::test_v1"],
    )
    assert sel3 == []
    assert dropped3 == []
    assert pruned3 is None
    assert info3["decision"] == "quarantined_unjustified_holdout_failure"


def test_mutation_attribution_differential_counterexample_and_execution_backed_g07(
    tmp_path: Path,
) -> None:
    (tmp_path / "calc.py").write_text(
        "def clamp_positive(n: int) -> int:\n"
        "    if n < 0:\n"
        "        return 0\n"
        "    return n + 1\n\n"
        "def is_even_flag(n: int) -> bool:\n"
        "    return n % 2 == 0\n",
        encoding="utf-8",
    )
    patch = (
        "--- a/calc.py\n+++ b/calc.py\n@@ -0,0 +1,7 @@\n"
        "+def clamp_positive(n: int) -> int:\n"
        "+    if n < 0:\n"
        "+        return 0\n"
        "+    return n + 1\n"
        "+\n"
        "+def is_even_flag(n: int) -> bool:\n"
        "+    return n % 2 == 0\n"
    )
    contract = TaskContract(
        family_id="calc-ops",
        category=TaskCategory.FEATURE,
        difficulty_estimate=DifficultyEstimate.EASY,
        base_commit="0" * 40,
        quality_policy="forgebench-pilot-v1",
        objective="Implement clamp_positive and is_even_flag",
        allowed_paths=["calc.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior="clamp_positive clamps negative integers to 0 and increments non-negative values.",
                oracle="clamp_positive",
                evidence=["calc.py:clamp_positive"],
            ),
            RequirementSpec(
                id="R02",
                priority="mandatory",
                behavior="is_even_flag returns True iff integer is even.",
                oracle="is_even_flag",
                evidence=["calc.py:is_even_flag"],
            ),
        ],
    )
    cands = generate_ast_structural_mutants(tmp_path, patch, contract, max_mutants=12)
    req_ids = {c.requirement_id for c in cands}
    assert req_ids == {"R01", "R02"}
    assert len({c.operator_name for c in cands}) >= 5

    # Differential Hypothesis probe finds concrete counterexample & synthesizes a zero-LLM test.
    db = Database(tmp_path / "db.sqlite3")
    art = ArtifactStore(tmp_path / "art", db)
    rc = RunnerClient(db, art, default_mode=IsolationMode.TRUSTED_LOCAL_SUBPROCESS)
    env = EnvironmentSpec(
        id="env1",
        repository_id="repo1",
        adapter_version="python_pytest_v1",
        python_version="3.12",
        platform="test",
        lock_hash="h",
        test_argv=[str(REPO_ROOT / ".venv/bin/python"), "-m", "pytest"],
        isolation_mode=IsolationMode.TRUSTED_LOCAL_SUBPROCESS,
        assurance_label="lower_assurance_trusted_local",
        limits={},
        baseline_passed=True,
        baseline_test_ids=[],
        baseline_report_hash="0" * 64,
        created_at=utc_now_iso(),
    )
    target_cand = next(c for c in cands if c.enclosing_function == "clamp_positive")
    verdict, witness, synth_test = _probe_surviving_mutant_differential(
        patched_dir=tmp_path,
        cand=target_cand,
        env_spec=env,
        runner_client=rc,
        limits=ResourceLimits(timeout_seconds=10),
    )
    assert verdict == "counterexample"
    assert witness and "clamp_positive" in witness
    assert synth_test and "def test_arena_diff_" in synth_test

    # Execution-backed G07 rejects self-reported trace map when mapped test did NOT kill R01 mutant.
    vis_rep = ExecutionReport(
        execution_id="e1",
        isolation_mode=IsolationMode.PROCESS_ISOLATED_ORACLE,
        assurance_label="ok",
        exit_code=0,
        duration_seconds=0.1,
        collected_count=2,
        passed_count=2,
        failed_count=0,
        skipped_count=0,
        error_count=0,
        test_outcomes=[
            TestCaseOutcome(node_id="test_c.py::test_r1", outcome="passed"),
            TestCaseOutcome(node_id="test_c.py::test_r2", outcome="passed"),
        ],
    )
    qa_code = "def test_r1():\n    assert 1 == 1\ndef test_r2():\n    assert 2 == 2\n"
    m_rec = MutantRecord(
        id="m1",
        task_id="t1",
        task_version=1,
        operator_kind="structural",
        operator_name="arith_add_sub",
        requirement_id="R01",
        path="calc.py",
        line_start=4,
        description="d",
        patch_hash="h",
        status=MutantStatus.KILLED,
        eligible=True,
        killing_tests=["test_c.py::test_r2"],  # Killed ONLY by test_r2, NOT test_r1!
    )
    g07_mis = check_g07_traceability(
        contract, qa_code, {"R01": ["test_r1"], "R02": ["test_r2"]}, vis_rep, "vh", mutants=[m_rec]
    )
    assert g07_mis.status == GateStatus.FAIL
    assert g07_mis.details["unverified_by_mutation"] == ["R01"]


def test_irt_calibration_and_renamed_repo_memorization_control(tmp_path: Path) -> None:
    irt = fit_irt_calibration(
        {
            "strong_model": {
                "easy_task": True,
                "mid_task": True,
                "hard_task": True,
                "trivial_task": True,
            },
            "medium_model": {
                "easy_task": True,
                "mid_task": True,
                "hard_task": False,
                "trivial_task": True,
            },
            "weak_model": {
                "easy_task": True,
                "mid_task": False,
                "hard_task": False,
                "trivial_task": True,
            },
        }
    )
    models = irt["models"]
    tasks = irt["tasks"]
    assert isinstance(models, dict) and isinstance(tasks, dict)
    assert float(models["strong_model"]["ability_theta"]) > float(
        models["weak_model"]["ability_theta"]
    )
    assert float(tasks["hard_task"]["difficulty_beta"]) > float(
        tasks["easy_task"]["difficulty_beta"]
    )
    non_sep = irt["non_separating_tasks"]
    sep = irt["separating_tasks"]
    assert isinstance(non_sep, list) and "trivial_task" in non_sep
    assert isinstance(sep, list) and "mid_task" in sep
    assert irt["statistical_reliability"] == "preliminary_insufficient_sample"

    # Renamed-repo memorization control keeps upstream tests passing after renaming public identifiers.
    src_repo = tmp_path / "orig"
    (src_repo / "pkg").mkdir(parents=True)
    (src_repo / "tests").mkdir(parents=True)
    (src_repo / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (src_repo / "pkg" / "mathops.py").write_text(
        "def compute_bonus(price: int) -> int:\n    return price + 5\n", encoding="utf-8"
    )
    (src_repo / "tests" / "test_mathops.py").write_text(
        "from pkg.mathops import compute_bonus\ndef test_bonus():\n    assert compute_bonus(10) == 15\n",
        encoding="utf-8",
    )
    renamed_dir = tmp_path / "renamed"
    info = create_identifier_renamed_repo(src_repo, renamed_dir)
    renamed = info["renamed_symbols"]
    assert isinstance(renamed, dict) and "compute_bonus" in renamed
    assert (
        "compute_bonus"
        not in (renamed_dir / "pkg" / "mathops.py").read_text(encoding="utf-8").split("fb_ctrl_")[0]
    )
    proc = subprocess.run(
        [str(REPO_ROOT / ".venv/bin/python"), "-m", "pytest", "-q"],
        cwd=str(renamed_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_differential_probe_never_marks_real_object_input_bug_as_equivalent(
    tmp_path: Path,
) -> None:
    """Regression for count_bulk(items, threshold) >= -> >: crashing primitive probe must NEVER mark EQUIVALENT."""
    from forgebench.evaluation.mutation import (
        check_g08_strength,
        evaluate_mutants,
        summarize_mutation_records,
    )

    repo = tmp_path / "bulk_repo"
    repo.mkdir()
    (repo / "bulk.py").write_text(
        "class Item:\n"
        "    def __init__(self, quantity: int) -> None:\n"
        "        self.quantity = quantity\n",
        encoding="utf-8",
    )
    ref_patch = (
        "--- a/bulk.py\n"
        "+++ b/bulk.py\n"
        "@@ -1,3 +1,6 @@\n"
        " class Item:\n"
        "     def __init__(self, quantity: int) -> None:\n"
        "         self.quantity = quantity\n"
        "+\n"
        "+def count_bulk(items, threshold):\n"
        "+    return sum(1 for item in items if item.quantity >= threshold)\n"
    )
    weak_test = (
        "from bulk import Item, count_bulk\n\n"
        "def test_bulk_non_boundary():\n"
        "    assert count_bulk([Item(5), Item(1)], 3) == 1\n"
    )
    contract = TaskContract(
        family_id="bulk-counter",
        category=TaskCategory.FEATURE,
        difficulty_estimate=DifficultyEstimate.EASY,
        base_commit="0" * 40,
        quality_policy="forgebench-pilot-v1",
        objective="Count items whose quantity is at least threshold.",
        allowed_paths=["bulk.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior="Items with quantity >= threshold are counted.",
                oracle="count_bulk",
                evidence=["bulk.py:count_bulk"],
            )
        ],
    )
    policy = load_policy(REPO_ROOT / "policies/default.yaml")
    db = Database(tmp_path / "bulk.sqlite3")
    art = ArtifactStore(tmp_path / "bulk_art", db)
    now_bulk = utc_now_iso()
    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO repositories (
                id, name, canonical_source, source_kind, commit_sha, tree_hash,
                license, adapter, source_roots_json, import_status, created_at
            ) VALUES ('repo-bulk', 'bulk', '/tmp/bulk', 'local_git', '0000', '1111', 'MIT', 'python', '["."]', 'READY', ?);
            """,
            (now_bulk,),
        )
        conn.execute(
            """
            INSERT INTO environments (
                id, repository_id, adapter_version, python_version, platform,
                lock_hash, test_argv_json, isolation_mode, assurance_label,
                limits_json, baseline_passed, baseline_test_ids_json,
                baseline_report_hash, created_at
            ) VALUES (
                'env-bulk', 'repo-bulk', 'python_pytest_v1', '3.12', 'test',
                'h', '["python", "-m", "pytest"]', 'trusted_local_subprocess',
                'lower_assurance_trusted_local', '{}', 1, '[]', '0000', ?
            );
            """,
            (now_bulk,),
        )
        conn.execute(
            """
            INSERT INTO tasks (
                id, version, repository_id, family_id, category, difficulty_estimate,
                objective, contract_hash, state, assurance_level, policy_id, policy_hash,
                created_at, updated_at
            ) VALUES (
                't-bulk', 1, 'repo-bulk', 'bulk-counter', 'feature', 'easy',
                'Count bulk items', 'chash', 'VALIDATING', 'lower_assurance_trusted_local',
                'forgebench-pilot-v1', 'phash', ?, ?
            );
            """,
            (now_bulk, now_bulk),
        )
    rc = RunnerClient(db, art, default_mode=IsolationMode.TRUSTED_LOCAL_SUBPROCESS)
    env = EnvironmentSpec(
        id="env-bulk",
        repository_id="repo-bulk",
        adapter_version="python_pytest_v1",
        python_version="3.12",
        platform="test",
        lock_hash="h",
        test_argv=[str(REPO_ROOT / ".venv/bin/python"), "-m", "pytest"],
        isolation_mode=IsolationMode.TRUSTED_LOCAL_SUBPROCESS,
        assurance_label="lower_assurance_trusted_local",
        limits={},
        baseline_passed=True,
        baseline_test_ids=[],
        baseline_report_hash="0" * 64,
        created_at=utc_now_iso(),
    )
    records, _ = evaluate_mutants(
        task_id="t-bulk",
        task_version=1,
        base_snapshot_dir=repo,
        ref_a_patch=ref_patch,
        qa_test_path="test_bulk.py",
        qa_test_code=weak_test,
        env_spec=env,
        contract=contract,
        semantic_proposals=[],
        runner_client=rc,
        policy=policy,
        db=db,
        enable_differential_probe=True,
    )
    boundary_mutants = [r for r in records if r.operator_name == "boundary_gte_gt"]
    assert boundary_mutants, f"Expected boundary_gte_gt mutant in {records}"
    assert boundary_mutants[0].status == MutantStatus.SURVIVED
    assert boundary_mutants[0].eligible is True
    assert all(r.status != MutantStatus.EQUIVALENT for r in records)
    summary = summarize_mutation_records(records)
    assert int(str(summary["survived"])) >= 1
    g08 = check_g08_strength(records, policy)
    assert g08.status == GateStatus.FAIL


def test_runner_timeout_handles_macos_killpg_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression for macOS PermissionError from os.killpg when a test subprocess times out."""
    import os

    from runner.executor import RestrictedRunner
    from runner.protocol import ExecutionRequest

    snap = tmp_path / "slow_repo"
    snap.mkdir()
    (snap / "test_slow.py").write_text(
        "import time\n\ndef test_sleep():\n    time.sleep(10)\n",
        encoding="utf-8",
    )

    def _raise_perm(_pgid: int, _sig: int) -> None:
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(os, "killpg", _raise_perm)
    report = RestrictedRunner().execute(
        ExecutionRequest(
            snapshot_dir=snap,
            test_argv=[str(REPO_ROOT / ".venv/bin/python"), "-m", "pytest", "test_slow.py"],
            isolation_mode=IsolationMode.TRUSTED_LOCAL_SUBPROCESS,
            limits=ResourceLimits(timeout_seconds=1),
        )
    )
    assert report.timed_out is True
    assert report.exit_code == 124
    assert report.isolation_mode == IsolationMode.TRUSTED_LOCAL_SUBPROCESS
    assert report.assurance_label == "lower_assurance_trusted_local"


def test_yield_recovery_has_symbol_evidence_accepts_module_qualified_names(tmp_path: Path) -> None:
    """Module-qualified evidence matching file path passes while nonexistent or wrong-module refs fail."""
    pkg = tmp_path / "more_itertools"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "more.py").write_text(
        "def spy(iterable, n=1):\n    return [], iter(iterable)\n",
        encoding="utf-8",
    )
    graph = analyze_repository(tmp_path, ["."])
    assert graph.has_symbol_evidence("more_itertools/more.py:spy") is True
    assert graph.has_symbol_evidence("more_itertools/more.py:more_itertools.more.spy") is True
    assert graph.has_symbol_evidence("more_itertools/more.py:other_pkg.more.spy") is False
    assert graph.has_symbol_evidence("more_itertools/more.py:nonexistent_fn") is False
    assert graph.has_symbol_evidence("missing.py:spy") is False


def test_yield_recovery_extract_symbol_scoped_source_includes_line_window() -> None:
    """Line-number anchors (path:L<lineno>) remain verbatim even in large files."""
    body_lines = [f"def helper_{i}(x):\n    return x + {i}\n" for i in range(1, 220)]
    body_lines.insert(110, "# TODO: handle empty delimiter safely\nSENTINEL_MARKER = 748\n")
    src = "\n".join(body_lines)
    target_ln = next(
        idx for idx, line in enumerate(src.splitlines(), start=1) if "SENTINEL_MARKER = 748" in line
    )
    excerpt = extract_symbol_scoped_source(src, [f"pkg/mod.py:L{target_ln}"], max_chars=4500)
    assert "SENTINEL_MARKER = 748" in excerpt


def test_yield_recovery_compile_file_edits_includes_closest_verbatim_snippets(
    tmp_path: Path,
) -> None:
    """When old_text misses, safe_details returns verbatim candidate lines for repair retry."""
    (tmp_path / "app.py").write_text(
        "def compute_total(items, tax_rate=0.1):\n    return sum(items) * (1.0 + tax_rate)\n",
        encoding="utf-8",
    )
    with pytest.raises(ForgeBenchError) as exc_info:
        _compile_file_edits_to_diff(
            tmp_path,
            [
                FileEdit(
                    path="app.py",
                    old_text="def compute_total(items, tax_rate=0.2):",
                    new_text="def compute_total(items, tax_rate=0.15):",
                )
            ],
        )
    assert exc_info.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    snippets = exc_info.value.safe_details.get("closest_verbatim_snippets")
    assert isinstance(snippets, list)
    assert any("def compute_total(items, tax_rate=0.1):" in str(s) for s in snippets)


def test_yield_recovery_model_client_escalates_on_schema_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Selective escalation switches to escalation_model on retry and records actual model name."""
    seen_models: list[str] = []

    class _EscalationHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            model_used = str(payload.get("model", ""))
            seen_models.append(model_used)
            if len(seen_models) == 1:
                content = json.dumps({"unexpected_field": True})
            else:
                content = json.dumps(
                    {
                        "approved": True,
                        "notes": ["Verified clean contract and tests."],
                        "recommended_removals": [],
                    }
                )
            resp = {
                "choices": [{"message": {"content": content}}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 12},
            }
            body = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    monkeypatch.setenv("TEST_ESCALATION_KEY", "dummy-local-key")
    server = HTTPServer(("127.0.0.1", 0), _EscalationHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = ModelClient(
            mode="live",
            provider="openai_compatible",
            model_name="cheap-worker",
            escalation_model="strong-reasoner",
            base_url=f"http://127.0.0.1:{port}",
            api_key_env="TEST_ESCALATION_KEY",
        )
        budget = ModelBudget(max_tokens=10_000, max_calls=5)
        res = client.generate(
            role="auditor",
            schema=AuditorOutput,
            allowed_context={
                "contract": {"id": "t1"},
                "qa_test_code": "def test_x(): pass",
            },
            budget=budget,
            request_id="req-escalate",
            seed=1,
        )
        assert seen_models == ["cheap-worker", "strong-reasoner"]
        assert res.output.approved is True
        assert res.provenance.model_name == "strong-reasoner"
        assert res.provenance.retry_count == 1
    finally:
        server.shutdown()
        server.server_close()


def test_yield_recovery_check_docker_daemon_retries_transient_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """check_docker_daemon retries once on transient timeout before reporting unavailability."""
    import shutil
    import time

    from runner.protocol import check_docker_daemon

    calls = {"n": 0}

    def _fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls["n"] += 1
        if calls["n"] == 1:
            raise subprocess.TimeoutExpired(cmd="docker info", timeout=15)
        return subprocess.CompletedProcess(
            args=["docker", "info"], returncode=0, stdout="27.0", stderr=""
        )

    monkeypatch.setattr(shutil, "which", lambda _name: "/usr/local/bin/docker")
    monkeypatch.setattr(subprocess, "run", _fake_run)
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    assert check_docker_daemon() is True
    assert calls["n"] == 2


def test_yield_recovery_policy_execution_timeout_not_clamped_to_60s() -> None:
    """Pipeline and replay execution must honor policy execution_timeout_seconds rather than clamping to 60s."""
    pipe_src = (REPO_ROOT / "forgebench/factory/pipeline.py").read_text(encoding="utf-8")
    cand_src = (REPO_ROOT / "forgebench/evaluation/candidate.py").read_text(encoding="utf-8")
    assert "min(60, policy.budgets.execution_timeout_seconds)" not in pipe_src
    assert "min(60, policy.budgets.execution_timeout_seconds)" not in cand_src
    policy = load_policy(REPO_ROOT / "policies/default.yaml")
    assert policy.budgets.execution_timeout_seconds == 120


def test_yield_recovery_arena_zero_llm_append_restricted_to_hypothesis_structural_tests() -> None:
    """Only verified Hypothesis structural def test_diff_* tests may bypass qa_author during Arena repair."""
    pipe_src = (REPO_ROOT / "forgebench/factory/pipeline.py").read_text(encoding="utf-8")
    assert 'cand_obj.operator_kind == "structural"' in pipe_src
    assert '"def test_diff_"' in pipe_src


def test_yield_recovery_live_test_suite_validation_rejects_weak_assertions_for_retry() -> None:
    """In live mode, weak existence-only QA assertions trigger MODEL_SCHEMA_INVALID for 1-shot repair."""
    client = ModelClient(mode="live", provider="openai_compatible", model_name="test")
    weak_payload = {
        "test_path": "tests/test_generated_demo.py",
        "test_code": "def test_demo():\n    assert compute() is not None\n",
        "trace_matrix": {"R01": ["test_demo"]},
    }
    with pytest.raises(ForgeBenchError) as exc_info:
        client.validate_untrusted_output(weak_payload, schema=TestSuiteOutput)
    assert exc_info.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    assert exc_info.value.safe_details.get("weak_tests") == ["test_demo"]
