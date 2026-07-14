from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from liang.backtest.engine.runtime.live.event_log import LiveEventLog
from liang.backtest.engine.runtime.live.fault_drill import run_demo_fault_drill


class FaultDrillConnection:
    def __init__(self) -> None:
        self.messages: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.closed = False

    async def receive(self) -> dict[str, Any]:
        return await self.messages.get()

    async def close(self) -> None:
        self.closed = True


class FaultDrillAdapter:
    environment = "demo"

    def __init__(self) -> None:
        self.connections: list[FaultDrillConnection] = []

    async def open_user_stream(self) -> FaultDrillConnection:
        connection = FaultDrillConnection()
        self.connections.append(connection)
        return connection

    async def klines(self, *, symbol: str, interval: str, limit: int = 500):
        assert symbol == "BTCUSDT"
        assert interval == "1m"
        assert limit == 500
        return [{
            "time": 1_700_000_000,
            "closeTime": 1_700_000_059_999,
            "open": 100.0,
            "high": 101.0,
            "low": 99.0,
            "close": 100.0,
            "volume": 10.0,
        }]

    async def mark_price(self, *, symbol: str):
        return {
            "symbol": symbol,
            "markPrice": 100.0,
            "fundingRate": 0.0,
            "time": 1_700_000_120_000,
        }

    def account(self):
        return {
            "totalMarginBalance": "1000",
            "totalWalletBalance": "1000",
            "availableBalance": "1000",
            "totalInitialMargin": "0",
            "totalMaintMargin": "0",
            "totalUnrealizedProfit": "0",
            "assets": [],
        }

    def positions(self):
        return []

    def position_mode(self):
        return {"dualSidePosition": False}

    def open_orders(self, *, symbol: str | None = None):
        del symbol
        return []

    def order_history(self, *, symbol: str, limit: int = 100):
        assert symbol == "BTCUSDT"
        assert limit == 100
        return []

    def trades(self, *, symbol: str, limit: int = 100):
        assert symbol == "BTCUSDT"
        assert limit == 100
        return []


def test_demo_fault_drill_locks_recovers_and_restores_without_writes(tmp_path):
    adapter = FaultDrillAdapter()

    summary = asyncio.run(run_demo_fault_drill(
        output_dir=tmp_path,
        recovery_timeout_seconds=0.5,
        sync_timeout_seconds=1,
        poll_seconds=0,
        rate_limit_backoff_seconds=0,
        adapter=adapter,
        event_log_fsync=False,
    ))

    assert summary["passed"] is True
    assert summary["environment"] == "demo"
    assert summary["writesEnabled"] is False
    assert summary["liveEnabled"] is False
    assert summary["faultsAreInjected"] is True
    assert summary["restartReconciled"] is True
    assert summary["writeAttempts"] == 0
    assert summary["endingActiveOrders"] == 0
    assert summary["endingPositionCount"] == 0
    assert [item["fault"] for item in summary["drills"]] == [
        "network",
        "429",
        "418",
        "user-stream-disconnect",
    ]
    assert all(item["blockingReason"] for item in summary["drills"])
    assert all(item["recoveredState"] == "healthy" for item in summary["drills"])
    assert summary["drills"][-1]["generationAfter"] > (
        summary["drills"][-1]["generationBefore"]
    )
    assert len(adapter.connections) >= 3
    assert all(connection.closed for connection in adapter.connections)

    records = LiveEventLog(summary["eventLog"], fsync=False).records()
    assert sum(
        item["eventType"] == "venue.sync_failed" for item in records
    ) == 3
    assert any(item["eventType"] == "drill.completed" for item in records)
    raw = Path(summary["eventLog"]).read_text(encoding="utf-8")
    assert "controlled Demo" not in raw


def test_demo_fault_drill_rejects_live_adapter_before_network(tmp_path):
    adapter = FaultDrillAdapter()
    adapter.environment = "live"

    with pytest.raises(ValueError, match="demo-mode"):
        asyncio.run(run_demo_fault_drill(
            output_dir=tmp_path,
            adapter=adapter,
        ))

    assert adapter.connections == []
