"""Phase 9A / 9D live multi-agent runner for unseen-repo generation and comparative AI evaluation.

Requires an explicit OpenAI-compatible endpoint and API key in the named environment variable.
Fails closed if no live credential is configured; never fabricates remote LLM outputs.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import statistics
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

from fixtures.materialize import materialize_fixture_repo
from forgebench.config import AccessScope, load_settings
from forgebench.domain.errors import ForgeBenchError
from forgebench.domain.models import IsolationMode, TaskContract
from forgebench.factory.pipeline import FactoryRunConfig
from forgebench.model_gateway import ModelBudget, ModelClient, PatchOutput
from forgebench.quality.diff import apply_patch_safely
from forgebench.service import ApplicationService

REPO_ROOT = Path(__file__).resolve().parents[1]
UNSEEN_REPOS = ("ledger_core", "cronparse", "kvcache")


def _require_live_key(api_key_env: str) -> str:
    key = os.environ.get(api_key_env, "").strip()
    if not key:
        raise RuntimeError(
            f"Missing live API key in environment variable {api_key_env}. "
            "Export a real OpenAI-compatible API key before executing live LLM pilots."
        )
    return key


def run_phase9a_live_unseen(
    *,
    model: str,
    base_url: str,
    api_key_env: str,
    isolation_mode: IsolationMode,
    tasks_per_repo: int,
    seed: int,
    export_dir: Path,
) -> dict[str, object]:
    """Generate and certify live tasks on the 3 unseen repos with zero recorded blueprints."""
    _require_live_key(api_key_env)
    rows: list[dict[str, object]] = []
    started = time.monotonic()

    with tempfile.TemporaryDirectory(prefix="fb_live9a_") as td:
        tp = Path(td)
        settings = replace(
            load_settings(
                workspace_root=REPO_ROOT,
                data_dir=tp / "data",
                model_mode="live",
                runner_mode=isolation_mode.value,
            ),
            model_provider="openai_compatible",
            model_name=model,
            model_base_url=base_url,
            model_api_key_env=api_key_env,
        )
        svc = ApplicationService(settings=settings)

        for rname in UNSEEN_REPOS:
            src = REPO_ROOT / "experiments" / "unseen_repos" / rname
            rdir, _ = materialize_fixture_repo(src, tp / f"repo_{rname}")
            imp = svc.import_repository(str(rdir), isolation_mode=isolation_mode)
            repo_obj = imp["repository"]
            assert isinstance(repo_obj, dict)
            rid = str(repo_obj["id"])

            run_res = svc.create_factory_run(
                FactoryRunConfig(
                    repository_id=rid,
                    count=tasks_per_repo,
                    seed=seed,
                    replay_runs=2,
                )
            )
            tasks_list = run_res["tasks"]
            assert isinstance(tasks_list, list)
            for t in tasks_list:
                if not isinstance(t, dict):
                    continue
                rows.append(
                    {
                        "repo": rname,
                        "model": model,
                        "task_id": str(t["task_id"]),
                        "family_id": str(t["family_id"]),
                        "category": str(t["category"]),
                        "state": str(t["state"]),
                        "repair_rounds": int(t.get("repair_rounds", 0)),
                        "comparator_tokens": t.get("comparator_tokens"),
                    }
                )

    certified = sum(1 for r in rows if r["state"] == "CERTIFIED")
    arena_repairs = sum(1 for r in rows if int(str(r["repair_rounds"])) > 0)
    report: dict[str, object] = {
        "experiment": "phase9a_live_unseen_generation",
        "model": model,
        "base_url": base_url,
        "isolation_mode": isolation_mode.value,
        "unseen_repos": list(UNSEEN_REPOS),
        "proposed": len(rows),
        "certified": certified,
        "arena_repairs": arena_repairs,
        "wall_seconds": round(time.monotonic() - started, 2),
        "rows": rows,
    }
    _export_results(export_dir, "phase9a_live_unseen", report, rows)
    return report


def run_phase9d_multi_model_eval(
    *,
    models: list[str],
    base_url: str,
    api_key_env: str,
    isolation_mode: IsolationMode,
    max_tasks: int,
    max_tokens_per_task: int,
    seed: int,
    export_dir: Path,
) -> dict[str, object]:
    """Compare real coding models on certified tasks under identical constraints and Docker isolation."""
    _require_live_key(api_key_env)
    started = time.monotonic()
    rows: list[dict[str, object]] = []

    with tempfile.TemporaryDirectory(prefix="fb_live9d_") as td:
        tp = Path(td)
        # First certify a deterministic task pool (10 certified tasks across repos) under requested isolation.
        factory_svc = ApplicationService(
            settings=load_settings(
                workspace_root=REPO_ROOT,
                data_dir=tp / "data",
                model_mode="recorded",
                runner_mode=isolation_mode.value,
            )
        )
        certified_tasks: list[tuple[str, str, int, Path]] = []
        for rname in ("shop_api", "taskflow", "textkit"):
            if len(certified_tasks) >= max_tasks:
                break
            rdir, _ = materialize_fixture_repo(REPO_ROOT / "fixtures/repos" / rname, tp / rname)
            imp = factory_svc.import_repository(str(rdir), isolation_mode=isolation_mode)
            repo_obj = imp["repository"]
            assert isinstance(repo_obj, dict)
            rid = str(repo_obj["id"])
            run_res = factory_svc.create_factory_run(
                FactoryRunConfig(repository_id=rid, count=6, seed=seed, replay_runs=1)
            )
            tlist = run_res["tasks"]
            assert isinstance(tlist, list)
            for item in tlist:
                if isinstance(item, dict) and item.get("state") == "CERTIFIED":
                    certified_tasks.append(
                        (rname, str(item["task_id"]), int(item["version"]), rdir)
                    )
                    if len(certified_tasks) >= max_tasks:
                        break

        for model_id in models:
            client = ModelClient(
                mode="live",
                provider="openai_compatible",
                model_name=model_id,
                base_url=base_url,
                api_key_env=api_key_env,
            )
            for rname, task_id, version, rdir in certified_tasks:
                # Candidate model ONLY receives public task view (strictly no holdout or references).
                pub = factory_svc.get_task_version(task_id, version, scope=AccessScope.PUBLIC)
                contract = TaskContract.model_validate(pub["contract"])
                statement = str(pub.get("statement") or "")
                t0 = time.monotonic()

                with tempfile.TemporaryDirectory(prefix="fb_src_") as src_td:
                    work_dir = Path(src_td) / "repo"
                    shutil.copytree(
                        rdir, work_dir, ignore=shutil.ignore_patterns(".git", "__pycache__")
                    )
                    if contract.mutated_base_patch:
                        apply_patch_safely(
                            work_dir, contract.mutated_base_patch, allow_test_edits=False
                        )
                    allowed_sources: dict[str, str] = {}
                    for rel in contract.allowed_paths:
                        fpath = work_dir / rel
                        if fpath.is_file():
                            allowed_sources[rel] = fpath.read_text(encoding="utf-8")

                    budget = ModelBudget(
                        max_tokens=max_tokens_per_task, max_cost_usd=2.0, max_calls=2
                    )
                    error_msg = ""
                    tokens_consumed = 0
                    functional_pass = False
                    clean_solve = False
                    ratio_val: float | None = None
                    composite_score: float | None = None
                    introduced_violations = 0
                    rule_ids: list[str] = []
                    regression_failures = 0

                    try:
                        res = client.generate(
                            role="reference_a",
                            schema=PatchOutput,
                            allowed_context={
                                "contract": contract.model_dump(mode="json"),
                                "statement": statement,
                                "allowed_sources": allowed_sources,
                                "base_commit": contract.base_commit,
                                "policy_hash": contract.quality_policy,
                                "snapshot_dir": work_dir,
                            },
                            budget=budget,
                            request_id=f"9d-{model_id}-{task_id[:8]}",
                            seed=seed,
                        )
                        tokens_consumed = res.provenance.tokens_in + res.provenance.tokens_out
                        ev = factory_svc.evaluate_candidate(
                            task_id=task_id,
                            task_version=version,
                            candidate_label=model_id,
                            patch_text=res.output.patch_text,
                            run_performance=False,
                        )
                        ev_rec = ev["evaluation"]
                        assert isinstance(ev_rec, dict)
                        functional_pass = ev_rec.get("functional_status") == "PASS"
                        quality_pass = ev_rec.get("quality_status") == "PASS"
                        clean_solve = functional_pass and quality_pass
                        qrep = ev.get("quality_report")
                        if isinstance(qrep, dict):
                            comp = qrep.get("composite_score")
                            if isinstance(comp, (int, float)):
                                composite_score = float(comp)
                            minim = qrep.get("minimality")
                            if isinstance(minim, dict) and isinstance(
                                minim.get("ratio_to_comparator"), (int, float)
                            ):
                                ratio_val = float(minim["ratio_to_comparator"])
                            findings = qrep.get("findings")
                            if isinstance(findings, list):
                                introduced_violations = len(findings)
                                rule_ids = sorted(
                                    {
                                        str(f.get("rule_id", ""))
                                        for f in findings
                                        if isinstance(f, dict) and f.get("rule_id")
                                    }
                                )
                        frep = ev.get("functional_reports")
                        if isinstance(frep, dict):
                            base_rep = frep.get("baseline")
                            if isinstance(base_rep, dict):
                                regression_failures = int(base_rep.get("failed_count", 0)) + int(
                                    base_rep.get("error_count", 0)
                                )
                    except (ForgeBenchError, ValueError, OSError) as exc:
                        error_msg = f"{type(exc).__name__}: {exc}"

                rows.append(
                    {
                        "model": model_id,
                        "repo": rname,
                        "task_id": task_id,
                        "family_id": contract.family_id,
                        "functional_pass": functional_pass,
                        "clean_solve": clean_solve,
                        "proportionality_index": ratio_val,
                        "composite_score": composite_score,
                        "introduced_violations": introduced_violations,
                        "violated_rules": rule_ids,
                        "tokens_consumed": tokens_consumed,
                        "execution_time_seconds": round(time.monotonic() - t0, 3),
                        "regression_failures": regression_failures,
                        "error": error_msg,
                    }
                )

    per_model: dict[str, dict[str, object]] = {}
    for model_id in models:
        mrows = [r for r in rows if r["model"] == model_id]
        n = max(1, len(mrows))
        ratios = [
            float(r["proportionality_index"])
            for r in mrows
            if isinstance(r["proportionality_index"], (int, float))
        ]
        scores = [
            float(r["composite_score"])
            for r in mrows
            if isinstance(r["composite_score"], (int, float))
        ]
        per_model[model_id] = {
            "tasks_evaluated": len(mrows),
            "functional_pass_rate": round(sum(1 for r in mrows if r["functional_pass"]) / n, 4),
            "clean_solve_rate": round(sum(1 for r in mrows if r["clean_solve"]) / n, 4),
            "mean_proportionality_index": round(statistics.mean(ratios), 4) if ratios else None,
            "mean_composite_score": round(statistics.mean(scores), 2) if scores else None,
            "total_introduced_violations": sum(int(str(r["introduced_violations"])) for r in mrows),
            "total_tokens_consumed": sum(int(str(r["tokens_consumed"])) for r in mrows),
            "total_execution_time_seconds": round(
                sum(float(str(r["execution_time_seconds"])) for r in mrows), 2
            ),
            "total_regression_failures": sum(int(str(r["regression_failures"])) for r in mrows),
        }

    report: dict[str, object] = {
        "experiment": "phase9d_live_multi_agent_comparison",
        "models": models,
        "base_url": base_url,
        "isolation_mode": isolation_mode.value,
        "tasks_evaluated_per_model": len(certified_tasks),
        "wall_seconds": round(time.monotonic() - started, 2),
        "per_model_summary": per_model,
        "rows": rows,
    }
    _export_results(export_dir, "phase9d_live_eval", report, rows)
    return report


def _export_results(
    export_dir: Path, stem: str, report: dict[str, object], rows: list[dict[str, object]]
) -> None:
    export_dir.mkdir(parents=True, exist_ok=True)
    (export_dir / f"{stem}.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    with (export_dir / f"{stem}.jsonl").open("w", encoding="utf-8") as jf:
        for r in rows:
            jf.write(json.dumps(r, sort_keys=True) + "\n")
    if rows:
        fieldnames = list(rows[0].keys())
        with (export_dir / f"{stem}.csv").open("w", encoding="utf-8", newline="") as cf:
            w = csv.DictWriter(cf, fieldnames=fieldnames)
            w.writeheader()
            for r in rows:
                w.writerow({k: (json.dumps(v) if isinstance(v, list) else v) for k, v in r.items()})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="ForgeBench Phase 9A / 9D live OpenAI-compatible LLM benchmark runner."
    )
    parser.add_argument("--mode", choices=("9a", "9d"), required=True)
    parser.add_argument(
        "--models",
        required=True,
        help="Comma-separated model IDs (1 model for 9a, >=2 models for 9d).",
    )
    parser.add_argument(
        "--base-url",
        default=os.environ.get("FORGEBENCH_MODEL_BASE_URL", "https://api.openai.com/v1"),
    )
    parser.add_argument("--api-key-env", default="FORGEBENCH_MODEL_API_KEY")
    parser.add_argument(
        "--isolation",
        choices=("docker_vm_isolated", "process_isolated_oracle", "trusted_local_subprocess"),
        default="docker_vm_isolated",
    )
    parser.add_argument("--tasks", type=int, default=10)
    parser.add_argument("--max-tokens", type=int, default=16000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--export-dir", default=str(REPO_ROOT / "experiments" / "results"))
    args = parser.parse_args(argv)

    models = [m.strip() for m in args.models.split(",") if m.strip()]
    iso = IsolationMode(args.isolation)
    export_dir = Path(args.export_dir)

    try:
        if args.mode == "9a":
            out = run_phase9a_live_unseen(
                model=models[0],
                base_url=args.base_url,
                api_key_env=args.api_key_env,
                isolation_mode=iso,
                tasks_per_repo=max(1, args.tasks // 3),
                seed=args.seed,
                export_dir=export_dir,
            )
        else:
            out = run_phase9d_multi_model_eval(
                models=models,
                base_url=args.base_url,
                api_key_env=args.api_key_env,
                isolation_mode=iso,
                max_tasks=args.tasks,
                max_tokens_per_task=args.max_tokens,
                seed=args.seed,
                export_dir=export_dir,
            )
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    print(json.dumps({k: v for k, v in out.items() if k != "rows"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
