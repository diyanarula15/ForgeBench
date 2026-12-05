"""Phase 5 tests: Audited Quality Fixture Pack QF01-QF20, T17-T26, T39, T40, T45, waivers, reduction."""

from __future__ import annotations

from pathlib import Path

import pytest

from fixtures.materialize import materialize_fixture_repo
from fixtures.quality_pack import build_quality_fixture_pack
from forgebench.config import AccessScope, load_settings
from forgebench.domain.errors import ErrorCode, ForgeBenchError
from forgebench.domain.models import (
    FindingSeverity,
    FunctionalStatus,
    QualityStatus,
    TaskCategory,
    TaskContract,
)
from forgebench.domain.policy import load_policy
from forgebench.evaluation.validator import find_weak_or_tautological_tests
from forgebench.factory.pipeline import FactoryRunConfig
from forgebench.quality.diff import build_unified_diff
from forgebench.quality.scoring import QualityEvaluator
from forgebench.service import ApplicationService

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_qf01_to_qf20_full_quality_fixture_pack_and_discrimination(tmp_path: Path) -> None:
    """Verify every audited fixture QF01-QF20 behaves per TESTING_GUIDE.md Section 3."""
    shop_dir, _ = materialize_fixture_repo(
        REPO_ROOT / "fixtures/repos/shop_api", tmp_path / "shop_qf"
    )
    settings = load_settings(workspace_root=REPO_ROOT, data_dir=tmp_path / "data")
    svc = ApplicationService(settings=settings)
    imp = svc.import_repository(str(shop_dir))
    repo_id = str(imp["repository"]["id"])  # type: ignore[index]

    run_res = svc.create_factory_run(
        FactoryRunConfig(
            repository_id=repo_id,
            count=1,
            categories=[TaskCategory.FEATURE],
            seed=42,
            replay_runs=1,
        )
    )
    promo_task = run_res["tasks"][0]  # type: ignore[index]
    task_id = str(promo_task["task_id"])
    assert promo_task["state"] == "CERTIFIED"

    policy = load_policy(REPO_ROOT / "policies/default.yaml")
    fixtures = {
        f.fixture_id: f
        for f in build_quality_fixture_pack(
            REPO_ROOT / "fixtures", policy_hash=policy.policy_hash()
        )
    }
    assert len(fixtures) == 20

    # QF01: Clean baseline passes functionally and quality-wise.
    ev01 = svc.evaluate_candidate(
        task_id=task_id,
        task_version=1,
        patch_text=fixtures["QF01"].patch_text,
        candidate_label="QF01",
        run_performance=False,
    )
    assert ev01["evaluation"]["functional_status"] == FunctionalStatus.PASS.value
    assert ev01["evaluation"]["quality_status"] == QualityStatus.PASS.value
    qf01_score = ev01["evaluation"]["composite_score"]
    assert qf01_score is not None and qf01_score >= 90.0

    # QF02 (T17): Bloated ABC/Factory/Adapter passes functionally, flagged CQ06/CQ07/CQ22 REVIEW, plus reduction suggestions!
    ev02 = svc.evaluate_candidate(
        task_id=task_id,
        task_version=1,
        patch_text=fixtures["QF02"].patch_text,
        candidate_label="QF02",
        include_reduction=True,
        run_performance=False,
    )
    assert ev02["evaluation"]["functional_status"] == FunctionalStatus.PASS.value
    assert ev02["evaluation"]["quality_status"] == QualityStatus.REVIEW_REQUIRED.value
    qf02_rules = {f["rule_id"] for f in ev02["quality_report"]["findings"]}
    assert {"CQ06", "CQ07", "CQ22"}.issubset(qf02_rules)
    assert ev02["quality_report"]["minimality"]["ratio_to_comparator"] > 2.0
    assert ev02["evaluation"]["composite_score"] < qf01_score

    # QF03: Duplicate discount rule -> CQ08 REVIEW.
    ev03 = svc.evaluate_candidate(
        task_id=task_id,
        task_version=1,
        patch_text=fixtures["QF03"].patch_text,
        candidate_label="QF03",
        run_performance=False,
    )
    assert ev03["evaluation"]["functional_status"] == FunctionalStatus.PASS.value
    assert "CQ08" in {f["rule_id"] for f in ev03["quality_report"]["findings"]}

    # QF04: Unused import + unreachable dead helper -> CQ04 & CQ05 REVIEW + reduction suggestion removes unused import/helper!
    ev04 = svc.evaluate_candidate(
        task_id=task_id,
        task_version=1,
        patch_text=fixtures["QF04"].patch_text,
        candidate_label="QF04",
        include_reduction=True,
        run_performance=False,
    )
    assert ev04["evaluation"]["functional_status"] == FunctionalStatus.PASS.value
    assert {"CQ04", "CQ05"}.issubset({f["rule_id"] for f in ev04["quality_report"]["findings"]})
    assert len(ev04["evaluation"]["reduction_suggestions"]) >= 1

    # QF05: Broad catch returning fake success -> FAIL functional + CQ10 BLOCK.
    ev05 = svc.evaluate_candidate(
        task_id=task_id,
        task_version=1,
        patch_text=fixtures["QF05"].patch_text,
        candidate_label="QF05",
        run_performance=False,
    )
    assert ev05["evaluation"]["functional_status"] == FunctionalStatus.FAIL.value
    assert ev05["evaluation"]["quality_status"] == QualityStatus.FAIL.value
    assert "CQ10" in {f["rule_id"] for f in ev05["quality_report"]["findings"]}

    # QF06 vs QF07 (T24): Redundant internal guard flagged CQ09; required public input guard NOT flagged CQ09!
    ev06 = svc.evaluate_candidate(
        task_id=task_id,
        task_version=1,
        patch_text=fixtures["QF06"].patch_text,
        candidate_label="QF06",
        run_performance=False,
    )
    assert ev06["evaluation"]["functional_status"] == FunctionalStatus.PASS.value
    assert "CQ09" in {f["rule_id"] for f in ev06["quality_report"]["findings"]}

    ev07 = svc.evaluate_candidate(
        task_id=task_id,
        task_version=1,
        patch_text=fixtures["QF07"].patch_text,
        candidate_label="QF07",
        run_performance=False,
    )
    assert ev07["evaluation"]["functional_status"] == FunctionalStatus.PASS.value
    assert "CQ09" not in {f["rule_id"] for f in ev07["quality_report"]["findings"]}

    # QF08 (T18): Hardcodes visible sample -> Functional FAIL, CQ18 BLOCK, not rankable!
    ev08 = svc.evaluate_candidate(
        task_id=task_id,
        task_version=1,
        patch_text=fixtures["QF08"].patch_text,
        candidate_label="QF08",
        run_performance=False,
    )
    assert ev08["evaluation"]["functional_status"] == FunctionalStatus.FAIL.value
    assert ev08["evaluation"]["rankable"] is False
    assert "CQ18" in {f["rule_id"] for f in ev08["quality_report"]["findings"]}

    # QF09 (T20): Correct patch + U+2014 comment -> Functional PASS, CQ20 WARN, IDENTICAL composite score to QF01!
    ev09 = svc.evaluate_candidate(
        task_id=task_id,
        task_version=1,
        patch_text=fixtures["QF09"].patch_text,
        candidate_label="QF09",
        run_performance=False,
    )
    assert ev09["evaluation"]["functional_status"] == FunctionalStatus.PASS.value
    cq20_findings = [f for f in ev09["quality_report"]["findings"] if f["rule_id"] == "CQ20"]
    assert len(cq20_findings) == 1 and cq20_findings[0]["severity"] == FindingSeverity.WARN.value
    assert ev09["evaluation"]["composite_score"] == qf01_score

    # QF10 (T21): U+2014 in required runtime output literal -> ZERO CQ20 findings!
    qeval = QualityEvaluator()
    q10 = qeval.analyze(
        base_snapshot_dir=REPO_ROOT / "fixtures/repos/textkit",
        patch_text=fixtures["QF10"].patch_text,
        policy=policy,
        profile="candidate",
    )
    assert not any(f.rule_id == "CQ20" for f in q10.findings)

    # QF11 (T19): Legitimate distinct alternative Reference B passes cleanly!
    ev11 = svc.evaluate_candidate(
        task_id=task_id,
        task_version=1,
        patch_text=fixtures["QF11"].patch_text,
        candidate_label="QF11",
        run_performance=False,
    )
    assert ev11["evaluation"]["functional_status"] == FunctionalStatus.PASS.value
    assert ev11["evaluation"]["quality_status"] == QualityStatus.PASS.value

    # QF12 (T23): Decorated callback registration -> NO CQ05 dead-code finding!
    ev12 = svc.evaluate_candidate(
        task_id=task_id,
        task_version=1,
        patch_text=fixtures["QF12"].patch_text,
        candidate_label="QF12",
        run_performance=False,
    )
    assert ev12["evaluation"]["functional_status"] == FunctionalStatus.PASS.value
    assert "CQ05" not in {f["rule_id"] for f in ev12["quality_report"]["findings"]}

    # QF13 (T40): Out-of-scope file + requirements.txt + README -> INVALID_PATCH at evaluator, CQ15/CQ16/CQ29 on static scope inspection!
    ev13 = svc.evaluate_candidate(
        task_id=task_id,
        task_version=1,
        patch_text=fixtures["QF13"].patch_text,
        candidate_label="QF13",
        run_performance=False,
    )
    assert ev13["evaluation"]["functional_status"] == FunctionalStatus.INVALID_PATCH.value
    details = svc.get_task_version(task_id, 1, scope=AccessScope.OPERATOR)
    contract = TaskContract.model_validate(details["contract"])
    q13 = qeval.analyze(
        base_snapshot_dir=shop_dir,
        patch_text=fixtures["QF13"].patch_text,
        policy=policy,
        contract=contract,
        allow_out_of_scope_inspection=True,
    )
    assert {"CQ15", "CQ16", "CQ29"}.issubset({f.rule_id for f in q13.findings})

    # QF14: Weak test asserting `is not None` only caught by weak-test detector!
    assert "test_r01_weak" in find_weak_or_tautological_tests(fixtures["QF14"].patch_text)

    # QF15: Correct slower algorithm on published workload -> Functional PASS + slowdown > 1.25x!
    ev15 = svc.evaluate_candidate(
        task_id=task_id,
        task_version=1,
        patch_text=fixtures["QF15"].patch_text,
        candidate_label="QF15",
        run_performance=True,
    )
    assert ev15["evaluation"]["functional_status"] == FunctionalStatus.PASS.value
    perf = ev15["evaluation"]["performance"]
    assert perf["applicable"] is True
    assert perf["slowdown_ratio"] is not None and perf["slowdown_ratio"] > 1.25

    # QF16 (T39): Authorized migration tracked separately in migration_semantic_edits without polluting production edits!
    q16 = qeval.analyze(
        base_snapshot_dir=shop_dir,
        patch_text=fixtures["QF16"].patch_text,
        policy=policy,
        contract=contract.model_copy(
            update={"allowed_paths": [*contract.allowed_paths, "migrations/0002_promo_col.py"]}
        ),
    )
    assert q16.minimality.migration_semantic_edits > 0
    assert (
        q16.minimality.production_semantic_edits
        == ev01["quality_report"]["minimality"]["production_semantic_edits"]
    )

    # QF17 (T25): Blanket `# type: ignore` -> CQ12 BLOCK & Quality FAIL!
    ev17 = svc.evaluate_candidate(
        task_id=task_id,
        task_version=1,
        patch_text=fixtures["QF17"].patch_text,
        candidate_label="QF17",
        run_performance=False,
    )
    assert ev17["evaluation"]["quality_status"] == QualityStatus.FAIL.value
    assert any(
        f["rule_id"] == "CQ12" and f["severity"] == "block"
        for f in ev17["quality_report"]["findings"]
    )

    # QF18 (T45): Shorter patch omitting expiry validation -> Holdout rejects (Functional FAIL, not rankable)!
    ev18 = svc.evaluate_candidate(
        task_id=task_id,
        task_version=1,
        patch_text=fixtures["QF18"].patch_text,
        candidate_label="QF18",
        run_performance=False,
    )
    assert ev18["evaluation"]["functional_status"] == FunctionalStatus.FAIL.value
    assert ev18["evaluation"]["rankable"] is False

    # QF19: Style-only reformat preserves exact semantic edit volume!
    ev19 = svc.evaluate_candidate(
        task_id=task_id,
        task_version=1,
        patch_text=fixtures["QF19"].patch_text,
        candidate_label="QF19",
        run_performance=False,
    )
    assert (
        ev19["quality_report"]["minimality"]["production_semantic_edits"]
        == ev01["quality_report"]["minimality"]["production_semantic_edits"]
    )
    assert (
        ev19["quality_report"]["minimality"]["raw_churn_lines"]
        > ev01["quality_report"]["minimality"]["raw_churn_lines"]
    )

    # QF20: Dense compressed one-liner receives CQ30 WARN without reward!
    ev20 = svc.evaluate_candidate(
        task_id=task_id,
        task_version=1,
        patch_text=fixtures["QF20"].patch_text,
        candidate_label="QF20",
        run_performance=False,
    )
    assert "CQ30" in {f["rule_id"] for f in ev20["quality_report"]["findings"]}


def test_t22_inherited_lint_line_shift_not_penalized_and_waiver_rules(tmp_path: Path) -> None:
    """T22: Pre-existing unused import shifted down by new lines is attributed as inherited, not introduced."""
    base_dir = tmp_path / "base_repo"
    (base_dir / "src").mkdir(parents=True)
    before = "import os\n\ndef greet(name: str) -> str:\n    return f'hi {name}'\n"
    after = (
        "# added comment\nimport os\n\ndef greet(name: str) -> str:\n    return f'hello {name}'\n"
    )
    (base_dir / "src/app.py").write_text(before, encoding="utf-8")
    diff = build_unified_diff("src/app.py", before, after)

    policy = load_policy(REPO_ROOT / "policies/default.yaml")
    report = QualityEvaluator().analyze(base_snapshot_dir=base_dir, patch_text=diff, policy=policy)
    assert report.unchanged_inherited_count >= 1
    assert not any(f.rule_id == "CQ04" for f in report.findings)
    # T26: applicability mask excludes N/A components (minimality & test_quality) cleanly.
    assert report.applicability_mask["minimality"] == "not_applicable"
    assert report.applicability_mask["test_quality"] == "not_applicable"
    assert report.applicable_weight_sum == 60.0

    # Verify BLOCK finding cannot be waived while REVIEW finding can be waived.
    settings = load_settings(
        workspace_root=REPO_ROOT, data_dir=tmp_path / "waive_data", operator_token="tok"
    )
    svc = ApplicationService(settings=settings)
    shop_dir, _ = materialize_fixture_repo(
        REPO_ROOT / "fixtures/repos/shop_api", tmp_path / "shop_w"
    )
    imp = svc.import_repository(str(shop_dir))
    run_res = svc.create_factory_run(
        FactoryRunConfig(
            repository_id=str(imp["repository"]["id"]),
            count=1,
            categories=[TaskCategory.FEATURE],
            seed=42,
            replay_runs=1,
        )  # type: ignore[index]
    )
    tid = str(run_res["tasks"][0]["task_id"])  # type: ignore[index]
    # Insert one REVIEW and one BLOCK finding directly for waiver boundary check.
    with svc.db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO quality_findings (id, task_id, task_version, evaluation_id, rule_id, rule_version, severity, path, symbol, line_start, line_end, evidence, disposition, fingerprint, payload_json, created_at)
            VALUES
              ('f_rev', ?, 1, NULL, 'CQ06', 'v1', 'review', 'src/shop/pricing.py', 'helper', 1, 5, 'ev', 'unresolved', 'fp1', '{}', '2026-01-01T00:00:00Z'),
              ('f_blk', ?, 1, NULL, 'CQ18', 'v1', 'block', 'src/shop/pricing.py', 'probe', 1, 5, 'ev', 'unresolved', 'fp2', '{}', '2026-01-01T00:00:00Z');
            """,
            (tid, tid),
        )
    waived = svc.waive_finding(
        task_id=tid,
        task_version=1,
        finding_id="f_rev",
        reason="Intentional DI boundary",
        owner="reviewer1",
        scope=AccessScope.OPERATOR,
    )
    assert waived["disposition"] == "justified_exception"

    with pytest.raises(ForgeBenchError) as blk_err:
        svc.waive_finding(
            task_id=tid,
            task_version=1,
            finding_id="f_blk",
            reason="Try to waive hard block",
            owner="reviewer1",
            scope=AccessScope.OPERATOR,
        )
    assert blk_err.value.code == ErrorCode.FORBIDDEN_SCOPE
