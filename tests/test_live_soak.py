from __future__ import annotations

import asyncio
import json
import math
from pathlib import Path

import pytest

from liang.backtest.engine.runtime.live import LiveEventLog, run_demo_soak


class ReadOnlyDemoAdapter:
    def __init__(self, *, fail_mark: bool = False) -> None:
        self.fail_mark = fail_mark
        self.syncs = 0

    async def klines(self, *, symbol, interval, limit=500):
        self.syncs += 1
        return [{
            "time": 1_700_000_000,
            "closeTime": 1_700_000_059_999,
            "open": 100.0,
            "high": 102.0,
            "low": 99.0,
            "close": 101.0,
            "volume": 10.0,
        }]

    async def mark_price(self, *, symbol):
        if self.fail_mark:
            raise ConnectionError("demo mark unavailable")
        return {
            "symbol": symbol,
            "markPrice": 101.0,
            "lastFundingRate": 0.0001,
            "time": 1_700_000_120_000,
        }

    def account(self):
        return {
            "totalMarginBalance": 1000.0,
            "totalWalletBalance": 1000.0,
            "availableBalance": 1000.0,
            "totalInitialMargin": 0.0,
            "totalMaintMargin": 0.0,
            "totalUnrealizedProfit": 0.0,
            "assets": [],
        }

    def positions(self, *, symbol=None):
        return []

    def position_mode(self):
        return {"dualSidePosition": False}

    def open_orders(self, *, symbol=None):
        return []

    def order_history(self, *, symbol, limit=100):
        return []

    def trades(self, *, symbol, limit=100):
        return []


def test_demo_soak_writes_checkpoint_event_log_and_summary(tmp_path):
    adapter = ReadOnlyDemoAdapter()

    summary = asyncio.run(run_demo_soak(
        duration_seconds=60,
        poll_seconds=0,
        output_dir=tmp_path,
        checkpoint_every_cycles=1,
        adapter=adapter,
        max_cycles=2,
        event_log_fsync=False,
    ))

    assert summary["passed"] is True
    assert summary["environment"] == "demo"
    assert summary["writesEnabled"] is False
    assert summary["cycles"] == 2
    assert summary["successfulCycles"] == 2
    assert Path(summary["checkpoint"]).is_file()
    assert Path(summary["summary"]).is_file()
    persisted = json.loads(Path(summary["summary"]).read_text(encoding="utf-8"))
    assert persisted["runId"] == summary["runId"]
    event_log = LiveEventLog(summary["eventLog"], fsync=False)
    assert event_log.watermark() == summary["eventLogWatermark"]
    assert event_log.records()[-1]["eventType"] == "soak.completed"


def test_demo_soak_records_sync_failures_without_passing(tmp_path):
    summary = asyncio.run(run_demo_soak(
        duration_seconds=60,
        poll_seconds=0,
        output_dir=tmp_path,
        adapter=ReadOnlyDemoAdapter(fail_mark=True),
        max_cycles=2,
        event_log_fsync=False,
    ))

    assert summary["passed"] is False
    assert summary["successfulCycles"] == 0
    assert summary["failedCycles"] == 2
    assert summary["maxConsecutiveFailures"] == 2
    assert summary["lastError"] == "ConnectionError"
    assert summary["checkpoint"] is None
    event_log = LiveEventLog(summary["eventLog"], fsync=False)
    records = event_log.records()
    assert [
        item["eventType"] for item in records
    ].count("soak.sync_failed") == 2
    assert "demo mark unavailable" not in str(summary)
    assert "demo mark unavailable" not in str(records)


def test_demo_soak_resumes_checkpoint_and_reconciles_before_progress(tmp_path):
    first = asyncio.run(run_demo_soak(
        duration_seconds=60,
        poll_seconds=0,
        output_dir=tmp_path,
        adapter=ReadOnlyDemoAdapter(),
        max_cycles=1,
        event_log_fsync=False,
    ))
    run_dir = Path(first["eventLog"]).parent

    resumed = asyncio.run(run_demo_soak(
        duration_seconds=60,
        poll_seconds=0,
        adapter=ReadOnlyDemoAdapter(),
        resume_run_dir=run_dir,
        max_cycles=1,
        event_log_fsync=False,
    ))

    assert resumed["passed"] is True
    assert resumed["resumed"] is True
    assert resumed["runId"] == first["runId"]
    events = LiveEventLog(resumed["eventLog"], fsync=False).records()
    event_types = [item["eventType"] for item in events]
    alert_codes = [
        item["payload"]["code"]
        for item in events
        if item["eventType"] == "system.alert"
    ]
    assert "soak.resumed" in event_types
    assert "LIVE_RESTART_RECONCILE_REQUIRED" in alert_codes
    assert "LIVE_RESTART_RECONCILED" in alert_codes


@pytest.mark.parametrize(
    "kwargs",
    [
        {"duration_seconds": math.nan},
        {"duration_seconds": math.inf},
        {"poll_seconds": math.nan},
        {"sync_timeout_seconds": math.inf},
    ],
)
def test_demo_soak_rejects_non_finite_timing_values(tmp_path, kwargs):
    with pytest.raises(ValueError):
        asyncio.run(run_demo_soak(
            output_dir=tmp_path,
            adapter=ReadOnlyDemoAdapter(),
            **kwargs,
        ))
