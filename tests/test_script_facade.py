"""Tests for the script-style façade + the position-resize accounting it needs.

Two layers:

1. **Account resize math** (``add_to_position`` / ``reduce_position`` + gateway
   flip) verified against **hand-computed golden numbers** — including the
   path-equivalence invariant (splitting a close into N slices at one price
   realizes exactly the same PnL as one full close) and proportional entry-fee
   attribution. These are the money-critical assertions.
2. **Façade end-to-end**: a user ``.py`` strategy driving ``order_target_value``
   through open → reduce → add → flip → flat, plus the single-symbol / stock-API
   / no-live-SDK guard rails.
"""

from __future__ import annotations

import datetime as dt
import json
from types import SimpleNamespace

import pytest

from liang.backtest.analysis import declared_script_config
from liang.backtest.engine.broker import Broker, CostModel, ExchangeRules, Fill
from liang.backtest.engine.futures import FuturesEngineConfig
from liang.backtest.engine.futures.position import FuturesAccount
from liang.backtest.engine.runtime import run_runtime_backtest
from liang.backtest.engine.runtime.orders import BacktestOrderGateway
from liang.backtest.engine.runtime.facade import FacadeRuntime, load_script_strategy
from liang.backtest.engine.runtime.types import (
    OrderIntent,
    OrderStatus,
    OrderTicket,
)


def _bars(closes, *, start=1_700_000_000, step=3600, spread=0.5, volume=1_000_000.0):
    bars = []
    for i, close in enumerate(closes):
        open_price = closes[i - 1] if i > 0 else close
        high = max(open_price, close) + spread
        low = min(open_price, close) - spread
        bars.append({
            "time": start + i * step,
            "open": round(open_price, 4), "high": round(high, 4),
            "low": round(low, 4), "close": round(close, 4),
            "volume": volume, "interval": "1h",
        })
    return bars


def _no_cost_broker():
    return Broker(ExchangeRules(0.0001, 0.00001, 0.0), CostModel(0.0, 0.0, "percent", 0.0))


def _fill(side, price, qty, *, fee=0.0, slippage=0.0):
    return Fill(side=side, signal_price=price, fill_price=price, requested_quantity=qty,
                quantity=qty, notional=price * qty, fee=fee, slippage_cost=slippage,
                precision_loss=0.0, is_maker=False)


def _open_long(acc, qty, price, *, fee=0.0, lev=1.0):
    acc.open(_fill("BUY", price, qty, fee=fee), side_sign=1, time=0, index=0, reason="t",
             leverage=lev, mark_price=price, stop=None, take=None, trail=None)


def test_strategy_declares_account_and_position_management_config():
    strategy = load_script_strategy(
        source=(
            "set_strategy_config(market='futures', leverage=5, margin_mode='cross', "
            "max_position_fraction=0.75, max_total_exposure=3)\n"
            "set_universe(['BTCUSDT', 'ETHUSDT'])\n"
            "def initialize(context):\n    pass\n"
            "def handle_data(context, data):\n    pass\n"
        ),
        filename="managed.py",
        params={"leverage": 2},
    )

    assert strategy.runtime.strategy_config == {
        "market": "futures",
        "leverage": 5.0,
        "marginMode": "cross",
        "capitalFraction": 0.75,
        "maxTotalExposure": 3.0,
    }


def test_static_strategy_config_merges_multiple_calls_like_runtime():
    source = (
        "set_strategy_config(market='spot')\n"
        "set_strategy_config(max_position_fraction=0.5)\n"
    )
    runtime = FacadeRuntime()
    runtime.set_strategy_config(market="spot")
    runtime.set_strategy_config(max_position_fraction=0.5)

    assert declared_script_config(source) == runtime.strategy_config == {
        "market": "spot",
        "leverage": 1.0,
        "marginMode": "cross",
        "capitalFraction": 0.5,
        "maxTotalExposure": 1.0,
    }


# --- add_to_position: blended entry, no realized PnL ------------------------

def test_add_to_position_blends_entry_and_margin():
    acc = FuturesAccount(initial_capital=10_000, leverage=1)
    _open_long(acc, 10.0, 100.0)                 # entry 100, im 1000
    acc.add_to_position(_fill("BUY", 120.0, 10.0), side_sign=1, time=0, index=1,
                        leverage=1.0, mark_price=120.0)
    pos = acc.position
    # VWAP entry = (10*100 + 10*120)/20 = 110
    assert abs(pos.entry_price - 110.0) < 1e-9
    assert abs(pos.quantity - 20.0) < 1e-9
    assert abs(pos.initial_margin - 2200.0) < 1e-9     # 1000 + 120*10/1
    assert acc.trades == []                              # an add books no trade
    assert abs(acc.wallet_balance - 10_000.0) < 1e-9    # no cost -> wallet flat


# --- reduce_position: realized PnL on the slice only ------------------------

def test_reduce_position_realizes_slice_pnl_and_shrinks_lot():
    acc = FuturesAccount(initial_capital=10_000, leverage=1)
    _open_long(acc, 10.0, 100.0)
    trade = acc.reduce_position(_fill("SELL", 130.0, 4.0), time=10, index=1, exit_reason="rebal")
    # gross = (130-100)*4 = 120
    assert abs(trade["grossPnl"] - 120.0) < 1e-9
    assert trade["partial"] is True and trade["quantity"] == 4.0
    assert abs(acc.wallet_balance - 10_120.0) < 1e-9
    pos = acc.position
    assert abs(pos.quantity - 6.0) < 1e-9               # 10 - 4 remains
    assert abs(pos.entry_price - 100.0) < 1e-9          # entry unchanged
    assert abs(pos.initial_margin - 600.0) < 1e-9       # 1000 * (1 - 0.4)


def test_reduce_position_attributes_entry_fee_proportionally():
    acc = FuturesAccount(initial_capital=10_000, leverage=1)
    _open_long(acc, 10.0, 100.0, fee=1.0)               # entry fee 1.0 debited at open
    assert abs(acc.wallet_balance - 9_999.0) < 1e-9
    trade = acc.reduce_position(_fill("SELL", 100.0, 4.0, fee=0.4), time=10, index=1,
                                exit_reason="rebal")
    # same price -> gross 0; fees = entry_portion(1.0*0.4) + exit(0.4) = 0.8
    assert abs(trade["grossPnl"]) < 1e-9
    assert abs(trade["fees"] - 0.8) < 1e-9
    assert abs(trade["pnl"] - (-0.8)) < 1e-9
    # wallet only re-debits the exit fee (entry fee was taken at open): 9999 - 0.4
    assert abs(acc.wallet_balance - 9_998.6) < 1e-9
    # remaining entry fee conserved: 1.0 - 0.4 = 0.6
    assert abs(acc.position.entry_fee - 0.6) < 1e-9


# --- path equivalence: N partial reduces == one full close (golden) ---------

def test_partial_reduces_reconstruct_full_close_pnl():
    acc = FuturesAccount(initial_capital=10_000, leverage=1)
    _open_long(acc, 10.0, 100.0)
    p = 130.0
    g1 = acc.reduce_position(_fill("SELL", p, 3.0), time=1, index=1, exit_reason="s")["grossPnl"]
    g2 = acc.reduce_position(_fill("SELL", p, 3.0), time=2, index=2, exit_reason="s")["grossPnl"]
    g3 = acc.close(_fill("SELL", p, 4.0), time=3, index=3, exit_reason="s")["grossPnl"]
    total = g1 + g2 + g3
    # one full close of 10 @ 130 would realize (130-100)*10 = 300
    assert abs(total - 300.0) < 1e-9
    assert acc.position is None
    assert abs(acc.wallet_balance - 10_300.0) < 1e-9    # conservation


# --- gateway flip: close-then-open through zero -----------------------------

def test_gateway_flip_through_zero():
    acc = FuturesAccount(initial_capital=100_000, leverage=1,
                         max_position_fraction=1, max_total_exposure=1)
    gw = BacktestOrderGateway("BTCUSDT", acc, leverage=1)
    broker = _no_cost_broker()
    b0, b1, b2 = _bars([100, 100, 100])

    gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=10.0), now=b0["time"])
    gw.match(b1, broker, 1)
    assert acc.position.quantity == 10.0

    flip = gw.place(OrderIntent(symbol="BTCUSDT", side="SELL", type="MARKET", quantity=15.0),
                    now=b1["time"])
    gw.match(b2, broker, 2)
    # flip = close 10 long, open 5 short
    assert acc.position is not None
    assert abs(acc.position.quantity - (-5.0)) < 1e-9
    assert acc.position.side == "SHORT"
    assert len(acc.trades) == 1                          # the close leg booked one trade
    filled = [e for e in gw.events
              if e.client_order_id == flip.client_order_id and e.event_type == "FILLED"]
    assert len(filled) == 1                              # one FILLED event for the flip order


# --- façade end-to-end: order_target_value open/reduce/add/flip/flat --------

_SCRIPT_SOURCE = """
def initialize(context):
    context.g.n = 0
    set_universe("BTCUSDT")

def handle_data(context, data):
    context.g.n += 1
    n = context.g.n
    if n == 1:
        order_target_value("BTCUSDT", 5000)     # open long
    elif n == 3:
        order_target_value("BTCUSDT", 2000)     # partial reduce
    elif n == 5:
        order_target_value("BTCUSDT", 8000)     # add
    elif n == 7:
        order_target_value("BTCUSDT", -3000)    # flip to short
    elif n == 9:
        order_target_value("BTCUSDT", 0)        # flat
"""


def _cfg():
    return FuturesEngineConfig(
        initial_capital=100_000, rules=ExchangeRules(0.0001, 0.00001, 0.0),
        cost=CostModel(0.0, 0.0, "percent", 0.0), leverage=1,
        max_position_fraction=1.0, max_total_exposure=1.0,
    )


def test_script_order_target_drives_resize_end_to_end():
    bars = _bars([100.0] * 12)
    strat = load_script_strategy(source=_SCRIPT_SOURCE, filename="rotate.py", params={})
    runtime = run_runtime_backtest(bars, strat, _cfg(), symbol="BTCUSDT")
    res = runtime.result
    assert len(res.equity_series) == len(bars)
    assert runtime.order_events, "order_target_value should have placed orders"
    assert res.trades, "reduce/flip/flat should book trades"
    # Final bar liquidates -> flat book.
    assert res.exposure_series[-1]["value"] == 0.0
    # Conservation: at a flat all-same-price path with no cost, equity is preserved.
    assert abs(res.equity_series[-1]["value"] - 100_000.0) < 1e-6


def test_record_collects_deterministic_series_and_last_call_wins_per_bar():
    source = """
def initialize(context):
    set_universe("BTCUSDT")
    g.n = 0

def handle_data(context, data):
    g.n += 1
    record(signal=g.n, threshold=0.5)
    record(signal=g.n * 10)
"""
    bars = _bars([100.0] * 6)
    strategy = load_script_strategy(source=source, filename="record.py")

    runtime = run_runtime_backtest(bars, strategy, _cfg(), symbol="BTCUSDT")

    assert runtime.custom_series == {
        "signal": [
            {"time": bar["time"], "value": float((index + 1) * 10)}
            for index, bar in enumerate(bars[:-1])
        ],
        "threshold": [
            {"time": bar["time"], "value": 0.5}
            for bar in bars[:-1]
        ],
    }


def test_script_checkpoint_restores_g_record_and_scheduler_from_fresh_instance():
    source = """
def scheduled(context):
    g.scheduled += 1

def initialize(context):
    g.bars = 0
    g.scheduled = 0
    g.before = 0
    run_daily(scheduled, time="every_bar")

def before_trading_start(context):
    g.before += 1

def handle_data(context, data):
    g.bars += 1
    log.info("bar", g.bars)
    record(bars=g.bars, scheduled=g.scheduled)
    if g.bars == 1:
        order("BTCUSDT", 5)
    elif g.bars == 5:
        order_target("BTCUSDT", 0)
"""
    bars = _bars([100.0] * 9, volume=10.0)
    uninterrupted_strategy = load_script_strategy(
        source=source,
        filename="checkpoint.py",
    )
    uninterrupted = run_runtime_backtest(
        bars,
        uninterrupted_strategy,
        _cfg(),
        symbol="BTCUSDT",
    )

    for cursor in range(len(bars) - 1):
        partial = run_runtime_backtest(
            bars,
            load_script_strategy(source=source, filename="checkpoint.py"),
            _cfg(),
            symbol="BTCUSDT",
            checkpoint_at=cursor,
        )
        checkpoint = json.loads(json.dumps(partial.checkpoint, allow_nan=False))
        resumed_strategy = load_script_strategy(
            source=source,
            filename="checkpoint.py",
        )
        resumed = run_runtime_backtest(
            bars,
            resumed_strategy,
            _cfg(),
            symbol="BTCUSDT",
            resume_from=checkpoint,
        )

        assert resumed == uninterrupted, f"script checkpoint cursor {cursor} diverged"
        assert resumed_strategy.runtime.g.bars == len(bars) - 1
        assert resumed_strategy.runtime.g.scheduled == len(bars) - 1
        assert resumed_strategy.runtime.g.before == uninterrupted_strategy.runtime.g.before
        assert (
            resumed_strategy.runtime.log.records
            == uninterrupted_strategy.runtime.log.records
        )


def test_record_enforces_series_limit_atomically():
    runtime = FacadeRuntime()
    runtime.bind(SimpleNamespace(symbol="BTCUSDT", now=123))
    runtime.record(**{f"series_{index}": index for index in range(16)})

    with pytest.raises(ValueError, match="at most 16"):
        runtime.record(overflow=1)

    assert len(runtime.custom_series) == 16
    assert "overflow" not in runtime.custom_series


def test_script_multi_symbol_universe_and_stock_apis_guarded():
    rt = FacadeRuntime()
    rt.set_universe(["btcusdt", "ETHUSDT"])
    assert rt.universe == "BTCUSDT"
    assert rt.universe_symbols == ["BTCUSDT", "ETHUSDT"]
    from liang.backtest.engine.runtime.facade.api import build_namespace
    ns = build_namespace(rt)
    assert callable(ns["set_active_universe"])
    with pytest.raises(NotImplementedError):
        ns["get_fundamentals"]("q")


def test_set_universe_is_a_static_candidate_declaration():
    runtime = FacadeRuntime()
    runtime.set_universe(["BTCUSDT", "ETHUSDT"])
    runtime.set_universe(["BTCUSDT", "ETHUSDT"])

    with pytest.raises(ValueError, match="static candidate pool"):
        runtime.set_universe(["BTCUSDT", "SOLUSDT"])
    with pytest.raises(ValueError, match="static candidate pool"):
        runtime.set_active_universe(["DOGEUSDT"])


def test_facade_callables_and_context_hide_runtime_references():
    from liang.backtest.engine.runtime.facade.api import build_namespace

    rt = FacadeRuntime()
    namespace = build_namespace(rt)
    assert callable(namespace["order"])
    with pytest.raises(AttributeError):
        _ = namespace["order"].__self__
    with pytest.raises(AttributeError):
        _ = namespace["order"].__class__
    with pytest.raises(AttributeError):
        _ = rt.context._runtime
    with pytest.raises(AttributeError):
        _ = rt.context.__dict__


def test_facade_universe_must_match_bound_runtime_symbol():
    rt = FacadeRuntime()
    rt.set_universe("ethusdt")
    with pytest.raises(ValueError, match="does not match"):
        rt.bind(SimpleNamespace(symbol="BTCUSDT"))

    bound = FacadeRuntime()
    bound.bind(SimpleNamespace(symbol="btcusdt"))
    assert bound.universe == "BTCUSDT"
    with pytest.raises(ValueError, match="does not match"):
        bound.set_universe("ETHUSDT")


def test_multi_symbol_script_routes_data_history_and_target_orders():
    source = """
def initialize(context):
    set_universe(["BTCUSDT", "ETHUSDT"])
    g.rows = []
    g.placed = False
    g.primary = None
    g.universe = []

def handle_data(context, data):
    g.primary = context.symbol
    g.universe = context.universe
    g.rows.append([data["BTCUSDT"].close, data["ETHUSDT"].close,
                   data["ETHUSDT"].stale])
    btc = history("BTCUSDT", 2, "close")
    if len(btc) == 2 and btc[-1] > btc[-2] and not g.placed:
        order_target_percent("ETHUSDT", 0.1)
        g.placed = True
"""
    strategy = load_script_strategy(source=source, filename="rotation.py")
    runtime = run_runtime_backtest(
        {
            "BTCUSDT": _bars([100.0, 110.0, 120.0, 130.0]),
            "ETHUSDT": _bars([10.0, 11.0, 12.0, 13.0]),
        },
        strategy,
        _cfg(),
        symbol="BTCUSDT",
    )

    submitted = [
        event for event in runtime.order_events
        if event["eventType"] == "SUBMITTED"
    ]
    assert [event["symbol"] for event in submitted] == ["ETHUSDT"]
    assert strategy.runtime.g.primary == "BTCUSDT"
    assert strategy.runtime.g.universe == ["BTCUSDT", "ETHUSDT"]
    assert strategy.runtime.g.rows[:2] == [
        [100.0, 10.0, False],
        [110.0, 11.0, False],
    ]
    assert "active_universe" not in strategy.runtime.ctx.state
    assert not any(
        event.get("eventType") == "UNIVERSE"
        for event in runtime.result.events
    )


def test_monthly_active_universe_rotation_is_deterministic_and_audited():
    source = """
def rotate(context):
    symbols = ["BTCUSDT", "ETHUSDT"]
    scores = {}
    for symbol in symbols:
        closes = history(symbol, 2, "close")
        scores[symbol] = closes[-1] / closes[-2] - 1 if len(closes) == 2 else 0.0
    selected = max(symbols, key=lambda symbol: scores[symbol])
    set_active_universe([selected])
    for symbol in symbols:
        order_target_percent(symbol, 0.2 if symbol == selected else 0.0)
    g.selected.append(selected)

def initialize(context):
    set_universe(["BTCUSDT", "ETHUSDT"])
    g.selected = []
    g.visible = []
    g.active = []
    run_monthly(rotate, monthday=1, time="00:00")

def handle_data(context, data):
    g.visible.append(sorted(data))
    g.active.append(context.active_universe)
"""
    timestamps = [
        dt.datetime(2024, 1, 1, tzinfo=dt.timezone.utc),
        dt.datetime(2024, 1, 2, tzinfo=dt.timezone.utc),
        dt.datetime(2024, 2, 1, tzinfo=dt.timezone.utc),
        dt.datetime(2024, 2, 2, tzinfo=dt.timezone.utc),
        dt.datetime(2024, 2, 3, tzinfo=dt.timezone.utc),
    ]

    def run_once():
        bars = {
            "BTCUSDT": _bars([100.0] * len(timestamps)),
            "ETHUSDT": _bars([10.0, 10.0, 20.0, 20.0, 20.0]),
        }
        for rows in bars.values():
            for bar, timestamp in zip(rows, timestamps):
                bar["time"] = int(timestamp.timestamp())
        strategy = load_script_strategy(source=source, filename="monthly-rotation.py")
        runtime = run_runtime_backtest(
            bars,
            strategy,
            _cfg(),
            symbol="BTCUSDT",
        )
        return strategy, runtime

    first_strategy, first = run_once()
    second_strategy, second = run_once()
    universe_events = [
        event
        for event in first.result.events
        if event.get("eventType") == "UNIVERSE"
    ]

    assert [event["activeSymbols"] for event in universe_events] == [
        ["BTCUSDT"],
        ["ETHUSDT"],
    ]
    assert all(
        event["candidateSymbols"] == ["BTCUSDT", "ETHUSDT"]
        for event in universe_events
    )
    assert first_strategy.runtime.ctx.state["active_universe"] == ["ETHUSDT"]
    assert first_strategy.runtime.g.selected == ["BTCUSDT", "ETHUSDT"]
    assert first_strategy.runtime.g.visible == [
        ["BTCUSDT", "ETHUSDT"],
    ] * 4
    assert first_strategy.runtime.g.active == [
        ["BTCUSDT"],
        ["BTCUSDT"],
        ["ETHUSDT"],
        ["ETHUSDT"],
    ]
    assert {trade["symbol"] for trade in first.result.trades} == {
        "BTCUSDT",
        "ETHUSDT",
    }
    assert first.result.events == second.result.events
    assert first.order_events == second.order_events
    assert first.result.equity_series == second.result.equity_series
    assert second_strategy.runtime.ctx.state["active_universe"] == ["ETHUSDT"]


def test_prelisting_symbol_field_read_has_actionable_error():
    source = """
def initialize(context):
    set_universe(["BTCUSDT", "ETHUSDT"])

def handle_data(context, data):
    data["ETHUSDT"].close
"""
    strategy = load_script_strategy(source=source, filename="prelisting.py")
    btc = _bars([100.0, 101.0, 102.0, 103.0])
    eth = _bars([10.0, 11.0], start=btc[2]["time"])

    with pytest.raises(
        ValueError,
        match=r"ETHUSDT.*before its first listed bar",
    ):
        run_runtime_backtest(
            {"BTCUSDT": btc, "ETHUSDT": eth},
            strategy,
            _cfg(),
            symbol="BTCUSDT",
        )


def test_order_target_portfolio_is_sorted_and_exposes_portfolio_risk_view():
    source = """
def initialize(context):
    set_universe(["BTCUSDT", "ETHUSDT"])
    g.placed = False
    g.snapshot = None

def handle_data(context, data):
    if not g.placed:
        order_target_portfolio({"ETHUSDT": -0.2, "BTCUSDT": 0.3})
        g.placed = True
        return
    if g.snapshot is None:
        p = context.portfolio
        g.snapshot = {
            "exposures": p.exposures,
            "weights": p.weights,
            "grossExposure": p.gross_exposure,
            "netExposure": p.net_exposure,
            "grossLeverage": p.gross_leverage,
            "netLeverage": p.net_leverage,
        }
"""
    strategy = load_script_strategy(source=source, filename="portfolio.py")
    runtime = run_runtime_backtest(
        {
            "BTCUSDT": _bars([100.0] * 4),
            "ETHUSDT": _bars([10.0] * 4),
        },
        strategy,
        _cfg(),
        symbol="BTCUSDT",
    )

    submitted = [
        event["symbol"] for event in runtime.order_events
        if event["eventType"] == "SUBMITTED"
    ]
    assert submitted == ["BTCUSDT", "ETHUSDT"]
    snapshot = strategy.runtime.g.snapshot
    assert snapshot["exposures"] == {
        "BTCUSDT": pytest.approx(30_000.0),
        "ETHUSDT": pytest.approx(-20_000.0),
    }
    assert snapshot["weights"] == {
        "BTCUSDT": pytest.approx(0.3),
        "ETHUSDT": pytest.approx(-0.2),
    }
    assert snapshot["grossExposure"] == pytest.approx(50_000.0)
    assert snapshot["netExposure"] == pytest.approx(10_000.0)
    assert snapshot["grossLeverage"] == pytest.approx(0.5)
    assert snapshot["netLeverage"] == pytest.approx(0.1)


def test_order_target_counts_active_remaining_quantity():
    source = """
def initialize(context):
    set_universe("BTCUSDT")

def handle_data(context, data):
    order_target("BTCUSDT", 1)
    order_target("BTCUSDT", 1)
"""
    strategy = load_script_strategy(source=source, filename="pending-target.py")
    runtime = run_runtime_backtest(
        _bars([100.0, 100.0, 100.0, 100.0]),
        strategy,
        _cfg(),
        symbol="BTCUSDT",
    )
    submitted = [
        event
        for event in runtime.order_events
        if event["eventType"] == "SUBMITTED"
    ]
    assert len(submitted) == 1


def test_facade_rejected_order_logs_and_raises():
    class RejectedOrders:
        def place(self, intent):
            return OrderTicket(
                engine_order_id="eng-1",
                client_order_id="cid-1",
                symbol=intent.symbol,
                side=intent.side,
                type=intent.type,
                status=OrderStatus.REJECTED,
                accepted=False,
                reject_reason="risk-limit",
            )

    runtime = FacadeRuntime()
    runtime.bind(SimpleNamespace(symbol="BTCUSDT", orders=RejectedOrders()))
    with pytest.raises(RuntimeError, match="order rejected"):
        runtime.order("BTCUSDT", 1)
    assert runtime.log.records == [
        ("error", "order rejected for BTCUSDT: risk-limit"),
    ]


def test_run_daily_honors_utc_time_once_per_day():
    source = """
def scheduled(context):
    g.calls.append(context.current_dt.isoformat())

def initialize(context):
    g.calls = []
    run_daily(scheduled, time="09:30")

def handle_data(context, data):
    pass
"""
    timestamps = [
        dt.datetime(2024, 1, 1, 9, 0, tzinfo=dt.timezone.utc),
        dt.datetime(2024, 1, 1, 9, 29, tzinfo=dt.timezone.utc),
        dt.datetime(2024, 1, 1, 9, 30, tzinfo=dt.timezone.utc),
        dt.datetime(2024, 1, 1, 10, 0, tzinfo=dt.timezone.utc),
        dt.datetime(2024, 1, 2, 9, 31, tzinfo=dt.timezone.utc),
        dt.datetime(2024, 1, 2, 10, 0, tzinfo=dt.timezone.utc),
    ]
    bars = _bars([100.0] * len(timestamps))
    for bar, timestamp in zip(bars, timestamps):
        bar["time"] = int(timestamp.timestamp())

    strategy = load_script_strategy(source=source, filename="scheduled.py")
    run_runtime_backtest(bars, strategy, _cfg(), symbol="BTCUSDT")

    assert strategy.runtime.g.calls == [
        "2024-01-01T09:30:00+00:00",
        "2024-01-02T09:31:00+00:00",
    ]


@pytest.mark.parametrize(
    ("misfire", "expected_calls", "expected_action"),
    [
        (None, 4, None),
        ("skip", 0, "skipped"),
        ("fire_once", 1, "fired-once"),
    ],
)
def test_run_daily_misfire_policy_is_reported_by_runner(
    misfire,
    expected_calls,
    expected_action,
):
    argument = "" if misfire is None else f", misfire={misfire!r}"
    source = f"""
def scheduled(context):
    g.calls += 1

def initialize(context):
    g.calls = 0
    run_daily(scheduled, time="09:30"{argument})

def handle_data(context, data):
    pass
"""
    timestamps = [
        dt.datetime(2024, 1, 1, 9, 0, tzinfo=dt.timezone.utc),
        dt.datetime(2024, 1, 4, 10, 0, tzinfo=dt.timezone.utc),
        dt.datetime(2024, 1, 4, 11, 0, tzinfo=dt.timezone.utc),
    ]
    bars = _bars([100.0] * len(timestamps))
    for bar, timestamp in zip(bars, timestamps):
        bar["time"] = int(timestamp.timestamp())

    strategy = load_script_strategy(source=source, filename="misfire.py")
    runtime = run_runtime_backtest(bars, strategy, _cfg(), symbol="BTCUSDT")

    assert strategy.runtime.g.calls == expected_calls
    misfires = [
        event for event in runtime.result.events
        if event.get("eventType") == "MISFIRE"
    ]
    if expected_action is None:
        assert misfires == []
    else:
        assert len(misfires) == 1
        assert misfires[0]["policy"] == misfire
        assert misfires[0]["action"] == expected_action
        assert misfires[0]["missedCount"] == 4


@pytest.mark.parametrize("value", ["", "9:30", "24:00", "12:60", "noon", None])
def test_run_daily_rejects_invalid_or_ignored_times(value):
    rt = FacadeRuntime()
    with pytest.raises(ValueError, match="run_daily time|invalid run_daily"):
        rt.run_daily(lambda context: None, value)


def test_script_forbids_importing_binance_sdk():
    src = "import binance\ndef initialize(context):\n    pass\ndef handle_data(c, d):\n    pass\n"
    with pytest.raises(ImportError):
        load_script_strategy(source=src, filename="evil.py", params={})


def test_script_can_import_only_the_pure_research_modules():
    source = """
from liang.backtest.engine.indicators import obv
from liang.backtest.engine.cross_section import rank

def initialize(context):
    pass

def handle_data(context, data):
    pass
"""
    strategy = load_script_strategy(source=source, filename="research.py")
    assert strategy is not None

    forbidden = """
from liang.backtest.engine.runtime import run_runtime_backtest
def initialize(context):
    pass
def handle_data(context, data):
    pass
"""
    with pytest.raises(ImportError):
        load_script_strategy(source=forbidden, filename="runtime-access.py")


def test_script_requires_initialize_and_handle_data():
    with pytest.raises(ValueError):
        load_script_strategy(source="def initialize(c):\n    pass\n", filename="x.py", params={})
