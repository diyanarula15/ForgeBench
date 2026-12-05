"""Evidence-backed opportunity discovery and deterministic ranking over a RepositoryGraph."""

from __future__ import annotations

import hashlib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from forgebench.domain.models import DifficultyEstimate, TaskCategory
from forgebench.repository.graph import RepositoryGraph


class Opportunity(BaseModel):
    model_config = ConfigDict(extra="forbid")

    opportunity_id: str
    family_hint: str
    category: TaskCategory
    difficulty_estimate: DifficultyEstimate
    target_paths: list[str]
    target_symbols: list[str]
    evidence_score: float = Field(ge=0.0, le=1.0)
    rationale: str


CATEGORY_PRIORITY_ORDER: tuple[TaskCategory, ...] = (
    TaskCategory.FEATURE,
    TaskCategory.INPUT_VALIDATION,
    TaskCategory.BUG_REPAIR,
    TaskCategory.API_EVOLUTION,
    TaskCategory.PERSISTENCE,
)


def _deterministic_tiebreak(seed: int, key: str) -> str:
    return hashlib.sha256(f"{seed}:{key}".encode()).hexdigest()[:12]


def select_opportunities(
    graph: RepositoryGraph,
    *,
    count: int = 6,
    categories: list[TaskCategory] | None = None,
    seed: int = 42,
    existing_families: set[str] | None = None,
    use_recorded_catalog: bool = True,
) -> list[Opportunity]:
    """Rank bounded, evidence-linked task opportunities deterministically with category balance."""
    requested_cats = categories if categories else list(CATEGORY_PRIORITY_ORDER)
    # Exclude generic refactoring until explicit structural oracles are provided.
    allowed_cats = [cat for cat in requested_cats if cat != TaskCategory.REFACTORING]
    if not allowed_cats:
        allowed_cats = [TaskCategory.FEATURE]

    # Map each production file to its public symbols and incoming test references.
    syms_by_file: dict[str, list[str]] = {}
    for sym in graph.symbols:
        if sym.kind in {"function", "method", "class"} and not sym.is_test and sym.is_public:
            syms_by_file.setdefault(sym.path, []).append(f"{sym.path}:{sym.qualified_name}")

    auxiliary_dirs = {
        "scripts",
        "docs",
        "doc",
        "benchmark",
        "benchmarks",
        "fuzzer",
        "profiler",
        "examples",
    }
    prod_modules = sorted(
        (
            sym
            for sym in graph.symbols
            if sym.kind == "module"
            and not sym.is_test
            and sym.path != "setup.py"
            and not ({part.lower() for part in Path(sym.path).parts[:-1]} & auxiliary_dirs)
            and (not sym.path.endswith("__init__.py") or bool(syms_by_file.get(sym.path)))
        ),
        key=lambda sym: sym.path,
    )
    if not prod_modules:
        prod_modules = sorted(
            (sym for sym in graph.symbols if sym.kind == "module" and not sym.is_test),
            key=lambda sym: sym.path,
        )

    test_refs_by_file: dict[str, int] = {}
    for edge in graph.edges:
        if edge.kind == "tests":
            target_file = edge.target.split("::", 1)[0]
            test_refs_by_file[target_file] = test_refs_by_file.get(target_file, 0) + 1

    # Detect repository domain families from actual discovered files.
    candidates: list[Opportunity] = []
    file_set = set(graph.files)
    if use_recorded_catalog:
        if "src/shop/checkout.py" in file_set and "src/shop/pricing.py" in file_set:
            candidates.extend(_shop_opportunities(syms_by_file))
        elif "src/taskflow/board.py" in file_set and "src/taskflow/rules.py" in file_set:
            candidates.extend(_taskflow_opportunities(syms_by_file))
        elif "src/textkit/parser.py" in file_set and "src/textkit/formatter.py" in file_set:
            candidates.extend(_textkit_opportunities(syms_by_file))

    # General AST-driven opportunity discovery for any unseen Python repository (zero blueprint reliance).
    if not candidates:
        category_rationales: dict[TaskCategory, str] = {
            TaskCategory.FEATURE: "Add a cohesive domain feature extending public behavior",
            TaskCategory.INPUT_VALIDATION: "Enforce explicit boundary input validation and typed domain errors",
            TaskCategory.BUG_REPAIR: "Repair a concrete behavioral defect with deterministic regression coverage",
            TaskCategory.API_EVOLUTION: "Evolve public API backward-compatibly with optional parameters or query helper",
            TaskCategory.PERSISTENCE: "Add deterministic state serialization/deserialization or persistence round-trip",
        }
        difficulties: dict[TaskCategory, DifficultyEstimate] = {
            TaskCategory.INPUT_VALIDATION: DifficultyEstimate.EASY,
            TaskCategory.BUG_REPAIR: DifficultyEstimate.EASY,
            TaskCategory.API_EVOLUTION: DifficultyEstimate.MEDIUM,
            TaskCategory.FEATURE: DifficultyEstimate.MEDIUM,
            TaskCategory.PERSISTENCE: DifficultyEstimate.MEDIUM,
        }
        # Rank production modules by public API richness and existing test linkage.
        ranked_mods = sorted(
            prod_modules,
            key=lambda m: (
                -(len(syms_by_file.get(m.path, [])) + test_refs_by_file.get(m.path, 0)),
                m.path,
            ),
        )
        for mod_idx, mod in enumerate(ranked_mods):
            mod_syms = syms_by_file.get(mod.path, [mod.path])
            test_hits = test_refs_by_file.get(mod.path, 0)
            base_score = min(0.95, 0.55 + 0.08 * min(4, len(mod_syms)) + 0.04 * min(3, test_hits))
            for cat_idx, cat in enumerate(allowed_cats):
                # Rotate symbol focus across categories so each opportunity targets distinct behavior.
                sym_slice = (
                    mod_syms[cat_idx % len(mod_syms) : (cat_idx % len(mod_syms)) + 3]
                    if mod_syms
                    else [mod.path]
                )
                slug = mod.name.replace(".", "-").replace("_", "-")
                score = round(max(0.5, base_score - 0.02 * cat_idx - 0.01 * mod_idx), 3)
                candidates.append(
                    Opportunity(
                        opportunity_id=f"live-{slug}-{cat.value}-{cat_idx}",
                        family_hint=f"{slug}-{cat.value}",
                        category=cat,
                        difficulty_estimate=difficulties.get(cat, DifficultyEstimate.MEDIUM),
                        target_paths=[mod.path],
                        target_symbols=sym_slice,
                        evidence_score=score,
                        rationale=(
                            f"{category_rationales.get(cat, 'Extend behavior')} in {mod.path} "
                            f"(symbols={len(mod_syms)}, test_links={test_hits})."
                        ),
                    )
                )

    filtered = [
        opp
        for opp in candidates
        if opp.category in set(allowed_cats)
        and (existing_families is None or opp.family_hint not in existing_families)
    ]
    if not filtered:
        filtered = [opp for opp in candidates if opp.category in set(allowed_cats)]

    # Balance across requested categories while preserving deterministic ordering and tie-breakers.
    by_cat: dict[TaskCategory, list[Opportunity]] = {cat: [] for cat in allowed_cats}
    for opp in filtered:
        by_cat[opp.category].append(opp)
    for cat in allowed_cats:
        by_cat[cat].sort(
            key=lambda item: (
                -item.evidence_score,
                _deterministic_tiebreak(seed, item.opportunity_id),
                item.opportunity_id,
            )
        )

    selected: list[Opportunity] = []
    used_ids: set[str] = set()
    round_idx = 0
    while len(selected) < count:
        added_any = False
        for cat in allowed_cats:
            bucket = by_cat[cat]
            if round_idx < len(bucket):
                cand = bucket[round_idx]
                if cand.opportunity_id not in used_ids:
                    selected.append(cand)
                    used_ids.add(cand.opportunity_id)
                    added_any = True
                    if len(selected) >= count:
                        break
        if not added_any:
            break
        round_idx += 1

    return selected


def _shop_opportunities(syms_by_file: dict[str, list[str]]) -> list[Opportunity]:
    return [
        Opportunity(
            opportunity_id="shop-checkout-promotions",
            family_hint="checkout-promotions",
            category=TaskCategory.FEATURE,
            difficulty_estimate=DifficultyEstimate.MEDIUM,
            target_paths=["src/shop/pricing.py", "src/shop/checkout.py"],
            target_symbols=syms_by_file.get("src/shop/pricing.py", [])[:2]
            + syms_by_file.get("src/shop/checkout.py", [])[:2],
            evidence_score=0.98,
            rationale="PromotionCode and store registration exist, but pricing/checkout do not apply promotion codes.",
        ),
        Opportunity(
            opportunity_id="shop-bulk-tier-discount",
            family_hint="bulk-tier-discount",
            category=TaskCategory.FEATURE,
            difficulty_estimate=DifficultyEstimate.EASY,
            target_paths=["src/shop/pricing.py"],
            target_symbols=syms_by_file.get("src/shop/pricing.py", [])[:3],
            evidence_score=0.92,
            rationale="pricing.py supports item subtotals without volume tier discounts.",
        ),
        Opportunity(
            opportunity_id="shop-sku-quantity-validation",
            family_hint="sku-quantity-validation",
            category=TaskCategory.INPUT_VALIDATION,
            difficulty_estimate=DifficultyEstimate.EASY,
            target_paths=["src/shop/checkout.py", "src/shop/pricing.py"],
            target_symbols=syms_by_file.get("src/shop/checkout.py", [])[:2],
            evidence_score=0.91,
            rationale="checkout() does not deduplicate or enforce max cart line quantity limits.",
        ),
        Opportunity(
            opportunity_id="shop-tax-rounding-bug",
            family_hint="tax-rounding-bug",
            category=TaskCategory.BUG_REPAIR,
            difficulty_estimate=DifficultyEstimate.MEDIUM,
            target_paths=["src/shop/pricing.py"],
            target_symbols=syms_by_file.get("src/shop/pricing.py", [])[:3],
            evidence_score=0.90,
            rationale="Synthetic defect in half-up basis point tax rounding calculation.",
        ),
        Opportunity(
            opportunity_id="shop-cancel-restock-persistence",
            family_hint="cancel-restock-persistence",
            category=TaskCategory.PERSISTENCE,
            difficulty_estimate=DifficultyEstimate.MEDIUM,
            target_paths=["src/shop/checkout.py", "src/shop/store.py"],
            target_symbols=syms_by_file.get("src/shop/store.py", [])[:3],
            evidence_score=0.89,
            rationale="cancel_order updates status without restoring reserved product inventory.",
        ),
        Opportunity(
            opportunity_id="shop-order-summary-api",
            family_hint="order-summary-api",
            category=TaskCategory.API_EVOLUTION,
            difficulty_estimate=DifficultyEstimate.MEDIUM,
            target_paths=["src/shop/store.py", "src/shop/checkout.py"],
            target_symbols=syms_by_file.get("src/shop/store.py", [])[:2],
            evidence_score=0.88,
            rationale="OrderStore lacks customer revenue summary filtering by order status.",
        ),
        Opportunity(
            opportunity_id="shop-min-subtotal-promo-validation",
            family_hint="min-subtotal-promo-validation",
            category=TaskCategory.INPUT_VALIDATION,
            difficulty_estimate=DifficultyEstimate.MEDIUM,
            target_paths=["src/shop/pricing.py", "src/shop/checkout.py"],
            target_symbols=syms_by_file.get("src/shop/pricing.py", [])[:2],
            evidence_score=0.85,
            rationale="Minimum subtotal threshold enforcement for percentage coupons.",
        ),
        Opportunity(
            opportunity_id="shop-duplicate-promo-near-dup",
            family_hint="checkout-promotions-dup-check",
            category=TaskCategory.FEATURE,
            difficulty_estimate=DifficultyEstimate.MEDIUM,
            target_paths=["src/shop/pricing.py", "src/shop/checkout.py"],
            target_symbols=syms_by_file.get("src/shop/pricing.py", [])[:2],
            evidence_score=0.72,
            rationale="Near-duplicate promotion code proposal to exercise G11 diversity gate.",
        ),
        Opportunity(
            opportunity_id="shop-underspecified-shipping",
            family_hint="underspecified-shipping",
            category=TaskCategory.API_EVOLUTION,
            difficulty_estimate=DifficultyEstimate.HARD,
            target_paths=["src/shop/checkout.py"],
            target_symbols=syms_by_file.get("src/shop/checkout.py", [])[:1],
            evidence_score=0.65,
            rationale="Proposal referencing missing symbol to verify T03 contract validation gate.",
        ),
        Opportunity(
            opportunity_id="shop-holdout-mismatch-coupon",
            family_hint="holdout-mismatch-coupon",
            category=TaskCategory.PERSISTENCE,
            difficulty_estimate=DifficultyEstimate.HARD,
            target_paths=["src/shop/store.py"],
            target_symbols=syms_by_file.get("src/shop/store.py", [])[:2],
            evidence_score=0.62,
            rationale="Proposal whose visible tests diverge from frozen holdout to verify quarantine gate.",
        ),
    ]


def _taskflow_opportunities(syms_by_file: dict[str, list[str]]) -> list[Opportunity]:
    return [
        Opportunity(
            opportunity_id="taskflow-dependency-blocker-guard",
            family_hint="dependency-blocker-guard",
            category=TaskCategory.FEATURE,
            difficulty_estimate=DifficultyEstimate.MEDIUM,
            target_paths=["src/taskflow/board.py", "src/taskflow/rules.py"],
            target_symbols=syms_by_file.get("src/taskflow/board.py", [])[:3],
            evidence_score=0.97,
            rationale="Tasks declare blocked_by IDs but transition() allows moving to DONE while blockers remain unfinished.",
        ),
        Opportunity(
            opportunity_id="taskflow-tag-normalization-validation",
            family_hint="tag-normalization-validation",
            category=TaskCategory.INPUT_VALIDATION,
            difficulty_estimate=DifficultyEstimate.EASY,
            target_paths=["src/taskflow/board.py"],
            target_symbols=syms_by_file.get("src/taskflow/board.py", [])[:2],
            evidence_score=0.93,
            rationale="create_task accepts blank or duplicate unnormalized tags.",
        ),
        Opportunity(
            opportunity_id="taskflow-transition-bug-repair",
            family_hint="transition-bug-repair",
            category=TaskCategory.BUG_REPAIR,
            difficulty_estimate=DifficultyEstimate.EASY,
            target_paths=["src/taskflow/rules.py"],
            target_symbols=syms_by_file.get("src/taskflow/rules.py", [])[:2],
            evidence_score=0.91,
            rationale="Synthetic defect in workflow transition allowlist lookup.",
        ),
        Opportunity(
            opportunity_id="taskflow-board-snapshot-persistence",
            family_hint="board-snapshot-persistence",
            category=TaskCategory.PERSISTENCE,
            difficulty_estimate=DifficultyEstimate.MEDIUM,
            target_paths=["src/taskflow/board.py"],
            target_symbols=syms_by_file.get("src/taskflow/board.py", [])[:3],
            evidence_score=0.90,
            rationale="BoardService lacks JSON export/import persistence preserving tasks and audit entries.",
        ),
        Opportunity(
            opportunity_id="taskflow-priority-sort-api",
            family_hint="priority-sort-api",
            category=TaskCategory.API_EVOLUTION,
            difficulty_estimate=DifficultyEstimate.EASY,
            target_paths=["src/taskflow/rules.py", "src/taskflow/board.py"],
            target_symbols=syms_by_file.get("src/taskflow/rules.py", [])[:2],
            evidence_score=0.89,
            rationale="list_tasks supports filtering but not deterministic sorting by priority and task_id.",
        ),
        Opportunity(
            opportunity_id="taskflow-wip-limit-feature",
            family_hint="wip-limit-feature",
            category=TaskCategory.FEATURE,
            difficulty_estimate=DifficultyEstimate.MEDIUM,
            target_paths=["src/taskflow/board.py"],
            target_symbols=syms_by_file.get("src/taskflow/board.py", [])[:2],
            evidence_score=0.87,
            rationale="BoardService lacks optional per-owner in-progress WIP cap enforcement.",
        ),
        Opportunity(
            opportunity_id="taskflow-actor-validation",
            family_hint="actor-validation",
            category=TaskCategory.INPUT_VALIDATION,
            difficulty_estimate=DifficultyEstimate.EASY,
            target_paths=["src/taskflow/board.py"],
            target_symbols=syms_by_file.get("src/taskflow/board.py", [])[:2],
            evidence_score=0.86,
            rationale="transition() accepts empty/whitespace actor strings.",
        ),
        Opportunity(
            opportunity_id="taskflow-cycle-check-validation",
            family_hint="cycle-check-validation",
            category=TaskCategory.API_EVOLUTION,
            difficulty_estimate=DifficultyEstimate.MEDIUM,
            target_paths=["src/taskflow/board.py"],
            target_symbols=syms_by_file.get("src/taskflow/board.py", [])[:2],
            evidence_score=0.84,
            rationale="Add dependency addition API rejecting direct or transitive cycles.",
        ),
        Opportunity(
            opportunity_id="taskflow-missing-symbol-invalid",
            family_hint="taskflow-missing-symbol",
            category=TaskCategory.FEATURE,
            difficulty_estimate=DifficultyEstimate.HARD,
            target_paths=["src/taskflow/board.py"],
            target_symbols=syms_by_file.get("src/taskflow/board.py", [])[:1],
            evidence_score=0.64,
            rationale="Invalid contract referencing nonexistent webhook symbol (expected rejection).",
        ),
        Opportunity(
            opportunity_id="taskflow-duplicate-blocker-check",
            family_hint="dependency-blocker-dup",
            category=TaskCategory.FEATURE,
            difficulty_estimate=DifficultyEstimate.MEDIUM,
            target_paths=["src/taskflow/board.py", "src/taskflow/rules.py"],
            target_symbols=syms_by_file.get("src/taskflow/board.py", [])[:2],
            evidence_score=0.60,
            rationale="Near-duplicate blocker guard proposal for diversity filtering.",
        ),
    ]


def _textkit_opportunities(syms_by_file: dict[str, list[str]]) -> list[Opportunity]:
    return [
        Opportunity(
            opportunity_id="textkit-template-defaults",
            family_hint="template-defaults",
            category=TaskCategory.FEATURE,
            difficulty_estimate=DifficultyEstimate.MEDIUM,
            target_paths=["src/textkit/formatter.py"],
            target_symbols=syms_by_file.get("src/textkit/formatter.py", [])[:2],
            evidence_score=0.96,
            rationale="render_template raises KeyError on missing keys and does not support {{ key | default }} syntax.",
        ),
        Opportunity(
            opportunity_id="textkit-level-allowlist-validation",
            family_hint="level-allowlist-validation",
            category=TaskCategory.INPUT_VALIDATION,
            difficulty_estimate=DifficultyEstimate.EASY,
            target_paths=["src/textkit/parser.py"],
            target_symbols=syms_by_file.get("src/textkit/parser.py", [])[:2],
            evidence_score=0.93,
            rationale="parse_kv_line accepts arbitrary log level names without strict validation.",
        ),
        Opportunity(
            opportunity_id="textkit-top-terms-bug-repair",
            family_hint="top-terms-bug-repair",
            category=TaskCategory.BUG_REPAIR,
            difficulty_estimate=DifficultyEstimate.EASY,
            target_paths=["src/textkit/stats.py"],
            target_symbols=syms_by_file.get("src/textkit/stats.py", [])[:2],
            evidence_score=0.91,
            rationale="Synthetic defect in deterministic alphabetical tie-breaking of top_terms.",
        ),
        Opportunity(
            opportunity_id="textkit-jsonl-export-persistence",
            family_hint="jsonl-export-persistence",
            category=TaskCategory.PERSISTENCE,
            difficulty_estimate=DifficultyEstimate.MEDIUM,
            target_paths=["src/textkit/parser.py"],
            target_symbols=syms_by_file.get("src/textkit/parser.py", [])[:2],
            evidence_score=0.89,
            rationale="Add JSONL serialization/deserialization helpers for LogRecord collections.",
        ),
        Opportunity(
            opportunity_id="textkit-filter-records-api",
            family_hint="filter-records-api",
            category=TaskCategory.API_EVOLUTION,
            difficulty_estimate=DifficultyEstimate.EASY,
            target_paths=["src/textkit/stats.py"],
            target_symbols=syms_by_file.get("src/textkit/stats.py", [])[:2],
            evidence_score=0.88,
            rationale="Add min_level filtering option to count_by_level and summary helper.",
        ),
        Opportunity(
            opportunity_id="textkit-duplicate-key-validation",
            family_hint="duplicate-key-validation",
            category=TaskCategory.INPUT_VALIDATION,
            difficulty_estimate=DifficultyEstimate.EASY,
            target_paths=["src/textkit/parser.py"],
            target_symbols=syms_by_file.get("src/textkit/parser.py", [])[:2],
            evidence_score=0.86,
            rationale="Reject duplicate keys in a single key=value log line instead of silently overwriting.",
        ),
        Opportunity(
            opportunity_id="textkit-unicode-summary-badges",
            family_hint="unicode-summary-badges",
            category=TaskCategory.FEATURE,
            difficulty_estimate=DifficultyEstimate.EASY,
            target_paths=["src/textkit/formatter.py"],
            target_symbols=syms_by_file.get("src/textkit/formatter.py", [])[:2],
            evidence_score=0.85,
            rationale="Extend format_summary_line with optional metadata tags preserving U+2014 runtime separator.",
        ),
        Opportunity(
            opportunity_id="textkit-stopwords-api",
            family_hint="stopwords-api",
            category=TaskCategory.API_EVOLUTION,
            difficulty_estimate=DifficultyEstimate.EASY,
            target_paths=["src/textkit/stats.py"],
            target_symbols=syms_by_file.get("src/textkit/stats.py", [])[:2],
            evidence_score=0.84,
            rationale="Support optional stopwords exclusion set in top_terms.",
        ),
        Opportunity(
            opportunity_id="textkit-missing-symbol-invalid",
            family_hint="textkit-missing-symbol",
            category=TaskCategory.FEATURE,
            difficulty_estimate=DifficultyEstimate.HARD,
            target_paths=["src/textkit/parser.py"],
            target_symbols=syms_by_file.get("src/textkit/parser.py", [])[:1],
            evidence_score=0.63,
            rationale="Invalid contract referencing missing yaml_loader symbol (expected rejection).",
        ),
        Opportunity(
            opportunity_id="textkit-duplicate-template-check",
            family_hint="template-defaults-dup",
            category=TaskCategory.FEATURE,
            difficulty_estimate=DifficultyEstimate.MEDIUM,
            target_paths=["src/textkit/formatter.py"],
            target_symbols=syms_by_file.get("src/textkit/formatter.py", [])[:2],
            evidence_score=0.60,
            rationale="Near-duplicate template default proposal for diversity filtering.",
        ),
    ]
