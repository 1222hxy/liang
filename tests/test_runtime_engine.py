"""Tests for the imperative ctx.orders runtime engine.

Covers the plan's phase-0/1/2 acceptance: frozen types, read-only providers that
agree with the underlying account, the order lifecycle state machine (incl. the
UNKNOWN reconcile contract), and an end-to-end strategy that trades purely
through ``ctx.data / ctx.account / ctx.positions / ctx.orders``. Zero-regression
of the spot / declarative-futures engines is guarded by their own test modules.
"""

from __future__ import annotations

from copy import deepcopy
import json
from dataclasses import replace

import pytest

from liang.backtest.engine import indicators
from liang.backtest.engine.broker import Broker, CostModel, ExchangeRules, Fill
from liang.backtest.engine.futures import FuturesEngineConfig
from liang.backtest.engine.futures.position import FuturesAccount
from liang.backtest.engine.runtime import run_runtime_backtest
from liang.backtest.engine.runtime.context import _coerce_intent
from liang.backtest.engine.runtime.orders import BacktestOrderGateway
from liang.backtest.engine.runtime.providers import AccountProvider, DataProvider, PositionProvider
from liang.backtest.engine.runtime.types import OrderIntent, OrderStatus
from liang.backtest.engine.strategy import create_strategy


def _bars(closes, *, start=1_700_000_000, step=3600, spread=0.5, volume=1000.0):
    bars = []
    for i, close in enumerate(closes):
        open_price = closes[i - 1] if i > 0 else close
        high = max(open_price, close) + spread
        low = min(open_price, close) - spread
        bars.append({
            "time": start + i * step,
            "open": round(open_price, 4),
            "high": round(high, 4),
            "low": round(low, 4),
            "close": round(close, 4),
            "volume": volume,
            "interval": "1h",
        })
    return bars


def _no_cost_broker():
    return Broker(ExchangeRules(0.0001, 0.00001, 0.0), CostModel(0.0, 0.0, "percent", 0.0))


def _fill(side, price, qty):
    return Fill(side=side, signal_price=price, fill_price=price, requested_quantity=qty,
                quantity=qty, notional=price * qty, fee=0.0, slippage_cost=0.0,
                precision_loss=0.0, is_maker=False)


# --- frozen types ------------------------------------------------------------

def test_order_status_active_and_terminal_partitions():
    assert OrderStatus.WORKING.is_active and not OrderStatus.WORKING.is_terminal
    assert OrderStatus.FILLED.is_terminal and not OrderStatus.FILLED.is_active
    # UNKNOWN may still exist at the venue after a timeout/5xx. It must remain
    # in the active safety set until reconciliation proves a terminal state.
    assert OrderStatus.UNKNOWN.is_active and not OrderStatus.UNKNOWN.is_terminal


def test_order_intent_defaults():
    intent = OrderIntent(symbol="BTCUSDT", side="BUY")
    assert intent.type == "MARKET"
    assert intent.reduce_only is False and intent.tags == []


# --- providers agree with the account ---------------------------------------

def test_account_and_position_providers_match_account():
    acc = FuturesAccount(initial_capital=10_000, leverage=4, max_position_fraction=1,
                         max_total_exposure=4)
    acc.open(_fill("BUY", 100.0, 20.0), side_sign=1, time=0, index=0, reason="t",
             leverage=4, mark_price=100.0, stop=None, take=None, trail=None)
    ap = AccountProvider(acc, CostModel(0.0002, 0.0004, "percent", 0.0))
    ap._advance(mark_price=110.0)
    assert abs(ap.equity - acc.equity(110.0)) < 1e-9
    assert abs(ap.unrealized_pnl - 200.0) < 1e-9        # (110-100)*20
    assert ap.fee_taker == 0.0004
    # equity 10200, initial margin = 2000/... notional 2000/lev4 = 500
    assert abs(ap.available_balance - (ap.equity - 500.0)) < 1e-9

    pp = PositionProvider(acc, "BTCUSDT")
    pp._advance(mark_price=110.0, time=123)
    view = pp.get("BTCUSDT")
    assert view is not None and view.qty == 20.0 and view.position_side == "LONG"
    assert abs(pp.net_exposure() - 20.0 * 110.0) < 1e-9


def test_data_provider_caches_default_indicator_series_and_invalidates_on_growth(monkeypatch):
    bars = _bars([100, 101, 102, 103])
    provider = DataProvider(bars, "BTCUSDT", "usdm_futures")
    real_ema = indicators.ema
    calls = 0

    def counted_ema(values, period):
        nonlocal calls
        calls += 1
        return real_ema(values, period)

    monkeypatch.setattr(indicators, "ema", counted_ema)
    expected = real_ema([100.0, 101.0, 102.0, 103.0], 2)
    for index, value in enumerate(expected):
        provider._advance(index, float(bars[index]["close"]), 0.0)
        assert provider.indicator("ema", period=2) == value
    assert calls == 1

    bars.append({
        "time": bars[-1]["time"] + 3600,
        "open": 103.0,
        "high": 104.5,
        "low": 102.5,
        "close": 104.0,
        "volume": 1000.0,
        "interval": "1h",
    })
    provider._advance(4, 104.0, 0.0)
    assert provider.indicator("ema", period=2) == real_ema(
        [100.0, 101.0, 102.0, 103.0, 104.0],
        2,
    )[4]
    assert calls == 2


def test_data_provider_bars_limit_returns_visible_tail():
    bars = _bars([100, 101, 102, 103, 104])
    provider = DataProvider(bars, "BTCUSDT", "usdm_futures")
    provider._advance(3, 103.0, 0.0)

    assert provider.bars(limit=2) == bars[2:4]


def test_coerce_intent_reports_unknown_strategy_fields():
    with pytest.raises(TypeError) as exc_info:
        _coerce_intent({
            "symbol": "BTCUSDT",
            "side": "BUY",
            "quantitty": 1.0,
        })

    message = str(exc_info.value)
    assert "unknown order field(s): quantitty" in message
    assert "quantity" in message


# --- order lifecycle state machine ------------------------------------------

def _gateway():
    acc = FuturesAccount(initial_capital=10_000, leverage=1, max_position_fraction=1,
                         max_total_exposure=1)
    return acc, BacktestOrderGateway("BTCUSDT", acc, leverage=1), _no_cost_broker()


def test_market_order_fills_at_next_open():
    acc, gw, broker = _gateway()
    b0, b1 = _bars([100, 100])
    gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=1.0),
             now=b0["time"])
    gw.match(b1, broker, 1)
    assert acc.position is not None and acc.position.side == "LONG"
    assert any(e.event_type == "FILLED" for e in gw.events)
    assert gw.open_order_count() == 0


def test_gateway_normalizes_lowercase_intent_before_risk_and_execution():
    acc, gw, broker = _gateway()
    b0, b1 = _bars([100, 100])
    raw = OrderIntent(
        symbol="btcusdt",
        side="buy",
        type="market",
        quantity=1.0,
        working_type="last_price",
        position_side="both",
        margin_mode="CROSS",
    )

    ticket = gw.place(raw, now=b0["time"])
    view = gw.get(ticket.client_order_id)

    assert ticket.accepted is True
    assert (ticket.symbol, ticket.side, ticket.type) == ("BTCUSDT", "BUY", "MARKET")
    assert view is not None
    assert (view.symbol, view.side, view.type, view.position_side) == (
        "BTCUSDT", "BUY", "MARKET", "BOTH",
    )
    assert raw.side == "buy"  # boundary normalization does not mutate strategy state
    gw.match(b1, broker, 1)

    assert acc.position is not None
    assert acc.position.side == "LONG"


def test_gateway_rejects_order_margin_mode_that_differs_from_account():
    _account, gateway, _broker = _gateway()
    ticket = gateway.place(OrderIntent(
        symbol="BTCUSDT",
        side="BUY",
        type="MARKET",
        quantity=1.0,
        margin_mode="isolated",
    ), now=0)

    assert ticket.accepted is False
    assert ticket.reject_reason == "margin-mode-mismatch"


def test_limit_order_works_then_fills_when_crossed():
    acc, gw, broker = _gateway()
    b0, b1, b2 = _bars([100, 100, 94])  # b1 low ~99.5 won't hit 95; b2 dips through
    cid = gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT", price=95.0,
                               quantity=1.0), now=b0["time"]).client_order_id
    gw.match(b1, broker, 1)
    assert gw.get(cid).status == OrderStatus.WORKING
    assert gw.open_order_count() == 1
    gw.match(b2, broker, 2)
    assert gw.get(cid).status == OrderStatus.FILLED
    assert acc.position is not None and abs(acc.position.entry_price - 95.0) < 1e-9


def test_cancel_removes_working_order():
    acc, gw, broker = _gateway()
    b0, b1 = _bars([100, 100])
    cid = gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT", price=90.0,
                               quantity=1.0), now=b0["time"]).client_order_id
    gw.match(b1, broker, 1)
    assert gw.cancel(cid, now=b1["time"]) is True
    assert gw.get(cid).status == OrderStatus.CANCELED
    assert gw.open_order_count() == 0


def test_cancel_all_normalizes_lowercase_symbol():
    _, gw, _ = _gateway()
    b0, _ = _bars([100, 100])
    cid = gw.place(
        OrderIntent(
            symbol="BTCUSDT", side="BUY", type="LIMIT",
            price=90.0, quantity=1.0,
        ),
        now=b0["time"],
    ).client_order_id

    assert gw.cancel_all("btcusdt", now=b0["time"]) == 1
    assert gw.get(cid).status == OrderStatus.CANCELED


def test_post_only_rejected_when_marketable():
    acc, gw, broker = _gateway()
    b0, b1 = _bars([100, 100])
    # BUY limit above the open would immediately take -> post-only reject.
    cid = gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT", price=105.0,
                               quantity=1.0, post_only=True), now=b0["time"]).client_order_id
    gw.match(b1, broker, 1)
    view = gw.get(cid)
    assert view.status == OrderStatus.REJECTED and view.reject_reason == "post-only-would-take"


def test_reduce_only_without_position_rejected():
    acc, gw, broker = _gateway()
    b0, b1 = _bars([100, 100])
    cid = gw.place(OrderIntent(symbol="BTCUSDT", side="SELL", type="MARKET", quantity=1.0,
                               reduce_only=True), now=b0["time"]).client_order_id
    gw.match(b1, broker, 1)
    assert gw.get(cid).status == OrderStatus.REJECTED
    assert acc.position is None


def test_unknown_state_is_reachable_and_reconciles():
    """A backtest never times out, but the UNKNOWN->reconcile contract must hold."""
    acc, gw, broker = _gateway()
    b0, _ = _bars([100, 100])
    cid = gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=1.0),
                   now=b0["time"]).client_order_id
    assert gw.mark_unknown(cid, now=b0["time"]) is True
    assert gw.get(cid).status == OrderStatus.UNKNOWN
    assert gw.reconcile(cid, OrderStatus.FILLED, now=b0["time"]) is True
    assert gw.get(cid).status == OrderStatus.FILLED
    kinds = [e.event_type for e in gw.events]
    assert "UNKNOWN" in kinds and "RECONCILED_FILLED" in kinds


# --- end-to-end strategy through ctx.* --------------------------------------

def test_runtime_strategy_trades_through_ctx():
    # Rising then falling trend so the EMA cross opens long then flips short.
    closes = [100 + i for i in range(15)] + [115 - 2 * i for i in range(15)]
    bars = _bars(closes)
    cfg = FuturesEngineConfig(
        initial_capital=10_000, rules=ExchangeRules(0.0001, 0.00001, 0.0),
        cost=CostModel(0.0, 0.0, "percent", 0.0), leverage=3,
        max_position_fraction=1.0, max_total_exposure=3,
    )
    strat = create_strategy("runtime-ema-cross",
                            {"emaFast": 3, "emaSlow": 6, "capitalFraction": 0.5, "leverage": 3})
    runtime = run_runtime_backtest(bars, strat, cfg, symbol="BTCUSDT")
    res = runtime.result
    assert len(res.equity_series) == len(bars)
    assert runtime.order_events, "strategy should have placed orders via ctx.orders"
    assert res.trades, "at least one round-trip trade expected"
    assert res.futures["market"] == "futures"
    # Flat at the end (final bar liquidates).
    assert res.exposure_series[-1]["value"] == 0.0


def test_runtime_trade_excursions_follow_bars_held_from_the_open():
    class BuyOnce:
        params = {}

        def prepare(self, bars):
            pass

        def on_bar(self, ctx):
            if ctx.index == 0:
                ctx.orders.place(OrderIntent(
                    symbol=ctx.symbol,
                    side="BUY",
                    type="MARKET",
                    quantity=1.0,
                ))

    bars = [
        {"time": 0, "open": 100.0, "high": 100.0, "low": 100.0,
         "close": 100.0, "volume": 1_000.0, "interval": "1h"},
        {"time": 3600, "open": 100.0, "high": 120.0, "low": 90.0,
         "close": 110.0, "volume": 1_000.0, "interval": "1h"},
        {"time": 7200, "open": 110.0, "high": 115.0, "low": 100.0,
         "close": 110.0, "volume": 1_000.0, "interval": "1h"},
    ]
    runtime = run_runtime_backtest(
        bars,
        BuyOnce(),
        FuturesEngineConfig(
            initial_capital=10_000.0,
            rules=ExchangeRules(0.0001, 0.00001, 0.0),
            cost=CostModel(0.0, 0.0, "percent", 0.0),
            leverage=1.0,
            max_position_fraction=1.0,
            max_total_exposure=1.0,
        ),
        symbol="BTCUSDT",
    )

    trade = runtime.result.trades[0]
    assert trade["mfePct"] == 0.2
    assert trade["maePct"] == -0.1


def test_runtime_forwards_mark_bars_to_trailing_orders_end_to_end():
    class PlaceTrailingOnce:
        params = {}

        def __init__(self):
            self.ticket = None

        def prepare(self, bars):
            pass

        def on_bar(self, ctx):
            if self.ticket is None:
                self.ticket = ctx.orders.place({
                    "symbol": ctx.symbol,
                    "side": "SELL",
                    "type": "TRAILING_STOP_MARKET",
                    "quantity": 1.0,
                    "activationPrice": 105.0,
                    "callbackRate": 10.0,
                })

    bars = _bars([100.0, 100.0, 100.0, 100.0], spread=0.0)
    mark_bars = [
        {**bars[0], "high": 100.0, "low": 100.0},
        {**bars[1], "high": 110.0, "low": 95.0},
        {**bars[2], "open": 105.0, "high": 109.0, "low": 98.0},
        {**bars[3], "high": 100.0, "low": 100.0},
    ]
    strategy = PlaceTrailingOnce()
    runtime = run_runtime_backtest(
        bars,
        strategy,
        FuturesEngineConfig(
            initial_capital=10_000.0,
            rules=ExchangeRules(0.0001, 0.00001, 0.0),
            cost=CostModel(0.0, 0.0, "percent", 0.0),
            leverage=1.0,
            max_position_fraction=1.0,
            max_total_exposure=1.0,
            mark_price_bars=mark_bars,
        ),
        symbol="BTCUSDT",
    )

    fills = [
        fill
        for fill in runtime.order_fills
        if fill["engineOrderId"] == strategy.ticket.engine_order_id
    ]
    assert len(fills) == 1
    assert fills[0]["price"] == 99.0
    assert fills[0]["isMaker"] is False
    assert any(
        event["orderType"] == "TRAILING_STOP_MARKET"
        and event["eventType"] == "FILLED"
        for event in runtime.order_events
    )


class _CheckpointParityStrategy:
    params = {}

    def prepare(self, bars):
        self.bar_count = len(bars)

    def initialize(self, ctx):
        ctx.state.setdefault("decisions", 0)
        ctx.state.setdefault("scheduled", 0)
        ctx.state.setdefault("fillCallbacks", 0)
        ctx.scheduler.run_daily(
            lambda callback_ctx: callback_ctx.state.__setitem__(
                "scheduled",
                callback_ctx.state["scheduled"] + 1,
            ),
            time="every_bar",
        )
        ctx.on(
            "fill",
            lambda callback_ctx, _fill: callback_ctx.state.__setitem__(
                "fillCallbacks",
                callback_ctx.state["fillCallbacks"] + 1,
            ),
        )

    def on_bar(self, ctx):
        ctx.state["decisions"] += 1
        if ctx.index == 0:
            ctx.orders.place(OrderIntent(
                symbol=ctx.symbol,
                side="BUY",
                type="LIMIT",
                price=101.0,
                quantity=5.0,
                tags=["checkpoint-open"],
            ))
        elif ctx.index == 4 and ctx.state["fillCallbacks"] == 3:
            ctx.orders.place(OrderIntent(
                symbol=ctx.symbol,
                side="SELL",
                type="MARKET",
                quantity=5.0,
                close_position=True,
                tags=["checkpoint-close"],
            ))


def _checkpoint_config():
    return FuturesEngineConfig(
        initial_capital=100_000.0,
        rules=ExchangeRules(0.01, 0.01, 0.0),
        cost=CostModel(0.0, 0.0, "percent", 0.0),
        leverage=1.0,
        max_position_fraction=1.0,
        max_total_exposure=1.0,
        max_participation=0.2,
    )


def test_runtime_checkpoint_resumes_byte_identically_from_every_bar_boundary():
    bars = _bars([100.0] * 10, spread=1.0, volume=10.0)
    uninterrupted = run_runtime_backtest(
        bars,
        _CheckpointParityStrategy(),
        _checkpoint_config(),
        symbol="BTCUSDT",
    )

    for cursor in range(len(bars) - 1):
        partial = run_runtime_backtest(
            bars,
            _CheckpointParityStrategy(),
            _checkpoint_config(),
            symbol="BTCUSDT",
            checkpoint_at=cursor,
        )
        checkpoint = json.loads(json.dumps(
            partial.checkpoint,
            allow_nan=False,
            sort_keys=True,
        ))
        resumed = run_runtime_backtest(
            bars,
            _CheckpointParityStrategy(),
            _checkpoint_config(),
            symbol="BTCUSDT",
            resume_from=checkpoint,
        )

        assert resumed == uninterrupted, f"checkpoint cursor {cursor} diverged"


class _MultiCheckpointParityStrategy:
    params = {}

    def prepare(self, bars):
        pass

    def initialize(self, ctx):
        ctx.state.setdefault("callbacks", 0)
        ctx.on(
            "fill",
            lambda callback_ctx, _fill: callback_ctx.state.__setitem__(
                "callbacks",
                callback_ctx.state["callbacks"] + 1,
            ),
        )

    def on_bar(self, ctx):
        if ctx.index == 1:
            for symbol in ("BTCUSDT", "ETHUSDT"):
                ctx.orders.place(OrderIntent(
                    symbol=symbol,
                    side="BUY",
                    quantity=2.0,
                    tags=["multi-checkpoint-open"],
                ))
        elif ctx.index == 5 and ctx.state["callbacks"] == 2:
            for position in ctx.positions.list():
                ctx.orders.place(OrderIntent(
                    symbol=position.symbol,
                    side="SELL",
                    quantity=abs(position.qty),
                    close_position=True,
                    tags=["multi-checkpoint-close"],
                ))


def test_multi_runtime_checkpoint_resumes_sparse_timeline_byte_identically():
    start = 1_700_000_000
    btc = _bars([100.0] * 8, start=start, volume=100.0)
    eth = _bars([10.0] * 7, start=start + 3600, volume=100.0)
    del eth[2]
    bars = {"BTCUSDT": btc, "ETHUSDT": eth}
    config = _checkpoint_config()

    uninterrupted = run_runtime_backtest(
        bars,
        _MultiCheckpointParityStrategy(),
        config,
        symbol="BTCUSDT",
    )
    for cursor in range(7):
        partial = run_runtime_backtest(
            bars,
            _MultiCheckpointParityStrategy(),
            _checkpoint_config(),
            symbol="BTCUSDT",
            checkpoint_at=cursor,
        )
        checkpoint = json.loads(json.dumps(partial.checkpoint, allow_nan=False))
        resumed = run_runtime_backtest(
            bars,
            _MultiCheckpointParityStrategy(),
            _checkpoint_config(),
            symbol="BTCUSDT",
            resume_from=checkpoint,
        )

        assert resumed == uninterrupted, f"multi checkpoint cursor {cursor} diverged"


def test_runtime_checkpoint_is_strict_json_and_rejects_mismatched_inputs():
    bars = _bars([100.0] * 6, spread=1.0, volume=10.0)
    partial = run_runtime_backtest(
        bars,
        _CheckpointParityStrategy(),
        _checkpoint_config(),
        symbol="BTCUSDT",
        checkpoint_at=2,
    )
    checkpoint = json.loads(json.dumps(partial.checkpoint, allow_nan=False))

    changed_bars = [dict(bar) for bar in bars]
    changed_bars[0]["close"] = 99.0
    with pytest.raises(ValueError, match="dataFingerprint"):
        run_runtime_backtest(
            changed_bars,
            _CheckpointParityStrategy(),
            _checkpoint_config(),
            symbol="BTCUSDT",
            resume_from=checkpoint,
        )

    changed_config = replace(_checkpoint_config(), leverage=2.0)
    with pytest.raises(ValueError, match="configFingerprint"):
        run_runtime_backtest(
            bars,
            _CheckpointParityStrategy(),
            changed_config,
            symbol="BTCUSDT",
            resume_from=checkpoint,
        )


def test_runtime_checkpoint_rejects_changed_scheduler_registration():
    class ChangedScheduleStrategy(_CheckpointParityStrategy):
        def initialize(self, ctx):
            ctx.scheduler.run_daily(lambda _ctx: None, time="12:00")

    bars = _bars([100.0] * 6, spread=1.0, volume=10.0)
    partial = run_runtime_backtest(
        bars,
        _CheckpointParityStrategy(),
        _checkpoint_config(),
        symbol="BTCUSDT",
        checkpoint_at=2,
    )

    with pytest.raises(ValueError, match="scheduler checkpoint registrations"):
        run_runtime_backtest(
            bars,
            ChangedScheduleStrategy(),
            _checkpoint_config(),
            symbol="BTCUSDT",
            resume_from=partial.checkpoint,
        )


@pytest.mark.parametrize("checkpoint_at", [True, 1.5, -1, 6])
def test_runtime_checkpoint_rejects_invalid_cursor(checkpoint_at):
    with pytest.raises(ValueError, match="checkpoint_at"):
        run_runtime_backtest(
            _bars([100.0] * 6),
            _CheckpointParityStrategy(),
            _checkpoint_config(),
            symbol="BTCUSDT",
            checkpoint_at=checkpoint_at,
        )


def test_native_ctx_universe_controls_the_active_risk_subset():
    class ActiveSubsetStrategy:
        params = {}

        def __init__(self):
            self.placed = False
            self.candidates = ()
            self.active = ()
            self.inactive_ticket = None
            self.active_ticket = None
            self.state = None

        def prepare(self, bars):
            pass

        def on_bar(self, ctx):
            if self.placed:
                return
            self.placed = True
            self.candidates = ctx.universe.candidates
            self.active = ctx.universe.set_active(["ETHUSDT"])
            self.state = ctx.state
            self.inactive_ticket = ctx.orders.place(OrderIntent(
                symbol="BTCUSDT", side="BUY", quantity=1.0,
            ))
            self.active_ticket = ctx.orders.place(OrderIntent(
                symbol="ETHUSDT", side="BUY", quantity=1.0,
            ))

    strategy = ActiveSubsetStrategy()
    runtime = run_runtime_backtest(
        {
            "BTCUSDT": _bars([100.0, 100.0, 100.0, 100.0]),
            "ETHUSDT": _bars([10.0, 10.0, 10.0, 10.0]),
        },
        strategy,
        FuturesEngineConfig(
            initial_capital=10_000.0,
            rules=ExchangeRules(0.0001, 0.00001, 0.0),
            cost=CostModel(0.0, 0.0, "percent", 0.0),
            leverage=1.0,
            max_position_fraction=1.0,
            max_total_exposure=1.0,
        ),
        symbol="BTCUSDT",
    )

    assert strategy.candidates == ("BTCUSDT", "ETHUSDT")
    assert strategy.active == ("ETHUSDT",)
    assert strategy.inactive_ticket.accepted is False
    assert strategy.inactive_ticket.reject_reason == "symbol-not-active"
    assert strategy.active_ticket.accepted is True
    assert strategy.state["active_universe"] == ["ETHUSDT"]
    assert [
        event["activeSymbols"]
        for event in runtime.result.events
        if event.get("eventType") == "UNIVERSE"
    ] == [["ETHUSDT"]]


def test_runtime_max_leverage_samples_every_mark_to_market_bar():
    class BuyAndHold:
        params = {}

        def __init__(self):
            self.placed = False

        def prepare(self, bars):
            pass

        def on_bar(self, ctx):
            if self.placed:
                return
            self.placed = True
            ctx.orders.place(OrderIntent(
                symbol=ctx.symbol, side="BUY", quantity=200.0,
            ))

    runtime = run_runtime_backtest(
        _bars([100.0, 100.0, 80.0, 80.0]),
        BuyAndHold(),
        FuturesEngineConfig(
            initial_capital=10_000.0,
            rules=ExchangeRules(0.01, 0.01, 0.0),
            cost=CostModel(0.0, 0.0, "percent", 0.0),
            leverage=5.0,
            max_position_fraction=5.0,
            max_total_exposure=5.0,
        ),
        symbol="BTCUSDT",
    )

    assert runtime.result.futures["maxLeverageUsed"] == max(
        point["value"] for point in runtime.result.leverage_series
    )


def test_runtime_max_drawdown_stop_flattens_and_disables_strategy():
    class BuyAndHold:
        params = {}

        def __init__(self):
            self.calls = 0

        def prepare(self, bars):
            pass

        def on_bar(self, ctx):
            self.calls += 1
            if self.calls == 1:
                ctx.orders.place(OrderIntent(
                    symbol=ctx.symbol, side="BUY", quantity=100.0,
                ))

    strategy = BuyAndHold()
    runtime = run_runtime_backtest(
        _bars([100.0, 100.0, 80.0, 80.0, 90.0]),
        strategy,
        FuturesEngineConfig(
            initial_capital=10_000.0,
            rules=ExchangeRules(0.01, 0.01, 0.0),
            cost=CostModel(0.0, 0.0, "percent", 0.0),
            leverage=1.0,
            max_position_fraction=1.0,
            max_total_exposure=1.0,
            max_drawdown_stop=0.10,
        ),
        symbol="BTCUSDT",
    )

    assert strategy.calls == 3
    assert runtime.result.trades[-1]["exitReason"] == "max-drawdown-stop"
    assert runtime.result.exposure_series[-1]["value"] == 0
    assert any(event.get("type") == "risk-stop" for event in runtime.result.events)


def test_runtime_report_has_lifecycle_and_futures_fields():
    from liang.backtest.analysis import (
        STRATEGY_PRESETS,
        build_analysis_report,
        build_mock_price_bars,
    )

    bars = build_mock_price_bars(symbol="BTCUSDT", interval="1h",
                                 start_date="2025-01-01", end_date="2025-01-15")
    preset = next(p for p in STRATEGY_PRESETS if p["id"] == "runtime-ema-cross")
    report = build_analysis_report(bars=bars, strategy=deepcopy(preset), symbol="BTCUSDT",
                                   interval="1h", initial_capital=10_000.0, data_files=[],
                                   source_mode="mock")
    assert report["meta"]["engine"] == "futures-runtime-engine"
    assert report["strategy"]["market"] == "futures"
    assert report["configSnapshot"]["dataset"]["marketType"] == "futures"
    assert "orderLifecycle" in report
    assert "leverage" in report["series"]
    directions = {t["direction"] for t in report["trades"]}
    assert directions <= {"LONG", "SHORT"}
