"""Harbor v0.25.x task package exporter, Docker validator, and mutation/quality auditor."""

from __future__ import annotations

import json
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator

from forgebench.domain.errors import ErrorCode, ForgeBenchError
from forgebench.domain.models import (
    DifficultyEstimate,
    IsolationMode,
    RequirementSpec,
    TaskCategory,
    TaskContract,
)
from forgebench.domain.policy import QualityPolicy
from forgebench.evaluation.mutation import generate_ast_structural_mutants
from forgebench.evaluation.runner_client import TRUSTED_LOCAL_WARNING, RunnerClient
from forgebench.quality.diff import apply_patch_safely, parse_unified_diff
from forgebench.quality.scoring import QualityEvaluator
from runner.protocol import ExecutionRequest

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,64}$")
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
SAFE_GIT_URL_RE = re.compile(r"^https://[A-Za-z0-9._-]+/[A-Za-z0-9._/-]+(?:\.git)?$")


class HarborTaskSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: str
    title: str
    repository_url: str
    base_commit: str
    license_spdx: str = "BSD-3-Clause"
    category: str = "feature"
    difficulty: str = "medium"
    author_name: str = "PunjabiAgye oye"
    instruction_md: str
    solution_patch: str
    feature_test_code: str
    fail_to_pass: list[str] = Field(min_length=1)
    pass_to_pass: list[str] = Field(min_length=1)
    target_files: list[str] = Field(min_length=1)

    @field_validator("task_id")
    @classmethod
    def _validate_slug(cls, value: str) -> str:
        if not SLUG_RE.match(value):
            raise ValueError(f"Invalid Harbor task_id slug: {value!r}")
        return value

    @field_validator("base_commit")
    @classmethod
    def _validate_commit(cls, value: str) -> str:
        lower = value.strip().lower()
        if not SHA40_RE.match(lower):
            raise ValueError(f"base_commit must be a 40-char git SHA: {value!r}")
        return lower

    @field_validator("repository_url")
    @classmethod
    def _validate_repo_url(cls, value: str) -> str:
        clean = value.strip().rstrip("/")
        if not SAFE_GIT_URL_RE.match(clean):
            raise ValueError(f"repository_url must be a safe HTTPS git URL: {value!r}")
        return clean


class HarborRunOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent: str
    exit_code: int
    reward: float | None
    wall_seconds: float
    job_dir: str
    verifier_results: dict[str, object] = Field(default_factory=dict)
    stderr_tail: str = ""


class HarborValidationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: str
    task_dir: str
    nop: HarborRunOutcome
    oracle: HarborRunOutcome
    passed_validation: bool


class HarborMutationSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: str
    total_generated: int
    eligible_mutants: int
    killed_mutants: int
    survived_mutants: int
    kill_rate: float | None
    quality_status: str
    quality_score: float | None
    production_semantic_edits: int
    finding_ids: list[str] = Field(default_factory=list)
    mutant_details: list[dict[str, object]] = Field(default_factory=list)
    isolation_mode: str = IsolationMode.DOCKER_VM_ISOLATED.value
    assurance_label: str = "docker_vm_sandboxed"
    isolation_warning: str | None = None


_EVALUATE_PY = '''"""Harbor verifier script computing exact Track 1 reward without XML or runtime installs."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

TESTS_DIR = Path("/tests")
LOGS_DIR = Path("/logs/verifier")
WORK_DIR = Path("/tmp/forgebench_verifier_tests")

CONFTEST_SRC = """
import json
from pathlib import Path

_OUTCOMES = {}

def pytest_runtest_logreport(report):
    if report.when == "call" or (report.when in ("setup", "teardown") and report.failed):
        prev = _OUTCOMES.get(report.nodeid)
        if prev != "failed":
            _OUTCOMES[report.nodeid] = report.outcome

def pytest_sessionfinish(session, exitstatus):
    out = getattr(session.config.option, "fb_outcome_file", None)
    if out:
        Path(out).write_text(json.dumps(_OUTCOMES, indent=2), encoding="utf-8")

def pytest_addoption(parser):
    parser.addoption("--fb-outcome-file", action="store", default=None)
"""


def run_pytest(targets: list[str], outcome_path: Path, cwd: Path, plugin_dir: Path | None) -> tuple[int, dict[str, str], str]:
    cmd = [sys.executable, "-m", "pytest", "-q", "-o", "addopts=-m 'not stress'"]
    if plugin_dir is not None:
        cmd.extend(["-p", "fb_outcome_plugin", f"--fb-outcome-file={outcome_path}"])
    cmd.extend(targets)
    env = dict(**__import__("os").environ)
    if plugin_dir is not None:
        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{plugin_dir}:{existing}" if existing else str(plugin_dir)
    proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, env=env)
    outcomes: dict[str, str] = {}
    if outcome_path.is_file():
        outcomes = json.loads(outcome_path.read_text(encoding="utf-8"))
    combined = (proc.stdout or "") + "\\n" + (proc.stderr or "")
    return proc.returncode, outcomes, combined[-6000:]


def main() -> int:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    if WORK_DIR.exists():
        shutil.rmtree(WORK_DIR)
    WORK_DIR.mkdir(parents=True, exist_ok=True)

    (WORK_DIR / "fb_outcome_plugin.py").write_text(CONFTEST_SRC, encoding="utf-8")
    feature_copy = WORK_DIR / "test_feature.py"
    shutil.copy2(TESTS_DIR / "test_feature.py", feature_copy)

    fail_to_pass: list[str] = json.loads((TESTS_DIR / "fail_to_pass.json").read_text(encoding="utf-8"))
    pass_to_pass: list[str] = json.loads((TESTS_DIR / "pass_to_pass.json").read_text(encoding="utf-8"))

    reg_rc, reg_outcomes, reg_tail = run_pytest(
        pass_to_pass,
        LOGS_DIR / "regression_outcomes.json",
        Path("/app"),
        WORK_DIR,
    )
    reg_failed = [k for k, v in reg_outcomes.items() if v != "passed" and v != "skipped"]
    reg_passed = [k for k, v in reg_outcomes.items() if v == "passed"]

    feat_rc, feat_outcomes, feat_tail = run_pytest(
        [str(feature_copy)],
        LOGS_DIR / "feature_outcomes.json",
        Path("/app"),
        WORK_DIR,
    )

    matched_feature_passed = 0
    feature_status: dict[str, str] = {}
    for expected_id in fail_to_pass:
        suffix = expected_id.split("::", 1)[-1]
        matched_outcome = "failed"
        for nodeid, outcome in feat_outcomes.items():
            if nodeid.endswith(f"::{suffix}") or nodeid == expected_id:
                matched_outcome = outcome
                break
        feature_status[expected_id] = matched_outcome
        if matched_outcome == "passed":
            matched_feature_passed += 1

    total_feature = len(fail_to_pass)
    if reg_rc != 0 or len(reg_failed) > 0 or len(reg_passed) == 0:
        reward = 0.0
    elif total_feature > 0 and matched_feature_passed == total_feature and feat_rc == 0:
        reward = 1.0
    elif total_feature > 0:
        reward = round(matched_feature_passed / total_feature, 4)
    else:
        reward = 0.0

    (LOGS_DIR / "reward.txt").write_text(f"{reward}\\n", encoding="utf-8")
    summary = {
        "reward": reward,
        "regression_exit_code": reg_rc,
        "regression_passed_count": len(reg_passed),
        "regression_failed_count": len(reg_failed),
        "regression_failed_ids": reg_failed[:20],
        "feature_exit_code": feat_rc,
        "feature_passed_count": matched_feature_passed,
        "feature_total_count": total_feature,
        "feature_status": feature_status,
        "regression_log_tail": reg_tail,
        "feature_log_tail": feat_tail,
    }
    (LOGS_DIR / "results.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps({"reward": reward, "feature_passed": matched_feature_passed, "feature_total": total_feature, "regression_passed": len(reg_passed), "regression_failed": len(reg_failed)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def _toml_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _build_task_toml(spec: HarborTaskSpec) -> str:
    return (
        'schema_version = "1.4"\n\n'
        "[metadata]\n"
        f'task_id = "{_toml_escape(spec.task_id)}"\n'
        f'title = "{_toml_escape(spec.title)}"\n'
        f'repository = "{_toml_escape(spec.repository_url)}"\n'
        f'base_commit = "{spec.base_commit}"\n'
        f'license = "{_toml_escape(spec.license_spdx)}"\n'
        f'author_name = "{_toml_escape(spec.author_name)}"\n'
        f'category = "{_toml_escape(spec.category)}"\n'
        f'difficulty = "{_toml_escape(spec.difficulty)}"\n'
        'generated_by = "ForgeBench Harbor Factory"\n\n'
        "[verifier]\n"
        "timeout_sec = 600.0\n\n"
        "[agent]\n"
        "timeout_sec = 600.0\n\n"
        "[environment]\n"
        "build_timeout_sec = 600.0\n"
    )


def _build_dockerfile(spec: HarborTaskSpec) -> str:
    return (
        "FROM python:3.12-slim\n\n"
        "ENV DEBIAN_FRONTEND=noninteractive\n"
        "ENV TERM=xterm\n\n"
        "RUN apt-get update -qq \\\n"
        "    && apt-get install -y -qq --no-install-recommends git less \\\n"
        "    && rm -rf /var/lib/apt/lists/*\n\n"
        "WORKDIR /app\n\n"
        f"RUN git clone {spec.repository_url}.git /app \\\n"
        f"    && git checkout {spec.base_commit}\n\n"
        "RUN pip install --no-cache-dir flit-core==3.12.0 pytest==8.4.1 \\\n"
        "    && pip install --no-cache-dir --no-build-isolation --no-deps -e .\n"
    )


def _chmod_exec(path: Path) -> None:
    mode = path.stat().st_mode
    path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def export_harbor_task(spec: HarborTaskSpec, task_dir: Path) -> Path:
    """Export a Harbor v0.25.x standardized 5-part task directory."""
    if task_dir.exists():
        shutil.rmtree(task_dir)
    (task_dir / "environment").mkdir(parents=True, exist_ok=True)
    (task_dir / "solution").mkdir(parents=True, exist_ok=True)
    (task_dir / "tests").mkdir(parents=True, exist_ok=True)

    (task_dir / "task.toml").write_text(_build_task_toml(spec), encoding="utf-8")
    (task_dir / "instruction.md").write_text(spec.instruction_md.rstrip() + "\n", encoding="utf-8")
    (task_dir / "environment" / "Dockerfile").write_text(_build_dockerfile(spec), encoding="utf-8")

    patch_path = task_dir / "solution" / "patch.diff"
    patch_text = spec.solution_patch.rstrip("\n") + "\n"
    patch_path.write_text(patch_text, encoding="utf-8")

    solve_sh = task_dir / "solution" / "solve.sh"
    solve_sh.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        "cd /app\n"
        "git apply --check /solution/patch.diff\n"
        "git apply /solution/patch.diff\n",
        encoding="utf-8",
    )
    _chmod_exec(solve_sh)

    (task_dir / "tests" / "test_feature.py").write_text(
        spec.feature_test_code.rstrip() + "\n", encoding="utf-8"
    )
    (task_dir / "tests" / "fail_to_pass.json").write_text(
        json.dumps(spec.fail_to_pass, indent=2) + "\n", encoding="utf-8"
    )
    (task_dir / "tests" / "pass_to_pass.json").write_text(
        json.dumps(spec.pass_to_pass, indent=2) + "\n", encoding="utf-8"
    )
    (task_dir / "tests" / "evaluate.py").write_text(_EVALUATE_PY, encoding="utf-8")

    test_sh = task_dir / "tests" / "test.sh"
    test_sh.write_text(
        "#!/usr/bin/env bash\nset -euo pipefail\npython3 /tests/evaluate.py\n",
        encoding="utf-8",
    )
    _chmod_exec(test_sh)

    return task_dir


def _resolve_harbor_bin(harbor_bin: Path | str | None = None) -> str:
    if harbor_bin is not None:
        return str(harbor_bin)
    venv_bin = Path(sys.executable).parent / "harbor"
    if venv_bin.is_file():
        return str(venv_bin)
    found = shutil.which("harbor")
    if found:
        return found
    raise ForgeBenchError(
        ErrorCode.RUNNER_UNAVAILABLE,
        "Harbor CLI not found on PATH or inside active virtualenv.",
        status_code=503,
    )


def _find_latest_file(root: Path, filename: str) -> Path | None:
    matches = sorted(root.rglob(filename), key=lambda p: p.stat().st_mtime, reverse=True)
    return matches[0] if matches else None


def _run_harbor_agent(
    task_dir: Path,
    agent: str,
    out_dir: Path,
    harbor_exe: str,
    timeout_seconds: int = 420,
) -> HarborRunOutcome:
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        harbor_exe,
        "run",
        "-p",
        str(task_dir.resolve()),
        "-a",
        agent,
        "-k",
        "1",
        "-o",
        str(out_dir.resolve()),
        "--no-delete",
        "-y",
    ]
    start = time.monotonic()
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
        check=False,
    )
    elapsed = round(time.monotonic() - start, 2)

    reward: float | None = None
    reward_file = _find_latest_file(out_dir, "reward.txt")
    if reward_file is not None:
        raw_reward = reward_file.read_text(encoding="utf-8").strip()
        try:
            reward = float(raw_reward)
        except ValueError:
            reward = None

    verifier_results: dict[str, object] = {}
    results_file = _find_latest_file(out_dir, "results.json")
    if results_file is not None:
        try:
            parsed = json.loads(results_file.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                verifier_results = parsed
        except json.JSONDecodeError:
            verifier_results = {}

    combined_err = ((proc.stdout or "") + "\n" + (proc.stderr or ""))[-2500:]
    return HarborRunOutcome(
        agent=agent,
        exit_code=proc.returncode,
        reward=reward,
        wall_seconds=elapsed,
        job_dir=str(out_dir),
        verifier_results=verifier_results,
        stderr_tail=combined_err,
    )


def run_harbor_validation(
    task_dir: Path,
    out_dir: Path,
    *,
    harbor_bin: Path | str | None = None,
) -> HarborValidationResult:
    """Run the official Harbor v0.25.x nop (0.0) and oracle (1.0) Docker validation matrix."""
    harbor_exe = _resolve_harbor_bin(harbor_bin)
    task_meta = tomllib.loads((task_dir / "task.toml").read_text(encoding="utf-8")).get(
        "metadata", {}
    )
    task_id = str(task_meta.get("task_id", task_dir.name))

    nop = _run_harbor_agent(task_dir, "nop", out_dir / "nop", harbor_exe)
    oracle = _run_harbor_agent(task_dir, "oracle", out_dir / "oracle", harbor_exe)
    passed = nop.reward == 0.0 and oracle.reward == 1.0
    return HarborValidationResult(
        task_id=task_id,
        task_dir=str(task_dir),
        nop=nop,
        oracle=oracle,
        passed_validation=passed,
    )


def run_harbor_mutation_and_quality(
    task_dir: Path,
    repo_dir: Path,
    policy: QualityPolicy,
    *,
    max_mutants: int = 12,
    include_regression_suite: bool = False,
    runner_client: RunnerClient | None = None,
    isolation_mode: IsolationMode = IsolationMode.DOCKER_VM_ISOLATED,
    docker_image: str = "forgebench-runner:py312",
    allow_trusted_local: bool = False,
) -> HarborMutationSummary:
    """Run deterministic AST mutation testing and ForgeBench quality analysis via RunnerClient."""
    effective_mode = runner_client.default_mode if runner_client is not None else isolation_mode
    effective_image = runner_client.docker_image if runner_client is not None else docker_image
    if effective_mode == IsolationMode.TRUSTED_LOCAL_SUBPROCESS and not allow_trusted_local:
        raise ForgeBenchError(
            ErrorCode.FORBIDDEN_SCOPE,
            "Trusted local subprocess execution requires explicit allow_trusted_local=True opt-in; "
            "use docker_vm_isolated when auditing untrusted repositories or generated code.",
            status_code=400,
        )

    client = runner_client or RunnerClient(
        default_mode=effective_mode,
        docker_image=effective_image,
    )
    isolation_warning = (
        TRUSTED_LOCAL_WARNING if effective_mode == IsolationMode.TRUSTED_LOCAL_SUBPROCESS else None
    )
    assurance_label = (
        "docker_vm_sandboxed"
        if effective_mode == IsolationMode.DOCKER_VM_ISOLATED
        else "lower_assurance_trusted_local"
    )

    task_meta = tomllib.loads((task_dir / "task.toml").read_text(encoding="utf-8")).get(
        "metadata", {}
    )
    task_id = str(task_meta.get("task_id", task_dir.name))
    base_commit = str(task_meta.get("base_commit", "0" * 40))
    patch_text = (task_dir / "solution" / "patch.diff").read_text(encoding="utf-8")
    feature_test = (task_dir / "tests" / "test_feature.py").read_text(encoding="utf-8")

    file_patches = parse_unified_diff(patch_text)
    target_paths = sorted({fp.target_path for fp in file_patches})

    if not target_paths:
        raise ForgeBenchError(
            ErrorCode.INVALID_INPUT,
            f"Harbor task patch for {task_id} modified zero target files.",
            status_code=400,
        )
    contract = TaskContract(
        family_id=task_id,
        category=TaskCategory.FEATURE,
        difficulty_estimate=DifficultyEstimate.MEDIUM,
        base_commit=base_commit,
        objective=str(task_meta.get("title", task_id)),
        allowed_paths=target_paths,
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior=str(task_meta.get("title", task_id)),
                oracle="Behavioral assertions in tests/test_feature.py",
                evidence=target_paths,
            )
        ],
        quality_policy=policy.policy_hash(),
    )

    quality_report = QualityEvaluator().analyze(
        base_snapshot_dir=repo_dir,
        patch_text=patch_text,
        policy=policy,
        contract=contract,
        profile="reference",
        visible_test_code=feature_test,
    )

    stage = Path(tempfile.mkdtemp(prefix="forgebench_harbor_mut_"))
    try:
        patched_dir = stage / "repo"
        shutil.copytree(
            repo_dir,
            patched_dir,
            ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache"),
        )
        apply_patch_safely(patched_dir, patch_text, allowed_paths=target_paths)

        mutants = generate_ast_structural_mutants(
            patched_dir,
            patch_text,
            contract,
            max_mutants=max_mutants,
        )

        p2p_file = task_dir / "tests" / "pass_to_pass.json"
        regression_targets: list[str] = []
        if include_regression_suite and p2p_file.is_file():
            raw_p2p = json.loads(p2p_file.read_text(encoding="utf-8"))
            if isinstance(raw_p2p, list):
                regression_targets = [str(item) for item in raw_p2p if isinstance(item, str)]

        killed = 0
        survived = 0
        details: list[dict[str, object]] = []
        feature_rel_path = "_fb_harbor_tests/test_feature.py"
        feature_argv = [
            "python",
            "-m",
            "pytest",
            "-x",
            "-o",
            "addopts=-m 'not stress'",
            "-o",
            "filterwarnings=default",
            feature_rel_path,
        ]
        # Verify unmutated oracle passes inside the same runner before auditing mutants,
        # preventing environment mismatches from producing false mutant kills.
        oracle_check = client.execute_ephemeral(
            ExecutionRequest(
                snapshot_dir=patched_dir,
                test_argv=feature_argv,
                extra_files={feature_rel_path: feature_test},
                limits=client.default_limits(timeout_seconds=30),
                isolation_mode=effective_mode,
                docker_image=effective_image,
            ),
            allow_trusted_local=allow_trusted_local,
        )
        if oracle_check.exit_code != 0:
            raise ForgeBenchError(
                ErrorCode.EXECUTION_FAILED,
                f"Unmutated reference patch failed feature tests inside {effective_mode.value} "
                f"before mutation audit for {task_id} (exit_code={oracle_check.exit_code}).",
                status_code=500,
                safe_details={"stdout_tail": oracle_check.stdout_excerpt[-600:]},
            )

        for idx, cand in enumerate(mutants, start=1):
            feat_req = ExecutionRequest(
                snapshot_dir=patched_dir,
                test_argv=feature_argv,
                extra_files={
                    cand.path: cand.mutated_source,
                    feature_rel_path: feature_test,
                },
                limits=client.default_limits(timeout_seconds=30),
                isolation_mode=effective_mode,
                docker_image=effective_image,
            )
            feat_report = client.execute_ephemeral(
                feat_req, allow_trusted_local=allow_trusted_local
            )
            if (
                feat_report.infra_error
                and not feat_report.timed_out
                and feat_report.exit_code >= 125
            ):
                raise ForgeBenchError(
                    ErrorCode.RUNNER_UNAVAILABLE,
                    f"Runner infrastructure failure while auditing mutant #{idx} for {task_id}: "
                    f"exit_code={feat_report.exit_code}",
                    status_code=503,
                )

            killed_by = "feature" if (feat_report.timed_out or feat_report.exit_code != 0) else ""
            status = "KILLED" if killed_by else "SURVIVED"

            if status == "SURVIVED" and regression_targets:
                reg_req = ExecutionRequest(
                    snapshot_dir=patched_dir,
                    test_argv=[
                        "python",
                        "-m",
                        "pytest",
                        "-x",
                        "-o",
                        "addopts=-m 'not stress'",
                        *regression_targets,
                    ],
                    extra_files={cand.path: cand.mutated_source},
                    limits=client.default_limits(timeout_seconds=120),
                    isolation_mode=effective_mode,
                    docker_image=effective_image,
                )
                reg_report = client.execute_ephemeral(
                    reg_req, allow_trusted_local=allow_trusted_local
                )
                if (
                    reg_report.infra_error
                    and not reg_report.timed_out
                    and reg_report.exit_code >= 125
                ):
                    raise ForgeBenchError(
                        ErrorCode.RUNNER_UNAVAILABLE,
                        f"Runner infrastructure failure during regression audit of mutant #{idx} "
                        f"for {task_id}: exit_code={reg_report.exit_code}",
                        status_code=503,
                    )
                if reg_report.timed_out or reg_report.exit_code != 0:
                    status = "KILLED"
                    killed_by = "regression"

            if status == "KILLED":
                killed += 1
            else:
                survived += 1
            details.append(
                {
                    "index": idx,
                    "operator": cand.operator_name,
                    "path": cand.path,
                    "line": cand.line_start,
                    "status": status,
                    "killed_by": killed_by or None,
                    "description": cand.description,
                }
            )

        eligible = killed + survived
        kill_rate = round(killed / eligible, 4) if eligible > 0 else None
        return HarborMutationSummary(
            task_id=task_id,
            total_generated=len(mutants),
            eligible_mutants=eligible,
            killed_mutants=killed,
            survived_mutants=survived,
            kill_rate=kill_rate,
            quality_status=quality_report.status.value,
            quality_score=quality_report.composite_score,
            production_semantic_edits=quality_report.minimality.production_semantic_edits,
            finding_ids=[f.rule_id for f in quality_report.findings],
            mutant_details=details,
            isolation_mode=effective_mode.value,
            assurance_label=assurance_label,
            isolation_warning=isolation_warning,
        )
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def load_harbor_suite_report(
    hackathon_dir: Path,
    *,
    include_operator_artifacts: bool = False,
) -> dict[str, object] | None:
    """Load recorded Harbor v0.25.x generation results and scoped task package artifacts."""
    report_path = hackathon_dir / "factory_report.json"
    if not report_path.is_file():
        return None
    raw = json.loads(report_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return None

    attempts = raw.get("attempts")
    attempt_list = (
        [a for a in attempts if isinstance(a, dict)] if isinstance(attempts, list) else []
    )
    validations = raw.get("harbor_validations")
    val_by_id = {
        str(v["task_id"]): v
        for v in (validations if isinstance(validations, list) else [])
        if isinstance(v, dict) and "task_id" in v
    }
    audits = raw.get("mutation_and_quality")
    audit_by_id = {
        str(m["task_id"]): m
        for m in (audits if isinstance(audits, list) else [])
        if isinstance(m, dict) and "task_id" in m
    }

    tasks_dir = hackathon_dir / "tasks"
    packages: list[dict[str, object]] = []
    for att in attempt_list:
        if att.get("status") != "EXPORTED":
            continue
        task_id = str(att.get("task_id", ""))
        if not task_id or not SLUG_RE.match(task_id):
            continue
        pkg_dir = tasks_dir / task_id
        if not pkg_dir.is_dir():
            continue

        task_toml_text = (
            (pkg_dir / "task.toml").read_text(encoding="utf-8")
            if (pkg_dir / "task.toml").is_file()
            else ""
        )
        parsed_meta: dict[str, object] = {}
        if task_toml_text:
            parsed_toml = tomllib.loads(task_toml_text)
            raw_meta = parsed_toml.get("metadata")
            if isinstance(raw_meta, dict):
                parsed_meta = {str(k): v for k, v in raw_meta.items()}

        instruction_md = (
            (pkg_dir / "instruction.md").read_text(encoding="utf-8")
            if (pkg_dir / "instruction.md").is_file()
            else ""
        )
        dockerfile = (
            (pkg_dir / "environment" / "Dockerfile").read_text(encoding="utf-8")
            if (pkg_dir / "environment" / "Dockerfile").is_file()
            else ""
        )
        test_feature = (
            (pkg_dir / "tests" / "test_feature.py").read_text(encoding="utf-8")
            if (pkg_dir / "tests" / "test_feature.py").is_file()
            else ""
        )
        fail_to_pass = (
            json.loads((pkg_dir / "tests" / "fail_to_pass.json").read_text(encoding="utf-8"))
            if (pkg_dir / "tests" / "fail_to_pass.json").is_file()
            else []
        )
        pass_to_pass = (
            json.loads((pkg_dir / "tests" / "pass_to_pass.json").read_text(encoding="utf-8"))
            if (pkg_dir / "tests" / "pass_to_pass.json").is_file()
            else []
        )

        val_entry = val_by_id.get(task_id)
        audit_entry = audit_by_id.get(task_id)
        nop_info = val_entry.get("nop") if isinstance(val_entry, dict) else None
        oracle_info = val_entry.get("oracle") if isinstance(val_entry, dict) else None
        nop_ver = nop_info.get("verifier_results") if isinstance(nop_info, dict) else {}
        oracle_ver = oracle_info.get("verifier_results") if isinstance(oracle_info, dict) else {}
        passed_harbor = (
            bool(val_entry.get("passed_validation")) if isinstance(val_entry, dict) else False
        )

        pkg_record: dict[str, object] = {
            "task_id": task_id,
            "title": str(att.get("title", parsed_meta.get("title", task_id))),
            "target_file": str(att.get("target_file", "")),
            "category": str(parsed_meta.get("category", "feature")),
            "difficulty": str(parsed_meta.get("difficulty", "medium")),
            "base_commit": str(parsed_meta.get("base_commit", raw.get("base_commit", ""))),
            "harbor_status": "HARBOR_VALIDATED" if passed_harbor else "HARBOR_UNVALIDATED",
            "forgebench_certification_status": "NOT_FORGEBENCH_CERTIFIED",
            "repair_rounds": int(att.get("repair_rounds", 0)),
            "fail_to_pass": fail_to_pass,
            "pass_to_pass": pass_to_pass,
            "nop_reward": nop_info.get("reward") if isinstance(nop_info, dict) else None,
            "oracle_reward": oracle_info.get("reward") if isinstance(oracle_info, dict) else None,
            "nop_wall_seconds": nop_info.get("wall_seconds")
            if isinstance(nop_info, dict)
            else None,
            "oracle_wall_seconds": (
                oracle_info.get("wall_seconds") if isinstance(oracle_info, dict) else None
            ),
            "regression_passed_count": (
                oracle_ver.get("regression_passed_count") if isinstance(oracle_ver, dict) else None
            ),
            "nop_feature_passed": (
                nop_ver.get("feature_passed_count") if isinstance(nop_ver, dict) else None
            ),
            "oracle_feature_passed": (
                oracle_ver.get("feature_passed_count") if isinstance(oracle_ver, dict) else None
            ),
            "mutation_killed": (
                audit_entry.get("killed_mutants") if isinstance(audit_entry, dict) else None
            ),
            "mutation_eligible": (
                audit_entry.get("eligible_mutants") if isinstance(audit_entry, dict) else None
            ),
            "mutation_kill_rate": (
                audit_entry.get("kill_rate") if isinstance(audit_entry, dict) else None
            ),
            "quality_status": (
                audit_entry.get("quality_status") if isinstance(audit_entry, dict) else None
            ),
            "quality_score": (
                audit_entry.get("quality_score") if isinstance(audit_entry, dict) else None
            ),
            "semantic_edits": (
                audit_entry.get("production_semantic_edits")
                if isinstance(audit_entry, dict)
                else None
            ),
            "finding_ids": (
                audit_entry.get("finding_ids", []) if isinstance(audit_entry, dict) else []
            ),
            "mutant_details": (
                audit_entry.get("mutant_details", [])
                if include_operator_artifacts and isinstance(audit_entry, dict)
                else []
            ),
            "instruction_md": instruction_md,
            "task_toml": task_toml_text,
            "dockerfile": dockerfile,
            "test_feature_py": test_feature,
        }
        if include_operator_artifacts:
            pkg_record["solution_patch"] = (
                (pkg_dir / "solution" / "patch.diff").read_text(encoding="utf-8")
                if (pkg_dir / "solution" / "patch.diff").is_file()
                else ""
            )
            pkg_record["solve_sh"] = (
                (pkg_dir / "solution" / "solve.sh").read_text(encoding="utf-8")
                if (pkg_dir / "solution" / "solve.sh").is_file()
                else ""
            )
        packages.append(pkg_record)

    rejected_attempts = [
        {
            "task_id": str(a.get("task_id", "")),
            "target_file": str(a.get("target_file", "")),
            "title": str(a.get("title", "")),
            "status": str(a.get("status", "REJECTED")),
            "repair_rounds": int(a.get("repair_rounds", 0)),
            "reason": str(a.get("reason", ""))[:260],
        }
        for a in attempt_list
        if a.get("status") != "EXPORTED"
    ]

    total_feature_tests = sum(
        len(p["fail_to_pass"]) for p in packages if isinstance(p["fail_to_pass"], list)
    )
    total_mut_killed = sum(
        int(p["mutation_killed"]) for p in packages if isinstance(p["mutation_killed"], int)
    )
    total_mut_eligible = sum(
        int(p["mutation_eligible"]) for p in packages if isinstance(p["mutation_eligible"], int)
    )

    return {
        "data_provenance": "recorded_live_harbor_run",
        "scope": "operator" if include_operator_artifacts else "public",
        "repository": str(raw.get("repository", "")),
        "base_commit": str(raw.get("base_commit", "")),
        "license": str(raw.get("license", "")),
        "model_name": str(raw.get("model_name", "")),
        "ast_summary": raw.get("ast_summary", {}),
        "telemetry_summary": raw.get("telemetry_summary", {}),
        "counts": {
            "proposals": len(attempt_list),
            "validated": sum(1 for p in packages if p["harbor_status"] == "HARBOR_VALIDATED"),
            "rejected": len(rejected_attempts),
            "feature_tests": total_feature_tests,
            "mutants_killed": total_mut_killed,
            "mutants_eligible": total_mut_eligible,
        },
        "packages": packages,
        "rejected_attempts": rejected_attempts,
    }
