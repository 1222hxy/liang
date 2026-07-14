from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

import pytest

from liang.backtest.engine.runtime.live import (
    LiveEventLog,
    LiveRuntimeSession,
    run_demo_soak,
)
from liang.backtest.engine.runtime.types import OrderIntent, OrderStatus
from liang.futures_adapter import (
    FuturesExchangeAdapter,
    normalize_futures_user_stream_event,
)


class FakeUserStreamConnection:
    def __init__(self) -> None:
        self.messages: asyncio.Queue[Any] = asyncio.Queue()
        self.closed = False

    async def receive(self) -> Mapping[str, Any]:
        value = await self.messages.get()
        if isinstance(value, BaseException):
            raise value
        return value

    async def close(self) -> None:
        self.closed = True


class StreamAdapter:
    def __init__(self, *connections: FakeUserStreamConnection) -> None:
        self.connections: asyncio.Queue[FakeUserStreamConnection] = asyncio.Queue()
        for connection in connections:
            self.connections.put_nowait(connection)
        self.open_calls = 0
        self.placed: list[dict[str, Any]] = []

    async def open_user_stream(self) -> FakeUserStreamConnection:
        self.open_calls += 1
        return await self.connections.get()

    async def klines(self, *, symbol, interval, limit=500):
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

    def place_order(self, payload, **kwargs):
        self.placed.append(dict(payload))
        return {"orderId": 101, "status": "NEW"}

    def cancel_order(self, *, symbol, order_id, recv_window=None, **kwargs):
        return {"orderId": order_id, "status": "CANCELED"}

    def cancel_all_orders(self, *, symbol, recv_window=None, **kwargs):
        return {"code": 200, "msg": "success"}


class Strategy:
    def on_bar(self, ctx):
        return None


async def _wait_until(predicate, *, attempts: int = 500) -> None:
    for _ in range(attempts):
        if predicate():
            return
        await asyncio.sleep(0.001)
    raise AssertionError("condition did not become true")


def _intent(client_order_id: str) -> OrderIntent:
    return OrderIntent(
        symbol="BTCUSDT",
        side="BUY",
        type="LIMIT",
        quantity=1.0,
        price=101.0,
        client_order_id=client_order_id,
    )


def test_user_stream_gap_barrier_relocks_across_disconnect(tmp_path):
    async def scenario() -> None:
        first = FakeUserStreamConnection()
        second = FakeUserStreamConnection()
        adapter = StreamAdapter(first, second)
        session = LiveRuntimeSession(
            "BTCUSDT",
            adapter=adapter,
            reconcile_venue=True,
            enable_user_stream=True,
            user_stream_reconnect_seconds=0.001,
            event_log_path=tmp_path / "events.jsonl",
            event_log_fsync=False,
        )

        await session.start_user_stream()
        await _wait_until(
            lambda: session.user_stream_status["state"] == "reconciling"
        )
        assert session.order_gateway.external_blocking_reason == (
            "user-stream-reconcile-required"
        )

        await session.sync()
        assert session.user_stream_status["state"] == "healthy"
        assert session.order_gateway.external_blocking_reason == ""

        await first.messages.put(ConnectionError("stream dropped"))
        await _wait_until(
            lambda: session.user_stream_status["generation"] == 2
            and session.user_stream_status["state"] == "reconciling"
        )
        assert first.closed is True
        assert session.order_gateway.external_blocking_reason == (
            "user-stream-reconcile-required"
        )
        blocked = session.order_gateway.place(
            _intent("reconnect-gap-blocked"),
            now=1_700_000_000,
            reference_price=101.0,
        )
        assert blocked.accepted is False
        assert blocked.reject_reason == "user-stream-reconcile-required"

        await session.sync()
        assert session.user_stream_status["state"] == "healthy"
        accepted = session.order_gateway.place(
            _intent("after-gap-sync"),
            now=1_700_000_001,
            reference_price=101.0,
        )
        assert accepted.accepted is True

        await session.stop_user_stream()
        assert second.closed is True
        assert session.order_gateway.external_blocking_reason == "user-stream-stopped"
        assert "LIVE_USER_STREAM_STALE" in {
            item["code"] for item in session.alerts
        }

    asyncio.run(scenario())


def test_user_stream_incremental_fill_and_account_gap_are_durable(tmp_path):
    async def scenario() -> None:
        connection = FakeUserStreamConnection()
        session = LiveRuntimeSession(
            "BTCUSDT",
            adapter=StreamAdapter(connection),
            reconcile_venue=True,
            enable_user_stream=True,
            event_log_path=tmp_path / "events.jsonl",
            event_log_fsync=False,
        )
        await session.start_user_stream()
        await _wait_until(
            lambda: session.user_stream_status["state"] == "reconciling"
        )
        await session.sync()
        ticket = session.order_gateway.place(
            _intent("stream-order"),
            now=1_700_000_000,
            reference_price=101.0,
        )
        assert ticket.accepted is True

        await connection.messages.put({
            "schemaVersion": 1,
            "eventType": "ORDER_TRADE_UPDATE",
            "eventTimeMs": 1_700_000_121_000,
            "transactionTimeMs": 1_700_000_121_000,
            "order": {
                "orderId": 101,
                "clientOrderId": "stream-order",
                "updateTime": 1_700_000_121_000,
                "symbol": "BTCUSDT",
                "type": "LIMIT",
                "side": "BUY",
                "positionSide": "BOTH",
                "status": "FILLED",
                "price": 101.0,
                "quantity": 1.0,
                "executedQuantity": 1.0,
                "reduceOnly": False,
                "closePosition": False,
            },
            "trade": {
                "id": 7,
                "orderId": 101,
                "symbol": "BTCUSDT",
                "side": "BUY",
                "positionSide": "BOTH",
                "price": 101.0,
                "quantity": 1.0,
                "quoteQuantity": 101.0,
                "realizedPnl": 0.0,
                "commission": 0.04,
                "commissionAsset": "USDT",
                "maker": False,
                "time": 1_700_000_121_000,
            },
        })
        await _wait_until(lambda: session.user_stream_status["cursor"] == 1)
        view = session.order_gateway.get("stream-order")
        assert view is not None
        assert view.status is OrderStatus.FILLED
        assert len(session.order_gateway.fills("stream-order")) == 1
        assert session.user_stream_status["state"] == "healthy"

        await connection.messages.put({
            "schemaVersion": 1,
            "eventType": "ACCOUNT_UPDATE",
            "eventTimeMs": 1_700_000_122_000,
            "transactionTimeMs": 1_700_000_122_000,
            "account": {"reason": "ORDER", "balances": [], "positions": []},
        })
        await _wait_until(lambda: session.user_stream_status["cursor"] == 2)
        assert session.user_stream_status["state"] == "reconciling"
        blocked = session.order_gateway.place(
            _intent("account-gap-blocked"),
            now=1_700_000_122,
            reference_price=101.0,
        )
        assert blocked.accepted is False
        assert session.order_gateway.external_blocking_reason == (
            "user-stream-reconcile-required"
        )

        records = LiveEventLog(
            tmp_path / "events.jsonl",
            fsync=False,
        ).records()
        stream_records = [
            item for item in records if item["eventType"] == "venue.user_stream"
        ]
        assert [item["sourceSequence"] for item in stream_records] == [1, 2]
        assert not any("listenKey" in str(item) for item in stream_records)
        await session.stop_user_stream()

    asyncio.run(scenario())


def test_user_stream_checkpoint_restores_cursor_but_not_health(tmp_path):
    async def scenario() -> None:
        event_log_path = tmp_path / "events.jsonl"
        checkpoint_path = tmp_path / "checkpoint.json"
        first_connection = FakeUserStreamConnection()
        first = LiveRuntimeSession(
            "BTCUSDT",
            adapter=StreamAdapter(first_connection),
            reconcile_venue=True,
            enable_user_stream=True,
            event_log_path=event_log_path,
            event_log_fsync=False,
        )
        await first.start_user_stream()
        await _wait_until(
            lambda: first.user_stream_status["state"] == "reconciling"
        )
        await first.sync()
        await first_connection.messages.put({
            "schemaVersion": 1,
            "eventType": "ACCOUNT_UPDATE",
            "eventTimeMs": 1_700_000_123_000,
            "transactionTimeMs": 1_700_000_123_000,
            "account": {"reason": "ORDER", "balances": [], "positions": []},
        })
        await _wait_until(lambda: first.user_stream_status["cursor"] == 1)
        await first.sync()
        first.save_checkpoint(checkpoint_path, Strategy())
        await first.stop_user_stream()

        second_connection = FakeUserStreamConnection()
        restored = LiveRuntimeSession(
            "BTCUSDT",
            adapter=StreamAdapter(second_connection),
            reconcile_venue=True,
            enable_user_stream=True,
            event_log_path=event_log_path,
            event_log_fsync=False,
        )
        restored.load_checkpoint(checkpoint_path, Strategy())
        assert restored.user_stream_status["cursor"] == 1
        assert restored.user_stream_status["state"] == "stopped"
        assert restored.order_gateway.external_blocking_reason == "user-stream-stopped"

        await restored.start_user_stream()
        await _wait_until(
            lambda: restored.user_stream_status["state"] == "reconciling"
        )
        await restored.sync()
        assert restored.user_stream_status["state"] == "healthy"
        assert restored.order_gateway.restart_reconcile_required is False
        await restored.stop_user_stream()

    asyncio.run(scenario())


def test_user_stream_rejects_credential_material_without_logging_it(tmp_path):
    async def scenario() -> None:
        first = FakeUserStreamConnection()
        second = FakeUserStreamConnection()
        adapter = StreamAdapter(first, second)
        session = LiveRuntimeSession(
            "BTCUSDT",
            adapter=adapter,
            reconcile_venue=True,
            enable_user_stream=True,
            user_stream_reconnect_seconds=0.001,
            event_log_path=tmp_path / "events.jsonl",
            event_log_fsync=False,
        )
        await session.start_user_stream()
        await _wait_until(
            lambda: session.user_stream_status["state"] == "reconciling"
        )
        await session.sync()
        await first.messages.put({
            "schemaVersion": 1,
            "eventType": "UNSUPPORTED",
            "eventTimeMs": 1_700_000_124_000,
            "transactionTimeMs": 1_700_000_124_000,
            "payload": {"listenKey": "never-persist-this"},
        })
        await _wait_until(lambda: adapter.open_calls == 2)
        await session.stop_user_stream()

        raw = (tmp_path / "events.jsonl").read_text(encoding="utf-8")
        assert "never-persist-this" not in raw
        assert "listenKey" not in raw
        assert "ValueError" in raw

    asyncio.run(scenario())


def test_demo_soak_can_require_user_stream_without_write_capability(tmp_path):
    async def scenario() -> None:
        connection = FakeUserStreamConnection()
        adapter = StreamAdapter(connection)
        summary = await run_demo_soak(
            duration_seconds=60,
            poll_seconds=0,
            output_dir=tmp_path,
            adapter=adapter,
            max_cycles=2,
            event_log_fsync=False,
            enable_user_stream=True,
        )

        assert summary["passed"] is True
        assert summary["writesEnabled"] is False
        assert summary["userStreamEnabled"] is True
        assert summary["userStreamStatus"]["state"] == "healthy"
        assert adapter.placed == []
        assert connection.closed is True

    asyncio.run(scenario())


def test_live_order_session_requires_user_stream_adapter(tmp_path):
    adapter = StreamAdapter()
    adapter.open_user_stream = None

    with pytest.raises(TypeError, match="open_user_stream"):
        LiveRuntimeSession(
            "BTCUSDT",
            environment="live",
            allow_orders=True,
            adapter=adapter,
            event_log_path=tmp_path / "events.jsonl",
            event_log_fsync=False,
        )


def test_sync_failure_event_identifies_component_without_error_message(tmp_path):
    async def scenario() -> None:
        adapter = StreamAdapter()

        async def fail_mark_price(*, symbol):
            raise RuntimeError("credential-like-detail-must-not-be-audited")

        adapter.mark_price = fail_mark_price
        session = LiveRuntimeSession(
            "BTCUSDT",
            adapter=adapter,
            reconcile_venue=True,
            event_log_path=tmp_path / "events.jsonl",
            event_log_fsync=False,
        )
        with pytest.raises(RuntimeError, match="credential-like-detail"):
            await session.step(object())

        events = LiveEventLog(
            tmp_path / "events.jsonl",
            fsync=False,
        ).records()
        failure = next(
            item for item in events if item["eventType"] == "venue.sync_failed"
        )
        assert failure["payload"] == {
            "failures": [{
                "component": "market.mark_price",
                "errorType": "RuntimeError",
            }]
        }
        assert "credential-like-detail" not in str(events)
        alert = next(
            item for item in events if item["eventType"] == "system.alert"
        )
        assert alert["payload"]["details"] == {"errorType": "RuntimeError"}

    asyncio.run(scenario())


def test_binance_user_stream_normalizer_maps_order_trade_and_hides_listen_key():
    event = normalize_futures_user_stream_event({
        "e": "ORDER_TRADE_UPDATE",
        "E": 1_700_000_100_000,
        "T": 1_700_000_100_001,
        "o": {
            "s": "BTCUSDT",
            "c": "client-1",
            "S": "BUY",
            "o": "LIMIT",
            "f": "GTC",
            "q": "0.5",
            "p": "100",
            "ap": "101",
            "x": "TRADE",
            "X": "FILLED",
            "i": 42,
            "l": "0.5",
            "z": "0.5",
            "L": "101",
            "N": "USDT",
            "n": "0.02",
            "T": 1_700_000_100_001,
            "t": 9,
            "m": False,
            "R": False,
            "ps": "BOTH",
            "rp": "1.5",
        },
    })

    assert event["eventType"] == "ORDER_TRADE_UPDATE"
    assert event["order"]["orderId"] == 42
    assert event["order"]["executedQuantity"] == 0.5
    assert event["trade"]["id"] == 9
    assert event["trade"]["quantity"] == 0.5
    assert "raw" not in event["order"]
    assert "raw" not in event["trade"]

    expired = normalize_futures_user_stream_event({
        "e": "listenKeyExpired",
        "E": 1_700_000_100_002,
        "listenKey": "must-not-escape",
    })
    assert expired == {
        "schemaVersion": 1,
        "eventType": "LISTENKEYEXPIRED",
        "eventTimeMs": 1_700_000_100_002,
        "transactionTimeMs": None,
        "expired": True,
    }


def test_binance_demo_user_stream_uses_demo_url_and_closes_key(monkeypatch):
    async def scenario() -> None:
        observed: dict[str, Any] = {"closed": 0}

        class WebSocket:
            async def recv(self):
                return '{"e":"ACCOUNT_UPDATE","E":1,"a":{"B":[],"P":[]}}'

            async def close(self):
                observed["websocketClosed"] = True

        async def connect(url, **kwargs):
            observed["url"] = url
            observed["kwargs"] = kwargs
            return WebSocket()

        monkeypatch.setattr(
            FuturesExchangeAdapter,
            "start_user_data_stream",
            lambda self: "demo-listen-key",
        )
        monkeypatch.setattr(
            FuturesExchangeAdapter,
            "close_user_data_stream",
            lambda self: observed.__setitem__("closed", observed["closed"] + 1),
        )
        monkeypatch.setattr("liang.futures_adapter.websockets.connect", connect)

        adapter = FuturesExchangeAdapter(environment="demo")
        connection = await adapter.open_user_stream(keepalive_seconds=60)
        event = await connection.receive()
        assert event["eventType"] == "ACCOUNT_UPDATE"
        assert observed["url"] == (
            "wss://demo-fstream.binance.com/ws/demo-listen-key"
        )
        assert observed["kwargs"]["proxy"] is None
        await connection.close()
        assert observed["closed"] == 1
        assert observed["websocketClosed"] is True

    asyncio.run(scenario())


def test_binance_user_stream_connection_failure_hides_listen_key(monkeypatch):
    async def scenario() -> None:
        closed = 0

        async def connect(url, **_kwargs):
            raise RuntimeError(f"cannot connect to {url}")

        def close_stream(_self):
            nonlocal closed
            closed += 1

        monkeypatch.setattr(
            FuturesExchangeAdapter,
            "start_user_data_stream",
            lambda self: "credential-like-listen-key",
        )
        monkeypatch.setattr(
            FuturesExchangeAdapter,
            "close_user_data_stream",
            close_stream,
        )
        monkeypatch.setattr("liang.futures_adapter.websockets.connect", connect)

        adapter = FuturesExchangeAdapter(environment="demo")
        with pytest.raises(RuntimeError, match="endpoints are unavailable") as caught:
            await adapter.open_user_stream()

        assert caught.value.__cause__ is None
        assert "credential-like-listen-key" not in str(caught.value)
        assert closed == 1

    asyncio.run(scenario())
