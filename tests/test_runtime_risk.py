"""Pre-order risk checks for the imperative runtime."""

from __future__ import annotations

import math
from decimal import Decimal

import pytest

from liang.backtest.engine.broker import Broker, CostModel, ExchangeRules
from liang.backtest.engine.futures.position import FuturesAccount
from liang.backtest.engine.runtime.orders import BacktestOrderGateway
from liang.backtest.engine.runtime.risk_gate import (
    RuntimeRiskGateController,
    RuntimeRiskLimits,
)
from liang.backtest.engine.runtime.types import OrderIntent, OrderStatus
from liang.risk import ClipPolicy, ExecutionBackend, RiskMode


def _limits(account: FuturesAccount, **overrides) -> RuntimeRiskLimits:
    values = {
        "max_leverage": Decimal("125"),
        "max_open_orders": 1_000_000,
        "max_order_notional": Decimal("1E+24"),
        "max_symbol_notional": Decimal(str(
            account.initial_capital * account.max_position_fraction
        )),
        "max_account_notional": Decimal(str(
            account.initial_capital * account.max_total_exposure
        )),
        "dynamic_account_budget": Decimal(str(
            account.initial_capital * account.max_total_exposure
        )),
        "dynamic_strategy_budget": Decimal(str(
            account.initial_capital * account.max_total_exposure
        )),
        "dynamic_symbol_budget": Decimal(str(
            account.initial_capital * account.max_position_fraction
        )),
    }
    values.update(overrides)
    return RuntimeRiskLimits(**values)


def _gateway(*, risk_limits=None, risk_controller=None, require_reference_price=False):
    account = FuturesAccount(
        initial_capital=100_000,
        leverage=2,
        max_position_fraction=1,
        max_total_exposure=2,
    )
    broker = Broker(
        ExchangeRules(0.0001, 0.00001, 0.0),
        CostModel(0.0, 0.0, "percent", 0.0),
    )
    gateway = BacktestOrderGateway(
        "BTCUSDT",
        account,
        leverage=2,
        broker=broker,
        risk_limits=(
            _limits(account, **(risk_limits or {}))
            if risk_controller is None
            else None
        ),
        risk_controller=risk_controller,
        require_reference_price=require_reference_price,
    )
    return account, gateway


def _multi_gateway(*, risk_limits=None, max_total_exposure=2.0, initial_capital=1_000.0):
    account = FuturesAccount(
        initial_capital=initial_capital,
        leverage=2.0,
        max_position_fraction=2.0,
        max_total_exposure=max_total_exposure,
        multi_symbol_mode=True,
    )
    brokers = {
        symbol: Broker(
            ExchangeRules(0.0001, 0.00001, 0.0),
            CostModel(0.0, 0.0, "percent", 0.0),
        )
        for symbol in ("BTCUSDT", "ETHUSDT")
    }
    gateway = BacktestOrderGateway(
        "BTCUSDT",
        account,
        leverage=2.0,
        broker=brokers,
        risk_limits=_limits(account, **(risk_limits or {})),
    )
    return account, gateway


def _seed_long(
    account: FuturesAccount,
    *,
    symbol: str,
    quantity: float,
    entry_price: float,
) -> None:
    broker = Broker(
        ExchangeRules(0.0001, 0.00001, 0.0),
        CostModel(0.0, 0.0, "percent", 0.0),
    )
    fill = broker.build_fill(
        side="BUY",
        reference_price=entry_price,
        requested_quantity=quantity,
        bar_volume=1_000_000.0,
    )
    account.open(
        fill,
        side_sign=1,
        time=0,
        index=0,
        reason="seed",
        leverage=account.leverage,
        mark_price=entry_price,
        stop=None,
        take=None,
        trail=None,
        symbol=symbol,
    )


def _assert_rejected(
    intent: OrderIntent,
    reason: str,
    *,
    risk_limits=None,
    risk_controller=None,
    price=100.0,
    require_reference_price=False,
):
    account, gateway = _gateway(
        risk_limits=risk_limits,
        risk_controller=risk_controller,
        require_reference_price=require_reference_price,
    )
    ticket = gateway.place(intent, now=1, reference_price=price)
    view = gateway.get(ticket.client_order_id)
    assert ticket.accepted is False
    assert view is not None and view.status == OrderStatus.REJECTED
    assert view.reject_reason == reason
    assert account.position is None
    assert gateway.open_order_count() == 0
    assert [event.event_type for event in gateway.events] == ["SUBMITTED", "REJECTED"]


def test_account_position_fraction_is_enforced_for_imperative_orders():
    _assert_rejected(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=1_001),
        "max-symbol-notional-exceeded",
        price=100.0,
    )


def test_rejects_invalid_quantity_type_and_price():
    _assert_rejected(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=math.nan),
        "invalid-quantity",
    )
    _assert_rejected(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="ICEBERG", quantity=1.0),
        "unsupported-type",
    )
    _assert_rejected(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT", quantity=1.0),
        "invalid-price",
    )


def test_rejects_when_open_order_limit_is_reached():
    _, gateway = _gateway(risk_limits={"max_open_orders": 1})
    first = gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT", quantity=1.0, price=90.0),
        now=1,
        reference_price=100.0,
    )
    assert first.accepted is True
    second = gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT", quantity=1.0, price=89.0),
        now=2,
        reference_price=100.0,
    )
    assert second.accepted is False
    assert second.reject_reason == "max-open-orders-exceeded"
    assert gateway.open_order_count() == 1


def test_rejects_order_above_notional_limit():
    _assert_rejected(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=11.0),
        "max-order-notional-exceeded",
        risk_limits={"max_order_notional": Decimal("1000")},
        price=100.0,
    )


def test_sell_limit_cannot_value_order_below_current_market():
    _, gateway = _gateway(
        risk_limits={"max_order_notional": Decimal("1000")},
    )
    ticket = gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="SELL",
            type="LIMIT",
            quantity=20.0,
            price=50.0,
        ),
        now=1,
        reference_price=100.0,
    )

    assert ticket.accepted is False
    assert ticket.reject_reason == "max-order-notional-exceeded"


def test_upward_stop_uses_trigger_price_for_notional_limit():
    _, gateway = _gateway(
        risk_limits={"max_order_notional": Decimal("1500")},
    )
    ticket = gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="BUY",
            type="STOP_MARKET",
            quantity=10.0,
            trigger_price=200.0,
        ),
        now=1,
        reference_price=100.0,
    )

    assert ticket.accepted is False
    assert ticket.reject_reason == "max-order-notional-exceeded"


def _tiered_leverage_gateway():
    brackets = [
        {
            "bracket": 1,
            "initialLeverage": 125,
            "notionalFloor": 0.0,
            "notionalCap": 250_000.0,
            "maintMarginRatio": 0.004,
            "cum": 0.0,
        },
        {
            "bracket": 2,
            "initialLeverage": 50,
            "notionalFloor": 250_000.0,
            "notionalCap": float("inf"),
            "maintMarginRatio": 0.01,
            "cum": 1_500.0,
        },
    ]
    account = FuturesAccount(
        initial_capital=1_000_000.0,
        leverage=125.0,
        max_position_fraction=125.0,
        max_total_exposure=125.0,
        maintenance_brackets=brackets,
    )
    broker = Broker(
        ExchangeRules(0.0001, 0.00001, 0.0),
        CostModel(0.0, 0.0, "percent", 0.0),
    )
    gateway = BacktestOrderGateway(
        "BTCUSDT",
        account,
        leverage=125.0,
        broker=broker,
        risk_limits=_limits(account),
    )
    return account, gateway, broker


def test_notional_tier_rejects_leverage_above_bracket_maximum():
    account, gateway, _ = _tiered_leverage_gateway()

    ticket = gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=3_000.0),
        now=1,
        reference_price=100.0,
    )

    assert ticket.accepted is False
    assert ticket.reject_reason == "leverage-bracket-exceeded"
    assert account.position is None


def test_gap_across_notional_tier_rejects_fill_without_mutating_account():
    account, gateway, broker = _tiered_leverage_gateway()
    ticket = gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=2_400.0),
        now=1,
        reference_price=100.0,
    )
    assert ticket.accepted is True

    gateway.match(
        {
            "time": 2,
            "open": 110.0,
            "high": 110.0,
            "low": 110.0,
            "close": 110.0,
            "volume": 1_000_000.0,
        },
        broker,
        1,
    )

    view = gateway.get(ticket.client_order_id)
    assert view is not None and view.status == OrderStatus.REJECTED
    assert view.reject_reason == "leverage-bracket-exceeded"
    assert account.position is None
    assert account.wallet_balance == 1_000_000.0


def test_initial_margin_is_enforced_when_exposure_caps_exceed_leverage():
    account = FuturesAccount(
        initial_capital=1_000.0,
        leverage=2.0,
        max_position_fraction=10.0,
        max_total_exposure=10.0,
        maintenance_brackets=[],
    )
    broker = Broker(
        ExchangeRules(0.0001, 0.00001, 0.0),
        CostModel(0.0, 0.0, "percent", 0.0),
    )
    gateway = BacktestOrderGateway(
        "BTCUSDT",
        account,
        leverage=2.0,
        broker=broker,
        risk_limits=_limits(account),
    )

    ticket = gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=30.0),
        now=1,
        reference_price=100.0,
    )

    assert ticket.accepted is False
    assert ticket.reject_reason == "insufficient-initial-margin"
    assert account.position is None


def test_open_gap_cannot_turn_accepted_order_into_margin_deficit():
    account = FuturesAccount(
        initial_capital=1_000.0,
        leverage=2.0,
        max_position_fraction=10.0,
        max_total_exposure=10.0,
        maintenance_brackets=[],
    )
    broker = Broker(
        ExchangeRules(0.0001, 0.00001, 0.0),
        CostModel(0.0, 0.0, "percent", 0.0),
    )
    gateway = BacktestOrderGateway(
        "BTCUSDT",
        account,
        leverage=2.0,
        broker=broker,
        risk_limits=_limits(account),
    )
    ticket = gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=20.0),
        now=1,
        reference_price=100.0,
    )
    assert ticket.accepted is True

    gateway.match(
        {
            "time": 2,
            "open": 110.0,
            "high": 110.0,
            "low": 110.0,
            "close": 110.0,
            "volume": 1_000_000.0,
        },
        broker,
        1,
    )

    view = gateway.get(ticket.client_order_id)
    assert view is not None and view.status is OrderStatus.REJECTED
    assert view.reject_reason == "insufficient-initial-margin"
    assert account.position is None
    assert account.wallet_balance == 1_000.0


def test_market_order_without_reference_price_is_rejected():
    _assert_rejected(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=1.0),
        "reference-price-unavailable",
        risk_limits={"max_order_notional": Decimal("1")},
        price=0.0,
        require_reference_price=True,
    )


def test_accepts_valid_order_and_preserves_next_bar_matching():
    _, gateway = _gateway(risk_limits={
        "max_leverage": Decimal("5"),
        "max_open_orders": 5,
        "max_order_notional": Decimal("10000"),
    })
    ticket = gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="BUY",
            type="LIMIT",
            quantity=10.0,
            price=95.0,
            time_in_force="GTC",
            leverage=2,
        ),
        now=1,
        reference_price=100.0,
    )
    assert ticket.accepted is True
    assert gateway.get(ticket.client_order_id).status == OrderStatus.ACCEPTED


class _RiskControllerRaises(RuntimeRiskGateController):
    def authorize(self, **kwargs):
        del kwargs
        raise RuntimeError("broken policy")


def test_canonical_risk_controller_failure_is_isolated_and_rejected():
    controller = _RiskControllerRaises(
        backend=ExecutionBackend.BAR,
        symbols=("BTCUSDT",),
        strategy_id="runtime-strategy",
        risk_mode=RiskMode.GUARDRAIL_ONLY,
        clip_policy=ClipPolicy.ALL_OR_NONE,
        limits=RuntimeRiskLimits(),
    )
    _assert_rejected(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=1.0),
        "risk-engine-error:RuntimeError",
        risk_controller=controller,
    )


def test_order_leverage_must_match_the_leverage_used_by_execution():
    _, gateway = _gateway(risk_limits={"max_leverage": Decimal("5")})

    ticket = gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=1.0, leverage=1.0),
        now=1,
        reference_price=100.0,
    )

    assert ticket.accepted is False
    assert ticket.reject_reason == "leverage-mismatch"


def test_risk_enforces_per_symbol_and_account_notional_layers():
    _assert_rejected(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=2.0),
        "max-symbol-notional-exceeded",
        risk_limits={
            "max_symbol_notional": Decimal("100"),
            "max_account_notional": Decimal("1000"),
        },
        price=60.0,
    )
    _assert_rejected(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=2.0),
        "max-total-notional-exceeded",
        risk_limits={
            "max_symbol_notional": Decimal("1000"),
            "max_account_notional": Decimal("100"),
        },
        price=60.0,
    )


def test_notional_limit_counts_already_accepted_orders():
    _, gateway = _gateway(
        risk_limits={"max_symbol_notional": Decimal("1000")}
    )
    first = gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=6.0),
        now=1,
        reference_price=100.0,
    )
    second = gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=6.0),
        now=1,
        reference_price=100.0,
    )

    assert first.accepted is True
    assert second.accepted is False
    assert second.reject_reason == "max-symbol-notional-exceeded"


def test_opposite_pending_orders_reserve_risk_independently():
    _, gateway = _multi_gateway(
        max_total_exposure=1.0,
        initial_capital=1_000.0,
    )
    first = gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT", quantity=8.0, price=90.0),
        now=1,
        reference_price=100.0,
    )
    opposite = gateway.place(
        OrderIntent(symbol="BTCUSDT", side="SELL", type="LIMIT", quantity=8.0, price=110.0),
        now=1,
        reference_price=100.0,
    )
    hidden_same_side = gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT", quantity=3.0, price=90.0),
        now=1,
        reference_price=100.0,
    )

    assert first.accepted is True
    assert opposite.accepted is False
    assert opposite.reject_reason == "max-total-notional-exceeded"
    assert hidden_same_side.accepted is True


def test_reduce_only_exit_is_not_blocked_by_open_order_limit():
    account, gateway = _gateway(risk_limits={"max_open_orders": 1})
    _seed_long(account, symbol="BTCUSDT", quantity=1.0, entry_price=100.0)
    resting = gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", type="LIMIT", quantity=1.0, price=90.0),
        now=1,
        reference_price=100.0,
    )
    exit_order = gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="SELL",
            quantity=1.0,
            reduce_only=True,
        ),
        now=2,
        reference_price=100.0,
    )

    assert resting.accepted is True
    assert exit_order.accepted is True


def test_account_max_total_exposure_counts_pending_orders_across_symbols():
    _, gateway = _multi_gateway(
        max_total_exposure=1.0
    )
    first = gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=8.0),
        now=1,
        reference_price=100.0,
    )
    second = gateway.place(
        OrderIntent(symbol="ETHUSDT", side="BUY", quantity=8.0),
        now=1,
        reference_price=100.0,
    )

    assert first.accepted is True
    assert second.accepted is False
    assert second.reject_reason == "max-total-notional-exceeded"


def test_all_or_none_flip_is_rejected_without_spending_account_budget():
    account, gateway = _multi_gateway(
        max_total_exposure=1.0,
        initial_capital=10_000.0,
    )
    _seed_long(
        account, symbol="BTCUSDT", quantity=50.0, entry_price=100.0,
    )
    gateway.set_mark_prices({"BTCUSDT": 100.0, "ETHUSDT": 100.0})

    flip = gateway.place(
        OrderIntent(symbol="BTCUSDT", side="SELL", quantity=120.0),
        now=1,
        reference_price=100.0,
    )
    fills_remaining_capacity = gateway.place(
        OrderIntent(symbol="ETHUSDT", side="BUY", quantity=50.0),
        now=1,
        reference_price=100.0,
    )
    exceeds_after_pending = gateway.place(
        OrderIntent(symbol="ETHUSDT", side="BUY", quantity=0.1),
        now=1,
        reference_price=100.0,
    )

    assert flip.accepted is False
    assert flip.reject_reason == "risk.gate.all_or_none"
    assert fills_remaining_capacity.accepted is True
    assert exceeds_after_pending.accepted is False
    assert exceeds_after_pending.reject_reason == "max-total-notional-exceeded"


def test_configured_hard_exposure_cap_is_independent_of_marked_equity():
    profitable, profit_gateway = _multi_gateway(
        max_total_exposure=1.0,
        initial_capital=10_000.0,
    )
    _seed_long(
        profitable, symbol="BTCUSDT", quantity=50.0, entry_price=100.0,
    )
    profit_marks = {"BTCUSDT": 200.0, "ETHUSDT": 100.0}
    profit_gateway.set_mark_prices(profit_marks)
    target = profitable.target_quantity(200.0, 1.0, profit_marks)
    profit_order = profit_gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="BUY",
            quantity=target - 50.0,
        ),
        now=1,
        reference_price=200.0,
    )

    losing, loss_gateway = _multi_gateway(
        max_total_exposure=1.0,
        initial_capital=10_000.0,
    )
    _seed_long(
        losing, symbol="BTCUSDT", quantity=50.0, entry_price=100.0,
    )
    loss_gateway.set_mark_prices({"BTCUSDT": 50.0, "ETHUSDT": 100.0})
    loss_order = loss_gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=110.0),
        now=1,
        reference_price=50.0,
    )

    assert target == 75.0
    assert profit_order.accepted is False
    assert profit_order.reject_reason == "max-total-notional-exceeded"
    assert loss_order.accepted is True


def test_order_for_symbol_outside_runtime_universe_is_rejected():
    _, gateway = _multi_gateway()

    ticket = gateway.place(
        OrderIntent(symbol="DOGEUSDT", side="BUY", quantity=10.0),
        now=1,
        reference_price=0.1,
    )

    assert ticket.accepted is False
    assert ticket.reject_reason == "symbol-not-in-universe"
    assert gateway.open_order_count() == 0
    assert gateway.reserved_margin() == 0.0


def test_inactive_symbol_rejects_open_and_flip_but_allows_plain_close():
    account, gateway = _multi_gateway(
        max_total_exposure=2.0,
        initial_capital=10_000.0,
    )
    _seed_long(
        account,
        symbol="ETHUSDT",
        quantity=10.0,
        entry_price=100.0,
    )
    gateway.set_mark_prices({"BTCUSDT": 100.0, "ETHUSDT": 100.0})
    gateway.set_active_symbols(["BTCUSDT"])

    inactive_add = gateway.place(
        OrderIntent(symbol="ETHUSDT", side="BUY", quantity=1.0),
        now=1,
        reference_price=100.0,
    )
    exact_close = gateway.place(
        OrderIntent(symbol="ETHUSDT", side="SELL", quantity=10.0),
        now=2,
        reference_price=100.0,
    )
    flip_excess = gateway.place(
        OrderIntent(symbol="ETHUSDT", side="SELL", quantity=1.0),
        now=3,
        reference_price=100.0,
    )
    active_open = gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=1.0),
        now=4,
        reference_price=100.0,
    )

    assert inactive_add.accepted is False
    assert inactive_add.reject_reason == "symbol-not-active"
    assert exact_close.accepted is True
    assert flip_excess.accepted is False
    assert flip_excess.reject_reason == "symbol-not-active"
    assert active_open.accepted is True


def test_active_symbols_must_stay_inside_preloaded_runtime_universe():
    _, gateway = _multi_gateway()

    with pytest.raises(ValueError, match="outside the runtime universe"):
        gateway.set_active_symbols(["DOGEUSDT"])
