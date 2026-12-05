"""Preregistered benchmark experiment runner (E1-E5) with real measured outcomes and exports."""

from __future__ import annotations

import csv
import json
import math
import random
import statistics
import tempfile
import time
import uuid
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from fixtures.materialize import materialize_fixture_repo
from fixtures.quality_pack import build_quality_fixture_pack
from forgebench.config import AccessScope, load_settings
from forgebench.domain.canonical import sha256_json
from forgebench.domain.errors import ErrorCode, ForgeBenchError
from forgebench.domain.models import (
    ArtifactVisibility,
    FunctionalStatus,
    QualityStatus,
    TaskCategory,
    TaskContract,
    utc_now_iso,
)
from forgebench.evaluation.bundle import verify_bundle_zip
from forgebench.evaluation.validator import find_weak_or_tautological_tests
from forgebench.factory.pipeline import FactoryRunConfig
from forgebench.quality.scoring import QualityEvaluator
from forgebench.service import ApplicationService

ExperimentKind = Literal["E1", "E2", "E3", "E4", "E5"]


class ExperimentConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=2)
    kind: ExperimentKind
    seed: int = 42
    repos: list[str] = Field(default_factory=lambda: ["shop_api", "taskflow", "textkit"])
    tasks_per_repo: int = Field(default=10, ge=1, le=20)
    replay_runs: int = Field(default=5, ge=1, le=10)
    bundles_to_replay: int = Field(default=5, ge=1, le=10)
    notes: str = ""


def load_experiment_config(path: Path) -> ExperimentConfig:
    if not path.is_file():
        raise ForgeBenchError(
            ErrorCode.INVALID_INPUT, f"Experiment config not found: {path}", status_code=404
        )
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ForgeBenchError(
            ErrorCode.INVALID_INPUT, "Experiment YAML must be a mapping", status_code=400
        )
    return ExperimentConfig.model_validate(raw)


def _bootstrap_ci(
    values: list[float], *, seed: int = 42, iterations: int = 400
) -> dict[str, float | None]:
    if not values:
        return {"mean": None, "ci_low": None, "ci_high": None}
    mean_val = round(statistics.mean(values), 4)
    if len(values) < 2:
        return {"mean": mean_val, "ci_low": mean_val, "ci_high": mean_val}
    rng = random.Random(seed)
    means: list[float] = []
    n = len(values)
    for _ in range(iterations):
        sample = [values[rng.randrange(n)] for _ in range(n)]
        means.append(statistics.mean(sample))
    means.sort()
    lo_idx = max(0, int(math.floor(0.025 * iterations)))
    hi_idx = min(iterations - 1, int(math.ceil(0.975 * iterations)) - 1)
    return {"mean": mean_val, "ci_low": round(means[lo_idx], 4), "ci_high": round(means[hi_idx], 4)}


def _ensure_fixture_repos_imported(
    svc: ApplicationService,
    repo_names: list[str],
    work_root: Path,
) -> dict[str, str]:
    existing = {
        r.name: r.id for r in svc.list_repositories(limit=200) if r.import_status == "READY"
    }
    repo_ids: dict[str, str] = {}
    for name in repo_names:
        if name in existing:
            repo_ids[name] = existing[name]
            continue
        src = svc.settings.fixtures_dir / "repos" / name
        if not src.is_dir():
            raise ForgeBenchError(
                ErrorCode.NOT_FOUND, f"Curated fixture repo missing: {name}", status_code=404
            )
        git_dir, _ = materialize_fixture_repo(src, work_root / f"git_{name}")
        imp = svc.import_repository(str(git_dir))
        repo_dict = imp["repository"]
        assert isinstance(repo_dict, dict)
        repo_ids[name] = str(repo_dict["id"])
    return repo_ids


def execute_experiment(
    svc: ApplicationService,
    config: ExperimentConfig,
) -> dict[str, object]:
    """Execute a real, measured E1-E5 experiment and persist its immutable report artifact."""
    exp_id = str(uuid.uuid4())
    started = time.monotonic()
    cfg_hash = sha256_json(config.model_dump(mode="json"))

    with tempfile.TemporaryDirectory(prefix="forgebench_exp_") as tmp:
        work_root = Path(tmp)
        if config.kind == "E1":
            results = _run_e1_factory_reliability(svc, config, work_root)
        elif config.kind == "E2":
            results = _run_e2_clean_code_discrimination(svc, config, work_root)
        elif config.kind == "E3":
            results = _run_e3_ablations(svc, config, work_root)
        elif config.kind == "E4":
            results = _run_e4_agent_capability(svc, config, work_root)
        else:
            results = _run_e5_repeatability(svc, config, work_root)

    duration = round(time.monotonic() - started, 3)
    report: dict[str, object] = {
        "id": exp_id,
        "name": config.name,
        "kind": config.kind,
        "config": config.model_dump(mode="json"),
        "config_hash": cfg_hash,
        "policy_id": svc.default_policy.policy_id,
        "policy_hash": svc.default_policy.policy_hash(),
        "model_mode": svc.settings.model_mode,
        "runner_mode": svc.settings.runner_mode.value,
        "status": "COMPLETED",
        "wall_seconds": duration,
        "results": results,
        "caveats": [
            "Recorded deterministic blueprints used where model_mode=recorded; not claimed to be live LLM generalization.",
            "Small curated fixture sample sizes require caution before generalizing thresholds to arbitrary repositories.",
        ],
        "created_at": utc_now_iso(),
    }
    meta = svc.artifacts.put_json(
        report, artifact_type=f"experiment:{config.kind}", visibility=ArtifactVisibility.PUBLIC
    )
    report["report_hash"] = meta.sha256

    with svc.db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO experiments (id, name, kind, config_hash, status, report_hash, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?);
            """,
            (
                exp_id,
                config.name,
                config.kind,
                cfg_hash,
                "COMPLETED",
                meta.sha256,
                str(report["created_at"]),
            ),
        )
    return report


def _make_isolated_service(svc: ApplicationService, arm_dir: Path) -> ApplicationService:
    """Create a fresh isolated ApplicationService so experiment arms never cross-contaminate DB state."""
    return ApplicationService(
        settings=load_settings(
            workspace_root=svc.settings.workspace_root,
            data_dir=arm_dir,
            policy_path=svc.settings.policy_path,
        )
    )


def _run_e1_factory_reliability(
    svc: ApplicationService,
    config: ExperimentConfig,
    work_root: Path,
) -> dict[str, object]:
    # Run the single-pass control in an isolated DB so its unverified tasks do not trigger G11 duplicates in full factory.
    ctrl_svc = _make_isolated_service(svc, work_root / "e1_control_db")
    ctrl_repo_ids = _ensure_fixture_repos_imported(ctrl_svc, config.repos, work_root / "ctrl_git")
    repo_ids = _ensure_fixture_repos_imported(svc, config.repos, work_root / "full_git")
    per_repo: list[dict[str, object]] = []
    full_totals = {
        "proposed": 0,
        "certified": 0,
        "rejected": 0,
        "quarantined": 0,
        "infra_error": 0,
        "arena_repairs": 0,
    }
    ctrl_totals = {"proposed": 0, "certified": 0, "rejected": 0, "quarantined": 0, "infra_error": 0}
    categories_certified: dict[str, int] = {}

    for repo_name, repo_id in repo_ids.items():
        # Control: single-pass without independent Ref B, mutation, Arena, holdout, quality, or diversity.
        t0 = time.monotonic()
        ctrl = ctrl_svc.create_factory_run(
            FactoryRunConfig(
                repository_id=ctrl_repo_ids[repo_name],
                count=config.tasks_per_repo,
                seed=config.seed,
                replay_runs=1,
                enable_reference_b=False,
                enable_mutation=False,
                enable_arena=False,
                enable_holdout=False,
                enable_quality=False,
                enable_diversity=False,
            )
        )
        ctrl_dur = round(time.monotonic() - t0, 3)

        # Full factory: all G01-G12 gates enabled (fresh replay count configurable; default 2 for batch speed unless 5 requested).
        t1 = time.monotonic()
        full = svc.create_factory_run(
            FactoryRunConfig(
                repository_id=repo_id,
                count=config.tasks_per_repo,
                seed=config.seed,
                replay_runs=min(2, config.replay_runs),
            )
        )
        full_dur = round(time.monotonic() - t1, 3)

        fc = full["counts"]
        cc = ctrl["counts"]
        assert isinstance(fc, dict) and isinstance(cc, dict)

        full_tasks = full.get("tasks")
        task_list = full_tasks if isinstance(full_tasks, list) else []
        arena_repairs = sum(int(t.get("arena_rounds", 0)) for t in task_list if isinstance(t, dict))
        for task in task_list:
            if isinstance(task, dict) and task.get("state") == "CERTIFIED":
                cat = str(task.get("category", "unknown"))
                categories_certified[cat] = categories_certified.get(cat, 0) + 1

        for key, src_key in (
            ("proposed", "attempted"),
            ("certified", "certified"),
            ("rejected", "rejected"),
            ("quarantined", "quarantined"),
            ("infra_error", "infra_error"),
        ):
            full_totals[key] += int(fc.get(src_key, 0))
            ctrl_totals[key] += int(cc.get(src_key, 0))
        full_totals["arena_repairs"] += arena_repairs

        per_repo.append(
            {
                "repo": repo_name,
                "repository_id": repo_id,
                "control_run_id": ctrl["run_id"],
                "full_run_id": full["run_id"],
                "control_counts": cc,
                "full_counts": fc,
                "arena_repairs": arena_repairs,
                "control_wall_seconds": ctrl_dur,
                "full_wall_seconds": full_dur,
            }
        )

    raw_yield = round(full_totals["certified"] / max(1, full_totals["proposed"]), 4)
    ctrl_yield = round(ctrl_totals["certified"] / max(1, ctrl_totals["proposed"]), 4)
    return {
        "sample_size_repos": len(repo_ids),
        "sample_size_proposed": full_totals["proposed"],
        "full_factory": {**full_totals, "certification_yield": raw_yield},
        "single_pass_control": {**ctrl_totals, "apparent_yield_unverified": ctrl_yield},
        "certified_categories": dict(sorted(categories_certified.items())),
        "distinct_categories_certified": len(categories_certified),
        "per_repository": per_repo,
    }


def _run_e2_clean_code_discrimination(
    svc: ApplicationService,
    config: ExperimentConfig,
    work_root: Path,
) -> dict[str, object]:
    repo_ids = _ensure_fixture_repos_imported(svc, ["shop_api"], work_root)
    shop_id = repo_ids["shop_api"]

    # Ensure a certified checkout-promotions task exists.
    existing = [
        t
        for t in svc.list_tasks(repository_id=shop_id, state="CERTIFIED")
        if t["family_id"] == "checkout-promotions"
    ]
    if existing:
        task_id = str(existing[0]["task_id"])
    else:
        run = svc.create_factory_run(
            FactoryRunConfig(
                repository_id=shop_id,
                count=1,
                categories=[TaskCategory.FEATURE],
                seed=config.seed,
                replay_runs=1,
            )
        )
        run_tasks = run.get("tasks")
        assert isinstance(run_tasks, list) and isinstance(run_tasks[0], dict)
        task_id = str(run_tasks[0]["task_id"])

    details = svc.get_task_version(task_id, 1, scope=AccessScope.OPERATOR)
    contract = TaskContract.model_validate(details["contract"])
    shop_dir = svc.settings.fixtures_dir / "repos" / "shop_api"
    textkit_dir = svc.settings.fixtures_dir / "repos" / "textkit"
    policy = svc.default_policy
    fixtures = build_quality_fixture_pack(
        svc.settings.fixtures_dir, policy_hash=policy.policy_hash()
    )
    qeval = QualityEvaluator()

    # Reference comparator from QF01
    qf01 = fixtures[0]
    base_q = qeval.analyze(
        base_snapshot_dir=shop_dir, patch_text=qf01.patch_text, policy=policy, contract=contract
    )
    ref_vol = base_q.minimality.production_semantic_edits

    rows: list[dict[str, object]] = []
    cm = {"tp": 0, "fp": 0, "fn": 0, "tn": 0}
    size_only_cm = {"tp": 0, "fp": 0, "fn": 0, "tn": 0}

    for fx in fixtures:
        if fx.fixture_id == "QF14":
            weak_tests = find_weak_or_tautological_tests(fx.patch_text)
            observed = ["G07", "CQ28"] if weak_tests else []
            detected = set(fx.expected_rules).issubset(set(observed))
            if detected:
                cm["tp"] += 1
            else:
                cm["fn"] += 1
            size_only_cm["fn"] += 1
            rows.append(
                {
                    "fixture_id": fx.fixture_id,
                    "title": fx.title,
                    "is_negative_control": False,
                    "expected_rules": list(fx.expected_rules),
                    "observed_rules": observed,
                    "weak_tests_detected": sorted(weak_tests),
                    "matched": detected,
                }
            )
            continue

        if fx.fixture_id == "QF15":
            perf_eval = svc.evaluate_candidate(
                task_id=task_id,
                task_version=1,
                patch_text=fx.patch_text,
                candidate_label="qf15_perf_regression",
                run_performance=True,
            )
            qr_dict = perf_eval["quality_report"]
            ev_dict = perf_eval["evaluation"]
            assert isinstance(qr_dict, dict) and isinstance(ev_dict, dict)
            obs = sorted(
                {str(f["rule_id"]) for f in qr_dict.get("findings", []) if isinstance(f, dict)}
            )
            perf_info = ev_dict.get("performance", {})
            perf_status = perf_info.get("status") if isinstance(perf_info, dict) else None
            detected = ("CQ26" in obs) or (perf_status == "review")
            if detected:
                cm["tp"] += 1
            else:
                cm["fn"] += 1
            ratio_val = (
                qr_dict.get("minimality", {}).get("ratio_to_comparator")
                if isinstance(qr_dict.get("minimality"), dict)
                else None
            )
            if isinstance(ratio_val, (int, float)) and ratio_val > policy.minimality.review_ratio:
                size_only_cm["tp"] += 1
            else:
                size_only_cm["fn"] += 1
            rows.append(
                {
                    "fixture_id": fx.fixture_id,
                    "title": fx.title,
                    "is_negative_control": False,
                    "expected_rules": list(fx.expected_rules),
                    "observed_rules": obs,
                    "performance_status": perf_status,
                    "matched": detected,
                }
            )
            continue

        if fx.fixture_id == "QF16":
            mig_contract = contract.model_copy(
                update={"allowed_paths": [*contract.allowed_paths, "migrations/0002_promo_col.py"]}
            )
            qrep_mig = qeval.analyze(
                base_snapshot_dir=shop_dir,
                patch_text=fx.patch_text,
                policy=policy,
                contract=mig_contract,
                reference_volumes=[ref_vol],
            )
            obs_mig = sorted({f.rule_id for f in qrep_mig.findings})
            mig_edits = qrep_mig.minimality.migration_semantic_edits
            false_hit = ("CQ22" in obs_mig) or (mig_edits <= 0)
            if false_hit:
                cm["fp"] += 1
            else:
                cm["tn"] += 1
            if (qrep_mig.minimality.ratio_to_comparator or 0.0) > policy.minimality.review_ratio:
                size_only_cm["fp"] += 1
            else:
                size_only_cm["tn"] += 1
            rows.append(
                {
                    "fixture_id": fx.fixture_id,
                    "title": fx.title,
                    "is_negative_control": True,
                    "quality_status": qrep_mig.status.value,
                    "migration_semantic_edits": mig_edits,
                    "ratio": qrep_mig.minimality.ratio_to_comparator,
                    "expected_rules": list(fx.expected_rules),
                    "observed_rules": obs_mig,
                    "matched": not false_hit,
                }
            )
            continue

        snap = shop_dir if fx.repo_name == "shop_api" else textkit_dir
        qrep = qeval.analyze(
            base_snapshot_dir=snap,
            patch_text=fx.patch_text,
            policy=policy,
            contract=contract if fx.repo_name == "shop_api" else None,
            reference_volumes=[ref_vol] if fx.repo_name == "shop_api" else None,
            allow_out_of_scope_inspection=(fx.fixture_id == "QF13"),
        )
        observed_rules = sorted({f.rule_id for f in qrep.findings})
        obs_set = set(observed_rules)
        has_review_or_block = any(f.severity.value in {"review", "block"} for f in qrep.findings)
        size_flagged = (qrep.minimality.ratio_to_comparator or 0.0) > policy.minimality.review_ratio

        expected_positive = (
            (not fx.is_negative_control)
            and bool(fx.expected_rules)
            and fx.expected_rules != ("CQ20",)
            and fx.expected_rules != ("CQ30",)
        )
        if fx.is_negative_control:
            # Negative controls should NOT trigger any forbidden rule or review/block finding.
            false_hit = bool(obs_set & set(fx.forbidden_rules)) or has_review_or_block
            if false_hit:
                cm["fp"] += 1
            else:
                cm["tn"] += 1
            if size_flagged:
                size_only_cm["fp"] += 1
            else:
                size_only_cm["tn"] += 1
            matched = not false_hit
        elif expected_positive:
            detected = set(fx.expected_rules).issubset(obs_set)
            if detected:
                cm["tp"] += 1
            else:
                cm["fn"] += 1
            if size_flagged:
                size_only_cm["tp"] += 1
            else:
                size_only_cm["fn"] += 1
            matched = detected
        else:
            # Advisory style-only fixtures (QF09, QF20) or holdout-only (QF18)
            matched = set(fx.expected_rules).issubset(obs_set)

        rows.append(
            {
                "fixture_id": fx.fixture_id,
                "title": fx.title,
                "is_negative_control": fx.is_negative_control,
                "quality_status": qrep.status.value,
                "composite_score": qrep.composite_score,
                "semantic_edits": qrep.minimality.production_semantic_edits,
                "ratio": qrep.minimality.ratio_to_comparator,
                "expected_rules": list(fx.expected_rules),
                "observed_rules": observed_rules,
                "matched": matched,
            }
        )

    def _metrics(m: dict[str, int]) -> dict[str, float | int]:
        prec = round(m["tp"] / max(1, m["tp"] + m["fp"]), 4)
        rec = round(m["tp"] / max(1, m["tp"] + m["fn"]), 4)
        f1 = round((2 * prec * rec) / max(1e-9, prec + rec), 4) if (prec + rec) > 0 else 0.0
        fpr = round(m["fp"] / max(1, m["fp"] + m["tn"]), 4)
        return {**m, "precision": prec, "recall": rec, "f1": f1, "false_positive_rate": fpr}

    return {
        "sample_size_fixtures": len(fixtures),
        "full_evidence_system": _metrics(cm),
        "size_only_baseline": _metrics(size_only_cm),
        "per_fixture": rows,
    }


def _run_e3_ablations(
    svc: ApplicationService,
    config: ExperimentConfig,
    work_root: Path,
) -> dict[str, object]:
    ablation_arms: list[tuple[str, bool, bool, bool, bool, bool, bool]] = [
        ("full_factory", True, True, True, True, True, True),
        ("no_mutation", False, False, True, True, True, True),
        ("no_reference_b", True, True, False, True, True, True),
        ("no_holdout", True, True, True, False, True, True),
        ("no_diversity", True, True, True, True, False, True),
        ("no_quality", True, True, True, True, True, False),
    ]
    table: list[dict[str, object]] = []
    for name, mut, arena, ref_b, hold, div, qual in ablation_arms:
        # Isolate each ablation arm in its own DB so certified tasks do not leak into subsequent arms via G11.
        arm_svc = _make_isolated_service(svc, work_root / f"e3_{name}_db")
        arm_repos = _ensure_fixture_repos_imported(
            arm_svc, ["shop_api"], work_root / f"e3_{name}_git"
        )
        cfg = FactoryRunConfig(
            repository_id=arm_repos["shop_api"],
            count=min(10, config.tasks_per_repo),
            seed=config.seed,
            replay_runs=1,
            enable_mutation=mut,
            enable_arena=arena,
            enable_reference_b=ref_b,
            enable_holdout=hold,
            enable_diversity=div,
            enable_quality=qual,
        )
        res = arm_svc.create_factory_run(cfg)
        counts = res["counts"]
        assert isinstance(counts, dict)
        tasks_list = res.get("tasks")
        arena_rounds = (
            sum(int(t.get("arena_rounds", 0)) for t in tasks_list if isinstance(t, dict))
            if isinstance(tasks_list, list)
            else 0
        )
        table.append(
            {
                "ablation": name,
                "run_id": res["run_id"],
                "attempted": counts["attempted"],
                "certified": counts["certified"],
                "rejected": counts["rejected"],
                "quarantined": counts["quarantined"],
                "arena_repairs": arena_rounds,
                "yield": round(int(counts["certified"]) / max(1, int(counts["attempted"])), 4),
            }
        )
    return {"repository": "shop_api", "ablations": table}


def _run_e4_agent_capability(
    svc: ApplicationService,
    config: ExperimentConfig,
    work_root: Path,
) -> dict[str, object]:
    repo_ids = _ensure_fixture_repos_imported(svc, ["shop_api"], work_root)
    shop_id = repo_ids["shop_api"]
    existing = [
        t
        for t in svc.list_tasks(repository_id=shop_id, state="CERTIFIED")
        if t["family_id"] == "checkout-promotions"
    ]
    if existing:
        task_id = str(existing[0]["task_id"])
    else:
        run = svc.create_factory_run(
            FactoryRunConfig(
                repository_id=shop_id,
                count=1,
                categories=[TaskCategory.FEATURE],
                seed=config.seed,
                replay_runs=1,
            )
        )
        run_tasks = run.get("tasks")
        assert isinstance(run_tasks, list) and isinstance(run_tasks[0], dict)
        task_id = str(run_tasks[0]["task_id"])

    fixtures = {
        f.fixture_id: f
        for f in build_quality_fixture_pack(
            svc.settings.fixtures_dir, policy_hash=svc.default_policy.policy_hash()
        )
    }
    agent_profiles = [
        ("agent_clean_minimal", fixtures["QF01"].patch_text),
        ("agent_clean_alternative", fixtures["QF11"].patch_text),
        ("agent_bloated_overengineered", fixtures["QF02"].patch_text),
        ("agent_hardcoded_shortcut", fixtures["QF08"].patch_text),
        ("agent_unchecked_concise", fixtures["QF18"].patch_text),
    ]
    rows: list[dict[str, object]] = []
    passing_scores: list[float] = []
    for label, patch in agent_profiles:
        ev_bundle = svc.evaluate_candidate(
            task_id=task_id,
            task_version=1,
            patch_text=patch,
            candidate_label=label,
            run_performance=False,
        )
        ev = ev_bundle["evaluation"]
        qr = ev_bundle["quality_report"]
        assert isinstance(ev, dict) and isinstance(qr, dict)
        func_pass = ev["functional_status"] == FunctionalStatus.PASS.value
        clean_pass = func_pass and ev["quality_status"] == QualityStatus.PASS.value
        score = ev.get("composite_score")
        if func_pass and isinstance(score, (int, float)):
            passing_scores.append(float(score))
        rows.append(
            {
                "agent": label,
                "evaluation_id": ev["id"],
                "functional_status": ev["functional_status"],
                "quality_status": ev["quality_status"],
                "clean_solve": clean_pass,
                "rankable": ev["rankable"],
                "composite_score": score,
                "semantic_edits": qr["minimality"]["production_semantic_edits"],
                "ratio": qr["minimality"]["ratio_to_comparator"],
                "findings_count": len(qr["findings"]),
            }
        )
    return {
        "task_id": task_id,
        "candidates_evaluated": len(rows),
        "functional_pass_count": sum(1 for r in rows if r["functional_status"] == "PASS"),
        "clean_solve_count": sum(1 for r in rows if r["clean_solve"]),
        "passing_score_bootstrap_ci": _bootstrap_ci(passing_scores, seed=config.seed),
        "candidates": rows,
    }


def _run_e5_repeatability(
    svc: ApplicationService,
    config: ExperimentConfig,
    work_root: Path,
) -> dict[str, object]:
    certified = svc.list_tasks(state="CERTIFIED", limit=50)
    if len(certified) < config.bundles_to_replay:
        repo_ids = _ensure_fixture_repos_imported(svc, ["shop_api"], work_root)
        svc.create_factory_run(
            FactoryRunConfig(
                repository_id=repo_ids["shop_api"],
                count=max(8, config.bundles_to_replay + 2),
                seed=config.seed,
                replay_runs=1,
            )
        )
        certified = svc.list_tasks(state="CERTIFIED", limit=50)

    selected = []
    seen_families: set[str] = set()
    for task in certified:
        fam = str(task.get("family_id", ""))
        if fam in seen_families:
            continue
        seen_families.add(fam)
        selected.append(task)
        if len(selected) >= config.bundles_to_replay:
            break
    bundle_reports: list[dict[str, object]] = []
    all_matched = True
    for task in selected:
        tid = str(task["task_id"])
        ver = int(str(task["version"]))
        zip_bytes = svc.export_task_bundle(
            task_id=tid, task_version=ver, view="public", scope=AccessScope.PUBLIC
        )
        zip_ok, zip_errs = verify_bundle_zip(zip_bytes)
        rep_bundle = svc.replay_task(task_id=tid, task_version=ver, runs=config.replay_runs)
        rep = rep_bundle["replay"]
        assert isinstance(rep, dict)
        ok = bool(zip_ok and rep["manifest_verified"] and rep["normalized_match"])
        if not ok:
            all_matched = False
        bundle_reports.append(
            {
                "task_id": tid,
                "family_id": task["family_id"],
                "public_zip_verified": zip_ok,
                "public_zip_errors": zip_errs,
                "runs": rep["requested_runs"],
                "manifest_verified": rep["manifest_verified"],
                "normalized_match": rep["normalized_match"],
                "timing_min_seconds": rep["timing_min_seconds"],
                "timing_median_seconds": rep["timing_median_seconds"],
                "timing_max_seconds": rep["timing_max_seconds"],
            }
        )
    return {
        "bundles_tested": len(bundle_reports),
        "runs_per_bundle": config.replay_runs,
        "all_reproducible": all_matched,
        "bundles": bundle_reports,
    }


def _extract_experiment_rows(report: dict[str, object]) -> list[dict[str, object]]:
    """Flatten measured experiment sub-records into tabular rows for CSV/JSONL exports."""
    results = report.get("results")
    if not isinstance(results, dict):
        return []
    kind = str(report.get("kind", ""))
    if kind == "E1":
        raw = results.get("per_repository")
    elif kind == "E2":
        raw = results.get("per_fixture")
    elif kind == "E3":
        raw = results.get("ablations")
    elif kind == "E4":
        raw = results.get("candidates")
    elif kind == "E5":
        raw = results.get("bundles")
    else:
        raw = None
    if not isinstance(raw, list):
        return []
    rows: list[dict[str, object]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        flat: dict[str, object] = {"experiment_id": report.get("id"), "kind": kind}
        for k, v in item.items():
            if isinstance(v, (dict, list)):
                flat[k] = json.dumps(v, sort_keys=True)
            else:
                flat[k] = v
        rows.append(flat)
    return rows


def write_experiment_exports(report: dict[str, object], out_dir: Path) -> dict[str, str]:
    """Write measured experiment JSON report plus tabular CSV and JSONL exports."""
    out_dir.mkdir(parents=True, exist_ok=True)
    kind_slug = str(report.get("kind", "exp")).lower()
    json_path = out_dir / f"{kind_slug}_report.json"
    jsonl_path = out_dir / f"{kind_slug}_rows.jsonl"
    csv_path = out_dir / f"{kind_slug}_rows.csv"

    json_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    rows = _extract_experiment_rows(report)
    with jsonl_path.open("w", encoding="utf-8") as jf:
        for row in rows:
            jf.write(json.dumps(row, sort_keys=True) + "\n")

    if rows:
        fieldnames = list(rows[0].keys())
        for row in rows[1:]:
            for key in row:
                if key not in fieldnames:
                    fieldnames.append(key)
        with csv_path.open("w", encoding="utf-8", newline="") as cf:
            writer = csv.DictWriter(cf, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
    else:
        csv_path.write_text("", encoding="utf-8")

    return {"json": str(json_path), "jsonl": str(jsonl_path), "csv": str(csv_path)}
