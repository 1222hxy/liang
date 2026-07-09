"""Tests for pluggable matching and latency policy.

These exercise the new ``BarMatcher`` capabilities added on top of the legacy
MARKET/LIMIT engine: STOP_MARKET / TAKE_PROFIT_MARKET triggers, STOP/TAKE_PROFIT
limit-variant conditionals (trigger -> WORKING -> fill), participation-limited
partial fills across multiple bars, bar-counted execution latency, and custom
policy stubs to confirm the layers are genuinely swappable.
"""

from __future__ import annotations

import math

from liang.backtest.engine.broker import Broker, CostModel, ExchangeRules
from liang.backtest.engine.futures.position import FuturesAccount
from liang.backtest.engine.runtime.latency import BarLatencyEngine
from liang.backtest.engine.runtime.matching import (
    BarMatcher,
    MatchDecision,
    MatchOutcome,
    MatchingStrategy,
)
from liang.backtest.engine.runtime.orders import BacktestOrderGateway
from liang.backtest.engine.runtime.types import OrderIntent, OrderStatus


def _bars(closes, *, start=1_700_000_000, step=3600, spread=0.5, volume=1000.0):
    bars = []
    for i, close in enumerate(closes):
        op = closes[i - 1] if i > 0 else close
        bars.append({
            "time": start + i * step,
            "open": round(op, 4),
            "high": round(max(op, close) + spread, 4),
            "low": round(min(op, close) - spread, 4),
            "close": round(close, 4),
            "volume": volume,
            "interval": "1h",
        })
    return bars


def _raw_bars(ohlc, *, start=1_700_000_000, step=3600, volume=1000.0):
    """Build bars from explicit [open, high, low, close] tuples."""
    bars = []
    for i, (o, h, l, c) in enumerate(ohlc):
        bars.append({
            "time": start + i * step, "open": o, "high": h, "low": l, "close": c,
            "volume": volume, "interval": "1h",
        })
    return bars


def _broker():
    return Broker(ExchangeRules(0.0001, 0.00001, 0.0), CostModel(0.0, 0.0, "percent", 0.0))


def _gw(capital=10_000, leverage=1, matcher=None, latency=None):
    acc = FuturesAccount(initial_capital=capital, leverage=leverage,
                         max_position_fraction=1, max_total_exposure=leverage)
    gw = BacktestOrderGateway("BTCUSDT", acc, leverage=leverage, broker=_broker(),
                              matcher=matcher, latency=latency)
    return acc, gw, _broker()


# --- STOP_MARKET ----------------------------------------------------------

def test_stop_market_buy_triggers_and_fills():
    """A BUY STOP_MARKET fires when a bar's high crosses the trigger upward."""
    acc, gw, broker = _gw()
    bars = _bars([100, 100, 107])
    cid = gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="STOP_MARKET",
                               quantity=1.0, trigger_price=105.0),
                   now=bars[0]["time"]).client_order_id
    gw.match(bars[1], broker, 1)   # high=100.5 < 105 -> SKIP
    assert acc.position is None
    assert gw.open_order_count() == 1
    gw.match(bars[2], broker, 2)   # high=107.5 >= 105 -> FILL
    assert acc.position is not None and acc.position.side == "LONG"
    assert abs(acc.position.entry_price - 105.0) < 1e-9
    assert gw.get(cid).status == OrderStatus.FILLED


def test_stop_market_sell_triggers_and_fills():
    """A SELL STOP_MARKET fires when a bar's low crosses the trigger downward."""
    acc, gw, broker = _gw()
    bars = _bars([100, 100, 94])
    gw.place(OrderIntent(symbol="BTCUSDT", side="SELL", type="STOP_MARKET",
                         quantity=1.0, trigger_price=95.0), now=bars[0]["time"])
    gw.match(bars[1], broker, 1)   # low=99.5 > 95 -> SKIP
    assert acc.position is None
    gw.match(bars[2], broker, 2)   # low=93.5 <= 95 -> FILL
    assert acc.position is not None and acc.position.side == "SHORT"
    assert abs(acc.position.entry_price - 95.0) < 1e-9


# --- TAKE_PROFIT_MARKET ---------------------------------------------------

def test_take_profit_market_closes_long():
    """Open a long, then a SELL TP_MARKET closes it when price rallies."""
    acc, gw, broker = _gw()
    bars = _bars([100, 100, 107])
    gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=1.0),
             now=bars[0]["time"])
    gw.match(bars[1], broker, 1)   # fills at open=100, long 1 BTC
    assert acc.position is not None and acc.position.side == "LONG"
    tp = gw.place(OrderIntent(symbol="BTCUSDT", side="SELL", type="TAKE_PROFIT_MARKET",
                              quantity=1.0, trigger_price=105.0, reduce_only=True),
                  now=bars[1]["time"])
    gw.match(bars[2], broker, 2)   # high=107.5 >= 105 -> trigger, close at 105
    assert acc.position is None
    assert gw.get(tp.client_order_id).status == OrderStatus.FILLED
    assert len(acc.trades) == 1
    assert abs(acc.trades[0]["pnl"] - 5.0) < 1e-9


# --- STOP (limit) --------------------------------------------------------

def test_stop_limit_triggers_to_working_then_fills():
    """A BUY STOP (limit) triggers -> WORKING -> fills on a later bar."""
    acc, gw, broker = _gw()
    bars = _raw_bars([
        (100, 100.5, 99.5, 100),
        (100, 100.5, 99.5, 100),
        (106, 106.5, 105.5, 106),
        (106, 106.5, 102.5, 103),
    ])
    cid = gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="STOP",
                               quantity=1.0, trigger_price=105.0, price=103.0),
                   now=bars[0]["time"]).client_order_id
    gw.match(bars[1], broker, 1)
    assert gw.get(cid).status == OrderStatus.ACCEPTED
    gw.match(bars[2], broker, 2)
    assert gw.get(cid).status == OrderStatus.WORKING
    assert acc.position is None
    gw.match(bars[3], broker, 3)
    assert gw.get(cid).status == OrderStatus.FILLED
    assert acc.position is not None and acc.position.side == "LONG"
    assert abs(acc.position.entry_price - 103.0) < 1e-9


# --- Partial fills -------------------------------------------------------

def test_partial_fill_over_multiple_bars():
    """max_participation caps each bar's fill; order bleeds into the book."""
    acc, gw, broker = _gw(matcher=BarMatcher(max_participation=0.1))
    bars = _bars([100, 94, 94, 94, 94, 94], volume=1000.0)
    cid = gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT",
                               price=95.0, quantity=500.0),
                   now=bars[0]["time"]).client_order_id
    for i in range(1, 5):
        gw.match(bars[i], broker, i)
        view = gw.get(cid)
        assert view.status == OrderStatus.PARTIALLY_FILLED
        assert abs(view.executed_qty - 100.0 * i) < 1e-9
        assert acc.position is not None
    gw.match(bars[5], broker, 5)
    assert gw.get(cid).status == OrderStatus.FILLED
    assert abs(gw.get(cid).executed_qty - 500.0) < 1e-9


def test_partial_reduce_then_close():
    """A reduce-only SELL with partial fills trims the position over bars."""
    acc, gw, broker = _gw(capital=1_000_000, matcher=BarMatcher(max_participation=0.1))
    bars = _bars([100, 100, 106, 106, 106, 106, 106], volume=1000.0)
    gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=500.0),
             now=bars[0]["time"])
    gw.match(bars[1], broker, 1)
    assert abs(acc.position.quantity) == 500.0
    cid = gw.place(OrderIntent(symbol="BTCUSDT", side="SELL", type="LIMIT",
                               price=105.0, quantity=500.0, reduce_only=True),
                   now=bars[1]["time"]).client_order_id
    for i in range(2, 6):
        gw.match(bars[i], broker, i)
        view = gw.get(cid)
        assert view.status == OrderStatus.PARTIALLY_FILLED
        assert abs(acc.position.quantity - (500.0 - 100.0 * (i - 1))) < 1e-9
    gw.match(bars[6], broker, 6)
    assert gw.get(cid).status == OrderStatus.FILLED
    assert acc.position is None


def test_partial_fill_zero_volume_rests_without_rejecting():
    """A crossed limit with no participation capacity stays working."""
    acc, gw, broker = _gw(matcher=BarMatcher(max_participation=0.1))
    bars = _bars([100, 94, 94], volume=1000.0)
    bars[1]["volume"] = 0.0
    cid = gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT",
                               price=95.0, quantity=100.0),
                   now=bars[0]["time"]).client_order_id
    gw.match(bars[1], broker, 1)
    view = gw.get(cid)
    assert view.status == OrderStatus.WORKING
    assert view.executed_qty == 0.0
    assert acc.position is None
    gw.match(bars[2], broker, 2)
    assert gw.get(cid).status == OrderStatus.FILLED
    assert abs(gw.get(cid).executed_qty - 100.0) < 1e-9


def test_partial_reduce_only_larger_than_position_finishes_when_flat():
    """A reduce-only order is complete once its target position is gone."""
    acc, gw, broker = _gw(capital=1_000_000, matcher=BarMatcher(max_participation=0.1))
    bars = _bars([100, 100, 106, 106, 106], volume=1000.0)
    gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=200.0),
             now=bars[0]["time"])
    gw.match(bars[1], broker, 1)
    cid = gw.place(OrderIntent(symbol="BTCUSDT", side="SELL", type="LIMIT",
                               price=105.0, quantity=500.0, reduce_only=True),
                   now=bars[1]["time"]).client_order_id
    gw.match(bars[2], broker, 2)
    assert gw.get(cid).status == OrderStatus.PARTIALLY_FILLED
    assert abs(acc.position.quantity - 100.0) < 1e-9
    gw.match(bars[3], broker, 3)
    view = gw.get(cid)
    assert view.status == OrderStatus.FILLED
    assert abs(view.executed_qty - 200.0) < 1e-9
    assert acc.position is None
    gw.match(bars[4], broker, 4)
    assert gw.get(cid).status == OrderStatus.FILLED


# --- Latency -------------------------------------------------------------

def test_latency_delays_first_fill():
    """latency_bars=2 makes the order SKIP for 2 bars then fill on the 3rd."""
    acc, gw, broker = _gw(latency=BarLatencyEngine(latency_bars=2))
    bars = _bars([100, 100, 100, 100, 100])
    gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=1.0),
             now=bars[0]["time"])
    gw.match(bars[1], broker, 1)
    assert acc.position is None
    gw.match(bars[2], broker, 2)
    assert acc.position is None
    gw.match(bars[3], broker, 3)
    assert acc.position is not None and acc.position.side == "LONG"
    assert abs(acc.position.entry_price - 100.0) < 1e-9


class _ExtraDelayForStops:
    """Stub latency policy: STOP orders wait longer than regular orders."""

    def earliest_match_index(self, *, submitted_bar_index, intent):
        extra = 2 if "STOP" in intent.type else 0
        return submitted_bar_index + 1 + extra


def test_custom_latency_engine_is_pluggable():
    """A non-BarLatencyEngine policy controls first eligibility independently."""
    acc, gw, broker = _gw(latency=_ExtraDelayForStops())
    bars = _bars([100, 107, 107, 107])
    gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="STOP_MARKET",
                         quantity=1.0, trigger_price=105.0),
             now=bars[0]["time"])
    gw.match(bars[1], broker, 1)
    assert acc.position is None
    gw.match(bars[2], broker, 2)
    assert acc.position is None
    gw.match(bars[3], broker, 3)
    assert acc.position is not None and acc.position.side == "LONG"


# --- Custom matcher ------------------------------------------------------

class _FillAtHalfSpread:
    """Stub that always fills at (high+low)/2 to prove the policy is pluggable."""

    def evaluate(self, view, intent, bar, bar_index):
        del view, intent, bar_index
        mid = (float(bar["high"]) + float(bar["low"])) * 0.5
        return MatchDecision(MatchOutcome.FILL, fill_price=mid, is_maker=False)


def test_custom_matcher_is_pluggable():
    """A non-BarMatcher strategy controls fill price via the same gateway."""
    acc, gw, broker = _gw(matcher=_FillAtHalfSpread())
    bars = _bars([100, 110])
    gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=1.0),
             now=bars[0]["time"])
    gw.match(bars[1], broker, 1)
    assert acc.position is not None
    assert abs(acc.position.entry_price - 105.0) < 1e-9


# --- Policy guardrails ---------------------------------------------------

class _LatencyReturnsCurrentBar:
    def earliest_match_index(self, *, submitted_bar_index, intent):
        del intent
        return submitted_bar_index


class _LatencyReturnsGarbage:
    def earliest_match_index(self, *, submitted_bar_index, intent):
        del submitted_bar_index, intent
        return "not-an-index"


class _LatencyRaises:
    def earliest_match_index(self, *, submitted_bar_index, intent):
        del submitted_bar_index, intent
        raise RuntimeError("broken latency plugin")


def test_latency_guardrail_clamps_to_next_bar():
    """A latency plugin cannot make an order fill on the submission bar."""
    acc, gw, broker = _gw(latency=_LatencyReturnsCurrentBar())
    bars = _bars([100, 100])
    gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=1.0),
             now=bars[0]["time"])
    gw.match(bars[0], broker, 0)
    assert acc.position is None
    gw.match(bars[1], broker, 1)
    assert acc.position is not None


def test_latency_guardrail_falls_back_on_bad_value():
    """A broken latency plugin falls back to the causal next bar."""
    acc, gw, broker = _gw(latency=_LatencyReturnsGarbage())
    bars = _bars([100, 100])
    gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=1.0),
             now=bars[0]["time"])
    gw.match(bars[1], broker, 1)
    assert acc.position is not None


def test_latency_guardrail_falls_back_on_plugin_exception():
    """Plugin exceptions cannot break order placement or next-bar causality."""
    acc, gw, broker = _gw(latency=_LatencyRaises())
    bars = _bars([100, 100])
    gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=1.0),
             now=bars[0]["time"])
    gw.match(bars[0], broker, 0)
    assert acc.position is None
    gw.match(bars[1], broker, 1)
    assert acc.position is not None


# --- IOC / FOK ----------------------------------------------------------

def test_fok_expires_without_partial_fill_when_capacity_is_insufficient():
    acc, gw, broker = _gw(capital=1_000_000, matcher=BarMatcher(max_participation=0.1))
    bars = _bars([100, 94], volume=1000.0)
    cid = gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT",
                               price=95.0, quantity=500.0, time_in_force="FOK"),
                   now=bars[0]["time"]).client_order_id
    gw.match(bars[1], broker, 1)
    view = gw.get(cid)
    assert view.status == OrderStatus.EXPIRED
    assert view.executed_qty == 0.0
    assert gw.fills(cid) == []
    assert acc.position is None


def test_fok_fills_fully_when_capacity_is_sufficient():
    acc, gw, broker = _gw(capital=1_000_000, matcher=BarMatcher(max_participation=0.5))
    bars = _bars([100, 94], volume=1000.0)
    cid = gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT",
                               price=95.0, quantity=500.0, time_in_force="FOK"),
                   now=bars[0]["time"]).client_order_id
    gw.match(bars[1], broker, 1)
    view = gw.get(cid)
    assert view.status == OrderStatus.FILLED
    assert view.executed_qty == 500.0
    assert sum(fill.quantity for fill in gw.fills(cid)) == 500.0


def test_ioc_partially_fills_then_expires_remainder_on_same_bar():
    acc, gw, broker = _gw(capital=1_000_000, matcher=BarMatcher(max_participation=0.1))
    bars = _bars([100, 94], volume=1000.0)
    cid = gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT",
                               price=95.0, quantity=500.0, time_in_force="IOC"),
                   now=bars[0]["time"]).client_order_id
    gw.match(bars[1], broker, 1)
    view = gw.get(cid)
    assert view.status == OrderStatus.EXPIRED
    assert view.executed_qty == 100.0
    assert sum(fill.quantity for fill in gw.fills(cid)) == 100.0
    assert acc.position is not None and acc.position.quantity == 100.0
    assert [event.event_type for event in gw.events[-3:]] == [
        "FILLED", "PARTIAL_FILL", "EXPIRED",
    ]


class _MatcherRaises:
    def evaluate(self, view, intent, bar, bar_index):
        del view, intent, bar, bar_index
        raise RuntimeError("boom")


class _MatcherReturnsNonDecision:
    def evaluate(self, view, intent, bar, bar_index):
        del view, intent, bar, bar_index
        return {"outcome": "FILL"}


class _MatcherInvalidFill:
    def __init__(self, *, price=100.0, quantity=1.0):
        self.price = price
        self.quantity = quantity

    def evaluate(self, view, intent, bar, bar_index):
        del view, intent, bar, bar_index
        return MatchDecision(
            MatchOutcome.FILL,
            fill_price=self.price,
            fill_quantity=self.quantity,
        )


def _rejected_reason_for(matcher):
    acc, gw, broker = _gw(matcher=matcher)
    bars = _bars([100, 100])
    cid = gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=1.0),
                   now=bars[0]["time"]).client_order_id
    gw.match(bars[1], broker, 1)
    assert acc.position is None
    view = gw.get(cid)
    assert view.status == OrderStatus.REJECTED
    return view.reject_reason


def test_matcher_guardrail_rejects_plugin_exception():
    assert _rejected_reason_for(_MatcherRaises()) == "matcher-error:RuntimeError"


def test_matcher_guardrail_rejects_non_decision():
    assert _rejected_reason_for(_MatcherReturnsNonDecision()) == "matcher-invalid-decision"


def test_matcher_guardrail_rejects_invalid_fill_price():
    assert _rejected_reason_for(_MatcherInvalidFill(price=math.inf)) == "matcher-invalid-fill-price"


def test_matcher_guardrail_rejects_invalid_fill_quantity():
    assert _rejected_reason_for(_MatcherInvalidFill(quantity=-1.0)) == "matcher-invalid-fill-quantity"
