"""Gate G12 integrity verification, certificates, leak-checked zip exports, and JSONL/CSV outputs."""

from __future__ import annotations

import csv
import io
import json
import zipfile
from typing import Literal

from forgebench.config import AccessScope
from forgebench.domain.canonical import canonical_json_bytes, sha256_bytes
from forgebench.domain.errors import ErrorCode, ForgeBenchError
from forgebench.domain.models import (
    ArtifactVisibility,
    GateOutcome,
    GateStatus,
    IsolationMode,
    TaskCertificate,
    utc_now_iso,
)
from forgebench.domain.redaction import scan_secrets
from forgebench.persistence.artifacts import ArtifactStore

PUBLIC_FORBIDDEN_ROLE_SUBSTRINGS = (
    "holdout",
    "reference_a",
    "reference_b",
    "mutant",
    "transcript",
    "adversary",
)


def check_g12_integrity(
    *,
    artifacts: ArtifactStore,
    artifact_hashes: dict[str, str],
    holdout_hash: str | None,
) -> GateOutcome:
    """Verify all referenced artifacts exist, pass SHA-256 verification, contain no secrets, and isolate holdout."""
    errors: list[str] = []
    if not holdout_hash:
        errors.append("Frozen holdout artifact hash is missing")
    else:
        try:
            hold_meta = artifacts.get_metadata(holdout_hash, scope=AccessScope.OPERATOR)
            if hold_meta.visibility != ArtifactVisibility.PRIVATE_HOLDOUT:
                errors.append(
                    f"Holdout artifact must have private_holdout visibility, got {hold_meta.visibility}"
                )
        except ForgeBenchError as exc:
            errors.append(f"Holdout metadata invalid: {exc.message}")

    for role, digest in sorted(artifact_hashes.items()):
        ok, reason = artifacts.verify(digest)
        if not ok:
            errors.append(f"Artifact integrity failed for {role} ({digest}): {reason}")
            continue
        meta = artifacts.get_metadata(digest, scope=AccessScope.OPERATOR)
        if meta.visibility == ArtifactVisibility.PUBLIC and meta.media_type.startswith(
            ("text/", "application/json")
        ):
            raw_text = artifacts.get_text(digest, scope=AccessScope.OPERATOR)
            if scan_secrets(raw_text):
                errors.append(f"Secret pattern detected in public artifact {role} ({digest})")

    passed = not errors
    return GateOutcome(
        gate_id="G12",
        name="integrity",
        status=GateStatus.PASS if passed else GateStatus.FAIL,
        summary=(
            f"Verified {len(artifact_hashes)} immutable artifacts and private holdout boundary"
            if passed
            else "; ".join(errors)
        ),
        evidence_hashes=sorted(set(artifact_hashes.values())),
        details={"checked_artifacts": len(artifact_hashes), "errors": errors},
    )


def build_task_certificate(
    *,
    task_id: str,
    task_version: int,
    family_id: str,
    repository_id: str,
    base_commit: str,
    policy_id: str,
    policy_hash: str,
    assurance_level: str,
    isolation_mode: IsolationMode,
    gates: list[GateOutcome],
    mandatory_coverage: float,
    mutation_summary: dict[str, object],
    reference_volumes: list[int],
    artifact_hashes: dict[str, str],
) -> TaskCertificate:
    """Assemble immutable policy-aware TaskCertificate with explicit limitations."""
    all_passed = all(g.status in {GateStatus.PASS, GateStatus.NOT_APPLICABLE} for g in gates)
    limitations: list[str] = [
        "Certification means collected checks satisfied the frozen versioned policy, not formal proof of defect absence.",
    ]
    if (
        isolation_mode == IsolationMode.TRUSTED_LOCAL_SUBPROCESS
        or assurance_level == "lower_assurance_trusted_local"
    ):
        limitations.append(
            "Executed in lower_assurance_trusted_local in-process pytest mode; use docker_vm_isolated for hostile candidates."
        )
    elif isolation_mode == IsolationMode.PROCESS_ISOLATED_ORACLE:
        limitations.append(
            "Executed in process_isolated_oracle mode (separate OS process without container/network sandboxing); use docker_vm_isolated for untrusted code."
        )
    excluded = mutation_summary.get("excluded")
    excluded_dict = (
        {str(k): int(v) for k, v in excluded.items()}
        if isinstance(excluded, dict)
        else {"invalid": 0, "equivalent": 0, "inconclusive": 0}
    )
    score_raw = mutation_summary.get("mutation_score")
    mut_score = float(score_raw) if isinstance(score_raw, (int, float)) else None

    return TaskCertificate(
        task_id=task_id,
        task_version=task_version,
        family_id=family_id,
        repository_id=repository_id,
        base_commit=base_commit,
        policy_id=policy_id,
        policy_hash=policy_hash,
        assurance_level=assurance_level,
        isolation_mode=isolation_mode,
        certified=all_passed,
        gates=gates,
        mandatory_requirement_coverage=round(mandatory_coverage, 4),
        mutation_killed=int(str(mutation_summary.get("killed", 0))),
        mutation_eligible=int(str(mutation_summary.get("eligible", 0))),
        mutation_score=mut_score,
        mutation_excluded=excluded_dict,
        reference_comparator_tokens=min(reference_volumes) if reference_volumes else None,
        reference_range_tokens=sorted(reference_volumes),
        artifact_hashes=dict(sorted(artifact_hashes.items())),
        limitations=limitations,
        issued_at=utc_now_iso(),
    )


def export_task_zip(
    *,
    task_id: str,
    task_version: int,
    view: Literal["public", "operator"],
    scope: AccessScope,
    artifacts: ArtifactStore,
    role_hashes: dict[str, str],
    snapshot_hash: str,
    setup_instructions: str,
) -> bytes:
    """Build strictly scoped public or operator zip bundle with SHA-256 manifest and leak scan."""
    if view == "operator" and scope != AccessScope.OPERATOR:
        raise ForgeBenchError(
            ErrorCode.FORBIDDEN_SCOPE,
            "Operator access token is required to export operator task bundle",
            status_code=403,
        )

    files: dict[str, bytes] = {}
    files["base_snapshot.tar.gz"] = artifacts.get_bytes(snapshot_hash, scope=AccessScope.PUBLIC)
    files["SETUP.md"] = setup_instructions.encode("utf-8")

    public_roles = ("contract", "statement", "visible_tests", "public_certificate")
    operator_extra_roles = (
        "reference_a_patch",
        "reference_b_patch",
        "holdout_tests",
        "trace_matrix",
        "mutation_report",
        "quality_ref_a",
        "quality_ref_b",
        "certificate",
        "provenance",
    )

    roles_to_export = (
        list(public_roles) if view == "public" else list(public_roles) + list(operator_extra_roles)
    )
    ext_by_role = {
        "contract": "contract.json",
        "statement": "PROBLEM_STATEMENT.md",
        "visible_tests": "tests/visible_tests.py",
        "public_certificate": "public_summary.json",
        "reference_a_patch": "operator/reference_a.diff",
        "reference_b_patch": "operator/reference_b.diff",
        "holdout_tests": "operator/holdout_tests.py",
        "trace_matrix": "operator/trace_matrix.json",
        "mutation_report": "operator/mutation_report.json",
        "quality_ref_a": "operator/quality_ref_a.json",
        "quality_ref_b": "operator/quality_ref_b.json",
        "certificate": "operator/certificate.json",
        "provenance": "operator/provenance.json",
    }

    read_scope = AccessScope.PUBLIC if view == "public" else AccessScope.OPERATOR
    for role in roles_to_export:
        digest = role_hashes.get(role)
        if not digest:
            continue
        raw = artifacts.get_bytes(digest, scope=read_scope)
        archive_path = ext_by_role.get(role, f"artifacts/{role}")
        files[archive_path] = raw

    # Automated leak audit for public exports before packaging.
    if view == "public":
        for fname, raw in files.items():
            lower_name = fname.lower()
            if any(bad in lower_name for bad in PUBLIC_FORBIDDEN_ROLE_SUBSTRINGS):
                raise ForgeBenchError(
                    ErrorCode.FORBIDDEN_SCOPE,
                    f"Blocked private filename from public export: {fname}",
                    status_code=500,
                )
            if not fname.endswith(".tar.gz"):
                text = raw.decode("utf-8", errors="replace")
                if scan_secrets(text):
                    raise ForgeBenchError(
                        ErrorCode.FORBIDDEN_SCOPE,
                        f"Blocked secret disclosure in public export file: {fname}",
                        status_code=500,
                    )

    manifest = {
        "schema_version": 1,
        "task_id": task_id,
        "task_version": task_version,
        "view": view,
        "exported_at": utc_now_iso(),
        "files": {name: sha256_bytes(data) for name, data in sorted(files.items())},
    }
    files["manifest.json"] = canonical_json_bytes(manifest)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in sorted(files.items()):
            info = zipfile.ZipInfo(filename=name, date_time=(2026, 1, 1, 0, 0, 0))
            zf.writestr(info, data)
    return buf.getvalue()


def verify_bundle_zip(zip_bytes: bytes) -> tuple[bool, list[str]]:
    """Verify every file inside a task bundle zip matches manifest.json SHA-256 hashes."""
    errors: list[str] = []
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes), mode="r") as zf:
            names = set(zf.namelist())
            if "manifest.json" not in names:
                return False, ["manifest.json missing from bundle"]
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            expected_files = manifest.get("files", {})
            if not isinstance(expected_files, dict):
                return False, ["manifest.json files entry is invalid"]
            for fname, expected_hash in expected_files.items():
                if fname not in names:
                    errors.append(f"Missing manifest file: {fname}")
                    continue
                actual = sha256_bytes(zf.read(fname))
                if actual != expected_hash:
                    errors.append(
                        f"Hash mismatch for {fname}: expected {expected_hash}, got {actual}"
                    )
            extra = sorted(names - set(expected_files.keys()) - {"manifest.json"})
            if extra:
                errors.append(f"Unexpected unmanifested files in bundle: {extra}")
    except (zipfile.BadZipFile, json.JSONDecodeError, UnicodeDecodeError) as exc:
        return False, [f"Corrupted zip bundle: {exc}"]
    return not errors, errors


def rows_to_jsonl(rows: list[dict[str, object]]) -> str:
    return "\n".join(json.dumps(row, sort_keys=True, ensure_ascii=False) for row in rows) + (
        "\n" if rows else ""
    )


def rows_to_csv(rows: list[dict[str, object]], fieldnames: list[str]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: ("" if row.get(k) is None else row.get(k)) for k in fieldnames})
    return buf.getvalue()
