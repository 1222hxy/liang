"""Behavior tests for the BTC Donchian ATR Bundle."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from liang.strategy.testing import load_frozen_bundle
from liang.strategy_bundles import freeze_strategy_bundle


BUNDLE_ROOT = Path(__file__).parents[1]
TEST_PARAMS = {
    "entry_lookback": 5,
    "exit_lookback": 3,
    "atr_period": 3,
    "atr_stop_multiple": 2.0,
    "risk_per_trade": 0.01,
    "max_target_fraction": 0.8,
    "cooldown_bars": 2,
}


class _Orders:
    def __init__(self) -> None:
        self.open_count = 0

    def open_order_count(self, _symbol):
        return self.open_count


class _Positions:
    def __init__(self) -> None:
        self.position = None
        self.targets = []

    def get(self, _symbol):
        return self.position

    def target_percent(self, target, symbol, *, tags=()):
        ticket = SimpleNamespace(client_order_id=f"ticket-{len(self.targets) + 1}")
        self.targets.append((target, symbol, tags, ticket.client_order_id))
        return ticket


def _bar(close, *, high=None, low=None):
    return {
        "open": close,
        "high": close + 1.0 if high is None else high,
        "low": close - 1.0 if low is None else low,
        "close": close,
        "volume": 1.0,
    }


def _flat_history(close=100.0):
    return [_bar(close) for _ in range(5)]


def _load(params=None, state=None):
    frozen = freeze_strategy_bundle(BUNDLE_ROOT)
    loaded = load_frozen_bundle(
        frozen.snapshot.to_dict(),
        params={**TEST_PARAMS, **(params or {})},
        strategy_id=frozen.manifest.id,
        strategy_name=frozen.manifest.name,
        market="futures",
    )
    orders = _Orders()
    positions = _Positions()
    bars = []
    ctx = SimpleNamespace(
        state={} if state is None else state,
        params=loaded.params,
        symbol="BTCUSDT",
        data=SimpleNamespace(bars=lambda limit: bars[-limit:]),
        orders=orders,
        positions=positions,
        on=lambda _event, _callback: None,
    )
    loaded.initialize_context(ctx)
    return frozen, loaded, ctx, bars, orders, positions


def test_manifest_defaults_and_parameter_boundaries():
    frozen = freeze_strategy_bundle(BUNDLE_ROOT)
    assert frozen.manifest.id == "btc-donchian-atr"
    assert frozen.manifest.market.default == "futures"
    assert frozen.manifest.timeframes.default == "4h"
    assert frozen.manifest.universe.default == ("BTCUSDT",)

    with pytest.raises(ValueError, match="risk_per_trade"):
        load_frozen_bundle(
            frozen.snapshot.to_dict(),
            params={"risk_per_trade": 0.03},
            strategy_id=frozen.manifest.id,
            strategy_name=frozen.manifest.name,
            market="futures",
        )


def test_warmup_and_active_order_prevent_submission():
    _frozen, loaded, ctx, bars, orders, positions = _load()
    try:
        bars[:] = _flat_history()[:-1]
        loaded.on_bar(ctx)
        bars[:] = [*_flat_history(), _bar(103.0, high=104.0, low=101.0)]
        orders.open_count = 1
        loaded.on_bar(ctx)
    finally:
        loaded.close()

    assert positions.targets == []


@pytest.mark.parametrize(
    ("breakout_bar", "direction"),
    [
        (_bar(103.0, high=104.0, low=101.0), 1),
        (_bar(97.0, high=99.0, low=96.0), -1),
    ],
)
def test_breakouts_submit_symmetric_atr_sized_targets(breakout_bar, direction):
    _frozen, loaded, ctx, bars, _orders, positions = _load()
    try:
        bars[:] = [*_flat_history(), breakout_bar]
        loaded.on_bar(ctx)
    finally:
        loaded.close()

    target, symbol, tags, ticket_id = positions.targets[0]
    expected_atr = (2.0 + 2.0 + 4.0) / 3.0
    expected = min(0.8, 0.01 / ((expected_atr * 2.0) / breakout_bar["close"]))
    assert target == pytest.approx(direction * expected)
    assert symbol == "BTCUSDT"
    assert tags == ("donchian-atr", "entry")
    assert ctx.state["active_side"] == 0
    assert ctx.state["pending_order_id"] == ticket_id


def test_risk_sizing_respects_maximum_target_fraction():
    params = {"atr_stop_multiple": 1.0, "risk_per_trade": 0.02}
    _frozen, loaded, _ctx, bars, _orders, positions = _load(params=params)
    quiet = [
        _bar(100.0, high=100.01, low=99.99)
        for _ in range(5)
    ]
    try:
        bars[:] = [*quiet, _bar(100.03, high=100.04, low=100.01)]
        loaded.on_bar(_ctx)
    finally:
        loaded.close()

    assert positions.targets[0][0] == 0.8


def test_position_is_confirmed_from_view_then_trailing_stop_exits():
    _frozen, loaded, ctx, bars, _orders, positions = _load()
    positions.position = SimpleNamespace(qty=1.0, entry_price=100.0)
    try:
        bars[:] = [*_flat_history(), _bar(103.0, high=105.0, low=101.0)]
        loaded.on_bar(ctx)
        first_stop = ctx.state["stop_price"]
        assert ctx.state["active_side"] == 1
        assert ctx.state["extreme_price"] == 105.0

        bars.append(_bar(106.0, high=108.0, low=104.0))
        loaded.on_bar(ctx)
        raised_stop = ctx.state["stop_price"]
        assert raised_stop > first_stop

        bars.append(_bar(raised_stop, high=raised_stop + 1.0, low=raised_stop - 0.1))
        loaded.on_bar(ctx)
    finally:
        loaded.close()

    assert positions.targets[-1][0] == 0.0
    assert positions.targets[-1][2] == ("donchian-atr", "exit")
    assert ctx.state["pending_action"] == "exit"


def test_short_trailing_stop_is_tightened_and_exits():
    _frozen, loaded, ctx, bars, _orders, positions = _load()
    positions.position = SimpleNamespace(qty=-1.0, entry_price=100.0)
    try:
        bars[:] = [*_flat_history(), _bar(97.0, high=99.0, low=95.0)]
        loaded.on_bar(ctx)
        first_stop = ctx.state["stop_price"]
        assert ctx.state["active_side"] == -1
        assert ctx.state["extreme_price"] == 95.0

        bars.append(_bar(94.0, high=96.0, low=92.0))
        loaded.on_bar(ctx)
        lowered_stop = ctx.state["stop_price"]
        assert lowered_stop < first_stop

        bars.append(_bar(lowered_stop, high=lowered_stop + 0.1, low=lowered_stop - 1.0))
        loaded.on_bar(ctx)
    finally:
        loaded.close()

    assert positions.targets[-1][0] == 0.0
    assert positions.targets[-1][2] == ("donchian-atr", "exit")


@pytest.mark.parametrize(
    ("quantity", "exit_bar"),
    [
        (1.0, _bar(98.0, high=100.0, low=97.0)),
        (-1.0, _bar(102.0, high=103.0, low=100.0)),
    ],
)
def test_opposite_donchian_channel_exits_position(quantity, exit_bar):
    _frozen, loaded, ctx, bars, _orders, positions = _load()
    positions.position = SimpleNamespace(qty=quantity, entry_price=100.0)
    try:
        bars[:] = [*_flat_history(), exit_bar]
        loaded.on_bar(ctx)
    finally:
        loaded.close()

    assert positions.targets[-1][0] == 0.0
    assert positions.targets[-1][2] == ("donchian-atr", "exit")


def test_flat_confirmation_starts_cooldown_and_resume_preserves_state():
    state = {
        "bar_index": 9,
        "active_side": 1,
        "extreme_price": 110.0,
        "stop_price": 105.0,
        "cooldown_until": 0,
        "pending_order_id": "exit-ticket",
        "pending_action": "exit",
    }
    _frozen, loaded, ctx, bars, _orders, positions = _load(state=state)
    try:
        assert ctx.state["bar_index"] == 9
        bars[:] = [*_flat_history(), _bar(103.0, high=104.0, low=101.0)]
        loaded.on_bar(ctx)
    finally:
        loaded.close()

    assert positions.targets == []
    assert ctx.state["active_side"] == 0
    assert ctx.state["cooldown_until"] == 12
    assert ctx.state["pending_order_id"] is None
