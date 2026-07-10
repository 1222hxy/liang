"""Offline tests for the live/demo strategy-context runtime (``runtime/live``).

A ``FakeAdapter`` stands in for ``FuturesExchangeAdapter`` so nothing hits the
network: it serves canned klines/mark/account/positions and records any order
submission. This verifies the ctx.* mapping, the dry-run/submit gate, and the
sync→on_bar drive loop entirely offline.
"""

from __future__ import annotations

import asyncio
from typing import Any

from liang.backtest.engine.runtime.live import (
    LiveOrderGateway,
    LiveRuntimeSession,
    account_view_from_dict,
    intent_to_futures_payload,
    position_view_from_dict,
)
from liang.backtest.engine.runtime.types import OrderIntent, OrderStatus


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
                 account=None, positions=None) -> None:
        # klines()/mark_price() map raw rows the way the real adapter does.
        from liang.futures_adapter import normalize_futures_kline_bar
        self._bars = [normalize_futures_kline_bar(r) for r in klines_rows]
        self._mark = mark
        self._funding = funding
        self._account = account or {}
        self._positions = positions or []
        self.placed: list[dict[str, Any]] = []

    async def klines(self, *, symbol, interval, limit=500):
        return list(self._bars)

    async def mark_price(self, *, symbol):
        return {"symbol": symbol, "markPrice": self._mark, "lastFundingRate": self._funding}

    def account(self):
        return self._account

    def positions(self, *, symbol=None):
        return list(self._positions)

    def place_order(self, payload):
        self.placed.append(payload)
        return {"orderId": 999, "status": "NEW"}

    def cancel_order(self, *, symbol, order_id, recv_window=None):
        return {"orderId": order_id, "status": "CANCELED"}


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


def test_intent_to_payload_close_position_omits_quantity():
    p = intent_to_futures_payload(OrderIntent(symbol="BTCUSDT", side="SELL", type="MARKET",
                                              close_position=True, position_side="LONG"))
    assert p["close_position"] == "true"
    assert "quantity" not in p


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
    }


def test_gateway_rejects_bad_intent_without_submitting():
    adapter = FakeAdapter(klines_rows=_bars(3))
    gw = LiveOrderGateway(adapter, "BTCUSDT", dry_run=False)
    ticket = gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT", quantity=1), now=1)
    assert not ticket.accepted
    assert ticket.status == OrderStatus.REJECTED
    assert adapter.placed == []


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
    # last CLOSED bar: 5 rows minus the forming one = 4 bars, close of bar index 3 = 103.
    assert ctx.data.value("close") == 103.0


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
    assert strat.bars_seen == 4                     # forming bar dropped
    assert session.order_gateway.open_order_count() == 1
    assert adapter.placed == []                     # dry-run: nothing sent to venue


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
