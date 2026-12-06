"""Shared Pydantic v2 domain models across repository, factory, quality, and evaluation."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp with second precision."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class ArtifactVisibility(StrEnum):
    PUBLIC = "public"
    OPERATOR = "operator"
    PRIVATE_HOLDOUT = "private_holdout"


class TaskCategory(StrEnum):
    FEATURE = "feature"
    BUG_REPAIR = "bug_repair"
    INPUT_VALIDATION = "input_validation"
    API_EVOLUTION = "api_evolution"
    PERSISTENCE = "persistence"
    REFACTORING = "refactoring"


class DifficultyEstimate(StrEnum):
    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"


class TaskState(StrEnum):
    IMPORTED = "IMPORTED"
    BASELINE_VERIFIED = "BASELINE_VERIFIED"
    PROPOSED = "PROPOSED"
    CONTRACT_FROZEN = "CONTRACT_FROZEN"
    ARTIFACTS_GENERATED = "ARTIFACTS_GENERATED"
    VALIDATING = "VALIDATING"
    REPAIRING = "REPAIRING"
    CERTIFIED = "CERTIFIED"
    REJECTED = "REJECTED"
    QUARANTINED = "QUARANTINED"
    CANCELLED = "CANCELLED"
    INFRA_ERROR = "INFRA_ERROR"


ALLOWED_TASK_TRANSITIONS: dict[TaskState, frozenset[TaskState]] = {
    TaskState.IMPORTED: frozenset(
        {TaskState.BASELINE_VERIFIED, TaskState.REJECTED, TaskState.INFRA_ERROR}
    ),
    TaskState.BASELINE_VERIFIED: frozenset(
        {TaskState.PROPOSED, TaskState.CANCELLED, TaskState.INFRA_ERROR}
    ),
    TaskState.PROPOSED: frozenset(
        {
            TaskState.CONTRACT_FROZEN,
            TaskState.REJECTED,
            TaskState.QUARANTINED,
            TaskState.CANCELLED,
            TaskState.INFRA_ERROR,
        }
    ),
    TaskState.CONTRACT_FROZEN: frozenset(
        {
            TaskState.ARTIFACTS_GENERATED,
            TaskState.REJECTED,
            TaskState.QUARANTINED,
            TaskState.CANCELLED,
            TaskState.INFRA_ERROR,
        }
    ),
    TaskState.ARTIFACTS_GENERATED: frozenset(
        {
            TaskState.VALIDATING,
            TaskState.REJECTED,
            TaskState.QUARANTINED,
            TaskState.CANCELLED,
            TaskState.INFRA_ERROR,
        }
    ),
    TaskState.VALIDATING: frozenset(
        {
            TaskState.CERTIFIED,
            TaskState.REPAIRING,
            TaskState.REJECTED,
            TaskState.QUARANTINED,
            TaskState.CANCELLED,
            TaskState.INFRA_ERROR,
        }
    ),
    TaskState.REPAIRING: frozenset(
        {
            TaskState.VALIDATING,
            TaskState.QUARANTINED,
            TaskState.REJECTED,
            TaskState.CANCELLED,
            TaskState.INFRA_ERROR,
        }
    ),
    TaskState.CERTIFIED: frozenset(),
    TaskState.REJECTED: frozenset(),
    TaskState.QUARANTINED: frozenset(),
    TaskState.CANCELLED: frozenset(),
    TaskState.INFRA_ERROR: frozenset(),
}


class RunState(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"


class FindingSeverity(StrEnum):
    BLOCK = "block"
    REVIEW = "review"
    WARN = "warn"
    INFO = "info"


class FindingDisposition(StrEnum):
    UNRESOLVED = "unresolved"
    CONFIRMED = "confirmed"
    FALSE_POSITIVE = "false_positive"
    JUSTIFIED_EXCEPTION = "justified_exception"
    RESOLVED = "resolved"
    INCONCLUSIVE = "inconclusive"


class QualityStatus(StrEnum):
    PASS = "PASS"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    FAIL = "FAIL"
    INCOMPLETE = "INCOMPLETE"


class FunctionalStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    INFRA_ERROR = "INFRA_ERROR"
    INVALID_PATCH = "INVALID_PATCH"


class MutantStatus(StrEnum):
    KILLED = "KILLED"
    SURVIVED = "SURVIVED"
    INVALID = "INVALID"
    EQUIVALENT = "EQUIVALENT"
    INCONCLUSIVE = "INCONCLUSIVE"


class GateStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    INCOMPLETE = "INCOMPLETE"


class IsolationMode(StrEnum):
    DOCKER_VM_ISOLATED = "docker_vm_isolated"
    PROCESS_ISOLATED_ORACLE = "process_isolated_oracle"
    TRUSTED_LOCAL_SUBPROCESS = "trusted_local_subprocess"


class ArtifactMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sha256: str
    artifact_type: str
    storage_key: str
    byte_size: int = Field(ge=0)
    visibility: ArtifactVisibility
    media_type: str = "application/octet-stream"
    created_at: str


class HealthReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ok", "degraded"]
    version: str
    python_version: str
    db_ok: bool
    artifact_dir: str
    artifact_store_ok: bool
    runner_mode: IsolationMode
    runner_available: bool
    docker_available: bool
    model_mode: Literal["recorded", "live"]
    live_model_configured: bool
    default_policy_id: str
    default_policy_hash: str
    remediation: list[str] = Field(default_factory=list)


class RepositoryRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    canonical_source: str
    source_kind: Literal["local_git", "git_bundle", "https_allowlisted"]
    commit_sha: str
    tree_hash: str
    license: str
    adapter: str
    source_roots: list[str]
    import_status: Literal["READY", "BASELINE_FAILED", "UNSUPPORTED", "ERROR"]
    env_id: str | None = None
    snapshot_artifact_hash: str | None = None
    graph_artifact_hash: str | None = None
    baseline_report_hash: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    created_at: str


class EnvironmentSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    repository_id: str
    adapter_version: str
    python_version: str
    platform: str
    image_digest: str | None = None
    lock_hash: str
    test_argv: list[str]
    isolation_mode: IsolationMode
    assurance_label: str
    limits: dict[str, int]
    baseline_passed: bool
    baseline_test_ids: list[str]
    baseline_report_hash: str
    created_at: str


class RequirementSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^R\d{2,}$")
    priority: Literal["mandatory", "optional"] = "mandatory"
    behavior: str = Field(min_length=5)
    oracle: str = Field(min_length=3)
    evidence: list[str] = Field(min_length=1)
    examples: list[dict[str, object]] = Field(default_factory=list)


class InvariantSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^I\d{2,}$")
    behavior: str = Field(min_length=5)
    oracle: str = "existing test suite and behavioral check"


class ConstraintSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^C\d{2,}$")
    behavior: str = Field(min_length=5)
    kind: Literal["compatibility", "security", "performance", "structural", "scope"] = (
        "compatibility"
    )


class TaskContract(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    family_id: str = Field(min_length=2)
    category: TaskCategory
    difficulty_estimate: DifficultyEstimate = DifficultyEstimate.MEDIUM
    base_commit: str = Field(min_length=7)
    mutated_base_commit: str | None = None
    mutated_base_patch: str | None = None
    objective: str = Field(min_length=5)
    allowed_paths: list[str] = Field(min_length=1)
    requirements: list[RequirementSpec] = Field(min_length=1)
    invariants: list[InvariantSpec] = Field(default_factory=list)
    constraints: list[ConstraintSpec] = Field(default_factory=list)
    non_goals: list[str] = Field(default_factory=list)
    edge_cases: list[str] = Field(default_factory=list)
    error_format: str = "documented public exception or structured error"
    structural_oracle: str | None = None
    performance_workload: dict[str, object] | None = None
    quality_policy: str = Field(min_length=8)

    @field_validator("allowed_paths")
    @classmethod
    def _normalize_paths(cls, paths: list[str]) -> list[str]:
        normalized: list[str] = []
        seen: set[str] = set()
        for raw in paths:
            clean = raw.strip().replace("\\", "/")
            if not clean or clean.startswith("/") or ".." in clean.split("/"):
                raise ValueError(f"Unsafe or invalid allowed path: {raw}")
            if clean not in seen:
                seen.add(clean)
                normalized.append(clean)
        return normalized

    @field_validator("requirements")
    @classmethod
    def _unique_req_ids(cls, items: list[RequirementSpec]) -> list[RequirementSpec]:
        ids = [item.id for item in items]
        if len(ids) != len(set(ids)):
            raise ValueError("Requirement IDs must be unique")
        return items


class TestCaseOutcome(BaseModel):
    __test__ = False
    model_config = ConfigDict(extra="forbid")

    node_id: str
    outcome: Literal["passed", "failed", "skipped", "xfail", "xpass", "error"]
    duration_seconds: float = Field(ge=0.0, default=0.0)
    failure_kind: Literal[
        "none", "assertion", "setup_error", "import_error", "timeout", "other"
    ] = "none"
    message: str = ""


class ExecutionReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    execution_id: str
    isolation_mode: IsolationMode
    assurance_label: str
    exit_code: int
    timed_out: bool = False
    infra_error: bool = False
    error_code: str | None = None
    duration_seconds: float = Field(ge=0.0)
    collected_count: int = Field(ge=0)
    passed_count: int = Field(ge=0)
    failed_count: int = Field(ge=0)
    skipped_count: int = Field(ge=0)
    error_count: int = Field(ge=0)
    test_outcomes: list[TestCaseOutcome] = Field(default_factory=list)
    branch_coverage_percent: float | None = None
    changed_branch_coverage_percent: float | None = None
    coverage_unavailable_reason: str | None = None
    stdout_excerpt: str = ""
    stderr_excerpt: str = ""
    patch_hash: str | None = None
    suite_hash: str | None = None
    env_id: str | None = None
    seed: int = 42


class QualityFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    finding_id: str
    rule_id: str = Field(pattern=r"^CQ\d{2}$")
    rule_version: str = "v1"
    severity: FindingSeverity
    path: str
    symbol: str = ""
    line_start: int = Field(ge=0, default=0)
    line_end: int = Field(ge=0, default=0)
    observed_value: str = ""
    comparator: str = ""
    evidence: str
    suggested_remedy: str = ""
    contract_ids: list[str] = Field(default_factory=list)
    disposition: FindingDisposition = FindingDisposition.UNRESOLVED
    confidence: Literal["deterministic", "heuristic", "reviewer"] = "deterministic"
    provenance: str = "static"
    fingerprint: str = ""
    root_cause_key: str = ""
    is_inherited: bool = False


class MinimalityMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    production_semantic_edits: int = Field(ge=0)
    test_semantic_edits: int = Field(ge=0, default=0)
    doc_line_edits: int = Field(ge=0, default=0)
    config_line_edits: int = Field(ge=0, default=0)
    migration_semantic_edits: int = Field(ge=0, default=0)
    raw_added_lines: int = Field(ge=0)
    raw_deleted_lines: int = Field(ge=0)
    raw_churn_lines: int = Field(ge=0)
    semantic_changed_lines: int = Field(ge=0, default=0)
    formatting_only_churn_fraction: float = Field(ge=0.0, le=1.0, default=0.0)
    changed_files_count: int = Field(ge=0)
    ast_node_delta: int = 0
    reference_comparator: int | None = None
    reference_median: float | None = None
    reference_min: int | None = None
    reference_max: int | None = None
    ratio_to_comparator: float | None = None
    ratio_to_median: float | None = None
    absolute_diff_to_comparator: int | None = None
    ratio_status: Literal["green", "advisory", "review", "not_applicable"] = "not_applicable"


class ScoreComponentValue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    weight: float
    value: float | None = None
    status: Literal["applicable", "not_applicable", "unavailable"]
    reason: str = ""


class QualityReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policy_id: str
    policy_hash: str
    profile: Literal["candidate", "reference", "first_party"]
    status: QualityStatus
    composite_score: float | None = None
    applicability_mask: dict[str, str]
    applicable_weight_sum: float
    components: list[ScoreComponentValue]
    minimality: MinimalityMetrics
    findings: list[QualityFinding]
    introduced_findings_count: int = 0
    resolved_findings_count: int = 0
    unchanged_inherited_count: int = 0
    style_only_findings_count: int = 0
    tool_versions: dict[str, str] = Field(default_factory=dict)
    unavailable_tools: list[str] = Field(default_factory=list)


class MutantRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    task_id: str
    task_version: int
    operator_kind: Literal["structural", "semantic"]
    operator_name: str
    requirement_id: str
    critical: bool = False
    path: str
    line_start: int = Field(ge=0, default=0)
    description: str
    patch_hash: str
    status: MutantStatus
    eligible: bool
    witness_summary: str = ""
    killing_tests: list[str] = Field(default_factory=list)
    replay_verified_count: int = 1


class GateOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gate_id: str
    name: str
    status: GateStatus
    summary: str
    evidence_hashes: list[str] = Field(default_factory=list)
    details: dict[str, object] = Field(default_factory=dict)


class TaskCertificate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    task_id: str
    task_version: int
    family_id: str
    repository_id: str
    base_commit: str
    policy_id: str
    policy_hash: str
    assurance_level: str
    isolation_mode: IsolationMode
    certified: bool
    gates: list[GateOutcome]
    mandatory_requirement_coverage: float
    mutation_killed: int
    mutation_eligible: int
    mutation_score: float | None
    mutation_excluded: dict[str, int]
    reference_comparator_tokens: int | None
    reference_range_tokens: list[int]
    artifact_hashes: dict[str, str]
    limitations: list[str]
    issued_at: str


class PerformanceSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    applicable: bool
    status: Literal["pass", "review", "fail", "inconclusive", "not_applicable"]
    reason: str = ""
    warmups: int = 0
    repetitions: int = 0
    reference_median_ms: float | None = None
    candidate_median_ms: float | None = None
    candidate_p95_ms: float | None = None
    slowdown_ratio: float | None = None
    reference_peak_rss_kb: int | None = None
    candidate_peak_rss_kb: int | None = None
    memory_ratio: float | None = None
    cv: float | None = None
    raw_samples_ms: list[float] = Field(default_factory=list)


class CandidateEvaluation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    task_id: str
    task_version: int
    candidate_label: str
    candidate_patch_hash: str
    harness_version: str
    policy_hash: str
    isolation_mode: IsolationMode
    assurance_label: str
    functional_status: FunctionalStatus
    quality_status: QualityStatus
    rankable: bool
    composite_score: float | None
    applicability_mask: dict[str, str]
    visible_passed: bool | None = None
    holdout_passed: bool | None = None
    visible_only_pass: bool = False
    visible_execution_hash: str | None = None
    holdout_execution_hash: str | None = None
    regression_execution_hash: str | None = None
    quality_report_hash: str | None = None
    performance: PerformanceSummary
    reduction_suggestions: list[dict[str, object]] = Field(default_factory=list)
    result_hash: str
    created_at: str


class ReplayRunResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_index: int
    base_outcomes: dict[str, str]
    reference_outcomes: dict[str, dict[str, str]]
    duration_seconds: float
    canonical_outcome_hash: str


class ReplayReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    task_id: str
    task_version: int
    requested_runs: int
    manifest_verified: bool
    manifest_errors: list[str] = Field(default_factory=list)
    normalized_match: bool
    isolation_mode: IsolationMode
    assurance_label: str
    policy_hash: str
    runs: list[ReplayRunResult] = Field(default_factory=list)
    timing_min_seconds: float | None = None
    timing_median_seconds: float | None = None
    timing_max_seconds: float | None = None
    created_at: str
