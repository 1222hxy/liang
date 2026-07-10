from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace
from typing import Any

import pytest

from liang.backtest.engine.runtime.liquidity.fixed_point import InstrumentPrecision
from liang.marketdata.l1.binance_usdm import BinanceUsdmL1Adapter, DepthBook, SequenceGap
from liang.marketdata.l1.collector import CollectorConfig, L1CollectorService


PRECISION = InstrumentPrecision.from_values("0.1", "0.001")


def test_depth_book_bridges_snapshot_and_enforces_pu_chain() -> None:
    book = DepthBook("BTCUSDT", PRECISION)
    book.apply_snapshot({
        "lastUpdateId": 100,
        "bids": [["100.0", "1.000"]],
        "asks": [["100.2", "2.000"]],
    })
    assert book.apply_depth({
        "U": 99,
        "u": 101,
        "pu": 98,
        "b": [["100.1", "0.500"]],
        "a": [],
    }) == (1_001, 500, 1_002, 2_000)
    assert book.apply_depth({
        "U": 102,
        "u": 102,
        "pu": 101,
        "b": [["100.1", "0.400"]],
        "a": [],
    }) == (1_001, 400, 1_002, 2_000)

    with pytest.raises(SequenceGap, match="does not match prior"):
        book.apply_depth({
            "U": 103,
            "u": 103,
            "pu": 99,
            "b": [],
            "a": [],
        })


def test_depth_book_rejects_invalid_or_crossed_data() -> None:
    book = DepthBook("BTCUSDT", PRECISION)
    with pytest.raises(SequenceGap, match="crossed snapshot"):
        book.apply_snapshot({
            "lastUpdateId": 100,
            "bids": [["100.2", "1.000"]],
            "asks": [["100.1", "2.000"]],
        })

    book.apply_snapshot({
        "lastUpdateId": 100,
        "bids": [["100.0", "1.000"]],
        "asks": [["100.2", "2.000"]],
    })
    with pytest.raises(SequenceGap, match="invalid range"):
        book.apply_depth({"U": 102, "u": 101, "pu": 100, "b": [], "a": []})


def test_collector_uses_raw_trade_stream() -> None:
    url = BinanceUsdmL1Adapter().stream_url(["BTCUSDT"], "1m")
    assert "btcusdt@trade" in url
    assert "btcusdt@aggTrade" not in url


class _CaptureWriter:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def set_rules(self, _symbol: str, _rules: dict[str, Any]) -> None:
        pass

    def write(self, row: dict[str, Any]) -> None:
        self.rows.append(row)

    def flush(self) -> list[Any]:
        return []

    def close(self) -> list[Any]:
        return []


class _FakeAdapter:
    def __init__(self) -> None:
        self.snapshot_ids = iter((100, 101))
        self.kline_rows: list[list[Any]] = []

    def stream_url(self, _symbols: list[str], _interval: str) -> str:
        return "wss://example.invalid/stream"

    async def precision(self, _symbol: str) -> tuple[InstrumentPrecision, dict[str, Any]]:
        return PRECISION, {"tickSize": "0.1", "stepSize": "0.001"}

    async def depth_snapshot(self, _symbol: str, _limit: int) -> dict[str, Any]:
        return {
            "lastUpdateId": next(self.snapshot_ids),
            "bids": [["100.0", "1.000"]],
            "asks": [["100.2", "2.000"]],
        }

    async def server_time(self) -> int:
        return 1_700_000_000_000

    async def klines(
        self,
        _symbol: str,
        _interval: str,
        *,
        limit: int = 2,
    ) -> list[list[Any]]:
        assert limit == 2
        return self.kline_rows


class _FakeSocket:
    def __init__(self, messages: list[dict[str, Any]], exhausted: asyncio.Event) -> None:
        self.messages = iter(messages)
        self.exhausted = exhausted

    async def recv(self) -> str:
        try:
            return json.dumps({"data": next(self.messages)})
        except StopIteration:
            self.exhausted.set()
            await asyncio.Event().wait()
            raise AssertionError("unreachable")


class _Connection:
    def __init__(self, socket: _FakeSocket) -> None:
        self.socket = socket

    async def __aenter__(self) -> _FakeSocket:
        return self.socket

    async def __aexit__(self, *_args: object) -> None:
        return None


def test_collector_deduplicates_trade_and_bar_across_reconnects(monkeypatch) -> None:
    writer = _CaptureWriter()
    adapter = _FakeAdapter()
    service = L1CollectorService(
        CollectorConfig(symbols=["BTCUSDT"]),
        adapter=adapter,  # type: ignore[arg-type]
        writer=writer,  # type: ignore[arg-type]
    )
    service._last_error = "previous connection failure"
    message_sets = iter((
        [
            {
                "e": "depthUpdate", "s": "BTCUSDT", "E": 1_000,
                "U": 101, "u": 101, "pu": 100,
                "b": [["100.1", "0.500"]], "a": [],
            },
            {
                "e": "trade", "s": "BTCUSDT", "E": 1_100, "T": 1_050,
                "t": 50, "p": "100.2", "q": "0.010", "m": False,
            },
            {
                "e": "kline", "s": "BTCUSDT", "E": 1_200,
                "k": {
                    "x": True, "T": 1_199, "i": "1m", "o": "100.0",
                    "h": "101.0", "l": "99.0", "c": "100.5", "v": "3.000",
                },
            },
        ],
        [
            {
                "e": "depthUpdate", "s": "BTCUSDT", "E": 2_000,
                "U": 102, "u": 102, "pu": 101,
                "b": [["100.1", "0.400"]], "a": [],
            },
            {
                "e": "trade", "s": "BTCUSDT", "E": 2_100, "T": 1_050,
                "t": 50, "p": "100.2", "q": "0.010", "m": False,
            },
            {
                "e": "kline", "s": "BTCUSDT", "E": 2_200,
                "k": {
                    "x": True, "T": 1_199, "i": "1m", "o": "100.0",
                    "h": "101.0", "l": "99.0", "c": "100.5", "v": "3.000",
                },
            },
        ],
    ))

    def connect(*_args: object, **_kwargs: object) -> _Connection:
        return _Connection(_FakeSocket(next(message_sets), service._watchlist_changed))

    import websockets

    monkeypatch.setattr(websockets, "connect", connect)

    async def collect_twice() -> None:
        for _ in range(2):
            service._watchlist_changed.clear()
            await service._collect_connection(["BTCUSDT"])

    asyncio.run(collect_twice())

    trades = [row for row in writer.rows if row["event_type"] == "trade"]
    bars = [row for row in writer.rows if row["event_type"] == "bar_close"]
    bbo = [row for row in writer.rows if row["event_type"] == "bbo"]
    assert len(trades) == 1
    assert trades[0]["exchange_ts_ns"] == 1_050_000_000
    assert len(bars) == 1
    assert bars[0]["exchange_ts_ns"] == 1_199_000_000
    assert len(bbo) == 2
    assert service.status()["lastError"] == ""


def test_closed_kline_rest_reconciliation_is_deduplicated() -> None:
    writer = _CaptureWriter()
    adapter = _FakeAdapter()
    adapter.kline_rows = [[
        1_000, "100.0", "101.0", "99.0", "100.5", "3.000", 1_199,
    ]]
    service = L1CollectorService(
        CollectorConfig(symbols=["BTCUSDT"]),
        adapter=adapter,  # type: ignore[arg-type]
        writer=writer,  # type: ignore[arg-type]
    )

    async def reconcile_twice() -> None:
        for _ in range(2):
            await service._record_latest_closed_bars(
                ["BTCUSDT"],
                {"BTCUSDT": PRECISION},
                {"BTCUSDT": "rules-v1"},
            )

    asyncio.run(reconcile_twice())

    bars = [row for row in writer.rows if row["event_type"] == "bar_close"]
    assert len(bars) == 1
    assert bars[0]["source"] == "rest_kline"
    assert bars[0]["exchange_ts_ns"] == 1_199_000_000


def test_collector_storage_queue_keeps_receive_path_non_blocking() -> None:
    class SlowWriter(_CaptureWriter):
        def write(self, row: dict[str, Any]) -> None:
            time.sleep(0.1)
            super().write(row)

    writer = SlowWriter()
    service = L1CollectorService(
        CollectorConfig(symbols=["BTCUSDT"]),
        adapter=_FakeAdapter(),  # type: ignore[arg-type]
        writer=writer,  # type: ignore[arg-type]
    )

    async def exercise() -> float:
        service._writer_task = asyncio.create_task(service._writer_loop())
        started = time.perf_counter()
        service._write({"event_id": "queued"})
        elapsed = time.perf_counter() - started
        await service._shutdown_writer()
        return elapsed

    elapsed = asyncio.run(exercise())
    assert elapsed < 0.05
    assert writer.rows == [{"event_id": "queued"}]
