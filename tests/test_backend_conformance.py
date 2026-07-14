"""One frozen ctx-v1 Bundle exercised unchanged across all four backends."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from liang.backtest.engine.broker import CostModel, ExchangeRules
from liang.backtest.engine.futures import FuturesEngineConfig
from liang.backtest.engine.runtime import run_runtime_backtest
from liang.backtest.engine.runtime.liquidity import (
    BarClose,
    BboUpdate,
    L1EngineConfig,
    run_l1_backtest,
)
from liang.backtest.engine.runtime.live import LiveRuntimeSession
from liang.futures_adapter import normalize_futures_kline_bar
from liang.strategy.testing import load_frozen_bundle
from liang.strategy_bundles import freeze_strategy_bundle


_BUNDLE = Path("strategies/example-sma-cross")
_CLOSES = [3.0, 2.0, 1.0, 1.0, 2.0, 3.0, 4.0, 5.0]


def _strategy():
    frozen = freeze_strategy_bundle(_BUNDLE)
    return load_frozen_bundle(
        frozen.snapshot.to_dict(),
        params={"fast_period": 2, "slow_period": 3, "target_fraction": 0.5},
        strategy_id=frozen.manifest.id,
        strategy_name=frozen.manifest.name,
        market="futures",
    )


def _bar_rows() -> list[dict[str, Any]]:
    return [
        {
            "time": 1_700_000_000 + index * 3_600,
            "open": close,
            "high": close + 0.5,
            "low": max(close - 0.5, 0.1),
            "close": close,
            "volume": 1_000.0,
            "interval": "1h",
        }
        for index, close in enumerate(_CLOSES)
    ]


def _l1_rows() -> list[BboUpdate | BarClose]:
    events: list[BboUpdate | BarClose] = []
    sequence = 0
    for close in _CLOSES:
        sequence += 1
        ticks = int(close * 100)
        events.append(BboUpdate(
            event_id=f"bbo-{sequence}",
            symbol="BTCUSDT",
            exchange_ts_ns=sequence * 1_000_000_000,
            local_receive_ts_ns=sequence * 1_000_000_000,
            receive_seq=sequence,
            bid_price_ticks=max(ticks - 1, 1),
            bid_quantity_lots=100_000,
            ask_price_ticks=ticks + 1,
            ask_quantity_lots=100_000,
            update_id=sequence,
        ))
        sequence += 1
        events.append(BarClose(
            event_id=f"bar-{sequence}",
            symbol="BTCUSDT",
            exchange_ts_ns=sequence * 1_000_000_000,
            local_receive_ts_ns=sequence * 1_000_000_000,
            receive_seq=sequence,
            interval="1h",
            open_ticks=ticks,
            high_ticks=ticks + 50,
            low_ticks=max(ticks - 50, 1),
            close_ticks=ticks,
            volume_lots=100_000,
        ))
    return events


class _OfflineVenueAdapter:
    def __init__(self) -> None:
        self._bars = [
            normalize_futures_kline_bar([
                (1_700_000_000 + index * 3_600) * 1000,
                close,
                close + 0.5,
                max(close - 0.5, 0.1),
                close,
                1_000,
                (1_700_000_000 + (index + 1) * 3_600) * 1000 - 1,
                0,
                0,
                0,
                0,
                0,
            ])
            for index, close in enumerate(_CLOSES)
        ]
        self.visible = 3

    async def klines(self, *, symbol: str, interval: str, limit: int = 500):
        del symbol, interval, limit
        return list(self._bars[: self.visible])

    async def mark_price(self, *, symbol: str):
        return {
            "symbol": symbol,
            "markPrice": self._bars[self.visible - 1]["close"],
            "lastFundingRate": 0.0,
        }

    def account(self):
        return {
            "totalMarginBalance": "10000",
            "totalWalletBalance": "10000",
            "availableBalance": "10000",
            "totalInitialMargin": "0",
            "totalMaintMargin": "0",
            "totalUnrealizedProfit": "0",
            "assets": [],
        }

    def positions(self):
        return []


def _venue_artifacts(environment: str) -> dict[str, Any]:
    strategy = _strategy()
    adapter = _OfflineVenueAdapter()
    session = LiveRuntimeSession(
        "BTCUSDT",
        adapter=adapter,
        environment=environment,
        interval="1h",
        allow_orders=False,
        margin_mode="isolated",
        position_mode="one_way",
        leverage=1.0,
        params=dict(strategy.params),
    )
    try:
        asyncio.run(session.step(strategy))
        while adapter.visible < len(adapter._bars):
            adapter.visible += 1
            asyncio.run(session.step(strategy))
        artifacts = session.runtime_artifacts(strategy)
        artifacts["checkpoint"] = session.checkpoint_state(strategy)
        artifacts["state"] = session.ctx.state.snapshot()
        artifacts["decisions"] = len(session.order_gateway.events)
        return artifacts
    finally:
        strategy.close()


def _driver_approval_count(checkpoint: dict[str, Any]) -> int:
    driver_state = checkpoint["driverState"]
    driver = driver_state.get("executionDriver") or driver_state.get("driver")
    return len(driver["approvals"]["consumed"])


def _driver_event_count(checkpoint: dict[str, Any]) -> int:
    driver_state = checkpoint["driverState"]
    driver = driver_state.get("executionDriver") or driver_state.get("driver")
    return len(driver["decoder"]["fingerprints"])


def test_same_frozen_bundle_conforms_across_bar_l1_demo_and_live():
    source = (_BUNDLE / "strategy.py").read_text(encoding="utf-8").lower()
    assert "backend" not in source and "execution_mode" not in source

    bar_strategy = _strategy()
    try:
        bar = run_runtime_backtest(
            _bar_rows(),
            bar_strategy,
            FuturesEngineConfig(
                initial_capital=10_000,
                rules=ExchangeRules(0.01, 0.01, 0.0),
                cost=CostModel(0.0, 0.0, "percent", 0.0),
                market_type="futures",
                margin_mode="isolated",
                position_mode="one_way",
                leverage=1.0,
                max_position_fraction=1.0,
                max_total_exposure=1.0,
            ),
            symbol="BTCUSDT",
            checkpoint_at=len(_bar_rows()) - 2,
        )
    finally:
        bar_strategy.close()

    l1_strategy = _strategy()
    try:
        l1 = run_l1_backtest(
            _l1_rows(),
            l1_strategy,
            L1EngineConfig(
                initial_capital=10_000,
                rules=ExchangeRules(0.01, 0.01, 0.0),
                cost=CostModel(0.0, 0.0, "percent", 0.0),
                market_type="futures",
                margin_mode="isolated",
                position_mode="one_way",
            ),
            symbol="BTCUSDT",
            checkpoint_at=len(_l1_rows()) - 2,
        )
    finally:
        l1_strategy.close()

    demo = _venue_artifacts("demo")
    live = _venue_artifacts("live")
    artifacts = [
        {
            "runConfig": bar.run_config.to_dict(),
            "driver": bar.driver,
            "riskCapabilityStatus": bar.risk_capability_status,
            "riskEnforcementStatus": bar.risk_enforcement_status,
            "riskEvidence": bar.risk_evidence,
            "strategyIdentity": bar.strategy_identity,
            "checkpoint": bar.checkpoint,
        },
        {
            "runConfig": l1.run_config.to_dict(),
            "driver": l1.driver,
            "riskCapabilityStatus": l1.risk_capability_status,
            "riskEnforcementStatus": l1.risk_enforcement_status,
            "riskEvidence": l1.risk_evidence,
            "strategyIdentity": l1.strategy_identity,
            "checkpoint": l1.checkpoint,
        },
        demo,
        live,
    ]

    common_config = {
        key: artifacts[0]["runConfig"][key]
        for key in (
            "market", "symbols", "primarySymbol", "timeframe", "marginMode",
            "positionMode", "leverageBySymbol",
        )
    }
    bundle_hashes = {item["strategyIdentity"]["bundleSha256"] for item in artifacts}
    environment_hashes = {
        item["strategyIdentity"]["environmentFingerprint"]["sha256"]
        for item in artifacts
    }
    assert len(bundle_hashes) == len(environment_hashes) == 1
    assert all(
        {
            key: item["runConfig"][key] for key in common_config
        } == common_config
        for item in artifacts
    )
    assert [item["driver"]["kind"] for item in artifacts] == [
        "replay", "replay", "venue", "venue"
    ]
    assert all(item["riskCapabilityStatus"] == "active" for item in artifacts)
    assert all(item["riskEnforcementStatus"] == "enforced" for item in artifacts)
    assert all(item["riskEvidence"]["integritySha256"] for item in artifacts)
    assert all(
        set(item["checkpoint"]) == {
            "engine", "version", "identity", "sharedKernel", "driverState"
        }
        for item in artifacts
    )
    assert all(_driver_approval_count(item["checkpoint"]) > 0 for item in artifacts)
    assert all(_driver_event_count(item["checkpoint"]) > 0 for item in artifacts)
    assert demo["state"] == live["state"]
    assert bar.order_events and l1.order_events
