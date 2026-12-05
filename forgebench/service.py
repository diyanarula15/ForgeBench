"""Shared application control plane used by both CLI and FastAPI routes."""

from __future__ import annotations

import platform
import subprocess
from pathlib import Path
from typing import Literal

from forgebench import __version__
from forgebench.config import AccessScope, Settings, load_settings
from forgebench.domain.errors import ErrorCode, ForgeBenchError
from forgebench.domain.models import (
    FindingSeverity,
    HealthReport,
    IsolationMode,
    QualityFinding,
)
from forgebench.domain.policy import QualityPolicy, load_policy
from forgebench.persistence.artifacts import ArtifactStore
from forgebench.persistence.db import Database
from forgebench.persistence.queue import EventLog, IdempotencyStore, JobQueue
from forgebench.quality.prose import scan_prose_for_file
from runner.protocol import check_docker_daemon


class ApplicationService:
    """Single orchestration surface shared by CLI and HTTP API."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or load_settings()
        self.default_policy: QualityPolicy = load_policy(self.settings.policy_path)
        self.db = Database(self.settings.db_path)
        self.artifacts = ArtifactStore(self.settings.artifact_dir, self.db)
        self.jobs = JobQueue(self.db)
        self.events = EventLog(self.db)
        self.idempotency = IdempotencyStore(self.db)

    def health(self) -> HealthReport:
        db_ok = self.db.ping()
        artifact_ok = self.settings.artifact_dir.is_dir()
        docker_ok = check_docker_daemon()
        runner_ok = (
            docker_ok if self.settings.runner_mode == IsolationMode.DOCKER_VM_ISOLATED else True
        )
        live_key = self.settings.has_live_model_key()
        remediation: list[str] = []
        if self.settings.runner_mode == IsolationMode.DOCKER_VM_ISOLATED and not docker_ok:
            remediation.append(
                "Start Docker/Colima VM or set FORGEBENCH_RUNNER_MODE=trusted_local_subprocess."
            )
        if self.settings.model_mode == "live" and not live_key:
            remediation.append(
                f"Set {self.settings.model_api_key_env} for live model calls or switch to recorded mode."
            )
        status_val: Literal["ok", "degraded"] = (
            "ok" if (db_ok and artifact_ok and runner_ok) else "degraded"
        )
        return HealthReport(
            status=status_val,
            version=__version__,
            python_version=platform.python_version(),
            db_ok=db_ok,
            artifact_dir=str(self.settings.artifact_dir),
            artifact_store_ok=artifact_ok,
            runner_mode=self.settings.runner_mode,
            runner_available=runner_ok,
            docker_available=docker_ok,
            model_mode=self.settings.model_mode,
            live_model_configured=live_key,
            default_policy_id=self.default_policy.policy_id,
            default_policy_hash=self.default_policy.policy_hash(),
            remediation=remediation,
        )

    def list_policies(self) -> list[dict[str, object]]:
        items: list[dict[str, object]] = []
        seen_ids: set[str] = set()
        candidates: list[Path] = [self.settings.policy_path]
        if self.settings.policies_dir.is_dir():
            candidates.extend(sorted(self.settings.policies_dir.glob("*.yaml")))
        for path in candidates:
            if not path.is_file():
                continue
            policy = load_policy(path)
            if policy.policy_id in seen_ids:
                continue
            seen_ids.add(policy.policy_id)
            items.append(
                {
                    "policy_id": policy.policy_id,
                    "policy_hash": policy.policy_hash(),
                    "path": str(path.relative_to(self.settings.workspace_root))
                    if path.is_relative_to(self.settings.workspace_root)
                    else str(path),
                    "policy": policy.model_dump(mode="json"),
                }
            )
        return items

    def get_policy(self, policy_path: Path | None = None) -> tuple[QualityPolicy, str]:
        policy = load_policy(policy_path) if policy_path else self.default_policy
        return policy, policy.policy_hash()

    def get_artifact(self, sha256: str, *, scope: AccessScope) -> tuple[dict[str, object], bytes]:
        meta = self.artifacts.get_metadata(sha256, scope=scope)
        content = self.artifacts.get_bytes(sha256, scope=scope)
        return meta.model_dump(mode="json"), content

    def check_first_party_quality(
        self,
        *,
        base_ref: str | None = None,
        repo_root: Path | None = None,
    ) -> dict[str, object]:
        """Run first-party prose/em-dash/banner scan on newly added lines relative to base_ref."""
        root = (repo_root or self.settings.workspace_root).resolve()
        policy = self.default_policy
        em_first = FindingSeverity(policy.prose.first_party_new_em_dash)
        em_cand = FindingSeverity(policy.prose.candidate_new_em_dash)
        banner_sev = FindingSeverity(policy.prose.decorative_banners)

        added_by_file: dict[str, set[int] | None] = {}
        if base_ref:
            diff_proc = subprocess.run(
                ["git", "-C", str(root), "diff", "--unified=0", base_ref, "--"],
                capture_output=True,
                text=True,
                check=False,
            )
            if diff_proc.returncode != 0:
                raise ForgeBenchError(
                    ErrorCode.INVALID_INPUT,
                    f"Unable to compute git diff against {base_ref}: {diff_proc.stderr.strip()}",
                    status_code=400,
                )
            added_by_file = _parse_added_line_numbers(diff_proc.stdout)
        else:
            for candidate_path in sorted(root.rglob("*")):
                if not candidate_path.is_file():
                    continue
                if candidate_path.suffix.lower() not in {".py", ".md"}:
                    continue
                rel = candidate_path.relative_to(root).as_posix()
                if rel.startswith((".git/", ".venv/", "frontend/node_modules/", ".forgebench/")):
                    continue
                added_by_file[rel] = None

        findings: list[QualityFinding] = []
        for rel_path, line_set in sorted(added_by_file.items()):
            full_path = root / rel_path
            if not full_path.is_file():
                continue
            try:
                content = full_path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            findings.extend(
                scan_prose_for_file(
                    rel_path,
                    content,
                    added_lines=line_set,
                    profile="first_party",
                    em_dash_severity_first_party=em_first,
                    em_dash_severity_candidate=em_cand,
                    banner_severity=banner_sev,
                )
            )

        has_block = any(item.severity == FindingSeverity.BLOCK for item in findings)
        return {
            "profile": "first_party",
            "base_ref": base_ref,
            "policy_id": policy.policy_id,
            "policy_hash": policy.policy_hash(),
            "status": "FAIL" if has_block else "PASS",
            "finding_count": len(findings),
            "findings": [item.model_dump(mode="json") for item in findings],
        }


def _parse_added_line_numbers(diff_text: str) -> dict[str, set[int] | None]:
    """Parse git --unified=0 output into added line numbers per relative path."""
    import re

    result: dict[str, set[int] | None] = {}
    current_path: str | None = None
    hunk_re = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
    for line in diff_text.splitlines():
        if line.startswith("+++ b/"):
            current_path = line[6:].strip()
            result.setdefault(current_path, set())
        elif line.startswith("@@ ") and current_path is not None:
            match = hunk_re.match(line)
            if match:
                start = int(match.group(1))
                count = int(match.group(2)) if match.group(2) is not None else 1
                line_set = result[current_path]
                if line_set is not None and count > 0:
                    line_set.update(range(start, start + count))
    return result
