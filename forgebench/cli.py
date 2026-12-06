"""Thin CLI entrypoint sharing ApplicationService with the HTTP API."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from forgebench.config import AccessScope, load_settings
from forgebench.domain.errors import ForgeBenchError
from forgebench.domain.models import IsolationMode, TaskCategory
from forgebench.factory.pipeline import FactoryRunConfig
from forgebench.service import ApplicationService


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="forge", description="ForgeBench CLI")
    parser.add_argument(
        "--data-dir", type=Path, default=None, help="Override ForgeBench data directory"
    )
    parser.add_argument(
        "--policy", type=Path, default=None, help="Override default policy YAML path"
    )

    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser(
        "health", help="Check ForgeBench runtime, DB, artifact store, and runner health"
    )

    policy_parser = subparsers.add_parser("policy", help="Inspect and validate policy files")
    policy_sub = policy_parser.add_subparsers(dest="policy_cmd", required=True)
    inspect_p = policy_sub.add_parser("inspect", help="Validate and print policy hash and summary")
    inspect_p.add_argument("--file", type=Path, default=None)

    repo_parser = subparsers.add_parser("repo", help="Import and inspect repositories")
    repo_sub = repo_parser.add_subparsers(dest="repo_cmd", required=True)
    add_p = repo_sub.add_parser("add", help="Import a pinned Git repo or allowlisted HTTPS URL")
    add_p.add_argument("source", type=str)
    add_p.add_argument("--commit", type=str, default=None)
    add_p.add_argument("--isolation", choices=[m.value for m in IsolationMode], default=None)
    repo_sub.add_parser("list", help="List imported repositories")
    rinspect_p = repo_sub.add_parser("inspect", help="Inspect a repository and baseline report")
    rinspect_p.add_argument("repo_id", type=str)
    rgraph_p = repo_sub.add_parser(
        "graph", help="Print AST source graph for an imported repository"
    )
    rgraph_p.add_argument("repo_id", type=str)

    gen_p = subparsers.add_parser("generate", help="Run the task factory on a verified repository")
    gen_p.add_argument("--repo", required=True, dest="repo_id", type=str)
    gen_p.add_argument("--count", type=int, default=6)
    gen_p.add_argument("--seed", type=int, default=42)
    gen_p.add_argument(
        "--category", action="append", choices=[c.value for c in TaskCategory], default=[]
    )
    gen_p.add_argument("--replay-runs", type=int, default=None)
    gen_p.add_argument("--concurrency", type=int, default=1)

    task_parser = subparsers.add_parser("task", help="List and inspect generated tasks")
    task_sub = task_parser.add_subparsers(dest="task_cmd", required=True)
    tlist_p = task_sub.add_parser("list", help="List tasks")
    tlist_p.add_argument("--run-id", type=str, default=None)
    tlist_p.add_argument("--state", type=str, default=None)
    tinspect_p = task_sub.add_parser("inspect", help="Inspect a task version")
    tinspect_p.add_argument("task_id", type=str)
    tinspect_p.add_argument("--version", type=int, default=1)
    tinspect_p.add_argument("--view", choices=["public", "operator"], default="operator")

    eval_p = subparsers.add_parser(
        "evaluate", help="Evaluate a candidate patch against a task version"
    )
    eval_p.add_argument("task_id", type=str)
    eval_p.add_argument("--version", type=int, default=1)
    eval_p.add_argument("--patch", required=True, type=Path)
    eval_p.add_argument("--label", type=str, default="candidate")
    eval_p.add_argument(
        "--reduce", action="store_true", help="Compute hypothetical reduction suggestions"
    )

    replay_p = subparsers.add_parser("replay", help="Replay frozen task artifacts offline")
    replay_p.add_argument("task_id", type=str)
    replay_p.add_argument("--version", type=int, default=1)
    replay_p.add_argument("--runs", type=int, default=5)

    exp_p = subparsers.add_parser("export", help="Export public or operator task bundle zip")
    exp_p.add_argument("task_id", type=str)
    exp_p.add_argument("--version", type=int, default=1)
    exp_p.add_argument("--view", choices=["public", "operator"], default="public")
    exp_p.add_argument("--out", required=True, type=Path)

    exp_run_parser = subparsers.add_parser(
        "experiment", help="Run preregistered E1-E5 benchmark experiments"
    )
    exp_run_sub = exp_run_parser.add_subparsers(dest="exp_cmd", required=True)
    er_p = exp_run_sub.add_parser("run", help="Execute experiment YAML config")
    er_p.add_argument("config_file", type=Path)
    er_p.add_argument("--out", type=Path, default=None, help="Optional JSON output file")
    er_p.add_argument(
        "--export-dir",
        type=Path,
        default=None,
        help="Optional directory for JSON/CSV/JSONL exports",
    )

    quality_parser = subparsers.add_parser("quality", help="Code quality and first-party checks")
    quality_sub = quality_parser.add_subparsers(dest="quality_cmd", required=True)
    check_p = quality_sub.add_parser(
        "check", help="Check diff or working tree against quality policy"
    )
    check_p.add_argument("--base", type=str, default=None)
    check_p.add_argument("--profile", choices=["first-party"], default="first-party")

    serve_parser = subparsers.add_parser("serve", help="Run local FastAPI server")
    serve_parser.add_argument("--host", type=str, default=None)
    serve_parser.add_argument("--port", type=int, default=None)

    harbor_parser = subparsers.add_parser(
        "harbor", help="Generate and validate Harbor v0.25.x task packages"
    )
    harbor_sub = harbor_parser.add_subparsers(dest="harbor_cmd", required=True)
    hgen_p = harbor_sub.add_parser(
        "generate", help="Run automated Harbor task factory on a local Git clone"
    )
    hgen_p.add_argument("--repo-dir", required=True, type=Path)
    hgen_p.add_argument("--out-dir", required=True, type=Path)
    hgen_p.add_argument("--count", type=int, default=5)
    hgen_p.add_argument("--model", type=str, default="gemini-3.5-flash-lite")
    hgen_p.add_argument("--author", type=str, default="PunjabiAgye oye")
    hgen_p.add_argument("--skip-docker", action="store_true")
    hgen_p.add_argument("--skip-mutation", action="store_true")
    hgen_p.add_argument("--resume", action="store_true")
    hgen_p.add_argument(
        "--isolation-mode",
        choices=["docker_vm_isolated", "trusted_local_subprocess"],
        default="docker_vm_isolated",
        help="Runner isolation mode for preflight and mutation execution (default: docker_vm_isolated)",
    )
    hgen_p.add_argument(
        "--allow-trusted-local",
        action="store_true",
        help="Explicitly opt into lower-assurance host subprocess execution (trusted repos only)",
    )
    hgen_p.add_argument(
        "--docker-image",
        type=str,
        default="forgebench-runner:py312",
        help="Pinned Docker runner image for docker_vm_isolated execution",
    )

    hval_p = harbor_sub.add_parser(
        "validate", help="Run Harbor nop/oracle Docker validation on a task package"
    )
    hval_p.add_argument("task_dir", type=Path)
    hval_p.add_argument("--out-dir", required=True, type=Path)
    hval_p.add_argument(
        "--repo-dir",
        type=Path,
        default=None,
        help="Optional pinned base clone to also run AST mutation and clean-code audit",
    )
    hval_p.add_argument(
        "--isolation-mode",
        choices=["docker_vm_isolated", "trusted_local_subprocess"],
        default="docker_vm_isolated",
        help="Runner isolation mode for mutation audit (default: docker_vm_isolated)",
    )
    hval_p.add_argument(
        "--allow-trusted-local",
        action="store_true",
        help="Explicitly opt into lower-assurance host subprocess execution (trusted repos only)",
    )
    hval_p.add_argument(
        "--docker-image",
        type=str,
        default="forgebench-runner:py312",
        help="Pinned Docker runner image for docker_vm_isolated mutation execution",
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        settings = load_settings(data_dir=args.data_dir, policy_path=args.policy)
        service = ApplicationService(settings=settings)

        if args.command == "health":
            report = service.health()
            print(json.dumps(report.model_dump(mode="json"), indent=2))
            return 0 if report.status == "ok" else 1

        if args.command == "policy" and args.policy_cmd == "inspect":
            policy, digest = service.get_policy(args.file)
            print(
                json.dumps(
                    {
                        "policy_id": policy.policy_id,
                        "schema_version": policy.schema_version,
                        "policy_hash": digest,
                    },
                    indent=2,
                )
            )
            return 0

        if args.command == "repo":
            if args.repo_cmd == "add":
                iso = IsolationMode(args.isolation) if args.isolation else None
                result = service.import_repository(
                    args.source, commit=args.commit, isolation_mode=iso
                )
                print(json.dumps(result, indent=2))
                repo_dict = result["repository"]
                assert isinstance(repo_dict, dict)
                return 0 if repo_dict["import_status"] == "READY" else 1
            if args.repo_cmd == "list":
                print(
                    json.dumps(
                        {"items": [r.model_dump(mode="json") for r in service.list_repositories()]},
                        indent=2,
                    )
                )
                return 0
            if args.repo_cmd == "inspect":
                print(json.dumps(service.get_repository(args.repo_id), indent=2))
                return 0
            if args.repo_cmd == "graph":
                print(
                    json.dumps(
                        service.get_repository_graph(args.repo_id).model_dump(mode="json"), indent=2
                    )
                )
                return 0

        if args.command == "generate":
            cfg = FactoryRunConfig(
                repository_id=args.repo_id,
                count=args.count,
                categories=[TaskCategory(c) for c in args.category],
                seed=args.seed,
                replay_runs=args.replay_runs,
                concurrency=args.concurrency,
            )
            res = service.create_factory_run(cfg, policy_path=args.policy, run_async=False)
            print(json.dumps(res, indent=2))
            return 0

        if args.command == "task":
            if args.task_cmd == "list":
                print(
                    json.dumps(
                        {"items": service.list_tasks(run_id=args.run_id, state=args.state)},
                        indent=2,
                    )
                )
                return 0
            if args.task_cmd == "inspect":
                scope = AccessScope.OPERATOR if args.view == "operator" else AccessScope.PUBLIC
                print(
                    json.dumps(
                        service.get_task_version(args.task_id, args.version, scope=scope), indent=2
                    )
                )
                return 0

        if args.command == "evaluate":
            patch_text = args.patch.read_text(encoding="utf-8")
            res = service.evaluate_candidate(
                task_id=args.task_id,
                task_version=args.version,
                patch_text=patch_text,
                candidate_label=args.label,
                include_reduction=args.reduce,
            )
            print(json.dumps(res, indent=2))
            return 0

        if args.command == "replay":
            res = service.replay_task(
                task_id=args.task_id, task_version=args.version, runs=args.runs
            )
            print(json.dumps(res, indent=2))
            rep = res["replay"]
            assert isinstance(rep, dict)
            return 0 if (rep["manifest_verified"] and rep["normalized_match"]) else 1

        if args.command == "export":
            scope = AccessScope.OPERATOR if args.view == "operator" else AccessScope.PUBLIC
            blob = service.export_task_bundle(
                task_id=args.task_id,
                task_version=args.version,
                view=args.view,
                scope=scope,
            )
            args.out.write_bytes(blob)
            print(
                json.dumps({"out": str(args.out), "view": args.view, "bytes": len(blob)}, indent=2)
            )
            return 0

        if args.command == "experiment" and args.exp_cmd == "run":
            from forgebench.evaluation.experiments import write_experiment_exports

            res = service.run_experiment_file(args.config_file)
            if args.export_dir is not None:
                res["exported_files"] = write_experiment_exports(res, args.export_dir)
            out_text = json.dumps(res, indent=2)
            if args.out is not None:
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(out_text, encoding="utf-8")
            print(out_text)
            return 0

        if args.command == "quality" and args.quality_cmd == "check":
            result = service.check_first_party_quality(base_ref=args.base)
            print(json.dumps(result, indent=2))
            return 0 if result["status"] == "PASS" else 1

        if args.command == "serve":
            import uvicorn

            from forgebench.api.app import create_app

            host = args.host or settings.api_host
            port = args.port or settings.api_port
            uvicorn.run(create_app(service=service), host=host, port=port)
            return 0

        if args.command == "harbor" and args.harbor_cmd == "generate":
            from forgebench.domain.models import IsolationMode
            from forgebench.factory.harbor_pipeline import run_harbor_task_factory

            harbor_report = run_harbor_task_factory(
                repo_dir=args.repo_dir.resolve(),
                out_dir=args.out_dir.resolve(),
                count=args.count,
                model_name=args.model,
                author_name=args.author,
                run_docker_validation=not args.skip_docker,
                run_mutation_audit=not args.skip_mutation,
                resume_existing=args.resume,
                workspace_root=settings.workspace_root,
                isolation_mode=IsolationMode(args.isolation_mode),
                docker_image=args.docker_image,
                allow_trusted_local=args.allow_trusted_local,
            )
            print(json.dumps(harbor_report, indent=2))
            raw_exported = harbor_report.get("exported_count")
            exported = raw_exported if isinstance(raw_exported, int) else 0
            return 0 if exported >= args.count else 1

        if args.command == "harbor" and args.harbor_cmd == "validate":
            from forgebench.domain.models import IsolationMode
            from forgebench.evaluation.harbor import (
                run_harbor_mutation_and_quality,
                run_harbor_validation,
            )

            val_res = run_harbor_validation(args.task_dir.resolve(), args.out_dir.resolve())
            payload: dict[str, object] = val_res.model_dump(mode="json")
            if args.repo_dir is not None:
                audit_res = run_harbor_mutation_and_quality(
                    args.task_dir.resolve(),
                    args.repo_dir.resolve(),
                    service.default_policy,
                    isolation_mode=IsolationMode(args.isolation_mode),
                    docker_image=args.docker_image,
                    allow_trusted_local=args.allow_trusted_local,
                )
                payload["mutation_and_quality"] = audit_res.model_dump(mode="json")
            print(json.dumps(payload, indent=2))
            return 0 if val_res.passed_validation else 1

        parser.print_help()
        return 2
    except ForgeBenchError as exc:
        print(
            json.dumps(
                {"code": exc.code.value, "message": exc.message, "safe_details": exc.safe_details},
                indent=2,
            ),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
