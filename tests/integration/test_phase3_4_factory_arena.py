"""Phase 3 & 4 acceptance tests: role-separated factory, gates G01-G08, Counterexample Arena (T05-T16)."""

from __future__ import annotations

from pathlib import Path

from fixtures.materialize import materialize_fixture_repo
from forgebench.config import AccessScope, load_settings
from forgebench.domain.models import (
    ExecutionReport,
    GateStatus,
    IsolationMode,
    MutantRecord,
    MutantStatus,
    TaskCategory,
    TaskContract,
    TestCaseOutcome,
)
from forgebench.domain.policy import load_policy
from forgebench.evaluation.mutation import _classify_mutant_report, check_g08_strength
from forgebench.evaluation.validator import (
    check_g05_regression,
    check_g06_fairness,
    check_g07_traceability,
)
from forgebench.factory.pipeline import FactoryRunConfig
from forgebench.service import ApplicationService

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_t05_t06_t07_t11_flagship_promotions_arena_and_certification(tmp_path: Path) -> None:
    """End-to-end shop_api checkout-promotions: expired mutant survives weak suite, Arena kills it, certified."""
    shop_dir, _ = materialize_fixture_repo(
        REPO_ROOT / "fixtures/repos/shop_api", tmp_path / "shop_git"
    )
    settings = load_settings(workspace_root=REPO_ROOT, data_dir=tmp_path / "data")
    svc = ApplicationService(settings=settings)

    imp = svc.import_repository(str(shop_dir))
    repo_id = imp["repository"]["id"]  # type: ignore[index]

    res = svc.create_factory_run(
        FactoryRunConfig(
            repository_id=str(repo_id),
            count=1,
            categories=[TaskCategory.FEATURE],
            seed=42,
            replay_runs=2,
        )
    )
    assert res["state"] == "COMPLETED"
    tasks = res["tasks"]
    assert isinstance(tasks, list) and len(tasks) == 1
    t = tasks[0]
    assert t["family_id"] == "checkout-promotions"
    assert t["state"] == "CERTIFIED"
    assert (
        t["arena_rounds"] == 1
    )  # T11: expired-code mutant survived initial suite, Arena strengthened & killed it!

    op_detail = svc.get_task_version(str(t["task_id"]), 1, scope=AccessScope.OPERATOR)
    summary = op_detail["task"]["summary"]  # type: ignore[index]
    arena = summary["arena_history"]
    assert len(arena) == 1
    assert arena[0]["operator_name"] == "omit_expiry_check"
    assert arena[0]["before_mutation_summary"]["critical_survived"]
    assert not arena[0]["after_mutation_summary"]["critical_survived"]

    # T05: verify provenance shows strict role isolation (no ref patches in qa_author/reference_b/holdout_qa).
    provenance = op_detail["provenance"]
    assert isinstance(provenance, list) and len(provenance) >= 6
    for entry in provenance:
        role = entry["role"]
        keys = set(entry["allowed_context_keys"])
        if role in {"reference_a", "reference_b", "qa_author", "holdout_qa"}:
            assert "reference_a_patch" not in keys
            assert "holdout_tests" not in keys

    # Public view must NOT expose holdout, references, or mutants.
    pub_detail = svc.get_task_version(str(t["task_id"]), 1, scope=AccessScope.PUBLIC)
    assert "holdout_tests" not in pub_detail
    assert "reference_a_patch" not in pub_detail
    assert "mutants" not in pub_detail


def test_t08_t09_t10_fairness_regression_and_traceability_gates() -> None:
    policy = load_policy(REPO_ROOT / "policies/default.yaml")
    contract = TaskContract(
        family_id="demo",
        category=TaskCategory.FEATURE,
        base_commit="abcdef1",
        objective="Demo contract for gate checks",
        allowed_paths=["src/a.py"],
        requirements=[
            {
                "id": "R01",
                "priority": "mandatory",
                "behavior": "Public foo computes result cleanly.",
                "oracle": "return value of foo",
                "evidence": ["src/a.py:foo"],
            }
        ],
        quality_policy=policy.policy_hash(),
    )

    # T08: Private symbol assertion flagged by G06.
    priv_test = "def test_r01():\n    assert obj._secret_cache == 1\n"
    g06 = check_g06_fairness(priv_test, "diff a", "diff b", contract)
    assert g06.status == GateStatus.FAIL
    assert "_secret_cache" in str(g06.details["private_symbol_references"])

    # T09: Regression or missing baseline test ID fails G05.
    reg_rep = ExecutionReport(
        execution_id="e1",
        isolation_mode=IsolationMode.TRUSTED_LOCAL_SUBPROCESS,
        assurance_label="lower_assurance_trusted_local",
        exit_code=0,
        duration_seconds=0.1,
        collected_count=1,
        passed_count=1,
        failed_count=0,
        skipped_count=0,
        error_count=0,
        test_outcomes=[TestCaseOutcome(node_id="tests/test_a.py::test_1", outcome="passed")],
    )
    g05 = check_g05_regression(
        ["tests/test_a.py::test_1", "tests/test_a.py::test_2"],
        {"reference_a": (reg_rep, "h1")},
    )
    assert g05.status == GateStatus.FAIL

    # T10: Skipped mandatory test or weak `is not None` assertion fails G07.
    weak_code = "def test_r01():\n    assert compute() is not None\n"
    vis_ok = ExecutionReport(
        execution_id="e2",
        isolation_mode=IsolationMode.TRUSTED_LOCAL_SUBPROCESS,
        assurance_label="lower_assurance_trusted_local",
        exit_code=0,
        duration_seconds=0.1,
        collected_count=1,
        passed_count=1,
        failed_count=0,
        skipped_count=0,
        error_count=0,
        test_outcomes=[TestCaseOutcome(node_id="tests/test_gen.py::test_r01", outcome="passed")],
    )
    g07_weak = check_g07_traceability(contract, weak_code, {"R01": ["test_r01"]}, vis_ok, "h2")
    assert g07_weak.status == GateStatus.FAIL

    good_code = "def test_r01():\n    assert compute() == 42\n"
    vis_skip = vis_ok.model_copy(
        update={
            "passed_count": 0,
            "skipped_count": 1,
            "test_outcomes": [
                TestCaseOutcome(node_id="tests/test_gen.py::test_r01", outcome="skipped")
            ],
        }
    )
    g07_skip = check_g07_traceability(contract, good_code, {"R01": ["test_r01"]}, vis_skip, "h3")
    assert g07_skip.status == GateStatus.FAIL


def test_t12_t14_mutant_classification_excluded_denominators_and_timeout() -> None:
    policy = load_policy(REPO_ROOT / "policies/default.yaml")

    # T14: Timeout execution is INCONCLUSIVE, never KILLED!
    timeout_rep = ExecutionReport(
        execution_id="t1",
        isolation_mode=IsolationMode.TRUSTED_LOCAL_SUBPROCESS,
        assurance_label="lower_assurance_trusted_local",
        exit_code=124,
        timed_out=True,
        infra_error=True,
        duration_seconds=2.0,
        collected_count=0,
        passed_count=0,
        failed_count=0,
        skipped_count=0,
        error_count=0,
    )
    status, eligible, killing = _classify_mutant_report(timeout_rep)
    assert status == MutantStatus.INCONCLUSIVE
    assert eligible is False
    assert killing == []

    # T12: Invalid/equivalent/inconclusive excluded from denominator; unresolved critical inconclusive blocks G08.
    mutants = [
        MutantRecord(
            id=f"k{i}",
            task_id="t",
            task_version=1,
            operator_kind="semantic",
            operator_name=f"op{i}",
            requirement_id="R01",
            critical=True,
            path="a.py",
            description="d",
            patch_hash="h",
            status=MutantStatus.KILLED,
            eligible=True,
            killing_tests=["test_1"],
        )
        for i in range(5)
    ] + [
        MutantRecord(
            id="inv1",
            task_id="t",
            task_version=1,
            operator_kind="structural",
            operator_name="inv",
            requirement_id="R01",
            critical=False,
            path="a.py",
            description="d",
            patch_hash="h",
            status=MutantStatus.INVALID,
            eligible=False,
        ),
        MutantRecord(
            id="eq1",
            task_id="t",
            task_version=1,
            operator_kind="structural",
            operator_name="eq",
            requirement_id="R01",
            critical=False,
            path="a.py",
            description="d",
            patch_hash="h",
            status=MutantStatus.EQUIVALENT,
            eligible=False,
        ),
        MutantRecord(
            id="inc_crit",
            task_id="t",
            task_version=1,
            operator_kind="semantic",
            operator_name="inc",
            requirement_id="R01",
            critical=True,
            path="a.py",
            description="d",
            patch_hash="h",
            status=MutantStatus.INCONCLUSIVE,
            eligible=False,
        ),
    ]
    g08 = check_g08_strength(mutants, policy)
    assert g08.status == GateStatus.FAIL
    assert g08.details["eligible"] == 5
    assert g08.details["excluded"] == {"invalid": 1, "equivalent": 1, "inconclusive": 1}


def test_t13_t15_t16_holdout_quarantine_and_duplicate_rejection(tmp_path: Path) -> None:
    """Running all 10 shop_api proposals exercises certified tasks, T03 rejection, T13 holdout quarantine, and T15 duplicate rejection."""
    shop_dir, _ = materialize_fixture_repo(
        REPO_ROOT / "fixtures/repos/shop_api", tmp_path / "shop_all"
    )
    settings = load_settings(workspace_root=REPO_ROOT, data_dir=tmp_path / "data")
    svc = ApplicationService(settings=settings)
    imp = svc.import_repository(str(shop_dir))
    repo_id = str(imp["repository"]["id"])  # type: ignore[index]

    res = svc.create_factory_run(
        FactoryRunConfig(repository_id=repo_id, count=10, seed=42, replay_runs=1)
    )
    by_family = {str(t["family_id"]): t for t in res["tasks"]}  # type: ignore[union-attr]
    assert by_family["checkout-promotions"]["state"] == "CERTIFIED"
    assert by_family["tax-rounding-bug"]["state"] == "CERTIFIED"
    assert by_family["cancel-restock-persistence"]["state"] == "CERTIFIED"
    assert by_family["order-summary-api"]["state"] == "CERTIFIED"
    # T03 missing symbol rejected
    assert by_family["underspecified-shipping"]["state"] == "REJECTED"
    # T15 reworded near-duplicate rejected by G11
    assert by_family["checkout-promotions-reworded"]["state"] == "REJECTED"
    # T13 holdout failure quarantined without holdout-driven repair
    assert by_family["holdout-mismatch-coupon"]["state"] == "QUARANTINED"
    assert res["counts"]["certified"] == 7  # type: ignore[index]
    assert res["counts"]["rejected"] == 2  # type: ignore[index]
    assert res["counts"]["quarantined"] == 1  # type: ignore[index]
