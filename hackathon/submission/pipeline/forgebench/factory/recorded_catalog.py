"""Dispatcher for deterministic recorded-mode generation blueprints across curated repos."""

from __future__ import annotations

from pathlib import Path

from forgebench.factory.catalog_shop import build_shop_blueprint
from forgebench.factory.catalog_taskflow import build_taskflow_blueprint
from forgebench.factory.catalog_textkit import build_textkit_blueprint


def lookup_recorded_blueprint(
    opportunity_id: str,
    *,
    snapshot_dir: Path,
    base_commit: str,
    policy_hash: str,
) -> dict[str, object] | None:
    if opportunity_id.startswith("shop-"):
        return build_shop_blueprint(
            opportunity_id,
            snapshot_dir=snapshot_dir,
            base_commit=base_commit,
            policy_hash=policy_hash,
        )
    if opportunity_id.startswith("taskflow-"):
        return build_taskflow_blueprint(
            opportunity_id,
            snapshot_dir=snapshot_dir,
            base_commit=base_commit,
            policy_hash=policy_hash,
        )
    if opportunity_id.startswith("textkit-"):
        return build_textkit_blueprint(
            opportunity_id,
            snapshot_dir=snapshot_dir,
            base_commit=base_commit,
            policy_hash=policy_hash,
        )
    return None
