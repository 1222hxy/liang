from __future__ import annotations

import asyncio
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from liang.backtest.engine.runtime.live.event_log import LiveEventLog
from liang.backtest.engine.runtime.live.order_soak import (
    DEMO_ORDER_SOAK_CONFIRMATION,
    run_demo_order_soak,
)
from liang.risk import InstrumentTradingRules


class BlockingUserStream:
    def __init__(self) -> None:
        self.messages: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.closed = False

    async def receive(self) -> dict[str, Any]:
        return await self.messages.get()

    async def close(self) -> None:
        self.closed = True


class OrderSoakAdapter:
    environment = "demo"

    def __init__(
        self,
        *,
        position_quantity: float = 0.0,
        fail_first_close: bool = False,
        fail_mark_calls: set[int] | None = None,
        margin_mode: str = "cross",
        leverage: float = 1.0,
    ) -> None:
        self.position_quantity = position_quantity
        self.fail_first_close = fail_first_close
        self.fail_mark_calls = set(fail_mark_calls or ())
        self.mark_calls = 0
        self.margin_mode = margin_mode
        self.leverage = leverage
        self.close_attempts = 0
        self.next_order_id = 100
        self.next_trade_id = 1000
        self.orders: list[dict[str, Any]] = []
        self.trade_rows: list[dict[str, Any]] = []
        self.placed: list[dict[str, Any]] = []
        self.cancel_all_calls = 0
        self.connection = BlockingUserStream()

    async def open_user_stream(self) -> BlockingUserStream:
        return self.connection

    async def instrument_trading_rules(
        self,
        *,
        symbol: str,
    ) -> InstrumentTradingRules:
        assert symbol == "BTCUSDT"
        return InstrumentTradingRules(
            contract_multiplier=Decimal(1),
            quantity_step=Decimal("0.001"),
            minimum_quantity=Decimal("0.001"),
            minimum_notional_amount=Decimal(5),
        )

    def position_configuration(self, *, symbol: str):
        assert symbol == "BTCUSDT"
        return {
            "symbol": symbol,
            "marginType": self.margin_mode,
            "leverage": self.leverage,
        }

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
        self.mark_calls += 1
        if self.mark_calls in self.fail_mark_calls:
            raise TimeoutError("controlled transient mark timeout")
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
        if abs(self.position_quantity) <= 1e-12:
            return []
        return [{
            "symbol": "BTCUSDT",
            "positionSide": "BOTH",
            "positionAmt": str(self.position_quantity),
            "entryPrice": "100",
            "markPrice": "100",
            "notional": str(self.position_quantity * 100),
            "unrealizedProfit": "0",
            "leverage": str(self.leverage),
            "marginType": self.margin_mode,
            "initialMargin": "0",
            "maintMargin": "0",
            "updateTime": 1_700_000_120_000,
        }]

    def position_mode(self):
        return {"dualSidePosition": False}

    def open_orders(self, *, symbol: str | None = None):
        del symbol
        return []

    def order_history(self, *, symbol: str, limit: int = 100):
        assert symbol == "BTCUSDT"
        assert limit == 100
        return list(self.orders)

    def trades(self, *, symbol: str, limit: int = 100):
        assert symbol == "BTCUSDT"
        assert limit == 100
        return list(self.trade_rows)

    def place_order(self, payload: dict[str, Any]):
        self.placed.append(dict(payload))
        reducing = payload.get("reduce_only") == "true"
        if reducing:
            self.close_attempts += 1
            if self.fail_first_close and self.close_attempts == 1:
                raise TimeoutError("credential-like-close-detail")
        quantity = float(payload["quantity"])
        side = str(payload["side"])
        if reducing:
            self.position_quantity = 0.0
        else:
            self.position_quantity += quantity if side == "BUY" else -quantity
        self.next_order_id += 1
        self.next_trade_id += 1
        order = {
            "orderId": self.next_order_id,
            "clientOrderId": payload["new_client_order_id"],
            "symbol": payload["symbol"],
            "side": side,
            "type": payload["type"],
            "positionSide": payload["position_side"],
            "status": "FILLED",
            "origQty": str(quantity),
            "executedQty": str(quantity),
            "reduceOnly": reducing,
            "updateTime": 1_700_000_120_000 + self.next_order_id,
        }
        self.orders.append(order)
        self.trade_rows.append({
            "id": self.next_trade_id,
            "orderId": self.next_order_id,
            "symbol": payload["symbol"],
            "side": side,
            "price": 100.0,
            "quantity": quantity,
            "quoteQuantity": quantity * 100.0,
            "commission": 0.01,
            "maker": False,
            "time": 1_700_000_120_000 + self.next_trade_id,
        })
        return dict(order)

    def cancel_order(self, **_kwargs):
        return {"status": "CANCELED"}

    def cancel_all_orders(self, **_kwargs):
        self.cancel_all_calls += 1
        return {"code": 200}


def _run(tmp_path: Path, adapter: OrderSoakAdapter, **kwargs: Any):
    return asyncio.run(run_demo_order_soak(
        confirmation=DEMO_ORDER_SOAK_CONFIRMATION,
        duration_seconds=60,
        poll_seconds=kwargs.pop("poll_seconds", 0),
        cycle_interval_seconds=kwargs.pop("cycle_interval_seconds", 0),
        state_timeout_seconds=0.05,
        sync_timeout_seconds=1,
        max_order_notional=10,
        output_dir=tmp_path,
        adapter=adapter,
        max_cycles=kwargs.pop("max_cycles", 1),
        event_log_fsync=False,
        sleep=kwargs.pop("sleep", asyncio.sleep),
        **kwargs,
    ))


def test_demo_order_soak_runs_bounded_open_and_close_cycles(tmp_path):
    adapter = OrderSoakAdapter()

    summary = _run(tmp_path, adapter, max_cycles=2)

    assert summary["passed"] is True
    assert summary["environment"] == "demo"
    assert summary["marginMode"] == "cross"
    assert summary["leverage"] == 1.0
    assert summary["liveEnabled"] is False
    assert summary["cycles"] == 2
    assert summary["submittedOrders"] == 4
    assert summary["endingPositionCount"] == 0
    assert summary["endingActiveOrders"] == 0
    assert summary["endingUnknownOrders"] == 0
    assert Decimal(summary["endingReservedRiskAmount"]) == 0
    assert len(adapter.placed) == 4
    assert [row.get("reduce_only") for row in adapter.placed] == [
        None,
        "true",
        None,
        "true",
    ]
    assert all("close_position" not in row for row in adapter.placed)
    assert adapter.connection.closed is True
    event_types = {
        item["eventType"]
        for item in LiveEventLog(summary["eventLog"], fsync=False).records()
    }
    assert {
        "soak.order_cycle_started",
        "soak.order_cycle_completed",
        "soak.order_completed",
        "venue.user_stream_state",
    } <= event_types


def test_demo_order_soak_refuses_nonempty_account_without_writes(tmp_path):
    adapter = OrderSoakAdapter(position_quantity=0.1)

    summary = _run(tmp_path, adapter)

    assert summary["passed"] is False
    assert summary["failureType"] == "DemoOrderSoakError"
    assert summary["submittedOrders"] == 0
    assert summary["cleanup"]["attempted"] is False
    assert adapter.placed == []
    assert adapter.position_quantity == 0.1


def test_demo_order_soak_cleans_up_after_uncertain_close(tmp_path):
    adapter = OrderSoakAdapter(fail_first_close=True)

    summary = _run(tmp_path, adapter)

    assert summary["passed"] is False
    assert summary["failureType"] == "DemoOrderSoakError"
    assert summary["cleanup"]["attempted"] is True
    assert summary["cleanup"]["closeAttempted"] is True
    assert summary["cleanup"]["succeeded"] is True
    assert summary["endingPositionCount"] == 0
    assert summary["endingActiveOrders"] == 0
    assert adapter.cancel_all_calls == 1
    assert adapter.close_attempts == 2
    raw = Path(summary["eventLog"]).read_text(encoding="utf-8")
    assert "credential-like-close-detail" not in raw


def test_demo_order_soak_recovers_transient_sync_failure_in_flight(tmp_path):
    adapter = OrderSoakAdapter(fail_mark_calls={2})

    summary = _run(tmp_path, adapter)

    assert summary["passed"] is True
    assert summary["cycles"] == 1
    assert summary["transientSyncFailures"] == 1
    assert summary["transientSyncFailureTypes"] == ["TimeoutError"]
    assert summary["endingPositionCount"] == 0
    assert summary["endingActiveOrders"] == 0


def test_demo_order_soak_throttles_idle_recovery_after_target_time(tmp_path):
    adapter = OrderSoakAdapter(fail_mark_calls={4})
    sleeps: list[float] = []

    async def recording_sleep(delay: float) -> None:
        sleeps.append(delay)
        await asyncio.sleep(delay)

    summary = _run(
        tmp_path,
        adapter,
        max_cycles=2,
        cycle_interval_seconds=0.001,
        poll_seconds=0.01,
        sleep=recording_sleep,
    )

    assert summary["passed"] is True
    assert summary["transientSyncFailures"] == 1
    assert sleeps[3] == pytest.approx(0.01)


def test_demo_order_soak_uses_existing_isolated_leverage_config(tmp_path):
    adapter = OrderSoakAdapter(margin_mode="isolated", leverage=5.0)

    summary = _run(tmp_path, adapter)

    assert summary["passed"] is True
    assert summary["marginMode"] == "isolated"
    assert summary["leverage"] == 5.0
    assert summary["endingPositionCount"] == 0


def test_demo_order_soak_confirmation_and_mode_fail_before_network(tmp_path):
    adapter = OrderSoakAdapter()
    with pytest.raises(ValueError, match="confirmation"):
        asyncio.run(run_demo_order_soak(
            confirmation="wrong",
            output_dir=tmp_path,
            adapter=adapter,
        ))
    assert adapter.placed == []

    adapter.environment = "live"
    with pytest.raises(ValueError, match="demo-mode"):
        asyncio.run(run_demo_order_soak(
            confirmation=DEMO_ORDER_SOAK_CONFIRMATION,
            output_dir=tmp_path,
            adapter=adapter,
        ))
    assert adapter.placed == []


def test_demo_order_soak_enforces_hard_notional_limit(tmp_path):
    with pytest.raises(ValueError, match="hard limit"):
        asyncio.run(run_demo_order_soak(
            confirmation=DEMO_ORDER_SOAK_CONFIRMATION,
            max_order_notional=501,
            output_dir=tmp_path,
            adapter=OrderSoakAdapter(),
        ))
