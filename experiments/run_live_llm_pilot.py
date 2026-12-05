"""Phase 9A/9D and Phase 10A/10C/10D live OpenAI-compatible LLM benchmark runner.

Requires an explicit OpenAI-compatible endpoint and API key in the named environment variable.
Fails closed with status=BLOCKED (exit code 2) when credentials are unavailable; never fabricates
remote model outputs or substitutes a local scripted HTTP server for genuine LLM reasoning.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import resource
import shutil
import statistics
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

from fixtures.materialize import materialize_fixture_repo
from forgebench.config import AccessScope, load_settings
from forgebench.domain.errors import ErrorCode, ForgeBenchError
from forgebench.domain.models import IsolationMode, TaskContract
from forgebench.factory.pipeline import FactoryRunConfig
from forgebench.model_gateway import ModelBudget, ModelClient, PatchOutput
from forgebench.quality.diff import apply_patch_safely
from forgebench.service import ApplicationService

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_EXTERNAL_MANIFEST = REPO_ROOT / "experiments" / "external_repos_manifest.json"


def _require_live_key(api_key_env: str) -> str:
    key = os.environ.get(api_key_env, "").strip()
    if not key:
        raise RuntimeError(
            f"BLOCKED: Missing live LLM API key in environment variable {api_key_env}. "
            "Export a real OpenAI-compatible API key before executing genuine LLM benchmarks."
        )
    return key


def _load_repo_specs(manifest_path: Path | None) -> list[dict[str, str]]:
    if manifest_path is not None and manifest_path.is_file():
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        repos = data.get("repositories", [])
        if isinstance(repos, list) and repos:
            out: list[dict[str, str]] = []
            for item in repos:
                if isinstance(item, dict) and item.get("url") and item.get("commit_sha"):
                    out.append(
                        {
                            "name": str(item.get("name", "")),
                            "source": str(item["url"]),
                            "commit": str(item["commit_sha"]),
                            "kind": "remote",
                        }
                    )
            if out:
                return out
    return [
        {
            "name": name,
            "source": str(REPO_ROOT / "experiments" / "unseen_repos" / name),
            "commit": "",
            "kind": "local",
        }
        for name in ("ledger_core", "cronparse", "kvcache")
    ]


def run_live_generation(
    *,
    model: str,
    base_url: str,
    api_key_env: str,
    isolation_mode: IsolationMode,
    tasks_per_repo: int,
    seed: int,
    manifest_path: Path | None,
    export_dir: Path,
    stem: str = "phase10c_live_generation",
) -> dict[str, object]:
    """Generate and certify fresh tasks on pinned repositories using a genuine live LLM."""
    _require_live_key(api_key_env)
    repo_specs = _load_repo_specs(manifest_path)
    rows: list[dict[str, object]] = []
    model_records: list[dict[str, object]] = []
    started = time.monotonic()

    with tempfile.TemporaryDirectory(prefix="fb_live_gen_") as td:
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

        for spec in repo_specs:
            if spec["kind"] == "local":
                rdir, _ = materialize_fixture_repo(
                    Path(spec["source"]), tp / f"repo_{spec['name']}"
                )
                imp = svc.import_repository(str(rdir), isolation_mode=isolation_mode)
            else:
                imp = svc.import_repository(
                    spec["source"],
                    commit=spec["commit"] or None,
                    isolation_mode=isolation_mode,
                )
            repo_obj = imp["repository"]
            assert isinstance(repo_obj, dict)
            rid = str(repo_obj["id"])
            log_offset = len(svc.model_client.access_log)
            t_repo = time.monotonic()

            run_res = svc.create_factory_run(
                FactoryRunConfig(
                    repository_id=rid,
                    count=tasks_per_repo,
                    seed=seed,
                    replay_runs=2,
                )
            )
            repo_wall = round(time.monotonic() - t_repo, 3)
            new_calls = svc.model_client.access_log[log_offset:]
            for prov in new_calls:
                rec = prov.model_dump(mode="json")
                rec["repo"] = spec["name"]
                model_records.append(rec)

            tasks_list = run_res["tasks"]
            assert isinstance(tasks_list, list)
            for t in tasks_list:
                if not isinstance(t, dict):
                    continue
                rows.append(
                    {
                        "repo": spec["name"],
                        "commit_sha": str(repo_obj.get("commit_sha", "")),
                        "model": model,
                        "task_id": str(t["task_id"]),
                        "family_id": str(t["family_id"]),
                        "category": str(t["category"]),
                        "state": str(t["state"]),
                        "repair_rounds": int(t.get("repair_rounds", 0)),
                        "comparator_tokens": t.get("comparator_tokens"),
                        "repo_wall_seconds": repo_wall,
                    }
                )

    certified = sum(1 for r in rows if r["state"] == "CERTIFIED")
    rejected = sum(1 for r in rows if r["state"] == "REJECTED")
    quarantined = sum(1 for r in rows if r["state"] == "QUARANTINED")
    infra_errors = sum(1 for r in rows if r["state"] == "INFRA_ERROR")
    arena_repairs = sum(1 for r in rows if int(str(r["repair_rounds"])) > 0)
    total_tokens = sum(
        int(str(m.get("tokens_in", 0))) + int(str(m.get("tokens_out", 0))) for m in model_records
    )
    total_cost = round(sum(float(str(m.get("estimated_cost_usd", 0.0))) for m in model_records), 6)
    peak_rss_kb = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)

    report: dict[str, object] = {
        "status": "COMPLETED",
        "experiment": stem,
        "model": model,
        "base_url": base_url,
        "isolation_mode": isolation_mode.value,
        "repositories": [s["name"] for s in repo_specs],
        "proposed": len(rows),
        "certified": certified,
        "rejected": rejected,
        "quarantined": quarantined,
        "infra_errors": infra_errors,
        "certification_yield": round(certified / max(1, len(rows)), 4),
        "arena_repairs": arena_repairs,
        "total_model_calls": len(model_records),
        "model_calls_per_certified_task": round(len(model_records) / certified, 2)
        if certified
        else None,
        "total_tokens": total_tokens,
        "total_cost_usd": total_cost,
        "cost_per_certified_task_usd": round(total_cost / certified, 6) if certified else None,
        "wall_seconds": round(time.monotonic() - started, 2),
        "peak_rss_kb": peak_rss_kb,
        "model_execution_records": model_records,
        "rows": rows,
    }
    _export_results(export_dir, stem, report, rows)
    return report


def run_multi_model_eval(
    *,
    models: list[str],
    base_url: str,
    api_key_env: str,
    isolation_mode: IsolationMode,
    max_tasks: int,
    max_tokens_per_task: int,
    seed: int,
    export_dir: Path,
    stem: str = "phase10d_multi_model_eval",
) -> dict[str, object]:
    """Compare real coding models on certified tasks under identical constraints and Docker isolation."""
    _require_live_key(api_key_env)
    started = time.monotonic()
    rows: list[dict[str, object]] = []
    model_records: list[dict[str, object]] = []

    with tempfile.TemporaryDirectory(prefix="fb_live_eval_") as td:
        tp = Path(td)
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
                # Candidate model strictly receives PUBLIC task view only (no holdouts, no references).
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
                    outcome_category = "infra_error"
                    tokens_in = 0
                    tokens_out = 0
                    cost_usd = 0.0
                    latency_ms = 0.0
                    retry_count = 0
                    response_hash = ""
                    functional_pass = False
                    clean_solve = False
                    semantic_edit_volume: int | None = None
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
                            request_id=f"eval-{model_id}-{task_id[:8]}",
                            seed=seed,
                        )
                        tokens_in = res.provenance.tokens_in
                        tokens_out = res.provenance.tokens_out
                        cost_usd = res.provenance.estimated_cost_usd
                        latency_ms = res.provenance.latency_ms
                        retry_count = res.provenance.retry_count
                        response_hash = res.provenance.response_hash
                        model_records.append(res.provenance.model_dump(mode="json"))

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
                        if clean_solve:
                            outcome_category = "clean_solve"
                        elif functional_pass:
                            outcome_category = "functional_pass_quality_issue"
                        else:
                            outcome_category = "functional_failure"

                        qrep = ev.get("quality_report")
                        if isinstance(qrep, dict):
                            # Never rank functionally incorrect solutions by cleanliness.
                            comp = qrep.get("composite_score")
                            if functional_pass and isinstance(comp, (int, float)):
                                composite_score = float(comp)
                            minim = qrep.get("minimality")
                            if isinstance(minim, dict):
                                if isinstance(minim.get("production_semantic_edits"), int):
                                    semantic_edit_volume = int(minim["production_semantic_edits"])
                                if isinstance(minim.get("ratio_to_comparator"), (int, float)):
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
                    except ForgeBenchError as exc:
                        error_msg = f"{exc.code.value}: {exc.message}"
                        if exc.code in {
                            ErrorCode.MODEL_SCHEMA_INVALID,
                            ErrorCode.UNSAFE_PATCH,
                            ErrorCode.BUDGET_EXHAUSTED,
                        }:
                            outcome_category = "incomplete_attempt"
                        else:
                            outcome_category = "infra_error"
                    except (ValueError, OSError) as exc:
                        error_msg = f"{type(exc).__name__}: {exc}"
                        outcome_category = "infra_error"

                rows.append(
                    {
                        "model": model_id,
                        "repo": rname,
                        "task_id": task_id,
                        "family_id": contract.family_id,
                        "outcome_category": outcome_category,
                        "functional_pass": functional_pass,
                        "clean_solve": clean_solve,
                        "semantic_edit_volume": semantic_edit_volume,
                        "proportionality_index": ratio_val,
                        "quality_score": composite_score,
                        "introduced_violations": introduced_violations,
                        "violated_rules": rule_ids,
                        "regression_failures": regression_failures,
                        "tokens_in": tokens_in,
                        "tokens_out": tokens_out,
                        "tokens_consumed": tokens_in + tokens_out,
                        "cost_usd": cost_usd,
                        "latency_ms": latency_ms,
                        "retry_count": retry_count,
                        "response_hash": response_hash,
                        "execution_time_seconds": round(time.monotonic() - t0, 3),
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
            float(r["quality_score"])
            for r in mrows
            if r["functional_pass"] and isinstance(r["quality_score"], (int, float))
        ]
        per_model[model_id] = {
            "tasks_evaluated": len(mrows),
            "functional_pass_rate": round(sum(1 for r in mrows if r["functional_pass"]) / n, 4),
            "clean_solve_rate": round(sum(1 for r in mrows if r["clean_solve"]) / n, 4),
            "incomplete_attempts": sum(
                1 for r in mrows if r["outcome_category"] == "incomplete_attempt"
            ),
            "infra_errors": sum(1 for r in mrows if r["outcome_category"] == "infra_error"),
            "functional_failures": sum(
                1 for r in mrows if r["outcome_category"] == "functional_failure"
            ),
            "mean_proportionality_index": round(statistics.mean(ratios), 4) if ratios else None,
            "mean_passing_quality_score": round(statistics.mean(scores), 2) if scores else None,
            "total_introduced_violations": sum(int(str(r["introduced_violations"])) for r in mrows),
            "total_regression_failures": sum(int(str(r["regression_failures"])) for r in mrows),
            "total_tokens_consumed": sum(int(str(r["tokens_consumed"])) for r in mrows),
            "total_cost_usd": round(sum(float(str(r["cost_usd"])) for r in mrows), 6),
            "total_execution_time_seconds": round(
                sum(float(str(r["execution_time_seconds"])) for r in mrows), 2
            ),
        }

    report: dict[str, object] = {
        "status": "COMPLETED",
        "experiment": stem,
        "models": models,
        "base_url": base_url,
        "isolation_mode": isolation_mode.value,
        "tasks_evaluated_per_model": len(certified_tasks),
        "wall_seconds": round(time.monotonic() - started, 2),
        "peak_rss_kb": int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss),
        "per_model_summary": per_model,
        "model_execution_records": model_records,
        "rows": rows,
    }
    _export_results(export_dir, stem, report, rows)
    return report


def _export_results(
    export_dir: Path, stem: str, report: dict[str, object], rows: list[dict[str, object]]
) -> None:
    export_dir.mkdir(parents=True, exist_ok=True)
    (export_dir / f"{stem}.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    with (export_dir / f"{stem}.jsonl").open("w", encoding="utf-8") as jf:
        for row in rows:
            jf.write(json.dumps(row, sort_keys=True) + "\n")
    if rows:
        fieldnames = list(rows[0].keys())
        with (export_dir / f"{stem}.csv").open("w", encoding="utf-8", newline="") as cf:
            w = csv.DictWriter(cf, fieldnames=fieldnames)
            w.writeheader()
            for row in rows:
                w.writerow(
                    {k: (json.dumps(v) if isinstance(v, list) else v) for k, v in row.items()}
                )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="ForgeBench Phase 9/10 live OpenAI-compatible LLM benchmark runner."
    )
    parser.add_argument("--mode", choices=("9a", "9d", "10c", "10d"), required=True)
    parser.add_argument(
        "--models",
        required=True,
        help="Comma-separated model IDs (1 model for 9a/10c, >=2 models for 9d/10d).",
    )
    parser.add_argument(
        "--base-url",
        default=os.environ.get("FORGEBENCH_MODEL_BASE_URL", "https://api.openai.com/v1"),
    )
    parser.add_argument("--api-key-env", default="FORGEBENCH_MODEL_API_KEY")
    parser.add_argument(
        "--repos-manifest",
        default=str(DEFAULT_EXTERNAL_MANIFEST),
        help="External repository provenance manifest JSON (used by --mode 10c).",
    )
    parser.add_argument(
        "--isolation",
        choices=("docker_vm_isolated", "process_isolated_oracle", "trusted_local_subprocess"),
        default="docker_vm_isolated",
    )
    parser.add_argument("--tasks", type=int, default=15)
    parser.add_argument("--max-tokens", type=int, default=16000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--export-dir", default=str(REPO_ROOT / "experiments" / "results"))
    args = parser.parse_args(argv)

    models = [m.strip() for m in args.models.split(",") if m.strip()]
    iso = IsolationMode(args.isolation)
    export_dir = Path(args.export_dir)

    try:
        if args.mode in {"9a", "10c"}:
            manifest = Path(args.repos_manifest) if args.mode == "10c" else None
            out = run_live_generation(
                model=models[0],
                base_url=args.base_url,
                api_key_env=args.api_key_env,
                isolation_mode=iso,
                tasks_per_repo=max(1, args.tasks // 3),
                seed=args.seed,
                manifest_path=manifest,
                export_dir=export_dir,
                stem="phase10c_live_generation" if args.mode == "10c" else "phase9a_live_unseen",
            )
        else:
            out = run_multi_model_eval(
                models=models,
                base_url=args.base_url,
                api_key_env=args.api_key_env,
                isolation_mode=iso,
                max_tasks=args.tasks,
                max_tokens_per_task=args.max_tokens,
                seed=args.seed,
                export_dir=export_dir,
                stem="phase10d_multi_model_eval" if args.mode == "10d" else "phase9d_live_eval",
            )
    except RuntimeError as exc:
        print(
            json.dumps(
                {
                    "status": "BLOCKED",
                    "mode": args.mode,
                    "api_key_env": args.api_key_env,
                    "reason": str(exc),
                },
                indent=2,
            ),
            file=sys.stderr,
        )
        return 2

    print(
        json.dumps(
            {k: v for k, v in out.items() if k not in {"rows", "model_execution_records"}},
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
