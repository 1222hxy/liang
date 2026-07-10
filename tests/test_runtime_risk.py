"""Pre-order risk checks for the imperative runtime."""

from __future__ import annotations

import math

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
