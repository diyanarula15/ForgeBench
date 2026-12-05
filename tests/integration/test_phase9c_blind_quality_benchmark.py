"""Phase 9C (P0.3): Blind 64-patch clean-code generalization benchmark on 3 unseen repos."""

from __future__ import annotations

from experiments.blind_clean_code_holdout import evaluate_blind_holdout


def test_phase9c_blind_64_patch_holdout_generalization() -> None:
    """Verify unmodified quality detectors generalize across 64 blind unseen-repo patches."""
    report = evaluate_blind_holdout(export_dir=None)
    assert report["total_patches"] == 64
    assert report["positive_defects"] == 32
    assert report["negative_controls"] == 32

    ev = report["evidence_rules_metrics"]
    sz = report["size_only_baseline_metrics"]
    assert isinstance(ev, dict)
    assert isinstance(sz, dict)

    # Unmodified detectors must generalize strongly on unseen repositories without threshold tuning.
    assert float(ev["f1"]) >= 0.95
    assert float(ev["recall"]) >= 0.95
    assert float(ev["false_positive_rate"]) <= 0.05
    # Evidence rules must dramatically outperform the naive size-only baseline.
    assert float(ev["f1"]) - float(sz["f1"]) >= 0.50
