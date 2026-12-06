"""Python 3.11+ RepositoryAdapter: metadata discovery, test discovery, and baseline verification."""

from __future__ import annotations

import platform
import re
import sys
import tomllib
import uuid
from dataclasses import dataclass
from pathlib import Path

from forgebench.domain.canonical import sha256_bytes, sha256_json
from forgebench.domain.models import (
    ArtifactVisibility,
    EnvironmentSpec,
    ExecutionReport,
    IsolationMode,
    utc_now_iso,
)
from forgebench.evaluation.runner_client import RunnerClient
from runner.protocol import ExecutionRequest, ResourceLimits

ADAPTER_VERSION = "python_pytest_v1"


@dataclass(frozen=True)
class RepoInspection:
    supported: bool
    adapter_name: str
    reason: str
    license: str
    source_roots: list[str]
    test_paths: list[str]
    test_argv: list[str]
    lock_hash: str
    python_files: list[str]
    test_files: list[str]


class PythonRepositoryAdapter:
    """Inspects a Python repository snapshot and builds/verifies its pinned baseline."""

    def inspect(self, snapshot_dir: Path) -> RepoInspection:
        py_files = sorted(
            p.relative_to(snapshot_dir).as_posix()
            for p in snapshot_dir.rglob("*.py")
            if ".git" not in p.parts and "__pycache__" not in p.parts
        )
        pyproject_path = snapshot_dir / "pyproject.toml"
        has_python_project = (
            bool(py_files) or pyproject_path.is_file() or (snapshot_dir / "setup.py").is_file()
        )
        if not has_python_project:
            return RepoInspection(
                supported=False,
                adapter_name="unsupported",
                reason="No Python source files or Python packaging manifest found (Python 3.11+ pytest adapter only).",
                license=_detect_license(snapshot_dir, None),
                source_roots=[],
                test_paths=[],
                test_argv=[],
                lock_hash=sha256_bytes(b"unsupported"),
                python_files=[],
                test_files=[],
            )

        pyproject_data: dict[str, object] | None = None
        if pyproject_path.is_file():
            try:
                pyproject_data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
            except (OSError, tomllib.TOMLDecodeError):
                pyproject_data = None

        source_roots = self._discover_source_roots(snapshot_dir, pyproject_data)
        test_paths = self._discover_test_paths(snapshot_dir, pyproject_data)
        test_files = self.discover_tests(snapshot_dir)
        license_name = _detect_license(snapshot_dir, pyproject_data)
        lock_hash = self._compute_dependency_lock_hash(snapshot_dir)

        if not test_files:
            return RepoInspection(
                supported=False,
                adapter_name="python_pytest",
                reason="Python repository has no discoverable pytest tests.",
                license=license_name,
                source_roots=source_roots,
                test_paths=test_paths,
                test_argv=[],
                lock_hash=lock_hash,
                python_files=py_files,
                test_files=[],
            )

        test_argv = [sys.executable, "-m", "pytest", *test_paths]
        return RepoInspection(
            supported=True,
            adapter_name="python_pytest",
            reason="ok",
            license=license_name,
            source_roots=source_roots,
            test_paths=test_paths,
            test_argv=test_argv,
            lock_hash=lock_hash,
            python_files=py_files,
            test_files=test_files,
        )

    def discover_tests(self, snapshot_dir: Path) -> list[str]:
        found: list[str] = []
        for path in sorted(snapshot_dir.rglob("*.py")):
            if ".git" in path.parts or "__pycache__" in path.parts:
                continue
            rel = path.relative_to(snapshot_dir).as_posix()
            if path.name.startswith("test_") or path.name.endswith("_test.py"):
                found.append(rel)
        return found

    def build_spec(
        self,
        *,
        repository_id: str,
        inspection: RepoInspection,
        isolation_mode: IsolationMode,
        docker_image: str,
        limits: ResourceLimits,
        baseline_report: ExecutionReport,
        baseline_report_hash: str,
    ) -> EnvironmentSpec:
        baseline_ids = sorted(
            item.node_id for item in baseline_report.test_outcomes if item.outcome == "passed"
        )
        baseline_passed = (
            not baseline_report.infra_error
            and baseline_report.exit_code == 0
            and baseline_report.collected_count > 0
            and baseline_report.failed_count == 0
            and baseline_report.error_count == 0
        )
        return EnvironmentSpec(
            id=str(uuid.uuid4()),
            repository_id=repository_id,
            adapter_version=ADAPTER_VERSION,
            python_version=platform.python_version(),
            platform=f"{platform.system()}-{platform.machine()}",
            image_digest=docker_image
            if isolation_mode == IsolationMode.DOCKER_VM_ISOLATED
            else None,
            lock_hash=inspection.lock_hash,
            test_argv=inspection.test_argv,
            isolation_mode=isolation_mode,
            assurance_label=baseline_report.assurance_label,
            limits=limits.model_dump(mode="json"),
            baseline_passed=baseline_passed,
            baseline_test_ids=baseline_ids,
            baseline_report_hash=baseline_report_hash,
            created_at=utc_now_iso(),
        )

    def baseline(
        self,
        *,
        snapshot_dir: Path,
        inspection: RepoInspection,
        runner_client: RunnerClient,
        isolation_mode: IsolationMode,
        docker_image: str,
        limits: ResourceLimits,
    ) -> tuple[ExecutionReport, str]:
        request = ExecutionRequest(
            snapshot_dir=snapshot_dir,
            test_argv=inspection.test_argv,
            limits=limits,
            isolation_mode=isolation_mode,
            docker_image=docker_image,
            seed=42,
        )
        return runner_client.run_and_record(
            request,
            role="baseline",
            visibility=ArtifactVisibility.PUBLIC,
        )

    def _discover_source_roots(
        self, snapshot_dir: Path, pyproject_data: dict[str, object] | None
    ) -> list[str]:
        roots: list[str] = []
        if pyproject_data and isinstance(pyproject_data.get("tool"), dict):
            tool = pyproject_data["tool"]
            pytest_cfg = tool.get("pytest") if isinstance(tool, dict) else None
            ini = pytest_cfg.get("ini_options") if isinstance(pytest_cfg, dict) else None
            if isinstance(ini, dict) and isinstance(ini.get("pythonpath"), list):
                for entry in ini["pythonpath"]:
                    if isinstance(entry, str) and (snapshot_dir / entry).is_dir():
                        roots.append(entry)
        if not roots and (snapshot_dir / "src").is_dir():
            roots.append("src")
        if not roots:
            roots.append(".")
        return roots

    def _discover_test_paths(
        self, snapshot_dir: Path, pyproject_data: dict[str, object] | None
    ) -> list[str]:
        if pyproject_data and isinstance(pyproject_data.get("tool"), dict):
            tool = pyproject_data["tool"]
            pytest_cfg = tool.get("pytest") if isinstance(tool, dict) else None
            ini = pytest_cfg.get("ini_options") if isinstance(pytest_cfg, dict) else None
            if isinstance(ini, dict) and isinstance(ini.get("testpaths"), list):
                paths = [str(p) for p in ini["testpaths"] if (snapshot_dir / str(p)).exists()]
                if paths:
                    return paths
        if (snapshot_dir / "tests").is_dir():
            return ["tests"]
        return ["."]

    def _compute_dependency_lock_hash(self, snapshot_dir: Path) -> str:
        manifest_files = [
            "pyproject.toml",
            "requirements.lock",
            "requirements.txt",
            "setup.cfg",
            "setup.py",
            "poetry.lock",
            "uv.lock",
        ]
        entries: list[list[str]] = []
        for name in manifest_files:
            path = snapshot_dir / name
            if path.is_file():
                entries.append([name, sha256_bytes(path.read_bytes())])
        entries.append(["python_runtime", platform.python_version()])
        return sha256_json(entries)


def _detect_license(snapshot_dir: Path, pyproject_data: dict[str, object] | None) -> str:
    proj_obj = pyproject_data.get("project") if pyproject_data else None
    if isinstance(proj_obj, dict):
        lic = proj_obj.get("license")
        if isinstance(lic, str) and lic.strip():
            return lic.strip()
        if isinstance(lic, dict):
            lic_text = lic.get("text")
            if isinstance(lic_text, str) and lic_text.strip():
                return lic_text.strip()
    for fname in ("LICENSE", "LICENSE.txt", "LICENSE.md"):
        path = snapshot_dir / fname
        if path.is_file():
            head = path.read_text(encoding="utf-8", errors="replace")[:500]
            if re.search(r"\bMIT License\b", head, re.IGNORECASE):
                return "MIT"
            if re.search(r"\bApache License\b", head, re.IGNORECASE):
                return "Apache-2.0"
            if re.search(r"\bBSD\b", head, re.IGNORECASE):
                return "BSD"
            return "CUSTOM"
    return "UNKNOWN"
