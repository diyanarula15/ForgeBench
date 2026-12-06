"""Behavioral Task DNA fingerprinting, duplicate detection (Gate G11), and corpus Vendi diversity score."""

from __future__ import annotations

import ast
import math
import re

from pydantic import BaseModel, ConfigDict, Field

from forgebench.domain.canonical import sha256_json
from forgebench.domain.errors import ForgeBenchError
from forgebench.domain.models import (
    GateOutcome,
    GateStatus,
    MutantRecord,
    MutantStatus,
    TaskContract,
)
from forgebench.domain.policy import QualityPolicy
from forgebench.quality.diff import parse_unified_diff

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
        "this",
        "must",
        "should",
        "be",
        "are",
        "not",
        "it",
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
    concept_tokens: list[str] = Field(default_factory=list)
    touched_lines: list[str] = Field(default_factory=list)
    diff_shape: dict[str, int] = Field(default_factory=dict)
    killed_mutant_sigs: list[str] = Field(default_factory=list)


def _stem_token(token: str) -> str:
    """Domain-agnostic light suffix stemming for regular English inflections."""
    low = token.lower().strip("_")
    for suffix in ("ation", "ment", "ness", "ing", "ied", "ed", "es", "s"):
        if len(low) - len(suffix) >= 4 and low.endswith(suffix):
            return low[: -len(suffix)]
    return low


def _char_ngrams(tokens: list[str], n: int = 4) -> set[str]:
    """Domain-agnostic character n-grams over normalized contract tokens."""
    grams: set[str] = set()
    for tok in tokens:
        if len(tok) < n:
            grams.add(tok)
            continue
        for i in range(len(tok) - n + 1):
            grams.add(tok[i : i + n])
    return grams


def _extract_patch_dna(reference_patch: str) -> tuple[list[str], dict[str, int]]:
    """Extract touched path:line markers and AST node-type histogram from a unified diff."""
    if not reference_patch.strip():
        return [], {}
    touched: set[str] = set()
    added_code: list[str] = []
    try:
        fps = parse_unified_diff(reference_patch)
        for fp in fps:
            for ln in sorted(fp.added_line_numbers):
                touched.add(f"{fp.target_path}:{ln // 5 * 5}")
            for h in fp.hunks:
                for line in h.lines:
                    if line.startswith("+"):
                        added_code.append(line[1:])
    except (ForgeBenchError, ValueError):
        return [], {}
    shape: dict[str, int] = {}
    non_empty = [ln for ln in added_code if ln.strip()]
    if non_empty:
        min_indent = min(len(ln) - len(ln.lstrip(" ")) for ln in non_empty)
        snippet = "\n".join(ln[min_indent:] if len(ln) >= min_indent else ln for ln in added_code)
        try:
            tree = ast.parse(snippet)
            for node in ast.walk(tree):
                kind = type(node).__name__
                if kind in {
                    "If",
                    "For",
                    "While",
                    "Try",
                    "Raise",
                    "Return",
                    "FunctionDef",
                    "ClassDef",
                    "Compare",
                    "BoolOp",
                    "BinOp",
                    "Call",
                    "Subscript",
                    "ListComp",
                    "DictComp",
                }:
                    shape[kind] = shape.get(kind, 0) + 1
        except SyntaxError:
            pass
    return sorted(touched), dict(sorted(shape.items()))


def compute_task_fingerprint(
    task_id: str,
    contract: TaskContract,
    *,
    reference_patch: str = "",
    mutants: list[MutantRecord] | None = None,
) -> TaskFingerprint:
    """Compute Behavioral Task DNA: canonical signature, symbols, concepts, diff shape, and killed mutants."""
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
    concepts = sorted(
        {_stem_token(tok) for tok in tokens}
        | {f"{p.strip().lower()}" for p in contract.allowed_paths}
    )
    touched_lines, diff_shape = _extract_patch_dna(reference_patch)
    killed_sigs = sorted(
        {
            f"{m.path}:{m.operator_name}:{m.line_start // 5 * 5}"
            for m in (mutants or [])
            if m.eligible and m.status == MutantStatus.KILLED
        }
    )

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
        concept_tokens=concepts,
        touched_lines=touched_lines,
        diff_shape=diff_shape,
        killed_mutant_sigs=killed_sigs,
    )


def _jaccard(left: set[str], right: set[str]) -> float:
    if not left and not right:
        return 0.0
    union = left | right
    return round(len(left & right) / len(union), 4) if union else 0.0


def _cosine_hist(left: dict[str, int], right: dict[str, int]) -> float:
    if not left or not right:
        return 0.0
    keys = set(left.keys()) | set(right.keys())
    dot = sum(left.get(k, 0) * right.get(k, 0) for k in keys)
    norm_l = math.sqrt(sum(v * v for v in left.values()))
    norm_r = math.sqrt(sum(v * v for v in right.values()))
    if norm_l == 0.0 or norm_r == 0.0:
        return 0.0
    return round(dot / (norm_l * norm_r), 4)


def behavioral_dna_similarity(left: TaskFingerprint, right: TaskFingerprint) -> float:
    """Compute symmetric [0, 1] Behavioral Task DNA similarity kernel between two tasks."""
    if left.task_id == right.task_id:
        return 1.0
    if left.canonical_signature == right.canonical_signature:
        return 1.0
    sym_sim = _jaccard(set(left.symbols), set(right.symbols))
    tok_sim = _jaccard(set(left.contract_tokens), set(right.contract_tokens))
    c_left = set(left.concept_tokens or [_stem_token(t) for t in left.contract_tokens])
    c_right = set(right.concept_tokens or [_stem_token(t) for t in right.contract_tokens])
    stem_sim = _jaccard(c_left, c_right)
    ngram_sim = _jaccard(_char_ngrams(left.contract_tokens), _char_ngrams(right.contract_tokens))
    cat_bonus = 1.0 if left.category == right.category else 0.0

    weights = [(0.35, sym_sim), (0.35, max(tok_sim, stem_sim, ngram_sim)), (0.15, cat_bonus)]
    if left.diff_shape and right.diff_shape:
        weights.append((0.15, _cosine_hist(left.diff_shape, right.diff_shape)))
    if left.touched_lines and right.touched_lines:
        weights.append((0.15, _jaccard(set(left.touched_lines), set(right.touched_lines))))
    if left.killed_mutant_sigs and right.killed_mutant_sigs:
        weights.append(
            (0.20, _jaccard(set(left.killed_mutant_sigs), set(right.killed_mutant_sigs)))
        )
    total_w = sum(w for w, _ in weights)
    return round(min(1.0, max(0.0, sum(w * v for w, v in weights) / total_w)), 6)


def _symmetric_eigenvalues(matrix: list[list[float]], *, max_sweeps: int = 80) -> list[float]:
    """Pure-Python cyclic Jacobi eigensolver for small real symmetric PSD kernel matrices."""
    n = len(matrix)
    if n == 0:
        return []
    if n == 1:
        return [matrix[0][0]]
    a = [list(row) for row in matrix]
    for _ in range(max_sweeps):
        max_off = 0.0
        for p in range(n - 1):
            for q in range(p + 1, n):
                apq = a[p][q]
                if abs(apq) > max_off:
                    max_off = abs(apq)
                if abs(apq) < 1e-12:
                    continue
                app = a[p][p]
                aqq = a[q][q]
                tau = (aqq - app) / (2.0 * apq)
                t = (1.0 / (abs(tau) + math.sqrt(1.0 + tau * tau))) * (1.0 if tau >= 0 else -1.0)
                c = 1.0 / math.sqrt(1.0 + t * t)
                s = t * c
                a[p][p] = app - t * apq
                a[q][q] = aqq + t * apq
                a[p][q] = 0.0
                a[q][p] = 0.0
                for r in range(n):
                    if r in (p, q):
                        continue
                    arp = a[r][p]
                    arq = a[r][q]
                    a[r][p] = a[p][r] = c * arp - s * arq
                    a[r][q] = a[q][r] = s * arp + c * arq
        if max_off < 1e-11:
            break
    return [a[i][i] for i in range(n)]


def compute_vendi_score(fingerprints: list[TaskFingerprint]) -> dict[str, object]:
    """Compute corpus Vendi Score exp(-sum(lambda_i * ln(lambda_i))) over Behavioral Task DNA kernel."""
    n = len(fingerprints)
    if n == 0:
        return {
            "vendi_score": 0.0,
            "corpus_size": 0,
            "effective_diversity_ratio": 0.0,
            "max_pairwise_similarity": 0.0,
        }
    if n == 1:
        return {
            "vendi_score": 1.0,
            "corpus_size": 1,
            "effective_diversity_ratio": 1.0,
            "max_pairwise_similarity": 0.0,
        }
    kernel: list[list[float]] = [[0.0] * n for _ in range(n)]
    max_off = 0.0
    for i in range(n):
        kernel[i][i] = 1.0
        for j in range(i + 1, n):
            sim = behavioral_dna_similarity(fingerprints[i], fingerprints[j])
            kernel[i][j] = sim
            kernel[j][i] = sim
            if sim > max_off:
                max_off = sim
    scaled = [[val / n for val in row] for row in kernel]
    eigs = [max(0.0, ev) for ev in _symmetric_eigenvalues(scaled)]
    total = sum(eigs)
    if total <= 0.0:
        return {
            "vendi_score": 1.0,
            "corpus_size": n,
            "effective_diversity_ratio": round(1.0 / n, 4),
            "max_pairwise_similarity": round(max_off, 4),
        }
    probs = [ev / total for ev in eigs if ev > 1e-12]
    entropy = -sum(p * math.log(p) for p in probs)
    vs = min(float(n), math.exp(entropy))
    return {
        "vendi_score": round(vs, 3),
        "corpus_size": n,
        "effective_diversity_ratio": round(vs / n, 4),
        "max_pairwise_similarity": round(max_off, 4),
    }


def check_g11_diversity(
    candidate_fp: TaskFingerprint,
    corpus: list[TaskFingerprint],
    policy: QualityPolicy,
) -> GateOutcome:
    """Detect exact, family-colliding, lexical/n-gram, and behavioral patch/mutant DNA duplicates."""
    matches: list[dict[str, object]] = []
    cand_syms = set(candidate_fp.symbols)
    cand_toks = set(candidate_fp.contract_tokens)
    cand_stems = set(
        candidate_fp.concept_tokens or [_stem_token(t) for t in candidate_fp.contract_tokens]
    )
    cand_ngrams = _char_ngrams(candidate_fp.contract_tokens)
    cand_family = candidate_fp.family_id.strip().lower()

    for existing in corpus:
        if existing.task_id == candidate_fp.task_id:
            continue
        same_family = bool(cand_family and existing.family_id.strip().lower() == cand_family)
        exact = policy.diversity.exact_signature_duplicate and (
            existing.canonical_signature == candidate_fp.canonical_signature
        )
        sym_sim = _jaccard(cand_syms, set(existing.symbols))
        tok_sim = _jaccard(cand_toks, set(existing.contract_tokens))
        ex_stems = set(
            existing.concept_tokens or [_stem_token(t) for t in existing.contract_tokens]
        )
        stem_sim = _jaccard(cand_stems, ex_stems)
        ngram_sim = _jaccard(cand_ngrams, _char_ngrams(existing.contract_tokens))
        diff_sim = _cosine_hist(candidate_fp.diff_shape, existing.diff_shape)
        touched_sim = _jaccard(set(candidate_fp.touched_lines), set(existing.touched_lines))
        killed_sim = _jaccard(
            set(candidate_fp.killed_mutant_sigs), set(existing.killed_mutant_sigs)
        )
        dna_sim = behavioral_dna_similarity(candidate_fp, existing)
        same_cat = existing.category == candidate_fp.category

        # Reject duplicate family_id, exact signature, high lexical/n-gram + symbol overlap,
        # or post-reference Behavioral Task DNA patch/mutant clones regardless of phrasing.
        is_near_dup = (
            same_family
            or exact
            or (
                same_cat
                and sym_sim >= policy.diversity.symbol_jaccard_review
                and max(tok_sim, stem_sim, ngram_sim)
                >= policy.diversity.contract_token_similarity_review
            )
            or (diff_sim >= 0.85 and touched_sim >= 0.60 and sym_sim >= 0.50)
            or (killed_sim >= 0.55 and sym_sim >= 0.50)
        )
        if is_near_dup:
            matches.append(
                {
                    "existing_task_id": existing.task_id,
                    "existing_family_id": existing.family_id,
                    "same_family_id": same_family,
                    "exact_signature": exact,
                    "symbol_jaccard": sym_sim,
                    "token_jaccard": tok_sim,
                    "stem_jaccard": stem_sim,
                    "ngram_jaccard": ngram_sim,
                    "diff_shape_cosine": diff_sim,
                    "touched_lines_jaccard": touched_sim,
                    "killed_mutant_jaccard": killed_sim,
                    "behavioral_dna_similarity": dna_sim,
                }
            )

    passed = not matches
    vendi = compute_vendi_score([*corpus, candidate_fp]) if passed else compute_vendi_score(corpus)
    return GateOutcome(
        gate_id="G11",
        name="diversity",
        status=GateStatus.PASS if passed else GateStatus.FAIL,
        summary=(
            f"Distinct Behavioral Task DNA (compared against {len(corpus)} corpus tasks; Vendi={vendi['vendi_score']}/{vendi['corpus_size']})"
            if passed
            else f"Duplicate or near-duplicate detected against {matches[0]['existing_family_id']}"
        ),
        details={
            "fingerprint": candidate_fp.model_dump(mode="json"),
            "matches": matches,
            "vendi_diversity": vendi,
        },
    )
