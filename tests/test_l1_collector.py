from __future__ import annotations

import asyncio
import json
from pathlib import Path
import time
from typing import Any

import pytest

from liang.backtest.engine.runtime.liquidity.fixed_point import InstrumentPrecision
from liang.marketdata.l1.binance_usdm import (
    BinanceUsdmL1Adapter,
    DepthBook,
    SequenceGap,
)
from liang.marketdata.l1.collector import (
    CollectorConfig,
    L1CollectorService,
    _required_event_ms,
)
from liang.marketdata.l1.daemon import _collector_is_healthy


PRECISION = InstrumentPrecision.from_values("0.1", "0.001")


def test_depth_book_bridges_snapshot_and_enforces_pu_chain() -> None:
    book = DepthBook("BTCUSDT", PRECISION)
    book.apply_snapshot(
        {
            "lastUpdateId": 100,
            "bids": [["100.0", "1.000"]],
            "asks": [["100.2", "2.000"]],
        }
    )
    assert book.apply_depth(
        {
            "U": 99,
            "u": 101,
            "pu": 98,
            "b": [["100.1", "0.500"]],
            "a": [],
        }
    ) == (1_001, 500, 1_002, 2_000)
    assert book.apply_depth(
        {
            "U": 102,
            "u": 102,
            "pu": 101,
            "b": [["100.1", "0.400"]],
            "a": [],
        }
    ) == (1_001, 400, 1_002, 2_000)

    with pytest.raises(SequenceGap, match="does not match prior"):
        book.apply_depth(
            {"U": 103, "u": 103, "pu": 99, "b": [], "a": []}
        )


def test_depth_book_rejects_invalid_or_crossed_data() -> None:
    book = DepthBook("BTCUSDT", PRECISION)
    with pytest.raises(SequenceGap, match="crossed snapshot"):
        book.apply_snapshot(
            {
                "lastUpdateId": 100,
                "bids": [["100.2", "1.000"]],
                "asks": [["100.1", "2.000"]],
            }
        )

    book.apply_snapshot(
        {
            "lastUpdateId": 100,
            "bids": [["100.0", "1.000"]],
            "asks": [["100.2", "2.000"]],
        }
    )
    with pytest.raises(SequenceGap, match="invalid range"):
        book.apply_depth({"U": 102, "u": 101, "pu": 100, "b": [], "a": []})


def test_collector_uses_only_feature_source_streams() -> None:
    urls = BinanceUsdmL1Adapter().stream_urls(["BTCUSDT"], "1m")

    assert urls["public"].startswith("wss://fstream.binance.com/public/stream?streams=")
    assert "btcusdt@bookTicker" in urls["public"]
    assert "depth" not in urls["public"]
    assert "markPrice" not in urls["public"]

    assert urls["market"].startswith("wss://fstream.binance.com/market/stream?streams=")
    assert "btcusdt@aggTrade" in urls["market"]
    assert "btcusdt@markPrice@1s" in urls["market"]
    assert "kline" not in urls["market"]
    assert "btcusdt@trade" not in urls["market"]


class _FakeAdapter:
    def stream_urls(self, _symbols: list[str], _interval: str) -> dict[str, str]:
        return {
            "public": "wss://example.invalid/public/stream",
            "market": "wss://example.invalid/market/stream",
        }

    async def precision(self, *_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("collector must not request exchange precision")

    async def depth_snapshot(self, *_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("collector must not request a depth snapshot")

    async def server_time(self, *_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("collector must not request server time")

    async def klines(self, *_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("collector must not request klines")


class _FakeSocket:
    def __init__(self, messages: list[dict[str, Any]]) -> None:
        self.messages = iter(messages)

    async def recv(self) -> str:
        try:
            return json.dumps({"data": next(self.messages)})
        except StopIteration:
            await asyncio.Event().wait()
            raise AssertionError("unreachable")


class _Connection:
    def __init__(self, socket: _FakeSocket) -> None:
        self.socket = socket

    async def __aenter__(self) -> _FakeSocket:
        return self.socket

    async def __aexit__(self, *_args: object) -> None:
        return None


def test_collector_aggregates_across_reconnects_without_rest(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    writes: list[tuple[str, list[dict[str, Any]], dict[str, Any]]] = []

    def capture(
        symbol: str, rows: list[dict[str, Any]], **kwargs: Any
    ) -> None:
        writes.append((symbol, [dict(row) for row in rows], kwargs))

    service = L1CollectorService(
        CollectorConfig(output_root=tmp_path, symbols=["BTCUSDT"]),
        adapter=_FakeAdapter(),  # type: ignore[arg-type]
        store_merge=capture,
    )
    public_message_sets = iter(
        (
            [
                {
                    "e": "bookTicker",
                    "s": "BTCUSDT",
                    "E": 1_000,
                    "u": 10,
                    "b": "99.0",
                    "B": "1.0",
                    "a": "101.0",
                    "A": "2.0",
                }
            ],
            [
                {
                    "e": "bookTicker",
                    "s": "BTCUSDT",
                    "E": 21_000,
                    "u": 11,
                    "b": "100.0",
                    "B": "3.0",
                    "a": "102.0",
                    "A": "4.0",
                }
            ],
        )
    )
    market_message_sets = iter(
        (
            [
                {
                    "e": "aggTrade",
                    "s": "BTCUSDT",
                    "E": 2_100,
                    "T": 2_000,
                    "a": 50,
                    "p": "100.0",
                    "q": "0.5",
                    "m": False,
                },
                {"e": "markPriceUpdate", "s": "BTCUSDT", "E": 6_000, "p": "100.5"},
            ],
            [
                {
                    "e": "aggTrade",
                    "s": "BTCUSDT",
                    "E": 20_100,
                    "T": 2_000,
                    "a": 50,
                    "p": "100.0",
                    "q": "0.5",
                    "m": False,
                },
                {"e": "markPriceUpdate", "s": "BTCUSDT", "E": 26_000, "p": "101.5"},
            ],
        )
    )

    def connect(url: str, *_args: object, **_kwargs: object) -> _Connection:
        messages = (
            next(public_message_sets)
            if "/public/" in url
            else next(market_message_sets)
        )
        return _Connection(_FakeSocket(messages))

    import websockets

    monkeypatch.setattr(websockets, "connect", connect)

    async def collect_twice() -> None:
        for expected_sequence in (3, 6):
            service._watchlist_changed.clear()

            async def stop_after_messages() -> None:
                while service.status()["receiveSequence"] < expected_sequence:
                    await asyncio.sleep(0)
                service._watchlist_changed.set()

            stopper = asyncio.create_task(stop_after_messages())
            await asyncio.wait_for(service._collect_connection(["BTCUSDT"]), timeout=1)
            await stopper
            await service._checkpoint_and_flush(["BTCUSDT"])

    asyncio.run(collect_twice())

    rows = [row for _symbol, batch, _kwargs in writes for row in batch]
    assert [row["time"] for row in rows] == [0, 20]
    assert rows[0]["trades"] == 1
    assert rows[1]["trades"] == 0
    assert rows[0]["bboCoverage"] == pytest.approx(0.5)
    assert rows[1]["bboCoverage"] == pytest.approx(0.5)
    assert all(kwargs["root"] == tmp_path for _symbol, _batch, kwargs in writes)
    assert service.status()["lastError"] == ""

    required = {
        "lastError",
        "lastEventNs",
        "outputRoot",
        "receiveSequence",
        "reconnects",
        "segmentId",
        "sessionId",
        "status",
        "watchlist",
        "writerError",
        "writerQueueDepth",
    }
    assert required <= service.status().keys()
    assert service.status()["rowsWritten"] == 2


def test_collector_same_bucket_reconnect_replaces_pending_with_cumulative_row(
    tmp_path: Path,
) -> None:
    writes: list[list[dict[str, Any]]] = []

    def capture(_symbol: str, rows: list[dict[str, Any]], **_kwargs: Any) -> None:
        writes.append([dict(row) for row in rows])

    service = L1CollectorService(
        CollectorConfig(output_root=tmp_path), store_merge=capture
    )

    async def exercise() -> None:
        service.aggregator.on_trade("BTCUSDT", 1_000, 100.0, 1.0, False, 1)
        await service._checkpoint_and_flush(["BTCUSDT"])
        service.aggregator.on_trade("BTCUSDT", 6_000, 101.0, 2.0, False, 2)
        await service._checkpoint_and_flush(["BTCUSDT"])

    asyncio.run(exercise())

    assert writes[0][0]["volume"] == 1.0
    assert writes[1][0]["volume"] == 3.0


def test_flush_failure_requeues_rows_and_recovers(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import liang.marketdata.l1.collector as collector_module

    monkeypatch.setattr(collector_module, "_PENDING_ROW_LIMIT", 1)
    attempts = 0

    def flaky(_symbol: str, _rows: list[dict[str, Any]], **_kwargs: Any) -> None:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise OSError("disk unavailable")

    service = L1CollectorService(
        CollectorConfig(output_root=tmp_path), store_merge=flaky
    )
    service.aggregator.on_trade("BTCUSDT", 1_000, 100.0, 1.0, False, 1)
    service._queue_rows("BTCUSDT", service.aggregator.drain("BTCUSDT"))

    async def flush_twice() -> None:
        await service._flush()
        assert service.status()["pendingRows"] == 1
        assert "disk unavailable" in service.status()["writerError"]
        assert service._storage_at_capacity()
        await service._flush()

    asyncio.run(flush_twice())

    assert attempts == 2
    assert service.status()["pendingRows"] == 0
    assert service.status()["writerError"] == ""


def test_collector_hydrates_current_partial_bucket_before_reconnect(
    tmp_path: Path,
) -> None:
    now = int(time.time()) // 10 * 10
    stored = {
        "time": now,
        "quoteUpdates": 0,
        "spreadTwBps": None,
        "spreadMinBps": None,
        "spreadMaxBps": None,
        "bidQtyTw": None,
        "askQtyTw": None,
        "bboCoverage": 0.0,
        "midOpen": None,
        "midHigh": None,
        "midLow": None,
        "midClose": None,
        "trades": 1,
        "volume": 1.0,
        "quoteVolume": 100.0,
        "takerBuyVolume": 1.0,
        "vwap": 100.0,
        "markPriceClose": None,
    }

    def load(*_args: Any, **_kwargs: Any) -> list[dict[str, Any]]:
        return [stored]

    service = L1CollectorService(
        CollectorConfig(output_root=tmp_path), store_read=load  # type: ignore[arg-type]
    )

    async def hydrate() -> None:
        await service._hydrate_current_buckets(["BTCUSDT"])

    asyncio.run(hydrate())
    service.aggregator.on_trade(
        "BTCUSDT", now * 1000 + 5_000, 101.0, 2.0, False, 2
    )
    row = service.aggregator.checkpoint("BTCUSDT")[0]
    assert row["trades"] == 2
    assert row["volume"] == 3.0


def test_event_timestamp_and_health_guards() -> None:
    with pytest.raises(ValueError, match="positive E"):
        _required_event_ms({"E": 0}, "E")
    with pytest.raises(ValueError, match="positive T/E"):
        _required_event_ms({}, "T", "E")

    assert not _collector_is_healthy(
        {"status": "collecting", "writerError": "disk unavailable"}
    )
    assert not _collector_is_healthy(
        {"status": "storage_blocked", "writerError": ""}
    )
    assert _collector_is_healthy({"status": "collecting", "writerError": ""})
