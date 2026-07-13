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
)
from liang.backtest.engine.runtime.orders import BacktestOrderGateway
from liang.backtest.engine.runtime.risk import BacktestRiskEngine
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
    for i, (o, h, low, c) in enumerate(ohlc):
        bars.append({
            "time": start + i * step,
            "open": o,
            "high": h,
            "low": low,
            "close": c,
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


def test_stop_market_gaps_fill_at_open_for_both_sides():
    scenarios = [
        ("SELL", 95.0, (90.0, 92.0, 88.0, 91.0), 90.0),
        ("BUY", 105.0, (110.0, 112.0, 108.0, 111.0), 110.0),
    ]
    for side, trigger, trigger_bar, expected_price in scenarios:
        acc, gw, broker = _gw()
        bars = _raw_bars([
            (100.0, 101.0, 99.0, 100.0),
            trigger_bar,
        ])
        order = gw.place(
            OrderIntent(
                symbol="BTCUSDT",
                side=side,
                type="STOP_MARKET",
                quantity=1.0,
                trigger_price=trigger,
            ),
            now=bars[0]["time"],
        )

        gw.match(bars[1], broker, 1)

        fill = gw.fills(order.client_order_id)[0]
        assert fill.price == expected_price
        assert fill.is_maker is False
        assert acc.position is not None


def test_open_and_intrabar_phases_share_one_bar_liquidity_budget():
    acc, gateway, broker = _gw()
    bar = _raw_bars(
        [(100.0, 101.0, 90.0, 95.0)],
        volume=10.0,
    )[0]
    gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=6.0),
        now=bar["time"] - 1,
    )
    intrabar = gateway.place(
        OrderIntent(
            symbol="BTCUSDT", side="BUY", type="LIMIT", quantity=6.0, price=95.0,
        ),
        now=bar["time"] - 1,
    )

    budget = gateway.match(bar, broker, 1, phase="open")
    gateway.match(
        bar,
        broker,
        1,
        phase="intrabar",
        liquidity_budget=budget,
    )

    assert acc.position is not None
    assert acc.position.quantity == 10.0
    assert gateway.get(intrabar.client_order_id).status == OrderStatus.PARTIALLY_FILLED
    assert gateway.get(intrabar.client_order_id).executed_qty == 4.0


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


def test_reduce_only_close_bypasses_min_notional_but_open_does_not():
    broker = Broker(
        ExchangeRules(tick_size=0.01, step_size=0.01, min_notional=1_000.0),
        CostModel(0.0, 0.0, "percent", 0.0),
    )
    account = FuturesAccount(
        initial_capital=10_000,
        leverage=1,
        max_position_fraction=1,
        max_total_exposure=1,
    )
    gateway = BacktestOrderGateway("BTCUSDT", account, leverage=1, broker=broker)
    bars = _raw_bars([
        (100.0, 101.0, 99.0, 100.0),
        (100.0, 101.0, 99.0, 100.0),
        (100.0, 101.0, 99.0, 100.0),
        (90.0, 91.0, 89.0, 90.0),
    ])

    too_small = gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=9.0),
        now=bars[0]["time"],
    )
    gateway.match(bars[1], broker, 1)
    assert gateway.get(too_small.client_order_id).status == OrderStatus.REJECTED
    assert account.position is None

    opened = gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=10.0),
        now=bars[1]["time"],
    )
    gateway.match(bars[2], broker, 2)
    assert gateway.get(opened.client_order_id).status == OrderStatus.FILLED
    assert account.position is not None

    closed = gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="SELL",
            type="MARKET",
            quantity=10.0,
            reduce_only=True,
        ),
        now=bars[2]["time"],
    )
    gateway.match(bars[3], broker, 3)
    assert gateway.get(closed.client_order_id).status == OrderStatus.FILLED
    assert account.position is None
    assert account.trades[0]["exitPrice"] == 90.0


def test_competing_spot_sells_cannot_mutate_account_into_a_short():
    broker = _broker()
    account = FuturesAccount(
        initial_capital=1_000.0,
        market_type="spot",
        max_position_fraction=1.0,
        max_total_exposure=1.0,
    )
    seed = broker.build_fill(
        side="BUY",
        reference_price=10.0,
        requested_quantity=10.0,
        bar_volume=1_000.0,
    )
    account.open(
        seed,
        side_sign=1,
        time=0,
        index=0,
        reason="seed",
        leverage=1.0,
        mark_price=10.0,
        stop=None,
        take=None,
        trail=None,
    )
    gateway = BacktestOrderGateway(
        "BTCUSDT",
        account,
        leverage=1.0,
        broker=broker,
        risk=BacktestRiskEngine(allow_short=False),
    )
    reduce_order = gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="SELL",
            type="MARKET",
            quantity=10.0,
            reduce_only=True,
        ),
        now=1,
        reference_price=10.0,
    )
    ordinary_sell = gateway.place(
        OrderIntent(
            symbol="BTCUSDT", side="SELL", type="MARKET", quantity=10.0,
        ),
        now=1,
        reference_price=10.0,
    )

    gateway.match(
        {
            "time": 2,
            "open": 10.0,
            "high": 10.0,
            "low": 10.0,
            "close": 10.0,
            "volume": 1_000.0,
        },
        broker,
        1,
    )

    assert gateway.get(reduce_order.client_order_id).status == OrderStatus.FILLED
    rejected = gateway.get(ordinary_sell.client_order_id)
    assert rejected.status == OrderStatus.REJECTED
    assert rejected.reject_reason == "spot-short-not-allowed"
    assert account.position is None
    assert account.wallet_balance == 1_000.0


# --- TRAILING_STOP_MARKET ------------------------------------------------

def test_trailing_sell_uses_prior_mark_high_watermark_and_hand_calculated_trigger():
    """callbackRate=10 means a 10% retreat from the prior 110 mark high -> 99."""
    acc, gw, broker = _gw()
    bars = _raw_bars([
        (100.0, 100.0, 100.0, 100.0),
        (100.0, 100.0, 100.0, 100.0),
        (100.0, 100.0, 100.0, 100.0),
    ])
    order = gw.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="SELL",
            type="TRAILING_STOP_MARKET",
            quantity=1.0,
            callback_rate=10.0,
        ),
        now=bars[0]["time"],
        reference_price=100.0,
    )

    # The old watermark's threshold is 90, so this bar cannot trigger.  Its
    # low (95) is below the *new* 99 threshold, proving the matcher does not
    # assume that the high happened before the low inside an OHLC bar.
    gw.match(
        bars[1],
        broker,
        1,
        mark_bar={"open": 100.0, "high": 110.0, "low": 95.0, "close": 100.0},
    )
    view = gw.get(order.client_order_id)
    assert view.status == OrderStatus.WORKING
    assert view.trailing_activated is True
    assert view.trailing_watermark == 110.0
    assert acc.position is None

    gw.match(
        bars[2],
        broker,
        2,
        mark_bar={"open": 105.0, "high": 109.0, "low": 98.0, "close": 100.0},
    )
    fill = gw.fills(order.client_order_id)[0]
    assert fill.price == 99.0
    assert fill.is_maker is False
    assert view.triggered is True
    assert view.status == OrderStatus.FILLED
    assert acc.position is not None and acc.position.quantity == -1.0


def test_trailing_buy_uses_prior_mark_low_watermark():
    """A 5% rebound from the prior 90 mark low triggers a BUY at 94.5."""
    acc, gw, broker = _gw()
    bars = _raw_bars([
        (100.0, 100.0, 100.0, 100.0),
        (100.0, 100.0, 100.0, 100.0),
        (100.0, 100.0, 100.0, 100.0),
    ])
    order = gw.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="BUY",
            type="TRAILING_STOP_MARKET",
            quantity=1.0,
            callback_rate=5.0,
        ),
        now=bars[0]["time"],
        reference_price=100.0,
    )

    gw.match(
        bars[1],
        broker,
        1,
        mark_bar={"open": 100.0, "high": 96.0, "low": 90.0, "close": 94.0},
    )
    view = gw.get(order.client_order_id)
    assert view.status == OrderStatus.WORKING
    assert view.trailing_watermark == 90.0
    assert acc.position is None

    gw.match(
        bars[2],
        broker,
        2,
        mark_bar={"open": 92.0, "high": 95.0, "low": 91.0, "close": 94.0},
    )
    fill = gw.fills(order.client_order_id)[0]
    assert fill.price == 94.5
    assert fill.is_maker is False
    assert view.status == OrderStatus.FILLED
    assert acc.position is not None and acc.position.quantity == 1.0


def test_trailing_activation_bar_cannot_also_reverse_and_trigger():
    acc, gw, broker = _gw()
    bars = _raw_bars([
        (100.0, 100.0, 100.0, 100.0),
        (100.0, 100.0, 100.0, 100.0),
        (100.0, 100.0, 100.0, 100.0),
        (100.0, 100.0, 100.0, 100.0),
    ])
    order = gw.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="SELL",
            type="TRAILING_STOP_MARKET",
            quantity=1.0,
            activation_price=105.0,
            callback_rate=1.0,
        ),
        now=bars[0]["time"],
        reference_price=100.0,
    )

    gw.match(
        bars[1],
        broker,
        1,
        mark_bar={"open": 100.0, "high": 104.0, "low": 99.0, "close": 103.0},
    )
    view = gw.get(order.client_order_id)
    assert view.status == OrderStatus.ACCEPTED
    assert view.trailing_activated is False

    # Activation at 105 and a deep same-bar low have an unknown ordering.  The
    # conservative contract activates only; it cannot trigger until a later bar.
    gw.match(
        bars[2],
        broker,
        2,
        mark_bar={"open": 100.0, "high": 106.0, "low": 95.0, "close": 104.0},
    )
    assert view.status == OrderStatus.WORKING
    assert view.trailing_activated is True
    assert view.trailing_watermark == 106.0
    assert acc.position is None

    gw.match(
        bars[3],
        broker,
        3,
        mark_bar={"open": 105.0, "high": 105.0, "low": 103.0, "close": 104.0},
    )
    assert gw.fills(order.client_order_id)[0].price == 104.94
    assert view.status == OrderStatus.FILLED


def test_triggered_trailing_remainder_stays_marketable_across_bars():
    acc, gw, broker = _gw(
        capital=1_000_000,
        matcher=BarMatcher(max_participation=0.1),
    )
    bars = _raw_bars([
        (100.0, 100.0, 100.0, 100.0),
        (100.0, 100.0, 100.0, 100.0),
        (100.0, 100.0, 100.0, 100.0),
    ], volume=10.0)
    order = gw.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="SELL",
            type="TRAILING_STOP_MARKET",
            quantity=2.0,
            callback_rate=1.0,
        ),
        now=bars[0]["time"],
        reference_price=100.0,
    )

    trigger = {"open": 100.0, "high": 100.0, "low": 99.0, "close": 99.0}
    gw.match(bars[1], broker, 1, mark_bar=trigger)
    view = gw.get(order.client_order_id)
    assert view.status == OrderStatus.PARTIALLY_FILLED
    assert view.executed_qty == 1.0

    no_longer_crossed = {
        "open": 100.0,
        "high": 100.0,
        "low": 100.0,
        "close": 100.0,
    }
    gw.match(bars[2], broker, 2, mark_bar=no_longer_crossed)
    assert view.status == OrderStatus.FILLED
    assert view.executed_qty == 2.0
    assert len(gw.fills(order.client_order_id)) == 2
    assert acc.position is not None and acc.position.quantity == -2.0


def test_trailing_callback_rate_validation_is_binance_percent_semantics():
    for callback_rate in (None, 0.09, 10.01, float("nan")):
        _, gw, _ = _gw()
        ticket = gw.place(
            OrderIntent(
                symbol="BTCUSDT",
                side="SELL",
                type="TRAILING_STOP_MARKET",
                quantity=1.0,
                callback_rate=callback_rate,
            ),
            now=1,
            reference_price=100.0,
        )
        assert ticket.status == OrderStatus.REJECTED
        assert ticket.reject_reason == "invalid-callback-rate"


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


def test_stop_limit_uses_trigger_activation_price_for_role_and_taker_fill():
    broker = Broker(
        ExchangeRules(0.01, 0.00001, 0.0),
        CostModel(maker_fee=0.001, taker_fee=0.002, slippage_rate=0.0),
    )
    bars = _raw_bars([
        (100.0, 100.5, 99.5, 100.0),
        (100.0, 106.0, 99.0, 105.0),
    ])

    _, maker_gw, _ = _gw()
    maker_order = maker_gw.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="BUY",
            type="STOP",
            quantity=1.0,
            trigger_price=105.0,
            price=103.0,
        ),
        now=bars[0]["time"],
    )
    maker_gw.match(bars[1], broker, 1)
    maker_fill = maker_gw.fills(maker_order.client_order_id)[0]
    assert maker_fill.price == 103.0
    assert maker_fill.is_maker is True
    assert abs(maker_fill.fee - maker_fill.notional * 0.001) < 1e-12

    _, taker_gw, _ = _gw()
    taker_order = taker_gw.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="BUY",
            type="STOP",
            quantity=1.0,
            trigger_price=105.0,
            price=107.0,
        ),
        now=bars[0]["time"],
    )
    taker_gw.match(bars[1], broker, 1)
    taker_fill = taker_gw.fills(taker_order.client_order_id)[0]
    assert taker_fill.price == 105.0
    assert taker_fill.is_maker is False
    assert abs(taker_fill.fee - taker_fill.notional * 0.002) < 1e-12


def test_triggered_stop_limit_keeps_trigger_state_after_partial_fill():
    acc, gw, broker = _gw(matcher=BarMatcher(max_participation=0.1))
    bars = _raw_bars([
        (100, 100.5, 99.5, 100),
        (106, 106.5, 102.5, 103),
        (103, 103.5, 102.5, 103),
    ], volume=100.0)
    cid = gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="STOP",
                               quantity=20.0, trigger_price=105.0, price=103.0),
                   now=bars[0]["time"]).client_order_id

    gw.match(bars[1], broker, 1)
    view = gw.get(cid)
    assert view.triggered is True
    assert view.status == OrderStatus.PARTIALLY_FILLED
    assert view.executed_qty == 10.0

    # The trigger is no longer touched, but the triggered remainder is a plain limit.
    gw.match(bars[2], broker, 2)
    assert gw.get(cid).status == OrderStatus.FILLED
    assert gw.get(cid).executed_qty == 20.0


def test_limit_price_bounds_adverse_slippage_for_buys_and_sells():
    broker = Broker(
        ExchangeRules(0.01, 0.00001, 0.0),
        CostModel(0.0, 0.0, "percent", 0.0005),
    )

    buy_acc, buy_gw, _ = _gw()
    buy_bars = _bars([100, 94])
    buy_cid = buy_gw.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT", price=95.0, quantity=1.0),
        now=buy_bars[0]["time"],
    ).client_order_id
    buy_gw.match(buy_bars[1], broker, 1)
    assert buy_gw.fills(buy_cid)[0].price == 95.0
    assert buy_acc.position.entry_price == 95.0

    sell_acc, sell_gw, _ = _gw()
    sell_bars = _bars([100, 106])
    sell_cid = sell_gw.place(
        OrderIntent(symbol="BTCUSDT", side="SELL", type="LIMIT", price=105.0, quantity=1.0),
        now=sell_bars[0]["time"],
    ).client_order_id
    sell_gw.match(sell_bars[1], broker, 1)
    assert sell_gw.fills(sell_cid)[0].price == 105.0
    assert sell_acc.position.entry_price == 105.0


def test_marketable_limit_is_taker_but_resting_limit_remains_maker():
    broker = Broker(
        ExchangeRules(0.01, 0.00001, 0.0),
        CostModel(maker_fee=0.001, taker_fee=0.002, slippage_rate=0.0),
    )

    _, taker_gw, _ = _gw()
    taker_bars = _raw_bars([
        (100.0, 100.5, 99.5, 100.0),
        (100.0, 101.0, 99.0, 100.0),
    ])
    taker_order = taker_gw.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT", price=105.0, quantity=1.0),
        now=taker_bars[0]["time"],
    )
    taker_gw.match(taker_bars[1], broker, 1)
    taker_fill = taker_gw.fills(taker_order.client_order_id)[0]
    assert taker_fill.price == 100.0
    assert taker_fill.is_maker is False
    assert abs(taker_fill.fee - taker_fill.notional * 0.002) < 1e-12

    _, maker_gw, _ = _gw()
    maker_bars = _raw_bars([
        (100.0, 100.5, 99.5, 100.0),
        (100.0, 100.5, 99.5, 100.0),
        (94.0, 95.0, 93.0, 94.0),
    ])
    maker_order = maker_gw.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT", price=95.0, quantity=1.0),
        now=maker_bars[0]["time"],
    )
    maker_gw.match(maker_bars[1], broker, 1)
    assert maker_gw.get(maker_order.client_order_id).status == OrderStatus.WORKING
    maker_gw.match(maker_bars[2], broker, 2)
    maker_fill = maker_gw.fills(maker_order.client_order_id)[0]
    assert maker_fill.is_maker is True
    assert abs(maker_fill.fee - maker_fill.notional * 0.001) < 1e-12


# --- Partial fills -------------------------------------------------------

def test_partial_fill_over_multiple_bars():
    """max_participation caps each bar's fill; order bleeds into the book."""
    acc, gw, broker = _gw(
        capital=100_000,
        matcher=BarMatcher(max_participation=0.1),
    )
    bars = _bars([100, 94, 94, 94, 94, 94], volume=1000.0)
    cid = gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT",
                               price=95.0, quantity=500.0),
                   now=bars[0]["time"]).client_order_id
    for i in range(1, 5):
        gw.match(bars[i], broker, i)
        view = gw.get(cid)
        assert view.status == OrderStatus.PARTIALLY_FILLED
        assert abs(view.executed_qty - 100.0 * i) < 1e-9
        assert gw.open_order_count() == 1
        assert acc.position is not None
    gw.match(bars[5], broker, 5)
    assert gw.get(cid).status == OrderStatus.FILLED
    assert abs(gw.get(cid).executed_qty - 500.0) < 1e-9
    assert gw.open_order_count() == 0


def test_bar_liquidity_budget_is_shared_across_orders():
    acc, gw, broker = _gw(
        capital=1_000_000,
        matcher=BarMatcher(max_participation=0.1),
    )
    bars = _bars([100, 94], volume=1000.0)
    first = gw.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT", price=95.0, quantity=100.0),
        now=bars[0]["time"],
    ).client_order_id
    second = gw.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT", price=95.0, quantity=100.0),
        now=bars[0]["time"],
    ).client_order_id

    gw.match(bars[1], broker, 1)

    assert sum(fill.quantity for fill in gw.fills()) == 100.0
    assert gw.get(first).status == OrderStatus.FILLED
    assert gw.get(second).status == OrderStatus.WORKING
    assert acc.position is not None and acc.position.quantity == 100.0


def test_execution_rejection_refunds_shared_bar_capacity():
    acc, gw, broker = _gw(
        capital=1_000_000,
        matcher=BarMatcher(max_participation=0.1),
    )
    bars = _bars([100, 100], volume=10.0)
    rejected = gw.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="SELL",
            type="MARKET",
            quantity=1.0,
            reduce_only=True,
        ),
        now=bars[0]["time"],
    ).client_order_id
    filled = gw.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=1.0),
        now=bars[0]["time"],
    ).client_order_id

    gw.match(bars[1], broker, 1)

    assert gw.get(rejected).status == OrderStatus.REJECTED
    assert gw.get(filled).executed_qty == 1.0
    assert acc.position is not None and acc.position.quantity == 1.0


def test_precision_rounding_refunds_unused_bar_capacity():
    broker = Broker(
        ExchangeRules(tick_size=0.01, step_size=1.0, min_notional=0.0),
        CostModel(0.0, 0.0, "percent", 0.0),
    )
    account = FuturesAccount(
        initial_capital=1_000_000,
        leverage=1,
        max_position_fraction=1,
        max_total_exposure=1,
    )
    gw = BacktestOrderGateway(
        "BTCUSDT",
        account,
        leverage=1,
        broker=broker,
        matcher=BarMatcher(max_participation=0.1),
    )
    bars = _bars([100, 100], volume=28.0)
    first = gw.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=1.9),
        now=bars[0]["time"],
    ).client_order_id
    second = gw.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=1.8),
        now=bars[0]["time"],
    ).client_order_id

    gw.match(bars[1], broker, 1)

    assert gw.get(first).executed_qty == 1.0
    assert gw.get(second).executed_qty == 1.0
    assert sum(fill.quantity for fill in gw.fills()) == 2.0


def test_splitting_an_order_does_not_increase_bar_capacity():
    bars = _bars([100, 94], volume=1000.0)

    _, one_gateway, one_broker = _gw(
        capital=1_000_000,
        matcher=BarMatcher(max_participation=0.1),
    )
    one_gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT", price=95.0, quantity=500.0),
        now=bars[0]["time"],
    )
    one_gateway.match(bars[1], one_broker, 1)

    _, split_gateway, split_broker = _gw(
        capital=1_000_000,
        matcher=BarMatcher(max_participation=0.1),
    )
    for _ in range(10):
        split_gateway.place(
            OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT", price=95.0, quantity=50.0),
            now=bars[0]["time"],
        )
    split_gateway.match(bars[1], split_broker, 1)

    assert sum(fill.quantity for fill in one_gateway.fills()) == 100.0
    assert sum(fill.quantity for fill in split_gateway.fills()) == 100.0


def test_passive_orders_use_price_time_priority_not_container_order():
    _, gw, broker = _gw(
        capital=1_000_000,
        matcher=BarMatcher(max_participation=0.1),
    )
    bars = _raw_bars([
        (100, 101, 99, 100),
        (100, 101, 94, 95),
    ], volume=1000.0)
    low_priority = gw.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT", price=95.0, quantity=100.0),
        now=bars[0]["time"],
    ).client_order_id
    high_priority = gw.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT", price=96.0, quantity=100.0),
        now=bars[0]["time"],
    ).client_order_id

    gw.match(bars[1], broker, 1)

    assert gw.get(high_priority).status == OrderStatus.FILLED
    assert gw.get(low_priority).status == OrderStatus.WORKING


def test_zero_volume_bar_cannot_fill_passive_limit():
    acc, gw, broker = _gw(matcher=BarMatcher())
    bars = _bars([100, 94], volume=0.0)
    cid = gw.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT", price=95.0, quantity=1.0),
        now=bars[0]["time"],
    ).client_order_id

    gw.match(bars[1], broker, 1)

    assert gw.get(cid).status == OrderStatus.WORKING
    assert gw.fills(cid) == []
    assert acc.position is None


def test_market_policy_defaults_to_partial_fill_then_expire():
    acc, gw, broker = _gw(
        capital=1_000_000,
        matcher=BarMatcher(max_participation=0.1),
    )
    bars = _bars([100, 100], volume=1000.0)
    cid = gw.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=250.0),
        now=bars[0]["time"],
    ).client_order_id

    gw.match(bars[1], broker, 1)

    assert gw.get(cid).status == OrderStatus.EXPIRED
    assert gw.get(cid).executed_qty == 100.0
    assert acc.position is not None and acc.position.quantity == 100.0


def test_partial_reduce_then_close():
    """A reduce-only SELL with partial fills trims the position over bars."""
    acc, gw, broker = _gw(
        capital=1_000_000,
        matcher=BarMatcher(max_participation=0.1, market_fill_policy="unlimited_fast"),
    )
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
    acc, gw, broker = _gw(
        capital=1_000_000,
        matcher=BarMatcher(max_participation=0.1, market_fill_policy="unlimited_fast"),
    )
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


def test_fok_quantity_is_canonicalized_before_all_or_none_check():
    broker = Broker(
        ExchangeRules(tick_size=0.01, step_size=1.0, min_notional=0.0),
        CostModel(0.0, 0.0, "percent", 0.0),
    )
    account = FuturesAccount(
        initial_capital=1_000_000,
        leverage=1,
        max_position_fraction=1,
        max_total_exposure=1,
    )
    gw = BacktestOrderGateway(
        "BTCUSDT",
        account,
        leverage=1,
        broker=broker,
        matcher=BarMatcher(),
    )
    bars = _raw_bars([
        (100, 101, 99, 100),
        (100, 101, 99, 100),
    ])
    cid = gw.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="BUY",
            type="LIMIT",
            price=101.0,
            quantity=1.9,
            time_in_force="FOK",
        ),
        now=bars[0]["time"],
    ).client_order_id

    gw.match(bars[1], broker, 1)

    view = gw.get(cid)
    assert view.orig_qty == 1.0
    assert view.executed_qty == 1.0
    assert view.status == OrderStatus.FILLED


def test_fok_flip_is_atomic_when_open_leg_fails_min_notional():
    broker = Broker(
        ExchangeRules(tick_size=0.01, step_size=0.01, min_notional=10.0),
        CostModel(0.0, 0.0, "percent", 0.0),
    )
    account = FuturesAccount(
        initial_capital=1_000_000,
        leverage=1,
        max_position_fraction=1,
        max_total_exposure=1,
    )
    gw = BacktestOrderGateway(
        "BTCUSDT",
        account,
        leverage=1,
        broker=broker,
        matcher=BarMatcher(),
    )
    bars = _raw_bars([
        (100, 101, 99, 100),
        (100, 101, 99, 100),
        (100, 101, 99, 100),
    ])
    gw.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=1.0),
        now=bars[0]["time"],
    )
    gw.match(bars[1], broker, 1)
    cid = gw.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="SELL",
            type="LIMIT",
            price=99.0,
            quantity=1.05,
            time_in_force="FOK",
        ),
        now=bars[1]["time"],
    ).client_order_id

    gw.match(bars[2], broker, 2)

    view = gw.get(cid)
    assert view.status == OrderStatus.EXPIRED
    assert view.executed_qty == 0.0
    assert gw.fills(cid) == []
    assert account.position is not None
    assert account.position.quantity == 1.0
    assert account.trades == []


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
