"""R6 shared-account multi-strategy runtime acceptance tests."""

from __future__ import annotations

from decimal import Decimal
import json

from liang.backtest.engine.broker import CostModel, ExchangeRules
from liang.backtest.engine.futures import FuturesEngineConfig
from liang.backtest.engine.runtime.multi_strategy import (
    MultiStrategyRuntime,
)
from liang.backtest.engine.runtime.runner import run_runtime_backtest
from liang.backtest.engine.runtime.types import OrderIntent, OrderStatus


def _bars(count: int = 4) -> list[dict[str, float | int | str]]:
    return [
        {
            "time": 1_700_000_000 + index * 3600,
            "open": 100.0,
            "high": 101.0,
            "low": 99.0,
            "close": 100.0,
            "volume": 1_000.0,
            "interval": "1h",
        }
        for index in range(count)
    ]


def _config(*, capital: float = 100.0) -> FuturesEngineConfig:
    return FuturesEngineConfig(
        initial_capital=capital,
        leverage=1.0,
        max_position_fraction=1.0,
        max_total_exposure=1.0,
        rules=ExchangeRules(
            tick_size=0.1,
            step_size=0.1,
            min_notional=1.0,
        ),
        cost=CostModel(0.0, 0.0, "percent", 0.0),
    )


class _BudgetStrategy:
    risk_mode = "dynamic"
    risk_clip_policy = "auto"
    params = {}

    def __init__(self, strategy_id: str) -> None:
        self.id = strategy_id
        self.ticket = None

    def prepare(self, bars) -> None:
        del bars

    def on_bar(self, ctx) -> None:
        if self.ticket is None:
            self.ticket = ctx.orders.place(OrderIntent(
                symbol="BTCUSDT",
                side="BUY",
                type="MARKET",
                quantity=0.6,
            ))


def test_multi_strategy_runtime_shares_account_budget_atomically():
    alpha = _BudgetStrategy("alpha")
    beta = _BudgetStrategy("beta")
    runtime = MultiStrategyRuntime((beta, alpha))
    run_runtime_backtest(
        _bars(),
        runtime,
        _config(),
        symbol="BTCUSDT",
    )
    assert alpha.ticket.accepted
    assert beta.ticket.accepted
    notices = next(iter(runtime.slots.values())).context.risk.decisions()
    approved = [notice.decision.approved_quantity for notice in notices[:2]]
    assert sum(approved) == Decimal("1")
    assert sorted(approved) == [Decimal("0.4"), Decimal("0.6")]


class _FailingStrategy:
    id = "alpha"
    risk_mode = "guardrail_only"
    risk_clip_policy = "all_or_none"
    params = {}

    def prepare(self, bars) -> None:
        del bars

    def on_bar(self, ctx) -> None:
        if hasattr(self, "ticket"):
            return
        self.ticket = ctx.orders.place(OrderIntent(
            symbol="BTCUSDT",
            side="BUY",
            type="LIMIT",
            quantity=0.1,
            price=50.0,
        ))
        raise RuntimeError("alpha failed")


class _HealthyStrategy:
    id = "beta"
    risk_mode = "guardrail_only"
    risk_clip_policy = "all_or_none"
    params = {}

    def prepare(self, bars) -> None:
        del bars

    def on_bar(self, ctx) -> None:
        if not hasattr(self, "ticket"):
            self.ticket = ctx.orders.place(OrderIntent(
                symbol="BTCUSDT",
                side="BUY",
                type="LIMIT",
                quantity=0.1,
                price=90.0,
            ))


def test_strategy_failure_pauses_and_cancels_only_its_own_orders():
    alpha = _FailingStrategy()
    beta = _HealthyStrategy()
    runtime = MultiStrategyRuntime((alpha, beta))

    result = run_runtime_backtest(
        _bars(),
        runtime,
        _config(capital=1_000.0),
        symbol="BTCUSDT",
    )

    alpha_slot = runtime.slots["alpha"]
    beta_slot = runtime.slots["beta"]
    assert alpha_slot.paused
    assert alpha_slot.pause_reason == "strategy-error:RuntimeError"
    assert not beta_slot.paused
    assert alpha_slot.context.orders.get(alpha.ticket.client_order_id).status is OrderStatus.CANCELED
    assert alpha_slot.context.orders.get(beta.ticket.client_order_id) is None
    assert beta_slot.context.orders.get(alpha.ticket.client_order_id) is None
    assert any(
        item.get("eventType") == "STRATEGY_PAUSED"
        and item.get("strategyId") == "alpha"
        for item in result.result.events
    )


class _CheckpointStrategy:
    risk_mode = "dynamic"
    risk_clip_policy = "auto"
    params = {}

    def __init__(self, strategy_id: str, quantity: float) -> None:
        self.id = strategy_id
        self.quantity = quantity

    def prepare(self, bars) -> None:
        del bars

    def initialize(self, ctx) -> None:
        ctx.state.setdefault("fills", 0)
        ctx.state.setdefault("bars", 0)
        ctx.on(
            "fill",
            lambda callback_ctx, _fill: callback_ctx.state.__setitem__(
                "fills",
                callback_ctx.state["fills"] + 1,
            ),
        )
        ctx.scheduler.run_daily(
            lambda callback_ctx: callback_ctx.state.__setitem__(
                "bars",
                callback_ctx.state["bars"] + 1,
            ),
            time="every_bar",
        )

    def on_bar(self, ctx) -> None:
        if ctx.index == 0:
            ctx.orders.place(OrderIntent(
                symbol="BTCUSDT",
                side="BUY",
                type="LIMIT",
                quantity=self.quantity,
                price=101.0,
            ))
        elif ctx.index == 3:
            position = ctx.positions.get("BTCUSDT")
            if position is not None:
                ctx.orders.place(OrderIntent(
                    symbol="BTCUSDT",
                    side="SELL",
                    type="MARKET",
                    quantity=self.quantity,
                    reduce_only=True,
                ))


def _checkpoint_runtime() -> MultiStrategyRuntime:
    return MultiStrategyRuntime((
        _CheckpointStrategy("alpha", 0.2),
        _CheckpointStrategy("beta", 0.3),
    ))


def test_multi_strategy_checkpoint_resume_is_byte_identical_at_every_boundary():
    bars = _bars(7)
    config = _config(capital=1_000.0)
    uninterrupted = run_runtime_backtest(
        bars,
        _checkpoint_runtime(),
        config,
        symbol="BTCUSDT",
    )

    for cursor in range(len(bars) - 1):
        partial = run_runtime_backtest(
            bars,
            _checkpoint_runtime(),
            config,
            symbol="BTCUSDT",
            checkpoint_at=cursor,
        )
        checkpoint = json.loads(json.dumps(partial.checkpoint, allow_nan=False))
        resumed = run_runtime_backtest(
            bars,
            _checkpoint_runtime(),
            config,
            symbol="BTCUSDT",
            resume_from=checkpoint,
        )

        assert resumed == uninterrupted, f"checkpoint cursor {cursor} diverged"
