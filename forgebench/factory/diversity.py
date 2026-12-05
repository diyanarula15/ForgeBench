"""Task fingerprinting, near-duplicate detection, and Gate G11 diversity check."""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict

from forgebench.domain.canonical import sha256_json
from forgebench.domain.models import GateOutcome, GateStatus, TaskContract
from forgebench.domain.policy import QualityPolicy

TOKEN_RE = re.compile(r"[a-z0-9_]+")
STOPWORDS = frozenset(
    {
        "the",
        "a",
        "an",
        "and",
        "or",
        "to",
        "of",
        "in",
        "for",
        "with",
        "on",
        "is",
        "by",
        "as",
        "from",
        "when",
        "that",
    }
)


class TaskFingerprint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: str
    family_id: str
    category: str
    canonical_signature: str
    symbols: list[str]
    contract_tokens: list[str]


def compute_task_fingerprint(task_id: str, contract: TaskContract) -> TaskFingerprint:
    """Compute canonical behavior signature, normalized symbols, and token bag."""
    symbols = sorted(
        {
            *(p.strip().lower() for p in contract.allowed_paths),
            *(ev.strip().lower() for req in contract.requirements for ev in req.evidence),
        }
    )
    text_parts = [
        contract.objective,
        *(req.behavior for req in contract.requirements),
        *(req.oracle for req in contract.requirements),
        *(inv.behavior for inv in contract.invariants),
    ]
    raw_tokens = TOKEN_RE.findall(" ".join(text_parts).lower())
    tokens = sorted({tok for tok in raw_tokens if len(tok) >= 3 and tok not in STOPWORDS})

    canonical_sig = sha256_json(
        {
            "category": contract.category.value,
            "allowed_paths": sorted(contract.allowed_paths),
            "requirement_oracles": sorted(
                req.oracle.strip().lower() for req in contract.requirements
            ),
            "evidence": sorted(
                {ev.strip().lower() for req in contract.requirements for ev in req.evidence}
            ),
        }
    )
    return TaskFingerprint(
        task_id=task_id,
        family_id=contract.family_id,
        category=contract.category.value,
        canonical_signature=canonical_sig,
        symbols=symbols,
        contract_tokens=tokens,
    )


def _jaccard(left: set[str], right: set[str]) -> float:
    if not left and not right:
        return 1.0
    union = left | right
    return round(len(left & right) / len(union), 4) if union else 0.0


def check_g11_diversity(
    candidate_fp: TaskFingerprint,
    corpus: list[TaskFingerprint],
    policy: QualityPolicy,
) -> GateOutcome:
    """Detect exact duplicates and high-overlap reworded near-duplicates against existing corpus."""
    matches: list[dict[str, object]] = []
    cand_syms = set(candidate_fp.symbols)
    cand_toks = set(candidate_fp.contract_tokens)

    for existing in corpus:
        if existing.task_id == candidate_fp.task_id:
            continue
        exact = policy.diversity.exact_signature_duplicate and (
            existing.canonical_signature == candidate_fp.canonical_signature
        )
        sym_sim = _jaccard(cand_syms, set(existing.symbols))
        tok_sim = _jaccard(cand_toks, set(existing.contract_tokens))
        same_cat = existing.category == candidate_fp.category

        # Near-duplicate if exact canonical signature matches, OR same category with both high symbol and text similarity,
        # OR very high token similarity (>= threshold) on overlapping symbols.
        is_near_dup = exact or (
            same_cat
            and sym_sim >= policy.diversity.symbol_jaccard_review
            and tok_sim >= policy.diversity.contract_token_similarity_review
        )
        if is_near_dup:
            matches.append(
                {
                    "existing_task_id": existing.task_id,
                    "existing_family_id": existing.family_id,
                    "exact_signature": exact,
                    "symbol_jaccard": sym_sim,
                    "token_jaccard": tok_sim,
                }
            )

    passed = not matches
    return GateOutcome(
        gate_id="G11",
        name="diversity",
        status=GateStatus.PASS if passed else GateStatus.FAIL,
        summary=(
            f"Distinct task fingerprint (compared against {len(corpus)} corpus tasks)"
            if passed
            else f"Duplicate or near-duplicate detected against {matches[0]['existing_family_id']}"
        ),
        details={
            "fingerprint": candidate_fp.model_dump(mode="json"),
            "matches": matches,
        },
    )
