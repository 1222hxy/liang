"""Offline tests for the live/demo strategy-context runtime (``runtime/live``).

A ``FakeAdapter`` stands in for ``FuturesExchangeAdapter`` so nothing hits the
network: it serves canned klines/mark/account/positions and records any order
submission. This verifies the ctx.* mapping, the dry-run/submit gate, and the
sync→on_bar drive loop entirely offline.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal
import time
from typing import Any

import pytest

from liang.backtest.engine.runtime.live import (
    LiveEventLogError,
    LiveOrderGateway,
    LiveRuntimeSession,
    account_view_from_dict,
    intent_to_futures_payload,
    position_view_from_dict,
)
from liang.backtest.engine.runtime.types import OrderIntent, OrderStatus
from liang.futures_adapter import instrument_trading_rules_from_exchange_info
from liang.risk import ClipPolicy, InstrumentTradingRules


_UNSET = object()


def _bars(n: int, start: float = 100.0) -> list[list[Any]]:
    """n raw Binance-style kline rows, close rising by 1 each bar (ms times)."""
    rows = []
    for i in range(n):
        t = (1_700_000_000 + i * 60) * 1000
        c = start + i
        rows.append([t, c - 0.5, c + 1, c - 1, c, 10.0, t + 59_999, 0, 0, 0, 0, 0])
    return rows


class FakeAdapter:
    """Duck-typed stand-in for FuturesExchangeAdapter (offline)."""

    def __init__(self, *, klines_rows, mark=61000.0, funding=0.0001,
                 mark_time=None, account=None, positions=None,
                 trading_rules=None,
                 dual_side_position=False,
                 open_orders=None, order_history=None, trades=None,
                 place_response=None, cancel_response=None,
                 cancel_all_response=_UNSET, place_error=None, cancel_error=None,
                 cancel_all_error=None, mark_error=None) -> None:
        # klines()/mark_price() map raw rows the way the real adapter does.
        from liang.futures_adapter import normalize_futures_kline_bar
        self._bars = [normalize_futures_kline_bar(r) for r in klines_rows]
        self._mark = mark
        self._funding = funding
        self._mark_time = mark_time
        self._account = account or {}
        self._positions = positions or []
        self._trading_rules = trading_rules or InstrumentTradingRules(
            contract_multiplier=Decimal(1),
            quantity_step=Decimal("0.00001"),
            minimum_quantity=Decimal("0.00001"),
            minimum_notional_amount=Decimal("0.00000001"),
        )
        self._position_mode = {"dualSidePosition": dual_side_position}
        self._open_orders = open_orders or []
        self._order_history = order_history or []
        self._trades = trades or []
        self._place_response = (
            {"orderId": 999, "status": "NEW"}
            if place_response is None
            else place_response
        )
        self._cancel_response = (
            {"orderId": 999, "status": "CANCELED"}
            if cancel_response is None
            else cancel_response
        )
        self._cancel_all_response = (
            {"code": 200, "msg": "success"}
            if cancel_all_response is _UNSET
            else cancel_all_response
        )
        self._place_error = place_error
        self._cancel_error = cancel_error
        self._cancel_all_error = cancel_all_error
        self._mark_error = mark_error
        self.placed: list[dict[str, Any]] = []
        self.canceled: list[dict[str, Any]] = []
        self.cancel_all_calls: list[dict[str, Any]] = []
        self.position_symbols: list[str | None] = []
        self.open_order_symbols: list[str | None] = []
        self.kline_calls = 0
        self.trading_rule_calls = 0

    async def instrument_trading_rules(self, *, symbol):
        self.trading_rule_calls += 1
        return self._trading_rules

    def cached_instrument_trading_rules(self, *, symbol):
        return self._trading_rules

    async def klines(self, *, symbol, interval, limit=500):
        self.kline_calls += 1
        return list(self._bars)

    async def mark_price(self, *, symbol):
        if self._mark_error is not None:
            raise self._mark_error
        payload = {
            "symbol": symbol,
            "markPrice": self._mark,
            "lastFundingRate": self._funding,
        }
        if self._mark_time is not None:
            payload["time"] = self._mark_time
        return payload

    def account(self):
        return self._account

    def positions(self, *, symbol=None):
        self.position_symbols.append(symbol)
        return list(self._positions)

    def position_mode(self):
        return dict(self._position_mode)

    def open_orders(self, *, symbol=None):
        self.open_order_symbols.append(symbol)
        return list(self._open_orders)

    def order_history(self, *, symbol, limit=100):
        return list(self._order_history)

    def trades(self, *, symbol, limit=100):
        return list(self._trades)

    def place_order(self, payload):
        self.placed.append(payload)
        if self._place_error is not None:
            raise self._place_error
        return self._place_response

    def cancel_order(self, *, symbol, order_id, recv_window=None):
        self.canceled.append({"symbol": symbol, "order_id": order_id})
        if self._cancel_error is not None:
            raise self._cancel_error
        return self._cancel_response

    def cancel_all_orders(self, *, symbol, recv_window=None):
        self.cancel_all_calls.append({"symbol": symbol})
        if self._cancel_all_error is not None:
            raise self._cancel_all_error
        return self._cancel_all_response


# ─── Pure mappers ────────────────────────────────────────────────────────────


def test_account_view_from_dict_maps_equity_and_fees():
    view = account_view_from_dict(
        {
            "totalMarginBalance": "1050",
            "totalWalletBalance": "1000",
            "availableBalance": "900",
            "totalInitialMargin": "100",
            "totalMaintMargin": "20",
            "totalUnrealizedProfit": "50",
            "assets": [{"asset": "USDT", "walletBalance": "1000", "availableBalance": "900", "marginBalance": "1050"}],
        },
        fee_maker=0.0002, fee_taker=0.0004,
    )
    assert view.account_type == "USDM_FUTURES"
    assert view.equity == 1050.0
    assert view.available_balance == 900.0
    assert view.unrealized_pnl == 50.0
    assert view.fee_taker == 0.0004
    assert view.balances[0].asset == "USDT"
    assert view.balances[0].locked == 100.0  # wallet - available


def test_position_view_from_dict_keeps_sign_and_liq():
    view = position_view_from_dict(
        {
            "symbol": "BTCUSDT", "positionSide": "SHORT", "positionAmt": "-0.5",
            "entryPrice": "60000", "markPrice": "59000", "notional": "-29500",
            "unrealizedProfit": "500", "leverage": "10", "marginType": "isolated",
            "liquidationPrice": "66000", "breakEvenPrice": "60050", "updateTime": 123,
        }
    )
    assert view.qty == -0.5
    assert view.position_side == "SHORT"
    assert view.liquidation_price == 66000.0
    assert view.break_even_price == 60050
    assert view.kind == "futures"


def test_futures_adapter_normalizes_instrument_trading_rules():
    rules = instrument_trading_rules_from_exchange_info(
        {
            "symbols": [{
                "symbol": "BTCUSDT",
                "filters": [
                    {"filterType": "LOT_SIZE", "stepSize": "0.001", "minQty": "0.002"},
                    {"filterType": "MIN_NOTIONAL", "notional": "5"},
                ],
            }],
        },
        symbol="btcusdt",
    )

    assert rules.quantity_step == Decimal("0.001")
    assert rules.minimum_quantity == Decimal("0.002")
    assert rules.minimum_notional_amount == Decimal("5")


# ─── intent → payload ────────────────────────────────────────────────────────


def test_intent_to_payload_market():
    p = intent_to_futures_payload(OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=0.3))
    assert p == {"symbol": "BTCUSDT", "side": "BUY", "type": "MARKET", "position_side": "BOTH", "quantity": 0.3}


def test_intent_to_payload_limit_requires_price():
    try:
        intent_to_futures_payload(OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT", quantity=1))
    except ValueError as exc:
        assert "price" in str(exc).lower()
    else:  # pragma: no cover
        raise AssertionError("expected ValueError")


def test_intent_to_payload_market_close_uses_explicit_reduce_only_quantity():
    p = intent_to_futures_payload(OrderIntent(
        symbol="BTCUSDT", side="SELL", type="MARKET", quantity=0.5,
        close_position=True, position_side="LONG",
    ))
    assert p["quantity"] == 0.5
    assert p["reduce_only"] == "true"
    assert "close_position" not in p


def test_intent_to_payload_market_close_requires_resolved_quantity():
    with pytest.raises(ValueError, match="invalid-quantity"):
        intent_to_futures_payload(OrderIntent(
            symbol="BTCUSDT", side="SELL", type="MARKET",
            close_position=True, position_side="LONG",
        ))


def test_live_payload_capability_does_not_expand_to_trailing_stop():
    with pytest.raises(ValueError, match="unsupported-type"):
        intent_to_futures_payload(OrderIntent(
            symbol="BTCUSDT",
            side="SELL",
            type="TRAILING_STOP_MARKET",
            quantity=0.3,
            callback_rate=1.0,
        ))


# ─── LiveOrderGateway dry-run / submit gate ──────────────────────────────────


def test_gateway_dry_run_does_not_submit():
    adapter = FakeAdapter(klines_rows=_bars(3))
    gw = LiveOrderGateway(adapter, "BTCUSDT", dry_run=True)
    ticket = gw.place(
        OrderIntent(symbol="btcusdt", side="buy", type="market", quantity=0.2),
        now=1,
    )
    assert ticket.accepted
    assert ticket.status == OrderStatus.ACCEPTED
    assert (ticket.symbol, ticket.side, ticket.type) == ("BTCUSDT", "BUY", "MARKET")
    view = gw.get(ticket.client_order_id)
    assert view is not None
    assert (view.symbol, view.side, view.type) == ("BTCUSDT", "BUY", "MARKET")
    assert ticket.venue_order_id is None
    assert adapter.placed == []          # nothing sent
    assert gw.open_order_count() == 1
    assert gw._adapter is None           # no venue write capability is script-reachable


def test_gateway_allow_orders_submits_once():
    adapter = FakeAdapter(klines_rows=_bars(3))
    gw = LiveOrderGateway(adapter, "BTCUSDT", dry_run=False)
    ticket = gw.place(
        OrderIntent(
            symbol="btcusdt",
            side="buy",
            type="market",
            quantity=0.2,
            position_side="long",
        ),
        now=1,
    )
    assert ticket.accepted
    assert ticket.venue_order_id == "999"
    assert len(adapter.placed) == 1
    assert adapter.placed[0] == {
        "symbol": "BTCUSDT",
        "side": "BUY",
        "type": "MARKET",
        "position_side": "LONG",
        "quantity": 0.2,
        "new_client_order_id": "rt-000001",
    }


def test_immediate_fill_blocks_followup_until_position_snapshot_absorbs_it():
    adapter = FakeAdapter(
        klines_rows=_bars(3),
        place_response={
            "orderId": 999,
            "status": "FILLED",
            "quantity": 10.0,
            "executedQuantity": 10.0,
            "updateTime": 2,
        },
    )
    gateway = LiveOrderGateway(adapter, "BTCUSDT", dry_run=False)
    account = account_view_from_dict({
        "totalMarginBalance": "1000",
        "totalWalletBalance": "1000",
        "availableBalance": "1000",
    })
    gateway.update_risk_snapshot(account, [], position_configs=[])

    first = gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=10.0),
        now=1,
        reference_price=100.0,
    )
    blocked = gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=1.0),
        now=1,
        reference_price=100.0,
    )

    assert first.status is OrderStatus.FILLED
    assert blocked.accepted is False
    assert blocked.reject_reason == "position-snapshot-stale-after-fill"
    assert len(adapter.placed) == 1

    position = position_view_from_dict({
        "symbol": "BTCUSDT",
        "positionSide": "BOTH",
        "positionAmt": "10",
        "entryPrice": "100",
        "markPrice": "100",
        "notional": "1000",
        "unrealizedProfit": "0",
        "leverage": "1",
        "marginType": "cross",
        "updateTime": 3,
    })
    gateway.update_risk_snapshot(account, [position], position_configs=[position])
    adapter._place_response = {"orderId": 1000, "status": "NEW"}
    reducing = gateway.place(
        OrderIntent(symbol="BTCUSDT", side="SELL", quantity=1.0),
        now=3,
        reference_price=100.0,
    )

    assert reducing.accepted is True
    assert len(adapter.placed) == 2


def test_gateway_rejects_bad_intent_without_submitting():
    adapter = FakeAdapter(klines_rows=_bars(3))
    gw = LiveOrderGateway(adapter, "BTCUSDT", dry_run=False)
    ticket = gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT", quantity=1), now=1)
    assert not ticket.accepted
    assert ticket.status == OrderStatus.REJECTED
    assert adapter.placed == []


def test_gateway_preserves_zero_order_id_and_cancels_real_order():
    adapter = FakeAdapter(
        klines_rows=_bars(3),
        place_response={"orderId": 0, "status": "NEW"},
        cancel_response={"orderId": 0, "status": "CANCELED"},
    )
    gateway = LiveOrderGateway(adapter, "BTCUSDT", dry_run=False)
    ticket = gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=0.2),
        now=1,
    )

    assert ticket.venue_order_id == "0"
    assert ticket.status is OrderStatus.WORKING
    assert gateway.cancel(ticket.client_order_id, now=2)
    assert adapter.canceled == [{"symbol": "BTCUSDT", "order_id": 0}]
    assert gateway.get(ticket.client_order_id).status is OrderStatus.CANCELED


def test_gateway_missing_venue_id_never_reports_fake_cancel_success():
    adapter = FakeAdapter(
        klines_rows=_bars(3),
        place_response={"status": "NEW"},
    )
    gateway = LiveOrderGateway(adapter, "BTCUSDT", dry_run=False)
    ticket = gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=0.2),
        now=1,
    )

    assert ticket.accepted
    assert ticket.status is OrderStatus.UNKNOWN
    assert gateway.open_order_count() == 1
    assert not gateway.cancel(ticket.client_order_id, now=2)
    assert adapter.canceled == []
    assert gateway.get(ticket.client_order_id).status is OrderStatus.UNKNOWN


def test_gateway_cancel_without_explicit_venue_status_fails_closed():
    adapter = FakeAdapter(
        klines_rows=_bars(3),
        cancel_response={"orderId": 999},
    )
    gateway = LiveOrderGateway(adapter, "BTCUSDT", dry_run=False)
    ticket = gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=0.2),
        now=1,
    )

    assert not gateway.cancel(ticket.client_order_id, now=2)
    assert gateway.get(ticket.client_order_id).status is OrderStatus.UNKNOWN
    assert gateway.open_order_count() == 1


def test_gateway_duplicate_client_id_does_not_overwrite_canonical_order():
    adapter = FakeAdapter(klines_rows=_bars(3))
    gateway = LiveOrderGateway(adapter, "BTCUSDT", dry_run=True)
    first = gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="BUY",
            type="MARKET",
            quantity=0.2,
            client_order_id="same-id",
        ),
        now=1,
    )
    duplicate = gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="SELL",
            type="MARKET",
            quantity=0.3,
            client_order_id="same-id",
        ),
        now=2,
    )

    assert first.accepted
    assert not duplicate.accepted
    assert duplicate.reject_reason == "duplicate-client-order-id"
    canonical = gateway.get("same-id")
    assert canonical.engine_order_id == first.engine_order_id
    assert canonical.side == "BUY"
    assert canonical.orig_qty == 0.2
    assert gateway.open_order_count() == 1


def test_gateway_transport_error_stays_unknown_and_auditable():
    adapter = FakeAdapter(
        klines_rows=_bars(3),
        place_error=TimeoutError("timeout after send"),
    )
    gateway = LiveOrderGateway(adapter, "BTCUSDT", dry_run=False)
    ticket = gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=0.2),
        now=1,
    )

    assert ticket.accepted
    assert ticket.status is OrderStatus.UNKNOWN
    assert gateway.open_order_count() == 1
    assert gateway.submitted[0]["status"] == "UNKNOWN"
    assert gateway.submitted[0]["error"] == "TimeoutError"
    assert "timeout after send" not in str(gateway.submitted)
    assert gateway.events[-1].event_type == "UNKNOWN"


def test_gateway_reads_sdk_style_response_data_object():
    class Data:
        order_id = 0
        status = "NEW"
        orig_qty = "0.2"
        executed_qty = "0"

    class Response:
        status = 200

        def data(self):
            return Data()

    adapter = FakeAdapter(klines_rows=_bars(3), place_response=Response())
    gateway = LiveOrderGateway(adapter, "BTCUSDT", dry_run=False)
    ticket = gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=0.2),
        now=1,
    )

    assert ticket.venue_order_id == "0"
    assert ticket.status is OrderStatus.WORKING
    assert gateway.get(ticket.client_order_id).orig_qty == 0.2


def test_gateway_reconcile_updates_status_and_deduplicates_fills():
    adapter = FakeAdapter(klines_rows=_bars(3))
    gateway = LiveOrderGateway(adapter, "BTCUSDT", dry_run=False)
    ticket = gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="BUY",
            type="MARKET",
            quantity=0.2,
            client_order_id="reconcile-me",
        ),
        now=1,
    )
    partial_row = {
        "orderId": 999,
        "clientOrderId": "reconcile-me",
        "status": "PARTIALLY_FILLED",
        "quantity": 0.2,
        "executedQuantity": 0.1,
        "updateTime": 2,
    }
    first_trade = {
        "id": 10,
        "orderId": 999,
        "symbol": "BTCUSDT",
        "side": "BUY",
        "price": 100.0,
        "quantity": 0.1,
        "commission": 0.004,
        "maker": False,
        "time": 2_000,
    }

    result = gateway.reconcile(
        open_orders=[partial_row],
        order_history=[],
        trades=[first_trade],
        now=2,
    )
    view = gateway.get(ticket.client_order_id)
    assert result == {"updatedOrders": 1, "newFills": 1, "unresolvedOrders": 0}
    assert view.status is OrderStatus.PARTIALLY_FILLED
    assert view.executed_qty == 0.1
    assert len(gateway.fills(ticket.client_order_id)) == 1

    repeated = gateway.reconcile(
        open_orders=[partial_row],
        order_history=[],
        trades=[first_trade],
        now=3,
    )
    assert repeated["newFills"] == 0
    assert len(gateway.fills(ticket.client_order_id)) == 1

    filled_row = {
        **partial_row,
        "status": "FILLED",
        "executedQuantity": 0.2,
        "updateTime": 4,
    }
    second_trade = {
        **first_trade,
        "id": 11,
        "quantity": 0.1,
        "time": 4_000,
    }
    gateway.reconcile(
        open_orders=[],
        order_history=[filled_row],
        trades=[first_trade, second_trade],
        now=4,
    )
    assert view.status is OrderStatus.FILLED
    assert view.executed_qty == 0.2
    assert gateway.open_order_count() == 0
    assert len(gateway.fills(ticket.client_order_id)) == 2


def test_gateway_reconcile_does_not_regress_terminal_state_from_stale_row():
    adapter = FakeAdapter(klines_rows=_bars(3))
    gateway = LiveOrderGateway(adapter, "BTCUSDT", dry_run=False)
    ticket = gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="BUY",
            type="MARKET",
            quantity=0.2,
            client_order_id="terminal-stays-terminal",
        ),
        now=1,
    )
    filled_row = {
        "orderId": 999,
        "clientOrderId": ticket.client_order_id,
        "status": "FILLED",
        "quantity": 0.2,
        "executedQuantity": 0.2,
        "updateTime": 4,
    }
    gateway.reconcile(
        open_orders=[],
        order_history=[filled_row],
        trades=[],
        now=4,
    )

    stale_working_row = {
        **filled_row,
        "status": "NEW",
        "executedQuantity": 0.0,
        "updateTime": 2,
    }
    result = gateway.reconcile(
        open_orders=[stale_working_row],
        order_history=[],
        trades=[],
        now=5,
    )

    view = gateway.get(ticket.client_order_id)
    assert result["updatedOrders"] == 0
    assert view.status is OrderStatus.FILLED
    assert view.executed_qty == 0.2
    assert gateway.open_order_count() == 0


def test_gateway_clamps_venue_executed_quantity_and_audits_anomaly():
    adapter = FakeAdapter(klines_rows=_bars(3))
    gateway = LiveOrderGateway(adapter, "BTCUSDT", dry_run=False)
    ticket = gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="BUY",
            type="MARKET",
            quantity=0.2,
            client_order_id="overfilled-row",
        ),
        now=1,
    )
    gateway.reconcile(
        open_orders=[{
            "orderId": 999,
            "clientOrderId": ticket.client_order_id,
            "status": "PARTIALLY_FILLED",
            "quantity": 0.2,
            "executedQuantity": 0.3,
            "updateTime": 2,
        }],
        order_history=[],
        trades=[],
        now=2,
    )

    view = gateway.get(ticket.client_order_id)
    assert view.executed_qty == 0.2
    anomalies = [
        event
        for event in gateway.events
        if event.event_type == "RECONCILE_ANOMALY"
    ]
    assert len(anomalies) == 1
    assert anomalies[0].reason == "venue-executed-qty-exceeds-orig"


def test_gateway_clamps_cumulative_trade_quantity_but_keeps_raw_fills():
    adapter = FakeAdapter(klines_rows=_bars(3))
    gateway = LiveOrderGateway(adapter, "BTCUSDT", dry_run=False)
    ticket = gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="BUY",
            type="MARKET",
            quantity=0.2,
            client_order_id="overfilled-trades",
        ),
        now=1,
    )
    trades = [
        {
            "id": trade_id,
            "orderId": 999,
            "symbol": "BTCUSDT",
            "side": "BUY",
            "price": 100.0,
            "quantity": 0.15,
            "commission": 0.0,
            "maker": False,
            "time": trade_id * 1_000,
        }
        for trade_id in (1, 2)
    ]
    gateway.reconcile(
        open_orders=[],
        order_history=[{
            "orderId": 999,
            "clientOrderId": ticket.client_order_id,
            "status": "FILLED",
            "quantity": 0.2,
            "executedQuantity": 0.2,
            "updateTime": 2,
        }],
        trades=trades,
        now=2,
    )

    view = gateway.get(ticket.client_order_id)
    assert view.status is OrderStatus.FILLED
    assert view.executed_qty == 0.2
    assert sum(fill.quantity for fill in gateway.fills(ticket.client_order_id)) == 0.3
    assert any(
        event.event_type == "RECONCILE_ANOMALY"
        and event.reason == "venue-executed-qty-exceeds-orig"
        for event in gateway.events
    )


# ─── Session sync + step ─────────────────────────────────────────────────────


def _session(**kw):
    adapter = FakeAdapter(
        klines_rows=_bars(5),
        account={"totalMarginBalance": "1000", "totalWalletBalance": "1000",
                 "availableBalance": "1000", "totalInitialMargin": "0",
                 "totalMaintMargin": "0", "totalUnrealizedProfit": "0", "assets": []},
        positions=[],
    )
    return adapter, LiveRuntimeSession("BTCUSDT", adapter=adapter, **kw)


def test_session_sync_populates_ctx():
    adapter, session = _session()
    asyncio.run(session.sync())
    ctx = session.ctx
    assert ctx.account.equity == 1000.0
    assert ctx.account.available_balance == 1000.0
    assert ctx.positions.get("BTCUSDT") is None
    # These are historical bars; closeTime proves all five are closed.
    assert len(ctx.data.bars()) == 5
    assert ctx.data.value("close") == 104.0


def test_order_enabled_session_sync_requests_account_wide_risk_state():
    adapter, session = _session(allow_orders=True)

    asyncio.run(session.sync())

    assert adapter.position_symbols == [None]
    assert adapter.open_order_symbols == [None]
    assert adapter.trading_rule_calls == 1


def test_sync_failure_locks_new_risk_until_a_complete_sync_succeeds():
    adapter, session = _session(allow_orders=True)
    asyncio.run(session.sync())
    adapter._mark_error = RuntimeError("mark unavailable")

    with pytest.raises(RuntimeError, match="mark unavailable"):
        asyncio.run(session.sync())

    assert session.order_gateway.external_blocking_reason == "venue-sync-failed"
    ticket = session.order_gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=0.1),
        now=1,
        reference_price=100.0,
    )
    assert ticket.accepted is False
    assert ticket.reject_reason == "venue-sync-failed"

    adapter._mark_error = None
    asyncio.run(session.sync())

    assert session.order_gateway.external_blocking_reason == ""


def test_order_enabled_session_uses_adapter_trading_rules_for_gate():
    adapter = FakeAdapter(
        klines_rows=_bars(5),
        account={
            "totalMarginBalance": "1000",
            "totalWalletBalance": "1000",
            "availableBalance": "1000",
        },
        trading_rules=InstrumentTradingRules(
            contract_multiplier=Decimal(1),
            quantity_step=Decimal("0.001"),
            minimum_quantity=Decimal("0.001"),
            minimum_notional_amount=Decimal(5),
        ),
    )
    session = LiveRuntimeSession("BTCUSDT", adapter=adapter, allow_orders=True)
    asyncio.run(session.sync())

    ticket = session.order_gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=0.0001),
        now=1,
        reference_price=100.0,
    )

    assert ticket.accepted is False
    assert adapter.placed == []


def test_live_gateway_resolves_quantity_for_close_position():
    adapter, session = _session()
    adapter._positions = [{
        "symbol": "BTCUSDT",
        "positionSide": "BOTH",
        "positionAmt": "0.5",
        "entryPrice": "100",
        "markPrice": "100",
        "notional": "50",
        "unrealizedProfit": "0",
        "leverage": "1",
        "marginType": "cross",
    }]
    asyncio.run(session.sync())

    ticket = session.order_gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="SELL",
            type="MARKET",
            close_position=True,
            position_side="BOTH",
        ),
        now=1,
        reference_price=100.0,
    )

    assert ticket.accepted is True
    assert session.order_gateway.get(ticket.client_order_id).orig_qty == 0.5


def test_session_startup_venue_order_counts_toward_open_order_limit():
    adapter = FakeAdapter(
        klines_rows=_bars(5),
        account={
            "totalMarginBalance": "1000",
            "totalWalletBalance": "1000",
            "availableBalance": "1000",
            "totalInitialMargin": "0",
            "totalMaintMargin": "0",
            "totalUnrealizedProfit": "0",
            "assets": [],
        },
        positions=[],
        open_orders=[{
            "orderId": 77,
            "clientOrderId": "preexisting-order",
            "symbol": "BTCUSDT",
            "side": "BUY",
            "type": "LIMIT",
            "status": "NEW",
            "price": 90.0,
            "quantity": 0.1,
            "executedQuantity": 0.0,
            "reduceOnly": False,
            "closePosition": False,
            "positionSide": "BOTH",
            "updateTime": 1,
        }],
    )
    session = LiveRuntimeSession(
        "BTCUSDT",
        adapter=adapter,
        allow_orders=True,
        risk_max_open_orders=1,
    )

    asyncio.run(session.sync())
    ticket = session.order_gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="BUY",
            type="LIMIT",
            quantity=0.1,
            price=89.0,
        ),
        now=2,
        reference_price=100.0,
    )

    assert ticket.accepted is False
    assert ticket.reject_reason == "max-open-orders-exceeded"
    assert adapter.placed == []


def test_live_canonical_account_snapshot_includes_other_symbols():
    gateway = LiveOrderGateway(
        object(),
        "BTCUSDT",
        dry_run=True,
        require_snapshot=True,
        clip_policy=ClipPolicy.AUTO,
    )
    account = account_view_from_dict({
        "totalMarginBalance": 1000,
        "totalWalletBalance": 1000,
        "availableBalance": 1000,
    })
    eth = position_view_from_dict({
        "symbol": "ETHUSDT",
        "positionAmt": 1,
        "entryPrice": 500,
        "markPrice": 500,
        "leverage": 1,
        "updateTime": 1,
    })

    gateway.update_risk_snapshot(
        account,
        [eth],
        position_configs=[eth],
        observed_at=1,
    )

    assert gateway.risk_context.snapshot().account.gross_notional_amount == 500


def test_live_canonical_gate_rejects_stale_cached_account_snapshot():
    gateway = LiveOrderGateway(
        object(),
        "BTCUSDT",
        dry_run=True,
        require_snapshot=True,
        clip_policy=ClipPolicy.AUTO,
    )
    account = account_view_from_dict({
        "totalMarginBalance": 1000,
        "totalWalletBalance": 1000,
        "availableBalance": 1000,
    })
    gateway.update_risk_snapshot(
        account,
        [],
        position_configs=[],
        observed_at=1,
    )

    ticket = gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="BUY",
            type="LIMIT",
            quantity=1,
            price=100,
        ),
        now=1000,
        reference_price=100,
    )

    assert ticket.accepted is False
    assert gateway.risk_context.snapshot().data_quality.account_data_age_ms == 999_000


def test_venue_only_unknown_order_blocks_new_risk_after_restart():
    gateway = LiveOrderGateway(
        object(),
        "BTCUSDT",
        dry_run=True,
        require_snapshot=True,
        max_position_fraction=1,
        max_total_exposure=1,
        clip_policy=ClipPolicy.AUTO,
    )
    row = {
        "orderId": 77,
        "clientOrderId": "preexisting-order",
        "symbol": "BTCUSDT",
        "side": "BUY",
        "type": "LIMIT",
        "status": "NEW",
        "price": 90,
        "quantity": 0.1,
        "executedQuantity": 0,
        "positionSide": "BOTH",
        "updateTime": 1,
    }
    gateway.reconcile(open_orders=[row], order_history=[], trades=[], now=1)
    account = account_view_from_dict({
        "totalMarginBalance": 1000,
        "totalWalletBalance": 1000,
        "availableBalance": 1000,
    })
    gateway.update_risk_snapshot(
        account,
        [],
        position_configs=[],
        observed_at=1,
    )
    gateway.reconcile(open_orders=[], order_history=[], trades=[], now=2)

    ticket = gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="BUY",
            type="LIMIT",
            quantity=0.1,
            price=89,
        ),
        now=2,
        reference_price=100,
    )

    assert gateway.get("preexisting-order").status is OrderStatus.UNKNOWN
    assert ticket.accepted is False
    assert any(
        order.status.value == "UNKNOWN"
        for order in gateway.risk_context.snapshot().orders
    )


def test_live_gateway_checkpoint_restore_locks_new_risk_until_reconciled():
    original = LiveOrderGateway(object(), "BTCUSDT", dry_run=True)
    accepted = original.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="BUY",
            type="LIMIT",
            quantity=0.1,
            price=90,
        ),
        now=1,
        reference_price=100,
    )
    checkpoint = original.snapshot_state()
    restored = LiveOrderGateway(object(), "BTCUSDT", dry_run=True)

    restored.restore_state(checkpoint)
    blocked = restored.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="BUY",
            type="LIMIT",
            quantity=0.1,
            price=89,
        ),
        now=2,
        reference_price=100,
    )
    restored.mark_restart_reconciled()
    resumed = restored.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="BUY",
            type="LIMIT",
            quantity=0.1,
            price=88,
        ),
        now=3,
        reference_price=100,
    )

    assert accepted.accepted is True
    assert restored.get(accepted.client_order_id) is not None
    assert blocked.accepted is False
    assert blocked.reject_reason == "restart-reconcile-required"
    assert resumed.accepted is True


def test_live_session_kill_switch_blocks_new_risk_until_explicit_reset():
    session = LiveRuntimeSession(
        "BTCUSDT",
        adapter=FakeAdapter(klines_rows=_bars(3)),
        max_position_fraction=None,
        max_total_exposure=None,
    )

    asyncio.run(session.engage_kill_switch("operator-test", cancel_orders=False))
    blocked = session.order_gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=0.1),
        now=1,
        reference_price=100,
    )

    assert session.kill_switch_active is True
    assert blocked.accepted is False
    assert blocked.reject_reason == "kill-switch-active"
    with pytest.raises(ValueError, match="invalid live kill switch reset confirmation"):
        session.reset_kill_switch("wrong")

    session.reset_kill_switch("RESET LIANG LIVE KILL SWITCH")
    resumed = session.order_gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=0.1),
        now=2,
        reference_price=100,
    )

    assert session.kill_switch_active is False
    assert resumed.accepted is True
    assert [item["code"] for item in session.alerts] == [
        "LIVE_KILL_SWITCH_ENGAGED",
        "LIVE_KILL_SWITCH_RESET",
    ]


def test_live_session_checkpoint_restores_state_and_requires_first_sync(tmp_path):
    _, original = _session()

    class StatefulStrategy:
        def initialize(self, ctx):
            ctx.state.setdefault("bars", 0)

        def on_bar(self, ctx):
            ctx.state["bars"] += 1

    first_strategy = StatefulStrategy()
    asyncio.run(original.step(first_strategy))
    checkpoint_path = original.save_checkpoint(
        tmp_path / "live-checkpoint.json",
        first_strategy,
    )

    adapter, restored = _session()
    second_strategy = StatefulStrategy()
    restored.load_checkpoint(checkpoint_path, second_strategy)
    blocked = restored.order_gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=0.1),
        now=1,
        reference_price=100.0,
    )

    assert restored.ctx.state["bars"] == 1
    assert blocked.accepted is False
    assert blocked.reject_reason == "restart-reconcile-required"
    asyncio.run(restored.sync())
    assert restored.order_gateway.restart_reconcile_required is False

    from liang.futures_adapter import normalize_futures_kline_bar
    adapter._bars.append(normalize_futures_kline_bar(_bars(6)[-1]))
    asyncio.run(restored.step(second_strategy))
    assert restored.ctx.state["bars"] == 2
    assert any(
        alert["code"] == "LIVE_RESTART_RECONCILED"
        for alert in restored.alerts
    )


def test_session_sync_restores_flat_position_leverage_and_margin_mode():
    adapter = FakeAdapter(
        klines_rows=_bars(5),
        account={
            "totalMarginBalance": "1000", "totalWalletBalance": "1000",
            "availableBalance": "1000", "totalInitialMargin": "0",
            "totalMaintMargin": "0", "totalUnrealizedProfit": "0", "assets": [],
        },
        positions=[{
            "symbol": "BTCUSDT", "positionSide": "BOTH", "positionAmt": "0",
            "entryPrice": "0", "markPrice": "61000", "notional": "0",
            "unrealizedProfit": "0", "leverage": "20", "marginType": "isolated",
            "initialMargin": "0", "maintMargin": "0", "updateTime": 123,
        }],
    )
    session = LiveRuntimeSession("BTCUSDT", adapter=adapter)

    asyncio.run(session.sync())

    assert session.ctx.positions.get("BTCUSDT") is None
    config = session.ctx.positions.config("BTCUSDT")
    assert (config.leverage, config.margin_mode, config.updated_at) == (
        20.0, "isolated", 123,
    )
    mismatch = session.order_gateway.place(
        OrderIntent(
            symbol="BTCUSDT", side="BUY", type="MARKET", quantity=0.01,
            margin_mode="cross",
        ),
        now=124,
        reference_price=61_000.0,
    )
    assert mismatch.accepted is False
    assert mismatch.reject_reason == "margin-mode-mismatch"


def test_order_enabled_session_sync_reconciles_orders_and_trades():
    adapter, session = _session(allow_orders=True)
    asyncio.run(session.sync())
    ticket = session.order_gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="BUY",
            type="LIMIT",
            quantity=0.2,
            price=99.0,
            client_order_id="session-reconcile",
        ),
        now=1,
    )
    adapter._open_orders = [{
        "orderId": 999,
        "clientOrderId": ticket.client_order_id,
        "status": "PARTIALLY_FILLED",
        "quantity": 0.2,
        "executedQuantity": 0.1,
        "updateTime": 2,
    }]
    adapter._trades = [{
        "id": 10,
        "orderId": 999,
        "symbol": "BTCUSDT",
        "side": "BUY",
        "price": 99.0,
        "quantity": 0.1,
        "commission": 0.001,
        "maker": True,
        "time": 2_000,
    }]

    asyncio.run(session.sync())

    view = session.order_gateway.get(ticket.client_order_id)
    assert view is not None
    assert view.status is OrderStatus.PARTIALLY_FILLED
    assert view.executed_qty == 0.1
    assert len(session.order_gateway.fills(ticket.client_order_id)) == 1


def test_sync_keeps_fill_watermark_when_order_history_leads_positions():
    adapter, session = _session(allow_orders=True)
    asyncio.run(session.sync())
    first = session.order_gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=10.0),
        now=1,
        reference_price=100.0,
    )
    assert first.accepted is True

    adapter._open_orders = []
    adapter._order_history = [{
        "orderId": 999,
        "clientOrderId": first.client_order_id,
        "status": "FILLED",
        "quantity": 10.0,
        "executedQuantity": 10.0,
        "updateTime": 2,
    }]
    adapter._positions = []
    asyncio.run(session.sync())

    blocked = session.order_gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=1.0),
        now=2,
        reference_price=100.0,
    )
    assert blocked.accepted is False
    assert blocked.reject_reason == "position-snapshot-stale-after-fill"
    assert len(adapter.placed) == 1

    adapter._positions = [{
        "symbol": "BTCUSDT",
        "positionSide": "BOTH",
        "positionAmt": "10",
        "entryPrice": "100",
        "markPrice": "100",
        "notional": "1000",
        "unrealizedProfit": "0",
        "leverage": "1",
        "marginType": "cross",
        "initialMargin": "1000",
        "maintMargin": "4",
        "updateTime": 3,
    }]
    asyncio.run(session.sync())
    adapter._place_response = {"orderId": 1000, "status": "NEW"}
    reducing = session.order_gateway.place(
        OrderIntent(symbol="BTCUSDT", side="SELL", quantity=1.0),
        now=3,
        reference_price=100.0,
    )

    assert reducing.accepted is True
    assert len(adapter.placed) == 2


def test_order_enabled_session_requires_snapshot_and_enforces_total_exposure():
    adapter, session = _session(allow_orders=True)
    unavailable = session.order_gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT", quantity=0.1, price=100.0),
        now=1,
        reference_price=100.0,
    )
    assert unavailable.accepted is False
    assert unavailable.reject_reason == "risk-snapshot-unavailable"

    asyncio.run(session.sync())
    too_large = session.order_gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=20.0),
        now=2,
        reference_price=100.0,
    )
    assert too_large.accepted is False
    assert too_large.reject_reason == "max-position-fraction-exceeded"
    assert adapter.placed == []


def test_unknown_order_threshold_engages_persistent_kill_switch():
    adapter, session = _session(allow_orders=True)
    asyncio.run(session.sync())
    ticket = session.order_gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="BUY",
            type="LIMIT",
            quantity=0.1,
            price=90.0,
        ),
        now=1,
        reference_price=100.0,
    )
    assert ticket.accepted

    asyncio.run(session.sync())
    blocked = session.order_gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=0.1),
        now=2,
        reference_price=100.0,
    )

    assert session.kill_switch_active
    assert session.order_gateway.get(ticket.client_order_id).status is OrderStatus.UNKNOWN
    assert blocked.accepted is False
    assert blocked.reject_reason == "kill-switch-active"
    assert len(adapter.placed) == 1
    assert any(
        alert["code"] == "LIVE_UNKNOWN_ORDER_THRESHOLD"
        and alert["severity"] == "CRITICAL"
        for alert in session.alerts
    )


def test_operator_kill_switch_cancels_orders_and_survives_checkpoint():
    adapter, session = _session(allow_orders=True)
    asyncio.run(session.sync())
    ticket = session.order_gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="BUY",
            type="LIMIT",
            quantity=0.1,
            price=90.0,
        ),
        now=1,
        reference_price=100.0,
    )
    assert ticket.accepted

    asyncio.run(session.engage_kill_switch("operator-test"))
    checkpoint = session.checkpoint_state(object())
    _, restored = _session(allow_orders=True)
    restored.restore_state(checkpoint, object())

    assert adapter.cancel_all_calls == [{"symbol": "BTCUSDT"}]
    assert session.order_gateway.get(ticket.client_order_id).status is OrderStatus.CANCELED
    assert restored.kill_switch_active
    assert any(
        alert["code"] == "LIVE_KILL_SWITCH_ENGAGED"
        for alert in restored.alerts
    )


def test_protection_watchdog_locks_unprotected_position():
    adapter, session = _session(
        allow_orders=True,
        protection_watchdog=True,
    )
    adapter._positions = [{
        "symbol": "BTCUSDT",
        "positionSide": "BOTH",
        "positionAmt": "1",
        "entryPrice": "100",
        "markPrice": "100",
        "notional": "100",
        "unrealizedProfit": "0",
        "leverage": "1",
        "marginType": "cross",
        "initialMargin": "100",
        "maintMargin": "1",
        "updateTime": 1,
    }]

    asyncio.run(session.sync())

    assert session.kill_switch_active
    assert any(
        alert["code"] == "LIVE_PROTECTION_MISSING"
        and alert["details"] == {"symbols": ["BTCUSDT"]}
        for alert in session.alerts
    )


def test_session_step_dispatches_strategy_and_places_dry_run():
    adapter, session = _session(allow_orders=False)

    class Strat:
        def __init__(self):
            self.calls = 0

        def prepare(self, bars):
            self.bars_seen = len(bars)

        def on_bar(self, ctx):
            self.calls += 1
            ctx.orders.place(OrderIntent(symbol=ctx.symbol, side="BUY", type="MARKET", quantity=0.1))

    strat = Strat()
    asyncio.run(session.step(strat))
    assert strat.calls == 1
    assert strat.bars_seen == 5
    assert session.order_gateway.open_order_count() == 1
    assert adapter.placed == []                     # dry-run: nothing sent to venue


def test_session_step_deduplicates_same_closed_bar():
    _, session = _session()

    class Strat:
        calls = 0

        def on_bar(self, ctx):
            self.calls += 1

    strat = Strat()
    first = asyncio.run(session.step(strat))
    second = asyncio.run(session.step(strat))
    assert first == second
    assert strat.calls == 1


def test_session_first_bar_does_not_catch_up_earlier_daily_schedule():
    _, session = _session()

    class Strat:
        def __init__(self):
            self.scheduled_calls = 0

        def initialize(self, ctx):
            ctx.scheduler.run_daily(
                lambda _ctx: setattr(
                    self, "scheduled_calls", self.scheduled_calls + 1
                ),
                time="09:30",
            )

        def on_bar(self, ctx):
            pass

    strategy = Strat()
    asyncio.run(session.step(strategy))

    assert strategy.scheduled_calls == 0


def test_session_ignores_bar_time_regression_without_canceling_orders():
    adapter, session = _session(allow_orders=True)

    class Strat:
        def __init__(self):
            self.calls = 0

        def on_bar(self, ctx):
            self.calls += 1
            if self.calls == 1:
                ctx.orders.place(OrderIntent(
                    symbol=ctx.symbol,
                    side="BUY",
                    type="LIMIT",
                    quantity=0.1,
                    price=90.0,
                ))

    strategy = Strat()
    newest = asyncio.run(session.step(strategy))
    adapter._bars = adapter._bars[:-1]
    regressed = asyncio.run(session.step(strategy))

    assert regressed < newest
    assert strategy.calls == 1
    assert adapter.cancel_all_calls == []
    assert session.safety_events[-1] == {
        "time": regressed,
        "event": "bar-time-regression-ignored",
        "observedBarTime": regressed,
        "lastBarTime": newest,
        "action": "ignored",
    }


def test_session_dispatches_order_callbacks_before_next_bar_on_bar():
    from liang.futures_adapter import normalize_futures_kline_bar

    adapter, session = _session()

    class Strat:
        def __init__(self):
            self.placed = False
            self.steps = []

        def initialize(self, ctx):
            ctx.on(
                "order_update",
                lambda _ctx, order: self.steps.append(
                    f"order:{order.status.value}"
                ),
            )

        def on_bar(self, ctx):
            self.steps.append("bar")
            if not self.placed:
                self.placed = True
                ctx.orders.place(OrderIntent(
                    symbol=ctx.symbol,
                    side="BUY",
                    type="MARKET",
                    quantity=0.1,
                ))

    strategy = Strat()
    asyncio.run(session.step(strategy))
    adapter._bars.append(normalize_futures_kline_bar(_bars(6)[-1]))
    asyncio.run(session.step(strategy))

    assert strategy.steps[0] == "bar"
    assert strategy.steps[-1] == "bar"
    assert any(step.startswith("order:") for step in strategy.steps[1:-1])


def test_session_repeats_prepare_once_for_each_new_closed_bar():
    from liang.futures_adapter import normalize_futures_kline_bar

    adapter, session = _session()

    class Strat:
        def __init__(self):
            self.prepare_windows = []
            self.calls = 0

        def prepare(self, bars):
            self.prepare_windows.append(
                (len(bars), bars[-1]["time"], bars[-1]["close"])
            )

        def on_bar(self, ctx):
            self.calls += 1

    strat = Strat()
    first = asyncio.run(session.step(strat))
    duplicate = asyncio.run(session.step(strat))

    adapter._bars.append(normalize_futures_kline_bar(_bars(6)[-1]))
    second = asyncio.run(session.step(strat))
    repeated_second = asyncio.run(session.step(strat))

    assert duplicate == first
    assert repeated_second == second
    assert second != first
    assert strat.calls == 2
    assert strat.prepare_windows == [
        (5, first, 104.0),
        (6, second, 105.0),
    ]


def test_session_drops_a_single_unclosed_bar_and_clears_stale_data():
    now_ms = int(time.time() * 1000)
    raw = _bars(1)
    raw[0][0] = now_ms
    raw[0][6] = now_ms + 59_999
    adapter = FakeAdapter(klines_rows=raw, mark_time=now_ms)
    session = LiveRuntimeSession("BTCUSDT", adapter=adapter)

    assert asyncio.run(session.sync()) is None
    assert session.ctx.data.bars() == []
    assert session.ctx.data.current_bar() == {}
    assert session.ctx.data.value("close") is None
    assert session.ctx.data.now == 0


def test_session_drop_unclosed_false_keeps_snapshot_without_unbound_time():
    adapter, session = _session(drop_unclosed=False)
    assert asyncio.run(session.sync()) is not None
    assert len(session.ctx.data.bars()) == 5


def test_session_failed_pull_does_not_half_apply_snapshot():
    adapter, session = _session()
    asyncio.run(session.sync())
    old_close = session.ctx.data.value("close")
    old_equity = session.ctx.account.equity

    adapter._account = {
        "totalMarginBalance": "2000",
        "totalWalletBalance": "2000",
        "availableBalance": "2000",
    }
    adapter._bars = []
    adapter._mark_error = RuntimeError("mark unavailable")
    with pytest.raises(RuntimeError, match="mark unavailable"):
        asyncio.run(session.sync())

    assert session.ctx.data.value("close") == old_close
    assert session.ctx.account.equity == old_equity


def test_order_enabled_session_requires_reconcile_and_bulk_cancel_contract():
    adapter = FakeAdapter(klines_rows=_bars(3))
    adapter.cancel_all_orders = None
    with pytest.raises(TypeError, match="cancel_all_orders"):
        LiveRuntimeSession("BTCUSDT", adapter=adapter, allow_orders=True)


def test_order_enabled_session_requires_position_mode_contract():
    adapter = FakeAdapter(klines_rows=_bars(3))
    adapter.position_mode = None
    with pytest.raises(TypeError, match="position_mode"):
        LiveRuntimeSession("BTCUSDT", adapter=adapter, allow_orders=True)


def test_order_enabled_session_rejects_position_mode_that_differs_from_run_config():
    adapter = FakeAdapter(
        klines_rows=_bars(3),
        dual_side_position=True,
        account={
            "totalMarginBalance": "1000",
            "totalWalletBalance": "1000",
            "availableBalance": "1000",
        },
    )
    session = LiveRuntimeSession("BTCUSDT", adapter=adapter, allow_orders=True)

    with pytest.raises(RuntimeError, match="immutable RunConfig"):
        asyncio.run(session.sync())

    assert session.ctx.account.equity == 0.0
    assert session.order_gateway.external_blocking_reason == (
        "venue-sync-apply-failed"
    )
    assert adapter.placed == []


def test_session_uses_run_config_when_v3_position_omits_execution_config():
    adapter = FakeAdapter(
        klines_rows=_bars(3),
        account={
            "totalMarginBalance": "1000",
            "totalWalletBalance": "1000",
            "availableBalance": "900",
        },
        positions=[{
            "symbol": "BTCUSDT",
            "positionSide": "BOTH",
            "positionAmt": "0.01",
            "entryPrice": "100",
            "markPrice": "101",
            "notional": "1.01",
        }],
    )
    session = LiveRuntimeSession(
        "BTCUSDT",
        adapter=adapter,
        allow_orders=True,
        margin_mode="isolated",
        leverage=5,
    )

    asyncio.run(session.sync())

    configuration = session.order_gateway.position_config("BTCUSDT")
    assert configuration.margin_mode == "isolated"
    assert configuration.leverage == 5.0


def test_strategy_failure_bulk_cancels_orders_and_preserves_original_error():
    adapter, session = _session(allow_orders=True)

    class Strat:
        def on_bar(self, ctx):
            ctx.orders.place(
                OrderIntent(
                    symbol=ctx.symbol,
                    side="BUY",
                    type="MARKET",
                    quantity=0.1,
                )
            )
            raise ValueError("strategy exploded")

    with pytest.raises(ValueError, match="strategy exploded"):
        asyncio.run(session.step(Strat()))

    assert adapter.cancel_all_calls == [{"symbol": "BTCUSDT"}]
    assert session.order_gateway.open_order_count() == 0
    assert session.safety_events[-1]["canceled"] == 1
    assert session.safety_events[-1]["remainingActive"] == 0
    assert session.safety_events[-1]["cleanupError"] == ""


def test_sync_failure_bulk_cancels_existing_orders():
    adapter, session = _session(allow_orders=True)
    asyncio.run(session.sync())
    ticket = session.order_gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT", quantity=0.1, price=90.0),
        now=1,
        reference_price=100.0,
    )
    assert ticket.accepted is True
    adapter._mark_error = RuntimeError("mark unavailable")

    with pytest.raises(RuntimeError, match="mark unavailable"):
        asyncio.run(session.step(object()))

    assert adapter.cancel_all_calls == [{"symbol": "BTCUSDT"}]
    assert session.safety_events[-1]["event"] == "session-sync-failure-order-cleanup"
    assert session.order_gateway.open_order_count() == 0


def test_event_log_failure_cannot_skip_sync_failure_order_cleanup():
    class FailingEventLog:
        def append(self, *_args, **_kwargs):
            raise OSError("event log unavailable")

    adapter, session = _session(allow_orders=True)
    asyncio.run(session.sync())
    ticket = session.order_gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="BUY",
            type="LIMIT",
            quantity=0.1,
            price=90.0,
        ),
        now=1,
        reference_price=100.0,
    )
    assert ticket.accepted is True
    session._event_log = FailingEventLog()
    adapter._mark_error = RuntimeError("mark unavailable")

    with pytest.raises(OSError, match="event log unavailable"):
        asyncio.run(session.step(object()))

    assert adapter.cancel_all_calls == [{"symbol": "BTCUSDT"}]
    assert session.order_gateway.open_order_count() == 0


def test_normal_run_stop_bulk_cancels_existing_orders():
    adapter, session = _session(allow_orders=True)

    class Strat:
        def on_bar(self, ctx):
            ctx.orders.place(OrderIntent(
                symbol=ctx.symbol,
                side="BUY",
                type="LIMIT",
                quantity=0.1,
                price=90.0,
            ))

    assert asyncio.run(session.run(Strat(), max_steps=1)) == 1
    assert adapter.cancel_all_calls == [{"symbol": "BTCUSDT"}]
    assert session.safety_events[-1]["event"] == "session-stop-order-cleanup"
    assert session.order_gateway.open_order_count() == 0


def test_user_stream_stop_failure_cannot_skip_normal_order_cleanup():
    adapter, session = _session(allow_orders=True)

    async def fail_user_stream_stop():
        raise RuntimeError("user stream close failed")

    session.stop_user_stream = fail_user_stream_stop

    class Strat:
        def on_bar(self, ctx):
            ctx.orders.place(OrderIntent(
                symbol=ctx.symbol,
                side="BUY",
                type="LIMIT",
                quantity=0.1,
                price=90.0,
            ))

    with pytest.raises(RuntimeError, match="user stream close failed"):
        asyncio.run(session.run(Strat(), max_steps=1))

    assert adapter.cancel_all_calls == [{"symbol": "BTCUSDT"}]
    assert session.order_gateway.open_order_count() == 0


@pytest.mark.parametrize("cancel_all_response", [None, {}])
def test_strategy_failure_does_not_treat_ambiguous_bulk_cancel_as_success(
    cancel_all_response,
):
    adapter = FakeAdapter(
        klines_rows=_bars(5),
        account={
            "totalMarginBalance": "1000",
            "totalWalletBalance": "1000",
            "availableBalance": "1000",
            "totalInitialMargin": "0",
            "totalMaintMargin": "0",
            "totalUnrealizedProfit": "0",
            "assets": [],
        },
        positions=[],
        cancel_all_response=cancel_all_response,
    )
    session = LiveRuntimeSession(
        "BTCUSDT",
        adapter=adapter,
        allow_orders=True,
    )

    class Strat:
        def on_bar(self, ctx):
            ctx.orders.place(
                OrderIntent(
                    symbol=ctx.symbol,
                    side="BUY",
                    type="MARKET",
                    quantity=0.1,
                )
            )
            raise ValueError("strategy exploded")

    with pytest.raises(ValueError, match="strategy exploded"):
        asyncio.run(session.step(Strat()))

    view = session.order_gateway.open_orders()[0]
    safety_event = session.safety_events[-1]
    assert view.status is OrderStatus.UNKNOWN
    assert adapter.cancel_all_calls == [{"symbol": "BTCUSDT"}]
    assert safety_event["canceled"] == 0
    assert safety_event["remainingActive"] == 1
    assert safety_event["cleanupError"] == "RuntimeError"


def test_order_enabled_session_rejects_script_facade_before_sync():
    from liang.backtest.engine.runtime.facade import load_script_strategy

    source = """
def initialize(context):
    pass

def handle_data(context, data):
    pass
"""
    adapter, session = _session(allow_orders=True)
    strategy = load_script_strategy(source=source)

    with pytest.raises(RuntimeError, match="disabled"):
        asyncio.run(session.step(strategy))
    assert adapter.kline_calls == 0


def test_session_run_stops_on_max_steps():
    adapter, session = _session()

    class Strat:
        def __init__(self):
            self.calls = 0

        def prepare(self, bars):
            pass

        def on_bar(self, ctx):
            self.calls += 1

    strat = Strat()
    steps = asyncio.run(session.run(strat, poll_seconds=0, max_steps=1))
    assert steps == 1
    assert strat.calls == 1


def test_reconcile_only_session_reads_venue_without_write_capability(tmp_path):
    adapter, session = _session(
        reconcile_venue=True,
        event_log_path=tmp_path / "events.jsonl",
        event_log_fsync=False,
    )
    adapter.place_order = None
    adapter.cancel_order = None
    adapter.cancel_all_orders = None

    asyncio.run(session.sync())
    ticket = session.order_gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=0.1),
        now=1_700_000_300,
        reference_price=104.0,
    )

    assert session.allow_orders is False
    assert session.reconcile_venue is True
    assert ticket.accepted is True
    assert adapter.placed == []
    assert adapter.open_order_symbols == [None]
    assert {item["eventType"] for item in session.event_log.records()} >= {
        "system.session_started",
        "market.snapshot",
        "account.snapshot",
        "position.snapshot",
        "venue.reconciled",
        "risk.decision",
        "order.lifecycle",
    }


def test_live_checkpoint_is_bound_to_durable_event_log(tmp_path):
    event_log_path = tmp_path / "events.jsonl"
    _, original = _session(
        event_log_path=event_log_path,
        event_log_fsync=False,
    )

    class Strategy:
        def on_bar(self, ctx):
            pass

    strategy = Strategy()
    asyncio.run(original.step(strategy))
    checkpoint = original.save_checkpoint(tmp_path / "checkpoint.json", strategy)

    _, restored = _session(
        event_log_path=event_log_path,
        event_log_fsync=False,
    )
    restored.load_checkpoint(checkpoint, Strategy())

    _, wrong_log = _session(
        event_log_path=tmp_path / "other-events.jsonl",
        event_log_fsync=False,
    )
    with pytest.raises(LiveEventLogError, match="session differs"):
        wrong_log.load_checkpoint(checkpoint, Strategy())
    assert wrong_log.event_log is not None
    assert wrong_log.event_log.sequence == 0


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ('{"version":1,"version":1}', "duplicate live runtime checkpoint field"),
        ('{"value":NaN}', "non-finite live runtime checkpoint value"),
    ],
)
def test_live_checkpoint_rejects_non_strict_json_without_logging_session(
    tmp_path,
    payload,
    message,
):
    event_log_path = tmp_path / "events.jsonl"
    _, session = _session(
        event_log_path=event_log_path,
        event_log_fsync=False,
    )
    checkpoint = tmp_path / "invalid-checkpoint.json"
    checkpoint.write_text(payload, encoding="utf-8")

    class Strategy:
        def on_bar(self, ctx):
            pass

    with pytest.raises(ValueError, match=message):
        session.load_checkpoint(checkpoint, Strategy())

    assert session.event_log is not None
    assert session.event_log.sequence == 0


def test_live_order_submission_requires_durable_event_log_path():
    adapter = FakeAdapter(klines_rows=_bars(3))

    with pytest.raises(ValueError, match="durable event log"):
        LiveRuntimeSession(
            "BTCUSDT",
            environment="live",
            adapter=adapter,
            allow_orders=True,
        )
