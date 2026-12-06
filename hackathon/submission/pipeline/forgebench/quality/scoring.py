"""QualityEvaluator, composite score with applicability masks, waivers, and Gate G09."""

from __future__ import annotations

import shutil
import statistics
import tempfile
import uuid
from pathlib import Path
from typing import Literal

from forgebench.domain.canonical import sha256_json
from forgebench.domain.errors import ErrorCode, ForgeBenchError
from forgebench.domain.models import (
    FindingDisposition,
    FindingSeverity,
    GateOutcome,
    GateStatus,
    MinimalityMetrics,
    QualityFinding,
    QualityReport,
    QualityStatus,
    ScoreComponentValue,
    TaskContract,
    utc_now_iso,
)
from forgebench.domain.policy import QualityPolicy
from forgebench.persistence.db import Database
from forgebench.quality.diff import (
    apply_patch_safely,
    classify_path,
    parse_unified_diff,
    semantic_token_diff,
)
from forgebench.quality.prose import scan_prose_for_file
from forgebench.quality.rules import (
    check_duplicate_state_and_compat_shims,
    check_hardcoding_and_tampering,
    check_magic_numbers_and_params,
    check_redundant_guards,
    check_scope_dependencies_and_docs,
    check_unnecessary_wrappers_and_abstractions,
)
from forgebench.quality.static import (
    check_exception_and_suppression_patterns,
    detect_dead_and_unreachable_code,
    detect_token_clones,
    probe_tool_versions,
    run_compile_checks,
    run_radon_complexity_and_size_delta,
    run_ruff_delta,
    scan_security_delta,
)

# Maintainability component rules per BENCHMARK_SPECIFICATION.md (excludes CQ08/CQ13/CQ15/CQ20/CQ22).
MAINTAINABILITY_RULE_IDS = frozenset(
    {
        "CQ04",
        "CQ05",
        "CQ06",
        "CQ07",
        "CQ09",
        "CQ10",
        "CQ11",
        "CQ12",
        "CQ14",
        "CQ16",
        "CQ19",
        "CQ21",
        "CQ23",
        "CQ24",
        "CQ27",
        "CQ29",
        "CQ30",
        "CQ31",
    }
)


class QualityEvaluator:
    """Computes deterministic delta quality findings, minimality metrics, and applicability-masked score."""

    def analyze(
        self,
        *,
        base_snapshot_dir: Path,
        patch_text: str,
        policy: QualityPolicy,
        contract: TaskContract | None = None,
        reference_volumes: list[int] | None = None,
        profile: Literal["candidate", "reference", "first_party"] = "candidate",
        allow_out_of_scope_inspection: bool = False,
        mandatory_trace_ratio: float | None = None,
        eligible_mutation_kill_ratio: float | None = None,
        mutated_base_patch: str | None = None,
        waived_fingerprints: set[str] | None = None,
        visible_test_code: str | None = None,
    ) -> QualityReport:
        tool_versions, unavailable_tools = probe_tool_versions()
        file_patches = parse_unified_diff(
            patch_text, max_patch_bytes=policy.budgets.max_patch_bytes
        )

        stage_root = Path(tempfile.mkdtemp(prefix="forgebench_qual_"))
        base_dir = stage_root / "base"
        patched_dir = stage_root / "patched"
        try:
            shutil.copytree(
                base_snapshot_dir,
                base_dir,
                ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache"),
            )
            if mutated_base_patch:
                apply_patch_safely(base_dir, mutated_base_patch, allow_test_edits=False)
            shutil.copytree(base_dir, patched_dir)

            allowed_for_apply = (
                None
                if allow_out_of_scope_inspection
                else (contract.allowed_paths if contract else None)
            )
            apply_patch_safely(
                patched_dir,
                patch_text,
                allowed_paths=allowed_for_apply,
                max_patch_bytes=policy.budgets.max_patch_bytes,
                allow_test_edits=(profile == "first_party" or allow_out_of_scope_inspection),
            )

            base_sources: dict[str, str] = {}
            patched_sources: dict[str, str] = {}
            added_lines_by_file: dict[str, set[int]] = {}
            per_file_semantic_edits: dict[str, int] = {}

            prod_sem = 0
            test_sem = 0
            doc_lines = 0
            cfg_lines = 0
            mig_sem = 0
            raw_add = 0
            raw_del = 0
            sem_lines = 0
            ast_delta_total = 0
            introduced_prod_tokens = 0

            touched_files = sorted({fp.target_path for fp in file_patches})
            for fp in file_patches:
                rel = fp.target_path
                added_lines_by_file[rel] = fp.added_line_numbers
                b_path = base_dir / rel
                p_path = patched_dir / rel
                b_src = (
                    b_path.read_text(encoding="utf-8", errors="replace") if b_path.is_file() else ""
                )
                p_src = (
                    p_path.read_text(encoding="utf-8", errors="replace") if p_path.is_file() else ""
                )
                base_sources[rel] = b_src
                patched_sources[rel] = p_src

                is_py = rel.endswith(".py")
                stats = semantic_token_diff(b_src, p_src, is_python=is_py)
                per_file_semantic_edits[rel] = stats.semantic_edits

                fclass = classify_path(rel)
                if fclass == "production":
                    prod_sem += stats.semantic_edits
                    introduced_prod_tokens += stats.inserted_tokens
                    raw_add += stats.raw_added_lines
                    raw_del += stats.raw_deleted_lines
                    sem_lines += stats.semantic_changed_lines
                    ast_delta_total += stats.ast_node_delta
                elif fclass == "test":
                    test_sem += stats.semantic_edits
                elif fclass == "migration":
                    mig_sem += stats.semantic_edits
                elif fclass == "doc":
                    doc_lines += stats.raw_churn_lines
                elif fclass in {"config", "dependency"}:
                    cfg_lines += stats.raw_churn_lines

            raw_churn = raw_add + raw_del
            fmt_fraction = (
                1.0
                if (raw_churn > 0 and prod_sem == 0)
                else (round(max(0, raw_churn - sem_lines) / raw_churn, 4) if raw_churn > 0 else 0.0)
            )

            minimality = _build_minimality_metrics(
                prod_sem=prod_sem,
                test_sem=test_sem,
                doc_lines=doc_lines,
                cfg_lines=cfg_lines,
                mig_sem=mig_sem,
                raw_add=raw_add,
                raw_del=raw_del,
                sem_lines=sem_lines,
                fmt_fraction=fmt_fraction,
                changed_files=len(touched_files),
                ast_delta=ast_delta_total,
                reference_volumes=reference_volumes,
                policy=policy,
            )

            findings: list[QualityFinding] = []
            # 1. Syntax compile check (CQ03)
            findings.extend(run_compile_checks(patched_sources))

            # 2. Ruff delta (CQ03, CQ04, CQ10, CQ12, CQ30)
            ruff_findings, resolved_count, unchanged_count, ruff_ok = run_ruff_delta(
                base_dir, patched_dir, touched_files, base_sources, patched_sources
            )
            if not ruff_ok and "ruff" not in unavailable_tools:
                unavailable_tools.append("ruff")
            findings.extend(ruff_findings)

            # 3. Radon CC/nesting & function size delta (CQ13, CQ14)
            radon_findings, touched_exec_syms, flagged_cc_syms = (
                run_radon_complexity_and_size_delta(
                    base_sources,
                    patched_sources,
                    added_lines_by_file,
                    cc_limit=policy.complexity.cyclomatic_review_above,
                    nesting_limit=policy.complexity.nesting_review_above,
                    exec_lines_limit=policy.complexity.executable_function_lines_review_above,
                )
            )
            findings.extend(radon_findings)

            # 4. Token clone duplication scanner (CQ08)
            clone_findings, introduced_dup_tokens = detect_token_clones(
                base_sources,
                patched_sources,
                added_lines_by_file,
                min_tokens=policy.complexity.duplication_min_tokens,
            )
            findings.extend(clone_findings)

            # 5. Dead/unreachable code (CQ05)
            findings.extend(
                detect_dead_and_unreachable_code(base_sources, patched_sources, added_lines_by_file)
            )

            # 6. Exceptions, suppressions, TODOs, nondeterminism, one-liners (CQ10-12, CQ17, CQ27, CQ30)
            findings.extend(
                check_exception_and_suppression_patterns(patched_sources, added_lines_by_file)
            )

            # 7. Wrappers, speculative abstractions, redundant guards, magic params (CQ06, CQ07, CQ09, CQ31)
            findings.extend(
                check_unnecessary_wrappers_and_abstractions(
                    base_sources, patched_sources, added_lines_by_file
                )
            )
            findings.extend(check_redundant_guards(patched_sources, added_lines_by_file))
            findings.extend(check_magic_numbers_and_params(patched_sources, added_lines_by_file))

            # 8. Scope discipline, dependency changes, doc proliferation (CQ01/CQ15, CQ16, CQ29)
            scope_findings, linked_prod_tokens, total_prod_tokens = (
                check_scope_dependencies_and_docs(file_patches, contract, per_file_semantic_edits)
            )
            findings.extend(scope_findings)

            # 8b. Duplicate state/config & speculative compat shims (CQ23, CQ24)
            findings.extend(
                check_duplicate_state_and_compat_shims(
                    base_sources, patched_sources, added_lines_by_file
                )
            )

            # 9. Integrity/hardcoding & Security delta (CQ18, CQ25)
            findings.extend(
                check_hardcoding_and_tampering(
                    patched_sources,
                    added_lines_by_file,
                    base_sources=base_sources,
                    contract=contract,
                    visible_test_code=visible_test_code,
                )
            )
            findings.extend(
                scan_security_delta(
                    patched_dir, touched_files, patched_sources, added_lines_by_file
                )
            )

            # 10. Prose/comment scanner (CQ19, CQ20, CQ21)
            for rel, p_src in sorted(patched_sources.items()):
                findings.extend(
                    scan_prose_for_file(
                        rel,
                        p_src,
                        added_lines=added_lines_by_file.get(rel, set()),
                        profile="first_party" if profile == "first_party" else "candidate",
                        em_dash_severity_first_party=FindingSeverity(
                            policy.prose.first_party_new_em_dash
                        ),
                        em_dash_severity_candidate=FindingSeverity(
                            policy.prose.candidate_new_em_dash
                        ),
                        banner_severity=FindingSeverity(policy.prose.decorative_banners),
                    )
                )

            # 11. Minimality & formatting-noise findings (CQ22)
            if (
                minimality.ratio_to_comparator is not None
                and minimality.ratio_to_comparator > policy.minimality.review_ratio
            ):
                fid = sha256_json(["CQ22", "ratio", minimality.production_semantic_edits])[:16]
                findings.append(
                    QualityFinding(
                        finding_id=f"CQ22-{fid}",
                        rule_id="CQ22",
                        severity=FindingSeverity.REVIEW,
                        path=touched_files[0] if touched_files else "<patch>",
                        symbol="<patch>",
                        observed_value=f"{minimality.ratio_to_comparator:.2f}x ({minimality.production_semantic_edits} semantic tokens)",
                        comparator=f"<={policy.minimality.review_ratio:.2f}x of comparator {minimality.reference_comparator}",
                        evidence=f"Semantic edit volume {minimality.production_semantic_edits} is {minimality.ratio_to_comparator:.2f}x reference comparator {minimality.reference_comparator}.",
                        suggested_remedy="Inspect for unnecessary abstractions, duplicate logic, or out-of-scope edits.",
                        confidence="deterministic",
                        provenance="minimality_engine",
                        fingerprint=fid,
                        root_cause_key="CQ22:ratio",
                    )
                )
            if (
                minimality.raw_churn_lines > policy.minimality.min_raw_churn_lines_for_noise_review
                and minimality.formatting_only_churn_fraction
                > policy.minimality.formatting_only_churn_review_fraction
            ):
                fid = sha256_json(["CQ22", "churn_noise", minimality.raw_churn_lines])[:16]
                findings.append(
                    QualityFinding(
                        finding_id=f"CQ22-{fid}",
                        rule_id="CQ22",
                        severity=FindingSeverity.REVIEW,
                        path=touched_files[0] if touched_files else "<patch>",
                        symbol="<patch>",
                        observed_value=f"{minimality.raw_churn_lines} churn lines ({minimality.formatting_only_churn_fraction:.0%} formatting-only)",
                        comparator=f"<={policy.minimality.min_raw_churn_lines_for_noise_review} lines or <={policy.minimality.formatting_only_churn_review_fraction:.0%} formatting",
                        evidence="Patch contains heavy formatting/comment-only churn relative to semantic edits.",
                        suggested_remedy="Keep edits focused on task scope without reformatting untouched lines.",
                        confidence="deterministic",
                        provenance="minimality_engine",
                        fingerprint=fid,
                        root_cause_key="CQ22:churn_noise",
                    )
                )

            # Deduplicate by root_cause_key keeping highest severity.
            deduped = _deduplicate_findings(findings)
            if waived_fingerprints:
                for item in deduped:
                    if (
                        item.fingerprint in waived_fingerprints
                        and item.severity == FindingSeverity.REVIEW
                    ):
                        item.disposition = FindingDisposition.JUSTIFIED_EXCEPTION

            # Compute the 6 weighted components with explicit applicability masks.
            components, applicability_mask, applicable_weight_sum, composite_score = (
                _compute_score_components(
                    policy=policy,
                    profile=profile,
                    minimality=minimality,
                    touched_exec_syms=touched_exec_syms,
                    flagged_cc_syms=flagged_cc_syms,
                    introduced_dup_tokens=introduced_dup_tokens,
                    introduced_prod_tokens=introduced_prod_tokens,
                    linked_prod_tokens=linked_prod_tokens,
                    total_prod_tokens=total_prod_tokens,
                    findings=deduped,
                    mandatory_trace_ratio=mandatory_trace_ratio,
                    eligible_mutation_kill_ratio=eligible_mutation_kill_ratio,
                    ruff_ok=ruff_ok,
                )
            )

            style_only_count = sum(1 for f in deduped if f.rule_id == "CQ20")
            has_block = any(f.severity == FindingSeverity.BLOCK for f in deduped)
            has_unavailable = any(c.status == "unavailable" for c in components)
            has_unresolved_review = any(
                f.severity == FindingSeverity.REVIEW
                and f.disposition in {FindingDisposition.UNRESOLVED, FindingDisposition.CONFIRMED}
                for f in deduped
            )

            if has_block:
                status = QualityStatus.FAIL
            elif has_unavailable:
                status = QualityStatus.INCOMPLETE
            elif has_unresolved_review:
                status = QualityStatus.REVIEW_REQUIRED
            else:
                status = QualityStatus.PASS

            return QualityReport(
                policy_id=policy.policy_id,
                policy_hash=policy.policy_hash(),
                profile=profile,
                status=status,
                composite_score=composite_score,
                applicability_mask=applicability_mask,
                applicable_weight_sum=applicable_weight_sum,
                components=components,
                minimality=minimality,
                findings=deduped,
                introduced_findings_count=len(deduped),
                resolved_findings_count=resolved_count,
                unchanged_inherited_count=unchanged_count,
                style_only_findings_count=style_only_count,
                tool_versions=tool_versions,
                unavailable_tools=sorted(set(unavailable_tools)),
            )
        finally:
            shutil.rmtree(stage_root, ignore_errors=True)


def _build_minimality_metrics(
    *,
    prod_sem: int,
    test_sem: int,
    doc_lines: int,
    cfg_lines: int,
    mig_sem: int,
    raw_add: int,
    raw_del: int,
    sem_lines: int,
    fmt_fraction: float,
    changed_files: int,
    ast_delta: int,
    reference_volumes: list[int] | None,
    policy: QualityPolicy,
) -> MinimalityMetrics:
    comparator: int | None = None
    ref_median: float | None = None
    ref_min: int | None = None
    ref_max: int | None = None
    ratio: float | None = None
    ratio_med: float | None = None
    abs_diff: int | None = None
    ratio_status: Literal["green", "advisory", "review", "not_applicable"] = "not_applicable"

    if reference_volumes:
        ref_min = min(reference_volumes)
        ref_max = max(reference_volumes)
        ref_median = round(float(statistics.median(reference_volumes)), 2)
        comparator = ref_min
        if comparator > 0:
            ratio = round(prod_sem / comparator, 4)
            abs_diff = prod_sem - comparator
            if ref_median > 0:
                ratio_med = round(prod_sem / ref_median, 4)
            if ratio <= policy.minimality.advisory_ratio:
                ratio_status = "green"
            elif ratio <= policy.minimality.review_ratio:
                ratio_status = "advisory"
            else:
                ratio_status = "review"
        else:
            ratio_status = "not_applicable"

    return MinimalityMetrics(
        production_semantic_edits=prod_sem,
        test_semantic_edits=test_sem,
        doc_line_edits=doc_lines,
        config_line_edits=cfg_lines,
        migration_semantic_edits=mig_sem,
        raw_added_lines=raw_add,
        raw_deleted_lines=raw_del,
        raw_churn_lines=raw_add + raw_del,
        semantic_changed_lines=sem_lines,
        formatting_only_churn_fraction=fmt_fraction,
        changed_files_count=changed_files,
        ast_node_delta=ast_delta,
        reference_comparator=comparator,
        reference_median=ref_median,
        reference_min=ref_min,
        reference_max=ref_max,
        ratio_to_comparator=ratio,
        ratio_to_median=ratio_med,
        absolute_diff_to_comparator=abs_diff,
        ratio_status=ratio_status,
    )


def _compute_score_components(
    *,
    policy: QualityPolicy,
    profile: str,
    minimality: MinimalityMetrics,
    touched_exec_syms: int,
    flagged_cc_syms: int,
    introduced_dup_tokens: int,
    introduced_prod_tokens: int,
    linked_prod_tokens: int,
    total_prod_tokens: int,
    findings: list[QualityFinding],
    mandatory_trace_ratio: float | None,
    eligible_mutation_kill_ratio: float | None,
    ruff_ok: bool,
) -> tuple[list[ScoreComponentValue], dict[str, str], float, float | None]:
    w = policy.scoring.weights
    components: list[ScoreComponentValue] = []

    # 1. Minimality (25)
    if minimality.ratio_to_comparator is not None:
        p = minimality.ratio_to_comparator
        min_val = 1.0 if p <= 0 else min(1.0, policy.minimality.advisory_ratio / p)
        components.append(
            ScoreComponentValue(
                name="minimality", weight=w.minimality, value=round(min_val, 4), status="applicable"
            )
        )
    else:
        components.append(
            ScoreComponentValue(
                name="minimality",
                weight=w.minimality,
                value=None,
                status="not_applicable",
                reason="no_positive_reference_comparator",
            )
        )

    # 2. Complexity (15)
    comp_val = 1.0 - (flagged_cc_syms / max(1, touched_exec_syms))
    components.append(
        ScoreComponentValue(
            name="complexity",
            weight=w.complexity,
            value=round(max(0.0, comp_val), 4),
            status="applicable",
        )
    )

    # 3. Duplication (10)
    sat_denom = max(
        1.0,
        policy.complexity.duplication_score_saturation_fraction * max(1, introduced_prod_tokens),
    )
    dup_val = 1.0 - min(1.0, introduced_dup_tokens / sat_denom)
    components.append(
        ScoreComponentValue(
            name="duplication",
            weight=w.duplication,
            value=round(max(0.0, dup_val), 4),
            status="applicable",
        )
    )

    # 4. Scope discipline (15)
    if total_prod_tokens > 0:
        scope_val = linked_prod_tokens / total_prod_tokens
        components.append(
            ScoreComponentValue(
                name="scope", weight=w.scope, value=round(scope_val, 4), status="applicable"
            )
        )
    else:
        components.append(
            ScoreComponentValue(
                name="scope",
                weight=w.scope,
                value=None,
                status="not_applicable",
                reason="zero_production_semantic_tokens",
            )
        )

    # 5. Maintainability rules (20) - strictly excludes CQ08/CQ13/CQ15/CQ20/CQ22!
    if not ruff_ok:
        components.append(
            ScoreComponentValue(
                name="maintainability",
                weight=w.maintainability,
                value=None,
                status="unavailable",
                reason="ruff_unavailable",
            )
        )
    else:
        review_cnt = 0
        warn_cnt = 0
        seen_roots: set[str] = set()
        for f in findings:
            if f.rule_id not in MAINTAINABILITY_RULE_IDS:
                continue
            if f.disposition in {
                FindingDisposition.FALSE_POSITIVE,
                FindingDisposition.JUSTIFIED_EXCEPTION,
                FindingDisposition.RESOLVED,
            }:
                continue
            rkey = f.root_cause_key or f.finding_id
            if rkey in seen_roots:
                continue
            seen_roots.add(rkey)
            if f.severity == FindingSeverity.REVIEW:
                review_cnt += 1
            elif f.severity == FindingSeverity.WARN:
                warn_cnt += 1
        penalty = (
            policy.scoring.maintainability_review_penalty * review_cnt
            + policy.scoring.maintainability_warn_penalty * warn_cnt
        )
        maint_val = max(0.0, 1.0 - (penalty / policy.scoring.maintainability_penalty_saturation))
        components.append(
            ScoreComponentValue(
                name="maintainability",
                weight=w.maintainability,
                value=round(maint_val, 4),
                status="applicable",
            )
        )

    # 6. Test/verification quality (15)
    if (
        profile == "reference"
        and mandatory_trace_ratio is not None
        and eligible_mutation_kill_ratio is not None
    ):
        tq_val = 0.5 * mandatory_trace_ratio + 0.5 * eligible_mutation_kill_ratio
        components.append(
            ScoreComponentValue(
                name="test_quality",
                weight=w.test_quality,
                value=round(tq_val, 4),
                status="applicable",
            )
        )
    else:
        components.append(
            ScoreComponentValue(
                name="test_quality",
                weight=w.test_quality,
                value=None,
                status="not_applicable",
                reason="candidate_tests_not_requested"
                if profile == "candidate"
                else "test_metrics_not_supplied",
            )
        )

    mask: dict[str, str] = {c.name: str(c.status) for c in components}
    if any(c.status == "unavailable" for c in components):
        return components, mask, 0.0, None

    applicable = [c for c in components if c.status == "applicable" and c.value is not None]
    weight_sum = sum(c.weight for c in applicable)
    if weight_sum <= 0.0:
        return components, mask, 0.0, None
    weighted_total = sum(c.weight * (c.value or 0.0) for c in applicable)
    score = round(100.0 * weighted_total / weight_sum, 2)
    return components, mask, round(weight_sum, 2), score


def _deduplicate_findings(findings: list[QualityFinding]) -> list[QualityFinding]:
    severity_rank = {
        FindingSeverity.BLOCK: 3,
        FindingSeverity.REVIEW: 2,
        FindingSeverity.WARN: 1,
        FindingSeverity.INFO: 0,
    }
    by_root: dict[str, QualityFinding] = {}
    for item in findings:
        key = item.root_cause_key or item.finding_id
        prev = by_root.get(key)
        if prev is None or severity_rank[item.severity] > severity_rank[prev.severity]:
            by_root[key] = item
    return sorted(by_root.values(), key=lambda f: (f.path, f.line_start, f.rule_id, f.finding_id))


def check_g09_quality(
    ref_quality_reports: dict[str, tuple[QualityReport, str]],
    policy: QualityPolicy,
) -> GateOutcome:
    """Gate G09: References pass hard quality gates, zero unresolved review, at least one proportionate ref."""
    evidence_hashes: list[str] = []
    blockers: list[str] = []
    proportionate_count = 0

    for ref_name, (report, rhash) in sorted(ref_quality_reports.items()):
        evidence_hashes.append(rhash)
        if report.status == QualityStatus.FAIL:
            blockers.append(f"{ref_name} has BLOCK quality findings")
        elif report.status == QualityStatus.INCOMPLETE:
            blockers.append(
                f"{ref_name} quality evaluation incomplete ({report.unavailable_tools})"
            )
        elif (
            policy.certification.require_no_unresolved_review
            and report.status == QualityStatus.REVIEW_REQUIRED
        ):
            blockers.append(f"{ref_name} has unresolved REVIEW findings")
        if report.minimality.ratio_status in {"green", "advisory", "not_applicable"}:
            proportionate_count += 1

    if proportionate_count == 0:
        blockers.append("No approved proportionate reference available")

    passed = not blockers and bool(ref_quality_reports)
    return GateOutcome(
        gate_id="G09",
        name="quality",
        status=GateStatus.PASS if passed else GateStatus.FAIL,
        summary=(
            f"All {len(ref_quality_reports)} reference quality reports passed policy {policy.policy_id}"
            if passed
            else "; ".join(blockers)
        ),
        evidence_hashes=evidence_hashes,
        details={
            ref: {
                "status": rep.status.value,
                "composite_score": rep.composite_score,
                "semantic_edits": rep.minimality.production_semantic_edits,
                "findings": len(rep.findings),
            }
            for ref, (rep, _) in sorted(ref_quality_reports.items())
        },
    )


def create_finding_waiver(
    *,
    db: Database,
    policy: QualityPolicy,
    task_id: str,
    task_version: int,
    finding_id: str,
    reason: str,
    owner: str,
    evidence_hash: str | None = None,
) -> dict[str, object]:
    """Record an audited waiver for an allowed REVIEW finding; hard integrity/BLOCK findings cannot be waived."""
    if not reason.strip() or not owner.strip():
        raise ForgeBenchError(
            ErrorCode.INVALID_INPUT, "Waiver requires non-empty reason and owner", status_code=400
        )

    with db.transaction() as conn:
        row = conn.execute(
            "SELECT * FROM quality_findings WHERE id = ? AND task_id = ? AND task_version = ?;",
            (finding_id, task_id, task_version),
        ).fetchone()
        if row is None:
            raise ForgeBenchError(
                ErrorCode.NOT_FOUND, f"Quality finding not found: {finding_id}", status_code=404
            )

        rule_id = str(row["rule_id"])
        severity = FindingSeverity(str(row["severity"]))
        if severity == FindingSeverity.BLOCK or rule_id in set(policy.rules.hard_integrity):
            raise ForgeBenchError(
                ErrorCode.FORBIDDEN_SCOPE,
                f"Cannot waive BLOCK or hard integrity finding ({rule_id})",
                status_code=400,
                safe_details={"rule_id": rule_id, "severity": severity.value},
            )

        waiver_id = str(uuid.uuid4())
        now = utc_now_iso()
        conn.execute(
            """
            INSERT INTO waivers (id, finding_id, task_id, task_version, rule_id, path, symbol, reason, owner, evidence_hash, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                waiver_id,
                finding_id,
                task_id,
                task_version,
                rule_id,
                str(row["path"]),
                str(row["symbol"]),
                reason.strip(),
                owner.strip(),
                evidence_hash,
                now,
            ),
        )
        conn.execute(
            "UPDATE quality_findings SET disposition = ? WHERE id = ?;",
            (FindingDisposition.JUSTIFIED_EXCEPTION.value, finding_id),
        )
    return {
        "waiver_id": waiver_id,
        "finding_id": finding_id,
        "rule_id": rule_id,
        "disposition": FindingDisposition.JUSTIFIED_EXCEPTION.value,
        "owner": owner.strip(),
        "reason": reason.strip(),
        "created_at": now,
    }
