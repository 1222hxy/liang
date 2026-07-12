"""Small test entrypoint for loading frozen Strategy Bundles."""

from __future__ import annotations

from typing import Any, Mapping

from ..strategy_bundles.loader import BundleStrategy, load_bundle_strategy


def load_frozen_bundle(
    bundle_snapshot: Mapping[str, Any],
    *,
    params: Mapping[str, Any] | None = None,
    strategy_id: str = "test-strategy",
    strategy_name: str = "Test strategy",
    market: str = "futures",
) -> BundleStrategy:
    return load_bundle_strategy(
        bundle_snapshot=bundle_snapshot,
        params=params or {},
        strategy_id=strategy_id,
        strategy_name=strategy_name,
        market=market,
    )


__all__ = ["load_frozen_bundle"]
