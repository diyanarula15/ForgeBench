"""Contract evidence validation, deterministic statement compilation, and versioned freezing."""

from __future__ import annotations

from dataclasses import dataclass, field

from forgebench.domain.canonical import sha256_json
from forgebench.domain.errors import ErrorCode, ForgeBenchError
from forgebench.domain.models import TaskCategory, TaskContract
from forgebench.repository.graph import RepositoryGraph


@dataclass(frozen=True)
class ContractValidationResult:
    valid: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def validate_contract_against_graph(
    contract: TaskContract,
    graph: RepositoryGraph,
) -> ContractValidationResult:
    """Validate that all paths, evidence symbols, IDs, and category preconditions hold."""
    errors: list[str] = []
    warnings: list[str] = []

    for path in contract.allowed_paths:
        if not graph.has_path(path):
            errors.append(f"Allowed path does not exist in pinned repository snapshot: {path}")

    seen_ids: set[str] = set()
    mandatory_count = 0
    for req in contract.requirements:
        if req.id in seen_ids:
            errors.append(f"Duplicate requirement ID: {req.id}")
        seen_ids.add(req.id)
        if req.priority == "mandatory":
            mandatory_count += 1
        for ev in req.evidence:
            if not graph.has_symbol_evidence(ev):
                errors.append(f"Requirement {req.id} references missing repository evidence: {ev}")
        if len(req.behavior.strip().split()) < 4:
            errors.append(f"Requirement {req.id} behavior is underspecified: {req.behavior!r}")

    for inv in contract.invariants:
        if inv.id in seen_ids:
            errors.append(f"Duplicate invariant ID: {inv.id}")
        seen_ids.add(inv.id)

    for con in contract.constraints:
        if con.id in seen_ids:
            errors.append(f"Duplicate constraint ID: {con.id}")
        seen_ids.add(con.id)

    if mandatory_count == 0:
        errors.append("Contract must declare at least one mandatory requirement.")

    if contract.category == TaskCategory.REFACTORING and not contract.structural_oracle:
        errors.append("Refactoring category requires an explicit structural_oracle.")

    if contract.category == TaskCategory.BUG_REPAIR and not contract.mutated_base_patch:
        warnings.append("Bug repair task has no synthetic mutated_base_patch recorded.")

    return ContractValidationResult(valid=not errors, errors=errors, warnings=warnings)


def compile_problem_statement(contract: TaskContract) -> str:
    """Deterministically compile public problem statement from structured contract fields."""
    lines: list[str] = [
        f"# Task: {contract.objective}",
        "",
        f"- **Family:** `{contract.family_id}`",
        f"- **Category:** `{contract.category.value}`",
        f"- **Estimated difficulty:** `{contract.difficulty_estimate.value}` (uncalibrated estimate)",
        f"- **Pinned base commit:** `{contract.base_commit}`",
        f"- **Quality policy hash:** `{contract.quality_policy}`",
        "",
        "## Allowed scope",
        "",
    ]
    for path in contract.allowed_paths:
        lines.append(f"- `{path}`")

    lines.extend(["", "## Requirements", ""])
    for req in contract.requirements:
        lines.append(f"### {req.id} ({req.priority})")
        lines.append(req.behavior)
        lines.append(f"- **Observable oracle:** {req.oracle}")
        lines.append(f"- **Repository evidence:** {', '.join(f'`{ev}`' for ev in req.evidence)}")
        if req.examples:
            lines.append("- **Examples:**")
            for ex in req.examples:
                lines.append(f"  - `{ex}`")
        lines.append("")

    if contract.invariants:
        lines.extend(["## Preserved invariants", ""])
        for inv in contract.invariants:
            lines.append(f"- **{inv.id}:** {inv.behavior} (oracle: {inv.oracle})")
        lines.append("")

    if contract.constraints:
        lines.extend(["## Constraints", ""])
        for con in contract.constraints:
            lines.append(f"- **{con.id} ({con.kind}):** {con.behavior}")
        lines.append("")

    if contract.edge_cases:
        lines.extend(["## Edge cases", ""])
        for edge in contract.edge_cases:
            lines.append(f"- {edge}")
        lines.append("")

    lines.extend(["## Error format", "", contract.error_format, ""])

    if contract.non_goals:
        lines.extend(["## Non-goals", ""])
        for item in contract.non_goals:
            lines.append(f"- {item}")
        lines.append("")

    return "\n".join(lines).strip() + "\n"


def compute_contract_hash(contract: TaskContract) -> str:
    """Compute canonical SHA-256 hash of a TaskContract."""
    return sha256_json(contract.model_dump(mode="json"))


def assert_contract_valid(contract: TaskContract, graph: RepositoryGraph) -> str:
    """Validate contract strictly and return its canonical hash, raising ForgeBenchError if invalid."""
    result = validate_contract_against_graph(contract, graph)
    if not result.valid:
        raise ForgeBenchError(
            ErrorCode.INVALID_INPUT,
            "Contract failed repository evidence validation",
            status_code=400,
            safe_details={"errors": result.errors},
        )
    return compute_contract_hash(contract)
