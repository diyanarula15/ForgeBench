"""Thin CLI entrypoint sharing ApplicationService with the HTTP API."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from forgebench.config import load_settings
from forgebench.domain.errors import ForgeBenchError
from forgebench.domain.models import IsolationMode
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
    inspect_p.add_argument("--file", type=Path, default=None, help="Policy YAML file to validate")

    repo_parser = subparsers.add_parser("repo", help="Import and inspect repositories")
    repo_sub = repo_parser.add_subparsers(dest="repo_cmd", required=True)
    add_p = repo_sub.add_parser("add", help="Import a pinned Git repo or allowlisted HTTPS URL")
    add_p.add_argument(
        "source", type=str, help="Local Git directory, .bundle file, or allowlisted HTTPS URL"
    )
    add_p.add_argument("--commit", type=str, default=None, help="Optional commit SHA or ref to pin")
    add_p.add_argument(
        "--isolation",
        choices=[m.value for m in IsolationMode],
        default=None,
        help="Runner isolation mode",
    )
    repo_sub.add_parser("list", help="List imported repositories")
    rinspect_p = repo_sub.add_parser("inspect", help="Inspect a repository and baseline report")
    rinspect_p.add_argument("repo_id", type=str)
    rgraph_p = repo_sub.add_parser(
        "graph", help="Print AST source graph for an imported repository"
    )
    rgraph_p.add_argument("repo_id", type=str)

    quality_parser = subparsers.add_parser("quality", help="Code quality and first-party checks")
    quality_sub = quality_parser.add_subparsers(dest="quality_cmd", required=True)
    check_p = quality_sub.add_parser(
        "check", help="Check diff or working tree against quality policy"
    )
    check_p.add_argument("--base", type=str, default=None, help="Git base ref for diff scanning")
    check_p.add_argument("--profile", choices=["first-party"], default="first-party")

    serve_parser = subparsers.add_parser("serve", help="Run local FastAPI server")
    serve_parser.add_argument("--host", type=str, default=None)
    serve_parser.add_argument("--port", type=int, default=None)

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
                items = [r.model_dump(mode="json") for r in service.list_repositories()]
                print(json.dumps({"items": items}, indent=2))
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
