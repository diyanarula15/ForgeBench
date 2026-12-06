"""Evidence-backed opportunity discovery and deterministic ranking over a RepositoryGraph."""

from __future__ import annotations

import ast
import hashlib
import random
import re
import subprocess
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from forgebench.domain.models import DifficultyEstimate, TaskCategory
from forgebench.repository.graph import RepositoryGraph, SymbolNode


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
    snapshot_dir: Path | None = None,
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

    # Real repository-grounded discovery (git history mining + AST gap signals + seed exploration).
    is_live_discovery = not candidates
    if is_live_discovery:
        prod_paths = {m.path for m in prod_modules}
        candidates.extend(
            _discover_git_history_opportunities(snapshot_dir, prod_paths, syms_by_file)
        )
        candidates.extend(
            _discover_static_gap_opportunities(
                graph, prod_modules, syms_by_file, test_refs_by_file, snapshot_dir
            )
        )
        # Fallback symbol-targeted proposals if a tiny repository has few gap signals.
        if len(candidates) < count:
            candidates.extend(
                _discover_symbol_fallback_opportunities(
                    prod_modules, syms_by_file, test_refs_by_file, allowed_cats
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
        if is_live_discovery:
            # Seed-sensitive score perturbation so different seeds explore diverse real symbols and gaps.
            def _seed_rank(item: Opportunity) -> tuple[float, str]:
                rng = random.Random(f"{seed}:{item.opportunity_id}")
                jitter = rng.uniform(-0.14, 0.14)
                return (-(item.evidence_score + jitter), item.opportunity_id)

            by_cat[cat].sort(key=_seed_rank)
        else:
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

    if is_live_discovery:
        # If an opportunity targets an internal submodule (e.g. pkg/_parser.py), include sibling pkg/__init__.py
        # so new public exports can be exposed cleanly at the package boundary.
        enriched: list[Opportunity] = []
        for opp in selected:
            paths = list(opp.target_paths)
            for p in list(paths):
                parent_init = (Path(p).parent / "__init__.py").as_posix()
                if (
                    Path(p).name.startswith("_")
                    and parent_init in file_set
                    and parent_init not in paths
                ):
                    paths.append(parent_init)
            enriched.append(
                opp.model_copy(update={"target_paths": paths}) if paths != opp.target_paths else opp
            )
        return enriched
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


_TODO_RE = re.compile(r"#\s*(?:TODO|FIXME|XXX)\b[:\s]*(.*)", re.IGNORECASE)
_ASYMMETRIC_PAIRS: tuple[tuple[str, str], ...] = (
    ("encode", "decode"),
    ("dump", "load"),
    ("dumps", "loads"),
    ("serialize", "deserialize"),
    ("to_dict", "from_dict"),
    ("format", "parse"),
)


def _classify_commit_category(subject: str) -> TaskCategory:
    low = subject.lower()
    if any(k in low for k in ("fix", "bug", "crash", "regress", "edge", "incorrect", "wrong")):
        return TaskCategory.BUG_REPAIR
    if any(k in low for k in ("valid", "reject", "error", "raise", "guard", "check", "negative")):
        return TaskCategory.INPUT_VALIDATION
    if any(k in low for k in ("serial", "dump", "load", "dict", "json", "persist", "export")):
        return TaskCategory.PERSISTENCE
    if any(k in low for k in ("param", "option", "arg", "kwarg", "deprecat", "api", "support")):
        return TaskCategory.API_EVOLUTION
    return TaskCategory.FEATURE


def _discover_git_history_opportunities(
    snapshot_dir: Path | None,
    prod_paths: set[str],
    syms_by_file: dict[str, list[str]],
) -> list[Opportunity]:
    """Mine real self-contained historical commits touching 1-2 production files + tests."""
    if snapshot_dir is None or not (snapshot_dir / ".git").exists():
        return []
    try:
        proc = subprocess.run(
            [
                "git",
                "-C",
                str(snapshot_dir),
                "log",
                "-n",
                "40",
                "--no-merges",
                "--pretty=format:COMMIT%x1f%H%x1f%s",
                "--numstat",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0 or not proc.stdout.strip():
        return []

    commits: list[tuple[str, str, list[tuple[str, int]]]] = []
    cur_sha = ""
    cur_subj = ""
    cur_files: list[tuple[str, int]] = []
    for raw in proc.stdout.splitlines():
        if raw.startswith("COMMIT\x1f"):
            if cur_sha:
                commits.append((cur_sha, cur_subj, cur_files))
            parts = raw.split("\x1f", 2)
            cur_sha = parts[1].strip() if len(parts) > 1 else ""
            cur_subj = parts[2].strip() if len(parts) > 2 else ""
            cur_files = []
        elif "\t" in raw and cur_sha:
            cols = raw.split("\t")
            if len(cols) == 3 and cols[0].isdigit() and cols[1].isdigit():
                cur_files.append((cols[2].strip(), int(cols[0]) + int(cols[1])))
    if cur_sha:
        commits.append((cur_sha, cur_subj, cur_files))

    opps: list[Opportunity] = []
    seen_families: set[str] = set()
    for sha, subject, file_stats in commits:
        touched_prod = [f for f, _ in file_stats if f in prod_paths]
        touched_tests = [
            f
            for f, _ in file_stats
            if f.endswith(".py")
            and (
                "test" in Path(f).parts
                or Path(f).name.startswith("test_")
                or Path(f).name.endswith("_test.py")
            )
        ]
        total_churn = sum(ch for f, ch in file_stats if f in prod_paths)
        if (
            not (1 <= len(touched_prod) <= 2)
            or not touched_tests
            or total_churn == 0
            or total_churn > 150
        ):
            continue
        cat = _classify_commit_category(subject)
        slug_base = re.sub(r"[^a-z0-9]+", "-", subject.lower()).strip("-")[:32]
        fam = f"git-{slug_base}-{sha[:7]}"
        if fam in seen_families:
            continue
        seen_families.add(fam)
        syms: list[str] = []
        for pf in touched_prod:
            syms.extend(syms_by_file.get(pf, [pf])[:4])
        opps.append(
            Opportunity(
                opportunity_id=f"git-{sha[:10]}",
                family_hint=fam,
                category=cat,
                difficulty_estimate=DifficultyEstimate.MEDIUM
                if total_churn > 25
                else DifficultyEstimate.EASY,
                target_paths=sorted(touched_prod),
                target_symbols=syms[:6] or sorted(touched_prod),
                evidence_score=0.92,
                rationale=(
                    f"Git history signal (commit {sha[:8]}: '{subject[:90]}', "
                    f"{total_churn} prod lines + {len(touched_tests)} test file(s)). "
                    "Design a fresh, novel behavioral requirement grounded in these touched symbols (do not replay or copy the historical published commit fix verbatim)."
                ),
            )
        )
        if len(opps) >= 8:
            break
    return opps


def _discover_static_gap_opportunities(
    graph: RepositoryGraph,
    prod_modules: Sequence[SymbolNode],
    syms_by_file: dict[str, list[str]],
    test_refs_by_file: dict[str, int],
    snapshot_dir: Path | None,
) -> list[Opportunity]:
    """Identify real static code gaps: untested public APIs, TODO/NotImplementedError, missing guards, asymmetric pairs."""
    tested_symbol_ids = {edge.target for edge in graph.edges if edge.kind == "tests"}
    opps: list[Opportunity] = []
    seen_ids: set[str] = set()

    def _add(opp: Opportunity) -> None:
        if opp.opportunity_id not in seen_ids:
            seen_ids.add(opp.opportunity_id)
            opps.append(opp)

    prod_path_set = {m.path for m in prod_modules}
    for sym in graph.symbols:
        if (
            sym.kind not in {"function", "method"}
            or sym.is_test
            or not sym.is_public
            or sym.path not in prod_path_set
        ):
            continue
        slug = re.sub(
            r"[^a-z0-9]+", "-", f"{Path(sym.path).stem}-{sym.qualified_name}".lower()
        ).strip("-")
        if sym.symbol_id not in tested_symbol_ids and sym.executable_lines >= 6:
            size_penalty = 0.14 if sym.executable_lines > 55 else 0.0
            _add(
                Opportunity(
                    opportunity_id=f"gap-untested-{slug}",
                    family_hint=f"{slug}-validation",
                    category=TaskCategory.INPUT_VALIDATION,
                    difficulty_estimate=DifficultyEstimate.EASY,
                    target_paths=[sym.path],
                    target_symbols=[f"{sym.path}:{sym.qualified_name}"],
                    evidence_score=round(
                        max(
                            0.55,
                            min(0.89, 0.72 + 0.01 * min(15, sym.executable_lines)) - size_penalty,
                        ),
                        3,
                    ),
                    rationale=(
                        f"Public symbol {sym.qualified_name} in {sym.path} ({sym.executable_lines} lines) "
                        "has zero direct test-graph links; tighten explicit boundary validation or edge-case behavior."
                    ),
                )
            )

    if snapshot_dir is None:
        return opps

    for mod in prod_modules:
        rel_path = str(getattr(mod, "path", ""))
        full = snapshot_dir / rel_path
        if not full.is_file():
            continue
        src = full.read_text(encoding="utf-8", errors="replace")
        try:
            tree = ast.parse(src)
        except SyntaxError:
            continue
        stem = re.sub(r"[^a-z0-9]+", "-", Path(rel_path).stem.lower()).strip("-") or "mod"
        pub_funcs = [
            node
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and not node.name.startswith("_")
        ]
        pub_names = {fn.name for fn in pub_funcs}

        # 1. TODO / FIXME / NotImplementedError gaps.
        for lineno, line in enumerate(src.splitlines(), 1):
            m = _TODO_RE.search(line)
            if m:
                note = m.group(1).strip()[:80] or "unfinished code path"
                enclosing_syms: list[str] = []
                for node in tree.body:
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        n_end = getattr(node, "end_lineno", node.lineno) or node.lineno
                        if node.lineno <= lineno <= n_end:
                            enclosing_syms.append(f"{rel_path}:{node.name}")
                            break
                if not enclosing_syms:
                    enclosing_syms = syms_by_file.get(rel_path, [rel_path])[:2]
                enclosing_syms.append(f"{rel_path}:L{lineno}")
                _add(
                    Opportunity(
                        opportunity_id=f"gap-todo-{stem}-{lineno}",
                        family_hint=f"{stem}-todo-{lineno}",
                        category=TaskCategory.FEATURE,
                        difficulty_estimate=DifficultyEstimate.MEDIUM,
                        target_paths=[rel_path],
                        target_symbols=enclosing_syms,
                        evidence_score=0.84,
                        rationale=f"TODO/FIXME marker at {rel_path}:{lineno} ('{note}').",
                    )
                )
                break

        for fn in pub_funcs:
            body_nodes = list(ast.walk(fn))
            has_not_impl = any(
                isinstance(n, ast.Name) and n.id == "NotImplementedError" for n in body_nodes
            )
            has_raise_val = any(
                isinstance(n, ast.Name) and n.id in {"ValueError", "TypeError"} for n in body_nodes
            )
            branch_count = sum(
                1
                for n in body_nodes
                if isinstance(n, (ast.If, ast.For, ast.While, ast.ExceptHandler))
            )
            fn_slug = re.sub(r"[^a-z0-9]+", "-", f"{stem}-{fn.name}".lower()).strip("-")
            fn_ref = f"{rel_path}:{fn.name}"
            fn_exec_lines = max(
                1, (getattr(fn, "end_lineno", fn.lineno) or fn.lineno) - fn.lineno + 1
            )
            size_penalty = (0.14 if fn_exec_lines > 55 else 0.0) + (
                0.12 if branch_count >= 7 else 0.0
            )

            if has_not_impl:
                _add(
                    Opportunity(
                        opportunity_id=f"gap-notimpl-{fn_slug}",
                        family_hint=f"{fn_slug}-feature",
                        category=TaskCategory.FEATURE,
                        difficulty_estimate=DifficultyEstimate.MEDIUM,
                        target_paths=[rel_path],
                        target_symbols=[fn_ref],
                        evidence_score=round(0.94 - size_penalty, 3),
                        rationale=f"Function {fn.name} in {rel_path} raises NotImplementedError.",
                    )
                )
            elif (
                len(fn.args.args) >= 1
                and not has_raise_val
                and (branch_count >= 2 or fn_exec_lines >= 5)
            ):
                _add(
                    Opportunity(
                        opportunity_id=f"gap-guard-{fn_slug}",
                        family_hint=f"{fn_slug}-input-validation",
                        category=TaskCategory.INPUT_VALIDATION,
                        difficulty_estimate=DifficultyEstimate.EASY,
                        target_paths=[rel_path],
                        target_symbols=[fn_ref],
                        evidence_score=round(0.88 - size_penalty, 3),
                        rationale=(
                            f"Public function {fn.name} in {rel_path} accepts {len(fn.args.args)} parameter(s) "
                            "without explicit ValueError/TypeError boundary validation."
                        ),
                    )
                )
            if branch_count >= 5:
                _add(
                    Opportunity(
                        opportunity_id=f"gap-evolve-{fn_slug}",
                        family_hint=f"{fn_slug}-api-evolution",
                        category=TaskCategory.API_EVOLUTION,
                        difficulty_estimate=DifficultyEstimate.MEDIUM,
                        target_paths=[rel_path],
                        target_symbols=[fn_ref],
                        evidence_score=round(
                            max(0.55, min(0.88, 0.74 + 0.02 * min(6, branch_count)) - size_penalty),
                            3,
                        ),
                        rationale=(
                            f"Public function {fn.name} in {rel_path} has {branch_count} branches "
                            f"(test_links={test_refs_by_file.get(rel_path, 0)}); suitable for backward-compatible API evolution or edge-case hardening."
                        ),
                    )
                )

        # 2. Asymmetric encode/decode, format/parse, dump/load pairs.
        for left_name, right_name in _ASYMMETRIC_PAIRS:
            if left_name in pub_names and right_name not in pub_names:
                _add(
                    Opportunity(
                        opportunity_id=f"gap-asym-{stem}-{left_name}",
                        family_hint=f"{stem}-{right_name}-persistence",
                        category=TaskCategory.PERSISTENCE,
                        difficulty_estimate=DifficultyEstimate.MEDIUM,
                        target_paths=[rel_path],
                        target_symbols=[f"{rel_path}:{left_name}"],
                        evidence_score=0.87,
                        rationale=(
                            f"Module {rel_path} exposes '{left_name}' without a matching '{right_name}' inverse."
                        ),
                    )
                )
            elif right_name in pub_names and left_name not in pub_names:
                _add(
                    Opportunity(
                        opportunity_id=f"gap-asym-{stem}-{right_name}",
                        family_hint=f"{stem}-{left_name}-persistence",
                        category=TaskCategory.PERSISTENCE,
                        difficulty_estimate=DifficultyEstimate.MEDIUM,
                        target_paths=[rel_path],
                        target_symbols=[f"{rel_path}:{right_name}"],
                        evidence_score=0.87,
                        rationale=(
                            f"Module {rel_path} exposes '{right_name}' without a matching '{left_name}' inverse."
                        ),
                    )
                )
    return opps


def _discover_symbol_fallback_opportunities(
    prod_modules: Sequence[SymbolNode],
    syms_by_file: dict[str, list[str]],
    test_refs_by_file: dict[str, int],
    allowed_cats: Sequence[TaskCategory],
) -> list[Opportunity]:
    """Minimal symbol-targeted fallback when a tiny repo has no git history or static gap signals."""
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
    ranked_mods = sorted(
        prod_modules,
        key=lambda m: (
            -(
                len(syms_by_file.get(str(getattr(m, "path", "")), []))
                + test_refs_by_file.get(str(getattr(m, "path", "")), 0)
            ),
            str(getattr(m, "path", "")),
        ),
    )
    out: list[Opportunity] = []
    for mod_idx, mod in enumerate(ranked_mods):
        mpath = str(getattr(mod, "path", ""))
        mname = str(getattr(mod, "name", mpath))
        mod_syms = syms_by_file.get(mpath, [mpath])
        test_hits = test_refs_by_file.get(mpath, 0)
        base_score = min(0.75, 0.50 + 0.05 * min(4, len(mod_syms)) + 0.02 * min(3, test_hits))
        for cat_idx, cat in enumerate(allowed_cats):
            sym_slice = (
                mod_syms[cat_idx % len(mod_syms) : (cat_idx % len(mod_syms)) + 3]
                if mod_syms
                else [mpath]
            )
            slug = mname.replace(".", "-").replace("_", "-")
            score = round(max(0.45, base_score - 0.02 * cat_idx - 0.01 * mod_idx), 3)
            out.append(
                Opportunity(
                    opportunity_id=f"live-{slug}-{cat.value}-{cat_idx}",
                    family_hint=f"{slug}-{cat.value}",
                    category=cat,
                    difficulty_estimate=difficulties.get(cat, DifficultyEstimate.MEDIUM),
                    target_paths=[mpath],
                    target_symbols=sym_slice,
                    evidence_score=score,
                    rationale=(
                        f"{category_rationales.get(cat, 'Extend behavior')} in {mpath} "
                        f"(symbols={len(mod_syms)}, test_links={test_hits})."
                    ),
                )
            )
    return out
