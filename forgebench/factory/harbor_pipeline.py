"""Automated AST-guided live-LLM Harbor v0.25.x Coding Task Factory pipeline."""

from __future__ import annotations

import ast
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from forgebench.domain.canonical import sha256_json
from forgebench.domain.errors import ErrorCode, ForgeBenchError
from forgebench.domain.models import ExecutionReport, IsolationMode
from forgebench.domain.policy import load_policy
from forgebench.domain.redaction import scan_secrets
from forgebench.evaluation.harbor import (
    HarborMutationSummary,
    HarborTaskSpec,
    HarborValidationResult,
    export_harbor_task,
    run_harbor_mutation_and_quality,
    run_harbor_validation,
)
from forgebench.evaluation.runner_client import TRUSTED_LOCAL_WARNING, RunnerClient
from forgebench.evaluation.validator import find_weak_or_tautological_tests
from forgebench.model_gateway import (
    FileEdit,
    ModelBudget,
    _compile_file_edits_to_diff,
    _extract_json_content,
    _parse_retry_after_seconds,
    _validate_generated_test_ast,
)
from forgebench.quality.diff import apply_patch_safely, normalize_relative_path
from forgebench.repository.graph import (
    RepositoryGraph,
    SymbolNode,
    analyze_repository,
    extract_symbol_scoped_source,
)
from runner.protocol import ExecutionRequest

SLUG_CLEAN_RE = re.compile(r"[^a-z0-9]+")


class FeatureProposalOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: str = Field(min_length=4, max_length=60)
    title: str = Field(min_length=8, max_length=140)
    category: Literal["feature", "api_evolution", "input_validation"] = "feature"
    difficulty: Literal["medium", "hard"] = "medium"
    target_symbol: str = Field(min_length=1, max_length=120)
    instruction_md: str = Field(min_length=200)


class ReferencePatchOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    edits: list[FileEdit] = Field(min_length=1, max_length=16)
    summary: str = ""


class FeatureTestOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    test_code: str = Field(min_length=120)
    test_names: list[str] = Field(min_length=4)


class TelemetryRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: str
    target_file: str
    attempt: int
    model_name: str
    tokens_in: int
    tokens_out: int
    latency_ms: float
    prompt_hash: str
    response_hash: str
    status: str


class TaskAttemptRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_file: str
    task_id: str
    title: str
    status: Literal["EXPORTED", "REJECTED"]
    reason: str
    repair_rounds: int
    fail_to_pass_count: int = 0
    pass_to_pass_targets: list[str] = Field(default_factory=list)
    harbor_dir: str | None = None


def _load_dotenv_if_present(workspace_root: Path) -> None:
    env_file = workspace_root / ".env.local"
    if not env_file.is_file():
        return
    for raw_line in env_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        cleaned = value.strip().strip('"').strip("'")
        if key.strip() and key.strip() not in os.environ:
            os.environ[key.strip()] = cleaned


def _normalize_slug(raw: str, prefix: str = "task") -> str:
    clean_prefix = SLUG_CLEAN_RE.sub("-", prefix.lower()).strip("-") or "task"
    slug = SLUG_CLEAN_RE.sub("-", raw.lower()).strip("-")
    if not slug.startswith(f"{clean_prefix}-"):
        slug = f"{clean_prefix}-{slug}"
    return slug[:60].rstrip("-")


def _resolve_git_meta(repo_dir: Path) -> tuple[str, str, str]:
    sha_proc = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=str(repo_dir),
        capture_output=True,
        text=True,
        check=True,
    )
    commit_sha = sha_proc.stdout.strip().lower()
    url_proc = subprocess.run(
        ["git", "config", "--get", "remote.origin.url"],
        cwd=str(repo_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    raw_url = url_proc.stdout.strip()
    if raw_url.endswith(".git"):
        raw_url = raw_url[:-4]
    license_spdx = "UNKNOWN"
    pyproject = repo_dir / "pyproject.toml"
    if pyproject.is_file():
        text = pyproject.read_text(encoding="utf-8")
        m = re.search(r'license\s*=\s*"([^"]+)"', text)
        if m:
            license_spdx = m.group(1)
    return raw_url, commit_sha, license_spdx


def _select_distinct_module_targets(
    graph: RepositoryGraph,
    repo_dir: Path,
    *,
    limit: int = 8,
) -> list[tuple[str, list[SymbolNode]]]:
    """Select distinct public production modules across separate subsystems, ordered by modularity."""
    syms_by_file: dict[str, list[SymbolNode]] = {}
    for sym in graph.symbols:
        if sym.is_test or sym.kind == "module":
            continue
        if sym.is_public:
            syms_by_file.setdefault(sym.path, []).append(sym)

    excluded_names = {
        "__init__.py",
        "_compat.py",
        "_winconsole.py",
        "_utils.py",
        "globals.py",
        "testing.py",
    }
    excluded_dirs = {"examples", "docs", "doc", "scripts", "tests", "benchmark", "benchmarks"}
    ranked: list[tuple[tuple[int, int, str], str, list[SymbolNode]]] = []
    for rel_path, symbols in syms_by_file.items():
        path_parts = {part.lower() for part in Path(rel_path).parts[:-1]}
        if path_parts & excluded_dirs:
            continue
        name = Path(rel_path).name
        if name in excluded_names or name.startswith("_"):
            continue
        full_path = repo_dir / rel_path
        if not full_path.is_file():
            continue
        size = full_path.stat().st_size
        if size < 2_000 or len(symbols) < 2:
            continue
        # Prefer focused modules (6KB-55KB) over large monoliths for whole-module reasoning.
        size_tier = 0 if 6_000 <= size <= 55_000 else (1 if size < 6_000 else 2)
        ranked.append(((size_tier, abs(size - 22_000), rel_path), rel_path, symbols))

    ranked.sort(key=lambda item: item[0])
    return [(rel_path, syms) for _, rel_path, syms in ranked[:limit]]


def _extract_module_context(
    repo_dir: Path,
    rel_path: str,
    target_symbols: list[str] | None = None,
    max_chars: int = 26_000,
) -> str:
    """Delegate verbatim AST symbol-scoped source slicing to canonical graph.extract_symbol_scoped_source."""
    source = (repo_dir / rel_path).read_text(encoding="utf-8")
    return extract_symbol_scoped_source(source, target_symbols or [], max_chars=max_chars)


def _discover_regression_targets(
    repo_dir: Path,
    target_file: str,
    *,
    max_submodule_files: int = 6,
    max_core_files: int = 5,
) -> list[str]:
    """Map a target module to both submodule-matched and core top-level upstream regression tests.

    Keeps submodule and core budgets separate so a multi-file test_<stem>/ directory cannot
    truncate core repository regression suites.
    """
    stem = Path(target_file).stem
    tests_root = repo_dir / "tests"
    if not tests_root.is_dir():
        alt = repo_dir / "test"
        if alt.is_dir():
            tests_root = alt
        else:
            return []

    rel_root = tests_root.relative_to(repo_dir).as_posix()
    submodule_targets: list[str] = []
    direct_file = tests_root / f"test_{stem}.py"
    if direct_file.is_file():
        submodule_targets.append(f"{rel_root}/test_{stem}.py")

    direct_dir = tests_root / f"test_{stem}"
    if direct_dir.is_dir():
        for child in sorted(direct_dir.glob("test_*.py")):
            submodule_targets.append(child.relative_to(repo_dir).as_posix())
            if len(submodule_targets) >= max_submodule_files:
                break

    core_targets: list[str] = []
    for child in sorted(tests_root.glob("test_*.py")):
        rel = child.relative_to(repo_dir).as_posix()
        if rel not in submodule_targets:
            core_targets.append(rel)
            if len(core_targets) >= max_core_files:
                break

    deduped: list[str] = []
    for item in submodule_targets + core_targets:
        if item not in deduped:
            deduped.append(item)
    return deduped


def _resolve_harbor_runner(
    *,
    runner_client: RunnerClient | None = None,
    isolation_mode: IsolationMode = IsolationMode.DOCKER_VM_ISOLATED,
    docker_image: str = "forgebench-runner:py312",
    allow_trusted_local: bool = False,
) -> tuple[RunnerClient, IsolationMode, str]:
    effective_mode = runner_client.default_mode if runner_client is not None else isolation_mode
    effective_image = runner_client.docker_image if runner_client is not None else docker_image
    if effective_mode == IsolationMode.TRUSTED_LOCAL_SUBPROCESS and not allow_trusted_local:
        raise ForgeBenchError(
            ErrorCode.FORBIDDEN_SCOPE,
            "Trusted local subprocess execution requires explicit allow_trusted_local=True opt-in; "
            "use docker_vm_isolated for untrusted repositories or generated code.",
            status_code=400,
        )
    client = runner_client or RunnerClient(
        default_mode=effective_mode,
        docker_image=effective_image,
    )
    return client, effective_mode, effective_image


def _filter_baseline_passing_targets(
    repo_dir: Path,
    targets: list[str],
    *,
    runner_client: RunnerClient | None = None,
    isolation_mode: IsolationMode = IsolationMode.DOCKER_VM_ISOLATED,
    docker_image: str = "forgebench-runner:py312",
    allow_trusted_local: bool = False,
) -> list[str]:
    """Verify discovered regression targets pass on unmodified base via isolated RunnerClient."""
    if not targets:
        return []
    client, effective_mode, effective_image = _resolve_harbor_runner(
        runner_client=runner_client,
        isolation_mode=isolation_mode,
        docker_image=docker_image,
        allow_trusted_local=allow_trusted_local,
    )
    probe = client.execute_ephemeral(
        ExecutionRequest(
            snapshot_dir=repo_dir,
            test_argv=["python", "-m", "pytest", "-o", "addopts=-m 'not stress'", *targets],
            limits=client.default_limits(timeout_seconds=120),
            isolation_mode=effective_mode,
            docker_image=effective_image,
        ),
        allow_trusted_local=allow_trusted_local,
    )
    if probe.exit_code == 0 and probe.failed_count == 0 and probe.error_count == 0:
        return targets
    passing: list[str] = []
    for target in targets:
        single = client.execute_ephemeral(
            ExecutionRequest(
                snapshot_dir=repo_dir,
                test_argv=["python", "-m", "pytest", "-o", "addopts=-m 'not stress'", target],
                limits=client.default_limits(timeout_seconds=60),
                isolation_mode=effective_mode,
                docker_image=effective_image,
            ),
            allow_trusted_local=allow_trusted_local,
        )
        if single.exit_code == 0 and single.failed_count == 0 and single.error_count == 0:
            passing.append(target)
    return passing


def _pick_test_style_example(repo_dir: Path, pass_to_pass: list[str]) -> str:
    for rel in pass_to_pass:
        p = repo_dir / rel
        if p.is_file():
            return p.read_text(encoding="utf-8")[:3500]
    return ""


def _call_llm_json(
    *,
    base_url: str,
    api_key: str,
    model_name: str,
    role: str,
    target_file: str,
    attempt: int,
    system_prompt: str,
    user_prompt: str,
    telemetry: list[TelemetryRecord],
    budget: ModelBudget | None = None,
) -> dict[str, object]:
    if scan_secrets(system_prompt) or scan_secrets(user_prompt):
        raise ForgeBenchError(
            ErrorCode.FORBIDDEN_SCOPE,
            "Secret material detected in Harbor model prompt; transmission blocked.",
            status_code=400,
        )

    payload = {
        "model": model_name,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.2,
        "max_tokens": 8192,
        "response_format": {"type": "json_object"},
    }
    prompt_hash = sha256_json(payload)[:16]
    est_tokens_in = max(1, (len(system_prompt) + len(user_prompt)) // 4)
    last_err: Exception | None = None

    for retry in range(1, 3):
        if budget is not None:
            budget.check_before_call(est_tokens_in)
        call_payload = dict(payload)
        if retry == 2:
            call_payload.pop("response_format", None)

        resp: httpx.Response | None = None
        start = time.monotonic()
        for http_try in range(1, 4):
            resp = httpx.post(
                f"{base_url.rstrip('/')}/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json=call_payload,
                timeout=90.0,
            )
            if resp.status_code in {429, 502, 503, 504} and http_try < 3:
                wait_s = _parse_retry_after_seconds(resp.headers.get("Retry-After"))
                time.sleep(min(wait_s if wait_s is not None else float(2**http_try), 15.0))
                continue
            break

        assert resp is not None
        latency_ms = round((time.monotonic() - start) * 1000.0, 2)
        if resp.status_code != 200:
            telemetry.append(
                TelemetryRecord(
                    role=role,
                    target_file=target_file,
                    attempt=attempt,
                    model_name=model_name,
                    tokens_in=0,
                    tokens_out=0,
                    latency_ms=latency_ms,
                    prompt_hash=prompt_hash,
                    response_hash="http_error",
                    status=f"HTTP_{resp.status_code}",
                )
            )
            raise ForgeBenchError(
                ErrorCode.MODEL_NOT_CONFIGURED,
                f"Live model HTTP {resp.status_code} for {role} on {target_file}",
                status_code=503,
            )

        body = resp.json()
        raw_content = body["choices"][0]["message"].get("content")
        content = str(raw_content) if raw_content is not None else ""
        usage = body.get("usage") or {}
        tokens_in = int(usage.get("prompt_tokens", 0))
        tokens_out = int(usage.get("completion_tokens", 0))
        if budget is not None:
            budget.consume(tokens_in, tokens_out, 0.0)
        resp_hash = sha256_json({"content": content})[:16]
        try:
            parsed_raw = _extract_json_content(content)
            if not isinstance(parsed_raw, dict):
                raise ValueError("Parsed JSON root is not an object")
            parsed = {str(k): v for k, v in parsed_raw.items()}
            telemetry.append(
                TelemetryRecord(
                    role=role,
                    target_file=target_file,
                    attempt=attempt,
                    model_name=model_name,
                    tokens_in=tokens_in,
                    tokens_out=tokens_out,
                    latency_ms=latency_ms,
                    prompt_hash=prompt_hash,
                    response_hash=resp_hash,
                    status="OK",
                )
            )
            return parsed
        except (ValueError, json.JSONDecodeError) as exc:
            last_err = exc
            telemetry.append(
                TelemetryRecord(
                    role=role,
                    target_file=target_file,
                    attempt=attempt,
                    model_name=model_name,
                    tokens_in=tokens_in,
                    tokens_out=tokens_out,
                    latency_ms=latency_ms,
                    prompt_hash=prompt_hash,
                    response_hash=resp_hash,
                    status=f"JSON_RETRY_{retry}",
                )
            )
    raise ValueError(f"Model failed to return valid JSON after retries: {last_err}")


def _compile_edits_to_patch(repo_dir: Path, edits: list[FileEdit], allowed_file: str) -> str:
    """Compile verbatim search/replace edits via canonical _compile_file_edits_to_diff with target guard."""
    allowed_norm = normalize_relative_path(allowed_file)
    for edit in edits:
        clean_path = normalize_relative_path(edit.path)
        if clean_path != allowed_norm:
            raise ValueError(f"Edit path {clean_path!r} outside allowed target {allowed_norm!r}")
        if not edit.old_text or len(edit.old_text) < 4:
            raise ValueError("Anchor old_text must be at least 4 characters")

    try:
        patch_text = _compile_file_edits_to_diff(repo_dir, edits)
    except ForgeBenchError as exc:
        hints = exc.safe_details.get("closest_verbatim_snippets")
        detail = f" (closest snippets: {hints})" if hints else ""
        raise ValueError(f"{exc.message}{detail}") from exc

    if not patch_text.strip():
        raise ValueError("Compiled patch made zero changes")

    # Verify patched Python syntax inside a disposable staging copy.
    stage = Path(tempfile.mkdtemp(prefix="forgebench_syntax_"))
    try:
        target_copy = stage / allowed_norm
        target_copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(repo_dir / allowed_norm, target_copy)
        apply_patch_safely(stage, patch_text, allowed_paths=[allowed_norm])
        ast.parse(target_copy.read_text(encoding="utf-8"))
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return patch_text


def _preflight_verify_task(
    *,
    repo_dir: Path,
    patch_text: str,
    target_file: str,
    test_code: str,
    pass_to_pass: list[str],
    runner_client: RunnerClient | None = None,
    isolation_mode: IsolationMode = IsolationMode.DOCKER_VM_ISOLATED,
    docker_image: str = "forgebench-runner:py312",
    allow_trusted_local: bool = False,
) -> tuple[bool, list[str], str]:
    """Run RunnerClient-isolated baseline (nop) + patched (oracle) verification before Harbor export."""
    tree = ast.parse(test_code)
    _validate_generated_test_ast(tree)
    weak = sorted(find_weak_or_tautological_tests(test_code))
    if weak:
        return (
            False,
            [],
            f"Generated tests contain weak or tautological assertions: {weak}",
        )

    client, effective_mode, effective_image = _resolve_harbor_runner(
        runner_client=runner_client,
        isolation_mode=isolation_mode,
        docker_image=docker_image,
        allow_trusted_local=allow_trusted_local,
    )
    feature_rel_path = "_fb_harbor_tests/test_feature.py"

    def _run_isolated(
        *,
        apply_patch: bool,
        targets: list[str],
        extra_args: list[str] | None = None,
        include_feature_file: bool = True,
        timeout_seconds: int = 60,
    ) -> ExecutionReport:
        argv = ["python", "-m", "pytest", "-o", "addopts=-m 'not stress'"]
        if extra_args:
            argv.extend(extra_args)
        argv.extend(targets)
        req = ExecutionRequest(
            snapshot_dir=repo_dir,
            test_argv=argv,
            patch_text=patch_text if apply_patch else None,
            allowed_patch_paths=[target_file] if apply_patch else None,
            extra_files={feature_rel_path: test_code} if include_feature_file else {},
            limits=client.default_limits(timeout_seconds=timeout_seconds),
            isolation_mode=effective_mode,
            docker_image=effective_image,
        )
        return client.execute_ephemeral(req, allow_trusted_local=allow_trusted_local)

    # 1. Collect exact pytest node IDs from test_feature.py inside isolated runner.
    collect = _run_isolated(
        apply_patch=True,
        targets=[feature_rel_path],
        extra_args=["--collect-only"],
        timeout_seconds=45,
    )
    if collect.exit_code != 0:
        return (
            False,
            [],
            f"test_feature.py collection failed:\n{collect.stdout_excerpt}\n{collect.stderr_excerpt}",
        )

    collected_ids: list[str] = []
    for line in collect.stdout_excerpt.splitlines():
        stripped = line.strip()
        if "::" in stripped and not stripped.startswith(("=", "-", "<")):
            suffix = stripped.split("::", 1)[1]
            collected_ids.append(f"tests/test_feature.py::{suffix}")
    if len(collected_ids) < 4:
        return False, [], f"Expected at least 4 collected tests, got {len(collected_ids)}"

    # 2. Baseline (nop): every feature test must fail on unmodified base.
    nop_feat = _run_isolated(
        apply_patch=False,
        targets=[feature_rel_path],
        extra_args=["--tb=no"],
        timeout_seconds=45,
    )
    passed_on_base = [o.node_id for o in nop_feat.test_outcomes if o.outcome == "passed"]
    if nop_feat.exit_code == 0 or passed_on_base or nop_feat.passed_count > 0:
        return (
            False,
            collected_ids,
            f"Baseline nop failed fail-to-pass gate (some feature tests passed on unmodified base): {passed_on_base[:5]}",
        )

    # 3. Oracle (patched): every feature test must pass on patched repo.
    oracle_feat = _run_isolated(
        apply_patch=True,
        targets=[feature_rel_path],
        timeout_seconds=45,
    )
    if oracle_feat.exit_code != 0 or oracle_feat.failed_count > 0 or oracle_feat.error_count > 0:
        return (
            False,
            collected_ids,
            f"Oracle feature tests failed:\n{oracle_feat.stdout_excerpt[-2500:]}\n{oracle_feat.stderr_excerpt[-1000:]}",
        )

    # 4. Regression check on patched repo: all pass_to_pass upstream tests must pass.
    oracle_reg = _run_isolated(
        apply_patch=True,
        targets=pass_to_pass,
        include_feature_file=False,
        timeout_seconds=120,
    )
    if oracle_reg.exit_code != 0 or oracle_reg.failed_count > 0 or oracle_reg.error_count > 0:
        return (
            False,
            collected_ids,
            f"Upstream regression suite failed on oracle patch:\n{oracle_reg.stdout_excerpt[-2500:]}\n{oracle_reg.stderr_excerpt[-1000:]}",
        )

    return True, collected_ids, "preflight_ok"


def run_harbor_task_factory(
    *,
    repo_dir: Path,
    out_dir: Path,
    count: int = 5,
    model_name: str = "gemini-3.5-flash-lite",
    author_name: str = "PunjabiAgye oye",
    run_docker_validation: bool = True,
    run_mutation_audit: bool = True,
    resume_existing: bool = False,
    workspace_root: Path | None = None,
    max_tokens: int = 500_000,
    max_calls: int = 120,
    runner_client: RunnerClient | None = None,
    isolation_mode: IsolationMode = IsolationMode.DOCKER_VM_ISOLATED,
    docker_image: str = "forgebench-runner:py312",
    allow_trusted_local: bool = False,
) -> dict[str, object]:
    """Run the end-to-end automated ForgeBench Harbor v0.25.x Task Factory on a Git repository."""
    root = workspace_root or Path.cwd()
    client, effective_mode, effective_image = _resolve_harbor_runner(
        runner_client=runner_client,
        isolation_mode=isolation_mode,
        docker_image=docker_image,
        allow_trusted_local=allow_trusted_local,
    )
    execution_warning = (
        TRUSTED_LOCAL_WARNING if effective_mode == IsolationMode.TRUSTED_LOCAL_SUBPROCESS else None
    )
    _load_dotenv_if_present(root)

    base_url = os.environ.get("FORGEBENCH_MODEL_BASE_URL", "").strip()
    api_key = os.environ.get("FORGEBENCH_MODEL_API_KEY", "").strip()
    if not base_url or not api_key:
        raise ForgeBenchError(
            ErrorCode.CONFIG_INVALID,
            "FORGEBENCH_MODEL_BASE_URL and FORGEBENCH_MODEL_API_KEY must be configured.",
            status_code=500,
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    tasks_root = out_dir / "tasks"
    tasks_root.mkdir(parents=True, exist_ok=True)
    logs_root = out_dir / "harbor_runs"

    repo_url, base_commit, license_spdx = _resolve_git_meta(repo_dir)
    if not repo_url:
        raise ForgeBenchError(
            ErrorCode.CONFIG_INVALID,
            f"Unable to determine git remote.origin.url for {repo_dir}",
            status_code=400,
        )
    slug_prefix = repo_dir.name.lower()
    source_roots = ["src"] if (repo_dir / "src").is_dir() else ["."]
    graph = analyze_repository(repo_dir, source_roots)
    policy = load_policy(root / "policies" / "default.yaml")
    budget = ModelBudget(max_tokens=max_tokens, max_cost_usd=100.0, max_calls=max_calls)

    targets = _select_distinct_module_targets(graph, repo_dir, limit=max(count + 6, 10))
    telemetry: list[TelemetryRecord] = []
    attempts: list[TaskAttemptRecord] = []
    validations: list[HarborValidationResult] = []
    audits: list[HarborMutationSummary] = []
    accepted_summaries: list[str] = []
    exported_dirs: list[Path] = []
    used_target_files: set[str] = set()

    if resume_existing and (out_dir / "factory_report.json").is_file():
        prev_report = json.loads((out_dir / "factory_report.json").read_text(encoding="utf-8"))
        for prev_att in prev_report.get("attempts", []):
            att_obj = TaskAttemptRecord.model_validate(prev_att)
            attempts.append(att_obj)
            if att_obj.status == "EXPORTED" and att_obj.harbor_dir:
                p_dir = Path(att_obj.harbor_dir)
                if p_dir.is_dir():
                    exported_dirs.append(p_dir)
                    used_target_files.add(att_obj.target_file)
                    accepted_summaries.append(
                        f"{att_obj.task_id} ({att_obj.target_file}): {att_obj.title}"
                    )
        for prev_val in prev_report.get("harbor_validations", []):
            validations.append(HarborValidationResult.model_validate(prev_val))
        for prev_audit in prev_report.get("mutation_and_quality", []):
            audits.append(HarborMutationSummary.model_validate(prev_audit))
        prev_tel = out_dir / "llm_telemetry.jsonl"
        if prev_tel.is_file():
            for line in prev_tel.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    telemetry.append(TelemetryRecord.model_validate_json(line))

    # Allow up to 2 passes across remaining distinct modules ordered by AST modularity score.
    candidate_queue = [(tf, syms) for tf, syms in targets if tf not in used_target_files]

    for target_file, symbols in candidate_queue + candidate_queue:
        if len(exported_dirs) >= count:
            break
        if target_file in used_target_files:
            continue

        symbol_names = [s.qualified_name for s in symbols[:18]]
        source_excerpt = _extract_module_context(repo_dir, target_file, symbol_names)
        raw_pass_to_pass = _discover_regression_targets(repo_dir, target_file)
        pass_to_pass = _filter_baseline_passing_targets(
            repo_dir,
            raw_pass_to_pass,
            runner_client=client,
            isolation_mode=effective_mode,
            docker_image=effective_image,
            allow_trusted_local=allow_trusted_local,
        )
        if not pass_to_pass:
            attempts.append(
                TaskAttemptRecord(
                    target_file=target_file,
                    task_id=_normalize_slug(Path(target_file).stem, prefix=slug_prefix),
                    title=f"Proposal on {target_file}",
                    status="REJECTED",
                    reason="No baseline-passing upstream regression tests discovered",
                    repair_rounds=0,
                )
            )
            continue
        test_style = _pick_test_style_example(repo_dir, pass_to_pass)

        try:
            # Role 1: Feature Architect (strictly non-bug-fix new feature development).
            arch_sys = (
                "You are a senior Python library architect designing an original, realistic "
                "feature-development benchmark task for an open-source repository. "
                "CRITICAL RULES: "
                "1) Propose a NEW feature or explicit behavior extension that DOES NOT EXIST in the source code below. "
                "2) NEVER propose a bug fix. "
                "3) Keep scope cleanly contained to the single target file provided, preserving 100% backward compatibility with all existing tests and avoiding deprecated symbols. "
                "4) Keep the feature crisp and unambiguous (1-2 new optional parameters or methods, 3-5 exact rules) so an independent engineer and an independent test author arrive at identical behavior without seeing each other's code. "
                "5) Return ONLY a single valid JSON object with keys: task_id, title, category (feature|api_evolution|input_validation), difficulty (medium|hard), target_symbol, instruction_md."
            )
            arch_user = (
                f"Repository: {repo_url}\n"
                f"Base commit: {base_commit}\n"
                f"Target file: {target_file}\n"
                f"Public symbols in target file: {symbol_names}\n"
                f"Already generated tasks on other modules (must be substantively distinct): {accepted_summaries}\n\n"
                f"Verbatim source of {target_file}:\n```python\n{source_excerpt}\n```\n\n"
                "Return JSON only. In instruction_md, write a clear, self-contained engineering specification "
                "with sections: Overview, Public API Specification, Behavioral Requirements (R01..R05), Edge Cases & Error Handling, and Backward Compatibility."
            )
            raw_prop = _call_llm_json(
                base_url=base_url,
                api_key=api_key,
                model_name=model_name,
                role="architect",
                target_file=target_file,
                attempt=1,
                system_prompt=arch_sys,
                user_prompt=arch_user,
                telemetry=telemetry,
                budget=budget,
            )
            proposal = FeatureProposalOutput.model_validate(raw_prop)
            slug = _normalize_slug(proposal.task_id, prefix=slug_prefix)

            # Role 2: Reference Engineer (sees ONLY instruction_md + verbatim target file).
            ref_sys = (
                "You are a senior Python library engineer implementing a feature specification cleanly and minimally. "
                "Modify ONLY the allowed target file using exact verbatim search-and-replace blocks. "
                "Every old_text must match a unique verbatim substring of the file. "
                "Avoid unnecessary abstractions, unused imports, redundant checks, or unrelated edits. "
                "Return JSON only matching keys: edits (list of {path, old_text, new_text}), summary."
            )
            patch_text = ""
            ref_error = ""
            for ref_try in range(1, 4):
                ref_user = (
                    f"Allowed file: {target_file}\n\n"
                    f"Feature Specification:\n{proposal.instruction_md}\n\n"
                    f"Verbatim source of {target_file}:\n```python\n{source_excerpt}\n```\n"
                )
                if ref_error:
                    ref_user += f"\nPrevious attempt failed with: {ref_error}\nFix the exact verbatim old_text anchor or Python syntax.\n"
                raw_ref = _call_llm_json(
                    base_url=base_url,
                    api_key=api_key,
                    model_name=model_name,
                    role="reference_engineer",
                    target_file=target_file,
                    attempt=ref_try,
                    system_prompt=ref_sys,
                    user_prompt=ref_user,
                    telemetry=telemetry,
                    budget=budget,
                )
                ref_out = ReferencePatchOutput.model_validate(raw_ref)
                try:
                    patch_text = _compile_edits_to_patch(repo_dir, ref_out.edits, target_file)
                    ref_error = ""
                    break
                except (ValueError, SyntaxError) as exc:
                    ref_error = str(exc)

            if not patch_text:
                attempts.append(
                    TaskAttemptRecord(
                        target_file=target_file,
                        task_id=slug,
                        title=proposal.title,
                        status="REJECTED",
                        reason=f"Reference patch compilation failed: {ref_error}",
                        repair_rounds=2,
                    )
                )
                continue

            # Role 3: Independent QA Test Author (sees ONLY instruction_md + unmodified baseline repo code).
            qa_sys = (
                "You are an independent QA engineer writing pytest behavioral feature tests strictly from the specification. "
                "CRITICAL RULES: "
                "1) Write 6 to 8 self-contained pytest test functions (`def test_...():`) covering every requirement, edge case, and error condition in the specification. "
                "2) Every single test function MUST exercise the NEW feature so that ALL tests fail on the unmodified baseline repository and ALL pass on a compliant implementation. "
                "3) Do NOT test unchanged baseline-only behavior in a separate test function (every test must fail before the feature is implemented). "
                "4) For expected exceptions, assert the exception type (e.g. `with pytest.raises(ValueError):`) and avoid brittle full-sentence message regexes unless exact wording was explicitly required in the spec. "
                "5) Never access deprecated library attributes or trigger deprecation warnings (pytest may run with filterwarnings=error). "
                "6) Return JSON only matching keys: test_code (complete Python file string), test_names (list of function names)."
            )
            test_code = ""
            collected_ids: list[str] = []
            preflight_err = ""
            repair_rounds = 0

            qa_base_context = (
                f"Feature Specification:\n{proposal.instruction_md}\n\n"
                f"Unmodified baseline source of {target_file} (for exact existing signatures and imports):\n"
                f"```python\n{source_excerpt[:14000]}\n```\n\n"
                f"Repository upstream test style excerpt:\n```python\n{test_style}\n```\n"
            )
            raw_qa = _call_llm_json(
                base_url=base_url,
                api_key=api_key,
                model_name=model_name,
                role="qa_author",
                target_file=target_file,
                attempt=1,
                system_prompt=qa_sys,
                user_prompt=qa_base_context,
                telemetry=telemetry,
                budget=budget,
            )
            qa_out = FeatureTestOutput.model_validate(raw_qa)
            test_code = qa_out.test_code

            # Bounded automated verification and role-targeted repair loop (max 3 rounds).
            for repair_try in range(1, 5):
                ok, collected_ids, msg = _preflight_verify_task(
                    repo_dir=repo_dir,
                    patch_text=patch_text,
                    target_file=target_file,
                    test_code=test_code,
                    pass_to_pass=pass_to_pass,
                    runner_client=client,
                    isolation_mode=effective_mode,
                    docker_image=effective_image,
                    allow_trusted_local=allow_trusted_local,
                )
                if ok:
                    preflight_err = ""
                    break
                preflight_err = msg
                if repair_try == 4:
                    break
                repair_rounds += 1

                is_qa_issue = (
                    "Baseline nop failed" in msg
                    or "collection failed" in msg
                    or "Expected at least" in msg
                    or "weak or tautological" in msg
                    or repair_try == 2
                )
                if is_qa_issue:
                    raw_qa = _call_llm_json(
                        base_url=base_url,
                        api_key=api_key,
                        model_name=model_name,
                        role="qa_author",
                        target_file=target_file,
                        attempt=repair_try + 1,
                        system_prompt=qa_sys,
                        user_prompt=(
                            f"{qa_base_context}\n"
                            f"Previous test suite failed preflight:\n{msg}\n"
                            "Revise test_code so every test function uses exact existing public API signatures, "
                            "tests the specified new feature cleanly, fails on unmodified baseline, and passes on a spec-compliant implementation.\n"
                        ),
                        telemetry=telemetry,
                        budget=budget,
                    )
                    qa_out = FeatureTestOutput.model_validate(raw_qa)
                    test_code = qa_out.test_code
                else:
                    fix_user = (
                        f"Allowed file: {target_file}\n\n"
                        f"Feature Specification:\n{proposal.instruction_md}\n\n"
                        f"Verbatim source of {target_file}:\n```python\n{source_excerpt}\n```\n\n"
                        f"Your previous patch was tested against the independent acceptance suite and failed:\n{msg}\n\n"
                        "Produce a revised complete list of exact verbatim search-and-replace edits against the ORIGINAL unmodified source above "
                        "that satisfies every specification requirement and passes all upstream regression tests."
                    )
                    raw_ref = _call_llm_json(
                        base_url=base_url,
                        api_key=api_key,
                        model_name=model_name,
                        role="reference_engineer",
                        target_file=target_file,
                        attempt=repair_try + 3,
                        system_prompt=ref_sys,
                        user_prompt=fix_user,
                        telemetry=telemetry,
                        budget=budget,
                    )
                    ref_out = ReferencePatchOutput.model_validate(raw_ref)
                    try:
                        patch_text = _compile_edits_to_patch(repo_dir, ref_out.edits, target_file)
                    except (ValueError, SyntaxError) as exc:
                        preflight_err = f"Reference repair patch failed to compile: {exc}"

            if preflight_err or not collected_ids:
                attempts.append(
                    TaskAttemptRecord(
                        target_file=target_file,
                        task_id=slug,
                        title=proposal.title,
                        status="REJECTED",
                        reason=preflight_err[:500],
                        repair_rounds=repair_rounds,
                    )
                )
                continue

            spec = HarborTaskSpec(
                task_id=slug,
                title=proposal.title,
                repository_url=repo_url,
                base_commit=base_commit,
                license_spdx=license_spdx,
                category=proposal.category,
                difficulty=proposal.difficulty,
                author_name=author_name,
                instruction_md=proposal.instruction_md,
                solution_patch=patch_text,
                feature_test_code=test_code,
                fail_to_pass=collected_ids,
                pass_to_pass=pass_to_pass,
                target_files=[target_file],
            )
            task_dir = export_harbor_task(spec, tasks_root / slug)

            if run_docker_validation:
                val = run_harbor_validation(task_dir, logs_root / slug)
                validations.append(val)
                if not val.passed_validation:
                    attempts.append(
                        TaskAttemptRecord(
                            target_file=target_file,
                            task_id=slug,
                            title=proposal.title,
                            status="REJECTED",
                            reason=(
                                f"Harbor Docker validation failed: nop={val.nop.reward}, "
                                f"oracle={val.oracle.reward}"
                            ),
                            repair_rounds=repair_rounds,
                            fail_to_pass_count=len(collected_ids),
                            pass_to_pass_targets=pass_to_pass,
                            harbor_dir=str(task_dir),
                        )
                    )
                    continue

            if run_mutation_audit:
                audit = run_harbor_mutation_and_quality(
                    task_dir,
                    repo_dir,
                    policy,
                    runner_client=client,
                    isolation_mode=effective_mode,
                    docker_image=effective_image,
                    allow_trusted_local=allow_trusted_local,
                )
                audits.append(audit)

            exported_dirs.append(task_dir)
            used_target_files.add(target_file)
            accepted_summaries.append(f"{slug} ({target_file}): {proposal.title}")
            print(
                f"[harbor-factory] EXPORTED {len(exported_dirs)}/{count}: {slug} ({target_file})",
                file=sys.stderr,
                flush=True,
            )
            attempts.append(
                TaskAttemptRecord(
                    target_file=target_file,
                    task_id=slug,
                    title=proposal.title,
                    status="EXPORTED",
                    reason="Verified fail-to-pass, pass-to-pass, and Harbor v0.25.x export",
                    repair_rounds=repair_rounds,
                    fail_to_pass_count=len(collected_ids),
                    pass_to_pass_targets=pass_to_pass,
                    harbor_dir=str(task_dir),
                )
            )
        except (
            ForgeBenchError,
            ValidationError,
            ValueError,
            KeyError,
            json.JSONDecodeError,
            SyntaxError,
        ) as exc:
            attempts.append(
                TaskAttemptRecord(
                    target_file=target_file,
                    task_id=_normalize_slug(Path(target_file).stem, prefix=slug_prefix),
                    title=f"Proposal on {target_file}",
                    status="REJECTED",
                    reason=f"{type(exc).__name__}: {str(exc)[:400]}",
                    repair_rounds=0,
                )
            )

    report: dict[str, object] = {
        "repository": repo_url,
        "base_commit": base_commit,
        "license": license_spdx,
        "model_name": model_name,
        "execution_isolation_mode": effective_mode.value,
        "execution_assurance_label": (
            "docker_vm_sandboxed"
            if effective_mode == IsolationMode.DOCKER_VM_ISOLATED
            else "lower_assurance_trusted_local"
        ),
        "execution_warning": execution_warning,
        "requested_count": count,
        "exported_count": len(exported_dirs),
        "ast_summary": {
            "files_count": len(graph.files),
            "test_files_count": len(graph.test_files),
            "symbols_count": len(graph.symbols),
            "edges_count": len(graph.edges),
        },
        "attempts": [a.model_dump(mode="json") for a in attempts],
        "harbor_validations": [v.model_dump(mode="json") for v in validations],
        "mutation_and_quality": [m.model_dump(mode="json") for m in audits],
        "telemetry_summary": {
            "total_calls": len(telemetry),
            "total_tokens_in": sum(t.tokens_in for t in telemetry),
            "total_tokens_out": sum(t.tokens_out for t in telemetry),
            "mean_latency_ms": (
                round(sum(t.latency_ms for t in telemetry) / len(telemetry), 2)
                if telemetry
                else 0.0
            ),
        },
    }

    (out_dir / "factory_report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    (out_dir / "llm_telemetry.jsonl").write_text(
        "\n".join(json.dumps(t.model_dump(mode="json")) for t in telemetry) + "\n",
        encoding="utf-8",
    )

    val_by_id = {v.task_id: v for v in validations}
    audit_by_id = {m.task_id: m for m in audits}
    csv_path = out_dir / "validation_summary.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "task_id",
                "target_file",
                "title",
                "status",
                "fail_to_pass_count",
                "nop_reward",
                "oracle_reward",
                "harbor_validated",
                "mutation_killed",
                "mutation_eligible",
                "mutation_kill_rate",
                "quality_status",
                "quality_score",
                "semantic_edits",
            ]
        )
        for att in attempts:
            v = val_by_id.get(att.task_id)
            m = audit_by_id.get(att.task_id)
            writer.writerow(
                [
                    att.task_id,
                    att.target_file,
                    att.title,
                    att.status,
                    att.fail_to_pass_count,
                    v.nop.reward if v else "",
                    v.oracle.reward if v else "",
                    v.passed_validation if v else "",
                    m.killed_mutants if m else "",
                    m.eligible_mutants if m else "",
                    m.kill_rate if m else "",
                    m.quality_status if m else "",
                    m.quality_score if m else "",
                    m.production_semantic_edits if m else "",
                ]
            )

    return report
