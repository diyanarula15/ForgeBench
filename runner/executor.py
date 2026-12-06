"""Restricted test execution service supporting subprocess, external oracle, and Docker VM modes."""

from __future__ import annotations

import contextlib
import json
import os
import resource
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Callable
from html.parser import HTMLParser
from pathlib import Path
from typing import Literal

from forgebench.domain.errors import ErrorCode, ForgeBenchError
from forgebench.domain.models import ExecutionReport, IsolationMode, TestCaseOutcome
from forgebench.domain.redaction import redact_text
from forgebench.quality.diff import apply_patch_safely, normalize_relative_path
from runner.protocol import ExecutionRequest, ResourceLimits, check_docker_daemon

ALLOWED_PYTHON_MODULES = frozenset({"pytest", "coverage"})
_DOCKER_SEMAPHORE = threading.Semaphore(2)


def _validate_test_argv(argv: list[str]) -> None:
    """Block arbitrary shell or non-test commands at the runner boundary."""
    if len(argv) < 3:
        raise ForgeBenchError(
            ErrorCode.INVALID_INPUT,
            "Runner test_argv must invoke python -m pytest or python -m coverage",
            status_code=400,
        )
    if argv[1] != "-m" or argv[2] not in ALLOWED_PYTHON_MODULES:
        raise ForgeBenchError(
            ErrorCode.INVALID_INPUT,
            f"Runner only permits python -m {sorted(ALLOWED_PYTHON_MODULES)}",
            status_code=400,
            safe_details={"argv_head": argv[:3]},
        )
    forbidden_flags = {"-c", "--eval", "--exec"}
    for token in argv:
        if token in forbidden_flags or "\n" in token or "\x00" in token:
            raise ForgeBenchError(
                ErrorCode.INVALID_INPUT,
                "Forbidden token in runner test_argv",
                status_code=400,
            )


def _sanitized_env(work_dir: Path, *, seed: int, src_roots: list[str]) -> dict[str, str]:
    """Construct a minimal environment stripping host credentials and API keys."""
    pythonpath_entries = [str(work_dir / root) for root in src_roots if (work_dir / root).exists()]
    pythonpath_entries.append(str(work_dir))
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(work_dir),
        "TMPDIR": str(work_dir / ".tmp"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "TERM": "xterm",
        "PYTHONHASHSEED": str(seed),
        "PYTHONPATH": os.pathsep.join(pythonpath_entries),
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
    }


def _discover_src_roots(work_dir: Path) -> list[str]:
    roots: list[str] = []
    if (work_dir / "src").is_dir():
        roots.append("src")
    return roots


def _make_preexec_limits(limits: ResourceLimits) -> Callable[[], None]:
    def _apply() -> None:
        os.setsid()
        cpu_limit = max(2, limits.timeout_seconds)
        with contextlib.suppress(ValueError, OSError):
            resource.setrlimit(resource.RLIMIT_CPU, (cpu_limit, cpu_limit))
        fsize_bytes = max(32 * 1024 * 1024, limits.max_log_bytes * 4)
        with contextlib.suppress(ValueError, OSError):
            resource.setrlimit(resource.RLIMIT_FSIZE, (fsize_bytes, fsize_bytes))

    return _apply


class _JUnitParser(HTMLParser):
    """Entity-safe JUnit XML tag parser without DTD or external entity expansion."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.outcomes: list[TestCaseOutcome] = []
        self._case_attrs: dict[str, str] | None = None
        self._child_tag: str | None = None
        self._child_attrs: dict[str, str] = {}
        self._child_text: list[str] = []
        self._status_tag: str | None = None
        self._status_attrs: dict[str, str] = {}
        self._status_text: str = ""

    def _begin_case(self, attrs: list[tuple[str, str | None]]) -> None:
        self._case_attrs = {k.lower(): (v or "") for k, v in attrs}
        self._status_tag = None
        self._status_attrs = {}
        self._status_text = ""

    def _finish_case(self) -> None:
        if self._case_attrs is None:
            return
        classname = self._case_attrs.get("classname", "").strip()
        name = self._case_attrs.get("name", "").strip()
        node_id = f"{classname}::{name}" if classname else name
        try:
            duration = max(0.0, float(self._case_attrs.get("time", "0.0") or 0.0))
        except ValueError:
            duration = 0.0

        if self._status_tag == "failure":
            msg = ((self._status_attrs.get("message") or "") + "\n" + self._status_text).strip()
            self.outcomes.append(
                TestCaseOutcome(
                    node_id=node_id,
                    outcome="failed",
                    duration_seconds=duration,
                    failure_kind=_classify_failure_kind(msg),
                    message=redact_text(msg[:1200]),
                )
            )
        elif self._status_tag == "error":
            msg = ((self._status_attrs.get("message") or "") + "\n" + self._status_text).strip()
            self.outcomes.append(
                TestCaseOutcome(
                    node_id=node_id,
                    outcome="error",
                    duration_seconds=duration,
                    failure_kind=_classify_failure_kind(msg, is_error=True),
                    message=redact_text(msg[:1200]),
                )
            )
        elif self._status_tag == "skipped":
            skip_type = self._status_attrs.get("type", "").lower()
            msg = (self._status_attrs.get("message") or self._status_text).strip()
            self.outcomes.append(
                TestCaseOutcome(
                    node_id=node_id,
                    outcome="xfail" if "xfail" in skip_type else "skipped",
                    duration_seconds=duration,
                    failure_kind="none",
                    message=redact_text(msg[:500]),
                )
            )
        else:
            self.outcomes.append(
                TestCaseOutcome(
                    node_id=node_id,
                    outcome="passed",
                    duration_seconds=duration,
                    failure_kind="none",
                )
            )
        self._case_attrs = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if lower == "testcase":
            self._begin_case(attrs)
        elif self._case_attrs is not None and lower in ("failure", "error", "skipped"):
            self._child_tag = lower
            self._child_attrs = {k.lower(): (v or "") for k, v in attrs}
            self._child_text = []

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if lower == "testcase":
            self._begin_case(attrs)
            self._finish_case()
        elif self._case_attrs is not None and lower in ("failure", "error", "skipped"):
            if self._status_tag is None:
                self._status_tag = lower
                self._status_attrs = {k.lower(): (v or "") for k, v in attrs}
                self._status_text = ""

    def handle_data(self, data: str) -> None:
        if self._child_tag is not None:
            self._child_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower == self._child_tag:
            if self._status_tag is None:
                self._status_tag = lower
                self._status_attrs = dict(self._child_attrs)
                self._status_text = "".join(self._child_text)
            self._child_tag = None
            self._child_attrs = {}
            self._child_text = []
        elif lower == "testcase":
            self._finish_case()


def parse_junit_xml(xml_path: Path) -> list[TestCaseOutcome]:
    """Parse pytest JUnit XML into structured normalized test outcomes."""
    if not xml_path.is_file():
        return []
    raw_xml = xml_path.read_text(encoding="utf-8", errors="replace")
    upper_head = raw_xml[:4096].upper()
    if "<!DOCTYPE" in upper_head or "<!ENTITY" in upper_head:
        return []
    parser = _JUnitParser()
    parser.feed(raw_xml)
    parser.close()
    parser.outcomes.sort(key=lambda item: item.node_id)
    return parser.outcomes


def _classify_failure_kind(
    message: str,
    *,
    is_error: bool = False,
) -> Literal["none", "assertion", "setup_error", "import_error", "timeout", "other"]:
    lower = message.lower()
    if "importerror" in lower or "modulenotfounderror" in lower or "syntaxerror" in lower:
        return "import_error"
    if "timeout" in lower or "timed out" in lower:
        return "timeout"
    if is_error or "fixture" in lower and "not found" in lower:
        return "setup_error"
    if (
        "assertionerror" in lower
        or "assert " in lower
        or "did not raise" in lower
        or "raises" in lower
    ):
        return "assertion"
    return "other"


def _parse_coverage_json(
    cov_json_path: Path, changed_paths: list[str]
) -> tuple[float | None, float | None, str | None]:
    if not cov_json_path.is_file():
        return None, None, "coverage_report_not_generated"
    try:
        data = json.loads(cov_json_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, None, f"coverage_parse_error:{exc}"

    totals = data.get("totals", {})
    num_branches = int(totals.get("num_branches", 0))
    covered_branches = int(totals.get("covered_branches", 0))
    overall = round((covered_branches / num_branches) * 100.0, 2) if num_branches > 0 else None

    if not changed_paths:
        return overall, overall, None if overall is not None else "no_branches_recorded"

    files_map = data.get("files", {})
    changed_num = 0
    changed_cov = 0
    normalized_targets = {normalize_relative_path(p) for p in changed_paths}
    for file_key, file_info in files_map.items():
        clean_key = file_key.replace("\\", "/")
        if any(
            clean_key == target or clean_key.endswith("/" + target) for target in normalized_targets
        ):
            summary = file_info.get("summary", {})
            changed_num += int(summary.get("num_branches", 0))
            changed_cov += int(summary.get("covered_branches", 0))
    if changed_num == 0:
        return overall, None, "no_changed_branches_attributed"
    return overall, round((changed_cov / changed_num) * 100.0, 2), None


def _truncate_log(raw: bytes, max_bytes: int) -> str:
    clipped = raw[:max_bytes]
    text = clipped.decode("utf-8", errors="replace")
    if len(raw) > max_bytes:
        text += "\n[TRUNCATED_BY_RUNNER_LOG_LIMIT]"
    return redact_text(text)


class RestrictedRunner:
    """Executes tests against ephemeral snapshot copies with resource limits and isolation labels."""

    def health_check(
        self, mode: IsolationMode = IsolationMode.TRUSTED_LOCAL_SUBPROCESS
    ) -> tuple[bool, str]:
        if mode == IsolationMode.DOCKER_VM_ISOLATED:
            if check_docker_daemon():
                return True, "docker_daemon_ready"
            return False, "docker_daemon_unavailable"
        return True, "local_subprocess_ready"

    def execute(self, request: ExecutionRequest) -> ExecutionReport:
        if request.isolation_mode == IsolationMode.PROCESS_ISOLATED_ORACLE:
            if not request.external_oracle_script:
                raise ForgeBenchError(
                    ErrorCode.INVALID_INPUT,
                    "process_isolated_oracle requires external_oracle_script; use docker_vm_isolated or trusted_local_subprocess for pytest execution",
                    status_code=400,
                )
            return self._execute_external_oracle(request)

        _validate_test_argv(request.test_argv)
        if not request.snapshot_dir.is_dir():
            raise ForgeBenchError(
                ErrorCode.INVALID_INPUT,
                f"Snapshot directory not found: {request.snapshot_dir}",
                status_code=400,
            )

        execution_id = str(uuid.uuid4())
        if request.isolation_mode == IsolationMode.DOCKER_VM_ISOLATED and sys.platform == "darwin":
            docker_stage_base = Path.home() / ".cache" / "forgebench-runner"
            docker_stage_base.mkdir(parents=True, exist_ok=True)
            stage_root = Path(
                tempfile.mkdtemp(prefix="forgebench_run_", dir=str(docker_stage_base))
            )
        else:
            stage_root = Path(tempfile.mkdtemp(prefix="forgebench_run_"))
        work_dir = stage_root / "workspace"
        report_dir = stage_root / "reports"
        report_dir.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copytree(
                request.snapshot_dir,
                work_dir,
                ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache"),
            )
            (work_dir / ".tmp").mkdir(exist_ok=True)

            if request.patch_text is not None:
                apply_patch_safely(
                    work_dir,
                    request.patch_text,
                    allowed_paths=request.allowed_patch_paths,
                    allow_test_edits=False,
                )

            for rel_path, content in request.extra_files.items():
                clean_rel = normalize_relative_path(rel_path)
                dest = (work_dir / clean_rel).resolve()
                if not dest.is_relative_to(work_dir.resolve()):
                    raise ForgeBenchError(
                        ErrorCode.UNSAFE_PATH, f"Unsafe extra file path: {rel_path}"
                    )
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(content, encoding="utf-8")

            if request.isolation_mode == IsolationMode.DOCKER_VM_ISOLATED:
                # Ensure unprivileged container UID 65534 can traverse /work:ro and write /reports/junit.xml on Linux;
                # parent stage_root remains 0o700 owned by the host runner user and is deleted in finally.
                for root_path, _dir_names, file_names in os.walk(work_dir):
                    dmode = Path(root_path).stat().st_mode
                    os.chmod(
                        root_path,
                        dmode | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH,
                    )
                    for fname in file_names:
                        fpath = Path(root_path) / fname
                        fmode = fpath.stat().st_mode
                        os.chmod(fpath, fmode | stat.S_IROTH | stat.S_IRGRP)
                os.chmod(
                    report_dir,
                    stat.S_IRWXU | stat.S_IRWXG | stat.S_IRWXO | stat.S_ISVTX,
                )
                return self._execute_in_docker(execution_id, request, work_dir, report_dir)
            return self._execute_in_subprocess(execution_id, request, work_dir, report_dir)
        finally:
            shutil.rmtree(stage_root, ignore_errors=True)

    def _execute_in_subprocess(
        self,
        execution_id: str,
        request: ExecutionRequest,
        work_dir: Path,
        report_dir: Path,
    ) -> ExecutionReport:
        junit_path = report_dir / "junit.xml"
        cov_json_path = report_dir / "coverage.json"
        cov_data_path = report_dir / ".coverage"

        base_args = list(request.test_argv)
        pytest_tail = [arg for arg in base_args[3:] if arg != "-q"]
        if request.collect_branch_coverage:
            cmd = [
                sys.executable,
                "-m",
                "coverage",
                "run",
                f"--data-file={cov_data_path}",
                "--branch",
                "-m",
                "pytest",
                "--no-header",
                "-q",
                f"--junitxml={junit_path}",
                "-o",
                "cache_dir=.tmp/pytest_cache",
                *pytest_tail,
            ]
        else:
            cmd = [
                sys.executable,
                "-m",
                "pytest",
                "--no-header",
                "-q",
                f"--junitxml={junit_path}",
                "-o",
                "cache_dir=.tmp/pytest_cache",
                *pytest_tail,
            ]

        env = _sanitized_env(work_dir, seed=request.seed, src_roots=_discover_src_roots(work_dir))
        started = time.monotonic()
        timed_out = False
        exit_code = -1
        stdout_bytes = b""
        stderr_bytes = b""

        proc = subprocess.Popen(
            cmd,
            cwd=str(work_dir),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
            preexec_fn=_make_preexec_limits(request.limits),
        )
        try:
            stdout_bytes, stderr_bytes = proc.communicate(timeout=request.limits.timeout_seconds)
            exit_code = int(proc.returncode)
        except subprocess.TimeoutExpired:
            timed_out = True
            with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
                os.killpg(proc.pid, signal.SIGKILL)
            with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
                proc.kill()
            stdout_bytes, stderr_bytes = proc.communicate()
            exit_code = 124

        duration = round(time.monotonic() - started, 4)
        outcomes = parse_junit_xml(junit_path)

        branch_cov: float | None = None
        changed_cov: float | None = None
        cov_reason: str | None = None
        if request.collect_branch_coverage and not timed_out and cov_data_path.is_file():
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "coverage",
                    "json",
                    f"--data-file={cov_data_path}",
                    "-o",
                    str(cov_json_path),
                ],
                cwd=str(work_dir),
                env=env,
                capture_output=True,
                timeout=20,
                check=False,
            )
            branch_cov, changed_cov, cov_reason = _parse_coverage_json(
                cov_json_path, request.changed_paths
            )
        elif request.collect_branch_coverage:
            cov_reason = "coverage_not_available_after_timeout_or_error"

        return _build_execution_report(
            execution_id=execution_id,
            isolation_mode=IsolationMode.TRUSTED_LOCAL_SUBPROCESS,
            assurance_label="lower_assurance_trusted_local",
            exit_code=exit_code,
            timed_out=timed_out,
            duration=duration,
            outcomes=outcomes,
            stdout_excerpt=_truncate_log(stdout_bytes, request.limits.max_log_bytes),
            stderr_excerpt=_truncate_log(stderr_bytes, request.limits.max_log_bytes),
            branch_coverage_percent=branch_cov,
            changed_branch_coverage_percent=changed_cov,
            coverage_unavailable_reason=cov_reason,
            request=request,
        )

    def _execute_in_docker(
        self,
        execution_id: str,
        request: ExecutionRequest,
        work_dir: Path,
        report_dir: Path,
    ) -> ExecutionReport:
        if not check_docker_daemon():
            raise ForgeBenchError(
                ErrorCode.RUNNER_UNAVAILABLE,
                "Docker daemon is not running for docker_vm_isolated execution",
                status_code=503,
            )

        container_name = f"forgebench-run-{execution_id[:12]}"
        junit_container = "/reports/junit.xml"
        pytest_tail = [arg for arg in request.test_argv[3:] if arg != "-q"]
        src_roots = _discover_src_roots(work_dir)
        pypath = ":".join([f"/work/{r}" for r in src_roots] + ["/work"])
        cmd = [
            "docker",
            "run",
            "--rm",
            f"--name={container_name}",
            "--label=forgebench=runner",
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--user=65534:65534",
            f"--memory={request.limits.memory_mb}m",
            f"--memory-swap={request.limits.memory_mb}m",
            f"--cpus={request.limits.cpu_count}",
            f"--pids-limit={request.limits.pid_limit}",
            "--tmpfs=/tmp:rw,noexec,nosuid,size=128m",
            "-v",
            f"{work_dir}:/work:ro",
            "-v",
            f"{report_dir}:/reports:rw",
            "-w",
            "/work",
            "-e",
            "HOME=/tmp",
            "-e",
            f"PYTHONPATH={pypath}",
            "-e",
            "PYTHONDONTWRITEBYTECODE=1",
            "-e",
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD=1",
            "-e",
            "TERM=xterm",
            "-e",
            f"PYTHONHASHSEED={request.seed}",
            request.docker_image,
            "python",
            "-m",
            "pytest",
            "--no-header",
            "-q",
            f"--junitxml={junit_container}",
            "-o",
            "cache_dir=/tmp/pytest_cache",
            *pytest_tail,
        ]

        with _DOCKER_SEMAPHORE:
            started = time.monotonic()
            timed_out = False
            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    timeout=request.limits.timeout_seconds,
                    check=False,
                )
                exit_code = int(proc.returncode)
                stdout_bytes = proc.stdout
                stderr_bytes = proc.stderr
            except subprocess.TimeoutExpired as exc:
                timed_out = True
                exit_code = 124
                stdout_bytes = exc.stdout if isinstance(exc.stdout, bytes) else b""
                stderr_bytes = exc.stderr if isinstance(exc.stderr, bytes) else b""
                # Explicitly remove the timed-out container without crashing if daemon is transiently busy.
                with contextlib.suppress(subprocess.TimeoutExpired, OSError):
                    subprocess.run(
                        ["docker", "rm", "-f", container_name],
                        capture_output=True,
                        timeout=15,
                        check=False,
                    )

        duration = round(time.monotonic() - started, 4)
        outcomes = parse_junit_xml(report_dir / "junit.xml")
        return _build_execution_report(
            execution_id=execution_id,
            isolation_mode=IsolationMode.DOCKER_VM_ISOLATED,
            assurance_label="docker_vm_sandboxed",
            exit_code=exit_code,
            timed_out=timed_out,
            duration=duration,
            outcomes=outcomes,
            stdout_excerpt=_truncate_log(stdout_bytes, request.limits.max_log_bytes),
            stderr_excerpt=_truncate_log(stderr_bytes, request.limits.max_log_bytes),
            branch_coverage_percent=None,
            changed_branch_coverage_percent=None,
            coverage_unavailable_reason="docker_mode_coverage_disabled",
            request=request,
        )

    def _execute_external_oracle(self, request: ExecutionRequest) -> ExecutionReport:
        """Higher-assurance mode: candidate runs in isolated dir; oracle stays outside it."""
        execution_id = str(uuid.uuid4())
        stage_root = Path(tempfile.mkdtemp(prefix="forgebench_oracle_"))
        candidate_dir = stage_root / "candidate_workspace"
        oracle_dir = stage_root / "oracle_private"
        oracle_dir.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copytree(
                request.snapshot_dir,
                candidate_dir,
                ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache"),
            )
            (candidate_dir / ".tmp").mkdir(exist_ok=True)
            if request.patch_text is not None:
                apply_patch_safely(
                    candidate_dir,
                    request.patch_text,
                    allowed_paths=request.allowed_patch_paths,
                    allow_test_edits=False,
                )

            assert request.external_oracle_script is not None
            oracle_script = oracle_dir / "run_oracle.py"
            oracle_script.write_text(request.external_oracle_script, encoding="utf-8")

            started = time.monotonic()
            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "CANDIDATE_WORKDIR": str(candidate_dir),
                "CANDIDATE_PYTHON": sys.executable,
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONHASHSEED": str(request.seed),
            }
            timed_out = False
            try:
                proc = subprocess.run(
                    [sys.executable, str(oracle_script)],
                    cwd=str(oracle_dir),
                    env=env,
                    capture_output=True,
                    timeout=request.limits.timeout_seconds,
                    check=False,
                )
                exit_code = int(proc.returncode)
                stdout_bytes = proc.stdout
                stderr_bytes = proc.stderr
            except subprocess.TimeoutExpired as exc:
                timed_out = True
                exit_code = 124
                stdout_bytes = exc.stdout if isinstance(exc.stdout, bytes) else b""
                stderr_bytes = exc.stderr if isinstance(exc.stderr, bytes) else b""

            duration = round(time.monotonic() - started, 4)
            outcomes: list[TestCaseOutcome] = []
            try:
                parsed = json.loads(stdout_bytes.decode("utf-8", errors="replace"))
                if isinstance(parsed, dict) and isinstance(parsed.get("cases"), list):
                    for case in parsed["cases"]:
                        outcomes.append(
                            TestCaseOutcome(
                                node_id=str(case["id"]),
                                outcome="passed" if case.get("passed") else "failed",
                                duration_seconds=float(case.get("duration", 0.0)),
                                failure_kind="none" if case.get("passed") else "assertion",
                                message=redact_text(str(case.get("message", ""))[:500]),
                            )
                        )
            except json.JSONDecodeError:
                pass

            return _build_execution_report(
                execution_id=execution_id,
                isolation_mode=IsolationMode.PROCESS_ISOLATED_ORACLE,
                assurance_label="higher_assurance_external_oracle",
                exit_code=exit_code,
                timed_out=timed_out,
                duration=duration,
                outcomes=outcomes,
                stdout_excerpt=_truncate_log(stdout_bytes, request.limits.max_log_bytes),
                stderr_excerpt=_truncate_log(stderr_bytes, request.limits.max_log_bytes),
                branch_coverage_percent=None,
                changed_branch_coverage_percent=None,
                coverage_unavailable_reason="external_oracle_process_mode",
                request=request,
            )
        finally:
            shutil.rmtree(stage_root, ignore_errors=True)


def _build_execution_report(
    *,
    execution_id: str,
    isolation_mode: IsolationMode,
    assurance_label: str,
    exit_code: int,
    timed_out: bool,
    duration: float,
    outcomes: list[TestCaseOutcome],
    stdout_excerpt: str,
    stderr_excerpt: str,
    branch_coverage_percent: float | None,
    changed_branch_coverage_percent: float | None,
    coverage_unavailable_reason: str | None,
    request: ExecutionRequest,
) -> ExecutionReport:
    passed = sum(1 for item in outcomes if item.outcome == "passed")
    failed = sum(1 for item in outcomes if item.outcome == "failed")
    skipped = sum(1 for item in outcomes if item.outcome in {"skipped", "xfail"})
    errors = sum(1 for item in outcomes if item.outcome == "error")
    collected = len(outcomes)
    infra_error = timed_out or (exit_code not in {0, 1} and collected == 0)
    error_code: str | None = None
    if timed_out:
        error_code = ErrorCode.EXECUTION_TIMEOUT.value
    elif infra_error:
        error_code = ErrorCode.EXECUTION_FAILED.value

    return ExecutionReport(
        execution_id=execution_id,
        isolation_mode=isolation_mode,
        assurance_label=assurance_label,
        exit_code=exit_code,
        timed_out=timed_out,
        infra_error=infra_error,
        error_code=error_code,
        duration_seconds=duration,
        collected_count=collected,
        passed_count=passed,
        failed_count=failed,
        skipped_count=skipped,
        error_count=errors,
        test_outcomes=outcomes,
        branch_coverage_percent=branch_coverage_percent,
        changed_branch_coverage_percent=changed_branch_coverage_percent,
        coverage_unavailable_reason=coverage_unavailable_reason,
        stdout_excerpt=stdout_excerpt,
        stderr_excerpt=stderr_excerpt,
        patch_hash=request.patch_hash,
        suite_hash=request.suite_hash,
        env_id=request.env_id,
        seed=request.seed,
    )
