from pathlib import Path
from types import SimpleNamespace

from liang.strategy.testing import load_frozen_bundle
from liang.strategy_bundles import freeze_strategy_bundle


class _Positions:
    def __init__(self) -> None:
        self.targets: list[tuple[float, str, tuple[str, ...]]] = []

    def target_percent(
        self,
        target: float,
        symbol: str,
        *,
        tags: tuple[str, ...] = (),
    ) -> None:
        self.targets.append((target, symbol, tags))


def test_template_bundle_executes_causal_cross_behavior():
    frozen = freeze_strategy_bundle(Path(__file__).parents[1])
    loaded = load_frozen_bundle(
        frozen.snapshot.to_dict(),
        params={"fast_period": 2, "slow_period": 3, "target_fraction": 0.25},
        strategy_id=frozen.manifest.id,
        strategy_name=frozen.manifest.name,
        market="futures",
    )
    positions = _Positions()
    bars: list[dict[str, float]] = []
    ctx = SimpleNamespace(
        state={},
        params=loaded.params,
        symbol="BTCUSDT",
        data=SimpleNamespace(bars=lambda limit: bars[-limit:]),
        orders=SimpleNamespace(open_order_count=lambda _symbol: 0),
        positions=positions,
        on=lambda _event, _callback: None,
    )
    try:
        loaded.initialize_context(ctx)
        bars[:] = [{"close": value} for value in (4.0, 3.0, 2.0, 1.0)]
        loaded.on_bar(ctx)
        bars[:] = [{"close": value} for value in (3.0, 2.0, 1.0, 4.0)]
        loaded.on_bar(ctx)
        bars[:] = [{"close": value} for value in (1.0, 2.0, 3.0, 0.5)]
        loaded.on_bar(ctx)
    finally:
        loaded.close()

    assert frozen.snapshot.bundle_sha256
    assert positions.targets == [
        (0.25, "BTCUSDT", ("ma-cross",)),
        (0.0, "BTCUSDT", ("ma-cross",)),
    ]
