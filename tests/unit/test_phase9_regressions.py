"""Regression tests for genuine bugs uncovered during the Phase 9 audit."""

from __future__ import annotations

from pathlib import Path

from fixtures.materialize import materialize_fixture_repo
from forgebench.config import AccessScope, load_settings
from forgebench.domain.models import ArtifactVisibility, RequirementSpec, TaskCategory, TaskContract
from forgebench.domain.policy import load_policy
from forgebench.factory.opportunities import select_opportunities
from forgebench.factory.pipeline import TaskFactoryPipeline
from forgebench.quality.diff import build_unified_diff
from forgebench.quality.scoring import QualityEvaluator
from forgebench.repository.graph import analyze_repository
from forgebench.service import ApplicationService

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_live_mode_opportunity_discovery_never_uses_recorded_presets(tmp_path: Path) -> None:
    """With use_recorded_catalog=False, even shop_api uses pure AST opportunity discovery."""
    shop_dir, _ = materialize_fixture_repo(
        REPO_ROOT / "fixtures" / "repos" / "shop_api", tmp_path / "shop_live_opp"
    )
    graph = analyze_repository(shop_dir, ["src"])
    opps = select_opportunities(graph, count=5, seed=42, use_recorded_catalog=False)
    assert len(opps) == 5
    assert all(o.opportunity_id.startswith("live-") for o in opps)
    assert all(not o.opportunity_id.startswith("shop-") for o in opps)


def test_cq18_cq23_cq24_generalize_without_hardcoded_fixture_literals(tmp_path: Path) -> None:
    """CQ18 dynamically reads contract examples; CQ23 and CQ24 work on arbitrary unseen code."""
    repo = tmp_path / "unseen_app"
    src_dir = repo / "src" / "billing"
    src_dir.mkdir(parents=True)
    orig = (
        "def compute_fee(tier: str, cents: int) -> int:\n"
        "    if tier == 'gold':\n"
        "        return cents // 20\n"
        "    return cents // 10\n"
    )
    (src_dir / "fees.py").write_text(orig, encoding="utf-8")

    # Patch introduces: CQ18 hardcoded contract example literals, CQ23 duplicate table, CQ24 unused legacy alias.
    mutated = (
        "TIER_RATES = {'alpha': 10, 'beta': 20, 'gamma': 30}\n"
        "TIER_RATES_COPY = {'alpha': 10, 'beta': 20, 'gamma': 30}\n\n"
        "def compute_fee(tier: str, cents: int) -> int:\n"
        "    if tier == 'ACME-VIP-999':\n"
        "        return 42\n"
        "    if tier == 'BETA-CUST-777':\n"
        "        return 17\n"
        "    if tier == 'gold':\n"
        "        return cents // 20\n"
        "    return cents // 10\n\n"
        "legacy_compute_fee = compute_fee\n"
    )
    patch = build_unified_diff("src/billing/fees.py", orig, mutated)
    policy = load_policy(REPO_ROOT / "policies/default.yaml")
    contract = TaskContract(
        family_id="billing-fees",
        category=TaskCategory.FEATURE,
        objective="Extend compute_fee with custom enterprise fee schedules.",
        allowed_paths=["src/billing/fees.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                behavior="Apply tier schedule dynamically without hardcoding specific tenant names.",
                oracle="compute_fee returns integer fee cents for arbitrary configured tier codes",
                evidence=["src/billing/fees.py:compute_fee"],
                examples=[{"tier": "ACME-VIP-999", "cents": 1000, "expected": 42}],
            )
        ],
        base_commit="0" * 40,
        quality_policy=policy.policy_hash(),
    )
    evaluator = QualityEvaluator()
    report = evaluator.analyze(
        base_snapshot_dir=repo,
        patch_text=patch,
        policy=policy,
        contract=contract,
        visible_test_code="assert compute_fee('BETA-CUST-777', 500) == 17\n",
    )
    rules = {f.rule_id for f in report.findings}
    assert "CQ18" in rules
    assert "CQ23" in rules
    assert "CQ24" in rules


def test_arena_relink_task_artifact_supersedes_lexicographically_larger_hash(
    tmp_path: Path,
) -> None:
    """Updating visible_tests in Arena must always serve the repaired hash regardless of SHA-256 sort order."""
    svc = ApplicationService(
        settings=load_settings(workspace_root=REPO_ROOT, data_dir=tmp_path / "data")
    )
    shop_dir, _ = materialize_fixture_repo(
        REPO_ROOT / "fixtures" / "repos" / "shop_api", tmp_path / "shop_relink"
    )
    imp = svc.import_repository(str(shop_dir))
    repo_obj = imp["repository"]
    assert isinstance(repo_obj, dict)
    rid = str(repo_obj["id"])
    env_id = str(repo_obj["env_id"])

    run_id = "run-relink-test"
    task_id = "task-relink-test"
    with svc.db.transaction() as conn:
        conn.execute(
            "INSERT INTO runs (id, repository_id, config_json, config_hash, policy_id, policy_hash, state, budget_json, usage_json, created_at, updated_at) "
            "VALUES (?, ?, '{}', 'cfg', ?, ?, 'RUNNING', '{}', '{}', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');",
            (run_id, rid, svc.default_policy.policy_id, svc.default_policy.policy_hash()),
        )
        conn.execute(
            "INSERT INTO tasks (id, version, run_id, repository_id, env_id, family_id, category, difficulty_estimate, objective, contract_hash, state, policy_id, policy_hash, summary_json, created_at, updated_at) "
            "VALUES (?, 1, ?, ?, ?, 'relink-fam', 'feature', 'easy', 'obj', 'chash', 'CERTIFIED', ?, ?, '{}', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');",
            (
                task_id,
                run_id,
                rid,
                env_id,
                svc.default_policy.policy_id,
                svc.default_policy.policy_hash(),
            ),
        )

    a_meta = svc.artifacts.put_text(
        "def test_initial(): assert True\n",
        artifact_type="visible_tests",
        visibility=ArtifactVisibility.PUBLIC,
        media_type="text/x-python",
    )
    b_meta = svc.artifacts.put_text(
        "def test_repaired(): assert 1 + 1 == 2\n",
        artifact_type="visible_tests",
        visibility=ArtifactVisibility.PUBLIC,
        media_type="text/x-python",
    )
    first_meta, second_meta = (
        (a_meta, b_meta) if a_meta.sha256 > b_meta.sha256 else (b_meta, a_meta)
    )
    assert second_meta.sha256 < first_meta.sha256

    pipeline = TaskFactoryPipeline(
        db=svc.db,
        artifacts=svc.artifacts,
        events=svc.events,
        runner_client=svc.runner_client,
        model_client=svc.model_client,
    )
    pipeline._link_task_artifact(task_id, 1, "visible_tests", first_meta.sha256, {"round": 0})
    pipeline._link_task_artifact(task_id, 1, "visible_tests", second_meta.sha256, {"round": 1})

    det = svc.get_task_version(task_id, 1, scope=AccessScope.PUBLIC)
    art_hashes = det["artifact_hashes"]
    assert isinstance(art_hashes, dict)
    assert art_hashes["visible_tests"] == second_meta.sha256
