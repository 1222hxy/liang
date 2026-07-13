"""Pre-order risk checks for the imperative runtime."""

from __future__ import annotations

import math

import pytest

from liang.backtest.engine.broker import Broker, CostModel, ExchangeRules
from liang.backtest.engine.futures.position import FuturesAccount
from liang.backtest.engine.runtime.orders import BacktestOrderGateway
from liang.backtest.engine.runtime.risk import BacktestRiskEngine, RiskDecision
from liang.backtest.engine.runtime.types import OrderIntent, OrderStatus


def _gateway(*, risk=None):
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
        risk=risk,
    )
    return account, gateway


def _multi_gateway(*, risk=None, max_total_exposure=2.0, initial_capital=1_000.0):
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
        "BTCUSDT", account, leverage=2.0, broker=brokers, risk=risk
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


def _assert_rejected(intent: OrderIntent, reason: str, *, risk=None, price=100.0):
    account, gateway = _gateway(risk=risk)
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
        "max-position-fraction-exceeded",
        risk=BacktestRiskEngine(),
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
    risk = BacktestRiskEngine(max_open_orders=1)
    _, gateway = _gateway(risk=risk)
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
        risk=BacktestRiskEngine(max_order_notional=1000.0),
        price=100.0,
    )


def test_sell_limit_cannot_value_order_below_current_market():
    _, gateway = _gateway(
        risk=BacktestRiskEngine(max_order_notional=1_000.0),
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
        risk=BacktestRiskEngine(max_order_notional=1_500.0),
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
        risk=BacktestRiskEngine(),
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
        risk=BacktestRiskEngine(),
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
        risk=BacktestRiskEngine(),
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
        risk=BacktestRiskEngine(max_order_notional=1.0),
        price=0.0,
    )


def test_accepts_valid_order_and_preserves_next_bar_matching():
    _, gateway = _gateway(
        risk=BacktestRiskEngine(
            max_leverage=5,
            max_open_orders=5,
            max_order_notional=10_000,
        )
    )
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


class _RiskRaises:
    def evaluate(self, intent, **kwargs):
        del intent, kwargs
        raise RuntimeError("broken policy")


class _RiskRejects:
    def evaluate(self, intent, **kwargs):
        del intent, kwargs
        return RiskDecision(False, "custom-risk")


def test_custom_risk_policy_is_isolated_and_can_reject():
    _assert_rejected(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=1.0),
        "risk-engine-error:RuntimeError",
        risk=_RiskRaises(),
    )


def test_order_leverage_must_match_the_leverage_used_by_execution():
    _, gateway = _gateway(risk=BacktestRiskEngine(max_leverage=5))

    ticket = gateway.place(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=1.0, leverage=1.0),
        now=1,
        reference_price=100.0,
    )

    assert ticket.accepted is False
    assert ticket.reject_reason == "leverage-mismatch"
    _assert_rejected(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=1.0),
        "custom-risk",
        risk=_RiskRejects(),
    )


def test_risk_enforces_per_symbol_and_account_notional_layers():
    _assert_rejected(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=2.0),
        "max-symbol-notional-exceeded",
        risk=BacktestRiskEngine(
            max_symbol_notional=100.0, max_total_notional=1_000.0
        ),
        price=60.0,
    )
    _assert_rejected(
        OrderIntent(symbol="BTCUSDT", side="BUY", quantity=2.0),
        "max-total-notional-exceeded",
        risk=BacktestRiskEngine(
            max_symbol_notional=1_000.0, max_total_notional=100.0
        ),
        price=60.0,
    )


def test_notional_limit_counts_already_accepted_orders():
    _, gateway = _gateway(risk=BacktestRiskEngine(max_symbol_notional=1_000.0))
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


def test_opposite_pending_orders_do_not_hide_a_same_side_worst_case():
    _, gateway = _multi_gateway(
        risk=BacktestRiskEngine(),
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
    assert opposite.accepted is True
    assert hidden_same_side.accepted is False
    assert hidden_same_side.reject_reason == "max-total-exposure-exceeded"


def test_reduce_only_exit_is_not_blocked_by_open_order_limit():
    account, gateway = _gateway(risk=BacktestRiskEngine(max_open_orders=1))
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
        risk=BacktestRiskEngine(), max_total_exposure=1.0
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
    assert second.reject_reason == "max-total-exposure-exceeded"


def test_flip_and_pending_orders_use_projected_net_exposure():
    account, gateway = _multi_gateway(
        risk=BacktestRiskEngine(),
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
        OrderIntent(symbol="ETHUSDT", side="BUY", quantity=30.0),
        now=1,
        reference_price=100.0,
    )
    exceeds_after_pending = gateway.place(
        OrderIntent(symbol="ETHUSDT", side="BUY", quantity=0.1),
        now=1,
        reference_price=100.0,
    )

    assert flip.accepted is True  # BTC final: long 50 -> short 70 = 7,000
    assert fills_remaining_capacity.accepted is True  # + ETH 3,000 = 10,000
    assert exceeds_after_pending.accepted is False
    assert exceeds_after_pending.reject_reason == "max-total-exposure-exceeded"


def test_total_exposure_uses_marked_equity_for_profit_and_loss():
    profitable, profit_gateway = _multi_gateway(
        risk=BacktestRiskEngine(),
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
        risk=BacktestRiskEngine(),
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
    assert profit_order.accepted is True  # marked equity is 15,000
    assert loss_order.accepted is False  # 8,000 notional > 7,500 equity
    assert loss_order.reject_reason == "max-total-exposure-exceeded"


def test_order_for_symbol_outside_runtime_universe_is_rejected():
    _, gateway = _multi_gateway(risk=BacktestRiskEngine())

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
        risk=BacktestRiskEngine(),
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
    _, gateway = _multi_gateway(risk=BacktestRiskEngine())

    with pytest.raises(ValueError, match="outside the runtime universe"):
        gateway.set_active_symbols(["DOGEUSDT"])
