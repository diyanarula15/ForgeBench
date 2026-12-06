"""Typed quality and certification policy loader with deterministic hashing."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from forgebench.domain.canonical import sha256_json
from forgebench.domain.errors import ErrorCode, ForgeBenchError

VALID_RULE_IDS = frozenset(f"CQ{i:02d}" for i in range(1, 33))


class CertificationPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_independent_references: int = Field(ge=1)
    mandatory_requirement_coverage: float = Field(ge=0.0, le=1.0)
    min_eligible_mutants: int = Field(ge=1)
    target_eligible_mutants: int = Field(ge=1)
    min_mutation_score: float = Field(ge=0.0, le=1.0)
    require_all_critical_mutants_killed: bool
    allow_unresolved_critical_mutants: bool
    clean_replay_runs: int = Field(ge=1)
    require_no_regressions: bool
    require_holdout_pass: bool
    require_no_unresolved_review: bool
    require_no_block_findings: bool
    changed_branch_coverage_target: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _validate_mutant_bounds(self) -> CertificationPolicy:
        if self.target_eligible_mutants < self.min_eligible_mutants:
            raise ValueError("target_eligible_mutants must be >= min_eligible_mutants")
        return self


class MinimalityPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    comparator: Literal["min_approved_reference_semantic_edit_volume"]
    token_algorithm: Literal["python_token_diff_v1"]
    advisory_ratio: float = Field(gt=0.0)
    review_ratio: float = Field(gt=0.0)
    ratio_zero_reference: Literal["not_applicable"]
    min_raw_churn_lines_for_noise_review: int = Field(ge=1)
    formatting_only_churn_review_fraction: float = Field(gt=0.0, le=1.0)

    @model_validator(mode="after")
    def _validate_ratios(self) -> MinimalityPolicy:
        if self.review_ratio < self.advisory_ratio:
            raise ValueError("review_ratio must be >= advisory_ratio")
        return self


class ComplexityPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cyclomatic_review_above: int = Field(ge=1)
    nesting_review_above: int = Field(ge=1)
    executable_function_lines_review_above: int = Field(ge=1)
    delta_only: bool
    duplication_min_tokens: int = Field(ge=5)
    duplication_score_saturation_fraction: float = Field(gt=0.0, le=1.0)


class ProsePolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    first_party_new_em_dash: Literal["block", "review", "warn"]
    candidate_new_em_dash: Literal["block", "review", "warn"]
    decorative_banners: Literal["block", "review", "warn"]
    scope: str
    exclude: list[str]


class PerformancePolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    warmups: int = Field(ge=0)
    repetitions: int = Field(ge=1)
    slowdown_review_ratio: float = Field(gt=1.0)
    memory_review_ratio: float = Field(gt=1.0)
    noise_cv_limit: float = Field(gt=0.0, le=1.0)
    required_only_if_published: bool


class BudgetPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repair_rounds_per_task: int = Field(ge=0)
    reference_attempts_per_role: int = Field(ge=1)
    reduction_attempts: int = Field(ge=0)
    max_parallel_runner_jobs: int = Field(ge=1)
    execution_timeout_seconds: int = Field(ge=1)
    execution_memory_mb: int = Field(ge=64)
    execution_cpu_count: int = Field(ge=1)
    execution_pid_limit: int = Field(ge=16)
    max_patch_bytes: int = Field(ge=1024)
    max_log_bytes: int = Field(ge=1024)


class ScoringWeights(BaseModel):
    model_config = ConfigDict(extra="forbid")

    minimality: float = Field(ge=0.0)
    complexity: float = Field(ge=0.0)
    duplication: float = Field(ge=0.0)
    scope: float = Field(ge=0.0)
    maintainability: float = Field(ge=0.0)
    test_quality: float = Field(ge=0.0)

    @model_validator(mode="after")
    def _validate_positive_total(self) -> ScoringWeights:
        total = (
            self.minimality
            + self.complexity
            + self.duplication
            + self.scope
            + self.maintainability
            + self.test_quality
        )
        if total <= 0.0:
            raise ValueError("Scoring weights sum must be positive")
        return self


class ScoringPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    weights: ScoringWeights
    maintainability_review_penalty: float = Field(ge=0.0)
    maintainability_warn_penalty: float = Field(ge=0.0)
    maintainability_penalty_saturation: float = Field(gt=0.0)
    style_only_in_composite: bool
    rank_only_functional_pass: bool
    require_same_applicability_mask: bool
    unavailable: Literal["incomplete"]
    not_applicable: Literal["exclude_weight"]


class RulesPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hard_integrity: list[str]
    review_by_default: list[str]
    warn_by_default: list[str]
    conditional_block: list[str]
    notes: str = ""

    @field_validator("hard_integrity", "review_by_default", "warn_by_default", "conditional_block")
    @classmethod
    def _validate_rule_ids(cls, value: list[str]) -> list[str]:
        unknown = [rule for rule in value if rule not in VALID_RULE_IDS]
        if unknown:
            raise ValueError(f"Unknown rule IDs: {unknown}")
        return value


class DiversityPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol_jaccard_review: float = Field(ge=0.0, le=1.0)
    contract_token_similarity_review: float = Field(ge=0.0, le=1.0)
    exact_signature_duplicate: bool


class QualityPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1]
    policy_id: str = Field(min_length=1)
    certification: CertificationPolicy
    minimality: MinimalityPolicy
    complexity: ComplexityPolicy
    prose: ProsePolicy
    performance: PerformancePolicy
    budgets: BudgetPolicy
    scoring: ScoringPolicy
    rules: RulesPolicy
    diversity: DiversityPolicy

    def policy_hash(self) -> str:
        """Compute deterministic content hash of this validated policy."""
        return sha256_json(self.model_dump(mode="json"))


def load_policy(path: Path) -> QualityPolicy:
    """Load and strictly validate a YAML quality policy file."""
    if not path.is_file():
        raise ForgeBenchError(
            ErrorCode.POLICY_INVALID,
            f"Policy file does not exist: {path}",
            status_code=400,
            safe_details={"path": str(path)},
        )
    try:
        raw_text = path.read_text(encoding="utf-8")
        data = yaml.safe_load(raw_text)
    except (OSError, yaml.YAMLError) as exc:
        raise ForgeBenchError(
            ErrorCode.POLICY_INVALID,
            f"Failed to parse policy YAML: {exc}",
            status_code=400,
            safe_details={"path": str(path)},
        ) from exc

    if not isinstance(data, dict):
        raise ForgeBenchError(
            ErrorCode.POLICY_INVALID,
            "Policy document must be a YAML mapping",
            status_code=400,
            safe_details={"path": str(path)},
        )
    try:
        return QualityPolicy.model_validate(data)
    except ValidationError as exc:
        raise ForgeBenchError(
            ErrorCode.POLICY_INVALID,
            "Policy failed schema validation",
            status_code=400,
            safe_details={"errors": exc.errors(include_url=False)},
        ) from exc
