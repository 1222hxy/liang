"""R6/R7 adapter-level canonical Gate assembly tests."""

from __future__ import annotations

import pytest

from liang.backtest.engine.broker import Broker, CostModel, ExchangeRules
from liang.backtest.engine.futures.position import FuturesAccount
from liang.backtest.engine.runtime.liquidity import (
    EventOrderGateway,
    InstrumentPrecision,
    L1EngineConfig,
)
from liang.backtest.engine.runtime.liquidity.account import ObservedFuturesAccount
from liang.backtest.engine.runtime.live.orders import LiveOrderGateway
from liang.backtest.engine.runtime.live.session import LiveRuntimeSession
from liang.backtest.engine.runtime.orders import BacktestOrderGateway
from liang.backtest.engine.runtime.types import OrderIntent
from liang.risk import ExecutionBackend, GateDecision


class _OfflineAdapter:
    pass


def _common_intent() -> OrderIntent:
    return OrderIntent(
        symbol="BTCUSDT",
        side="BUY",
        type="MARKET",
        quantity=1.0,
    )


def _bar_decision():
    rules = ExchangeRules(tick_size=1.0, step_size=1.0, min_notional=1.0)
    cost = CostModel(0.0, 0.0, "percent", 0.0)
    account = FuturesAccount(
        initial_capital=1_000.0,
        leverage=1.0,
        max_position_fraction=1.0,
        max_total_exposure=1.0,
    )
    gateway = BacktestOrderGateway(
        "BTCUSDT",
        account,
        leverage=1.0,
        broker=Broker(rules, cost),
    )
    ticket = gateway.place(_common_intent(), now=1, reference_price=100.0)
    assert ticket.accepted
    return gateway.risk_context.decisions()[-1].decision


def _l1_decision():
    rules = ExchangeRules(tick_size=1.0, step_size=1.0, min_notional=1.0)
    config = L1EngineConfig(
        initial_capital=1_000.0,
        rules=rules,
        cost=CostModel(0.0, 0.0, "percent", 0.0),
    )
    gateway = EventOrderGateway(
        "BTCUSDT",
        InstrumentPrecision.from_values(1.0, 1.0),
        ObservedFuturesAccount(1_000.0),
        config,
    )
    gateway.advance_time(1_000_000_000)
    ticket = gateway.place(_common_intent(), now=1, reference_price=100.0)
    assert ticket.accepted
    return gateway.risk_context.decisions()[-1].decision


def _network_decision(backend: ExecutionBackend):
    gateway = LiveOrderGateway(
        _OfflineAdapter(),
        "BTCUSDT",
        dry_run=True,
        backend=backend,
    )
    ticket = gateway.place(_common_intent(), now=1, reference_price=100.0)
    assert ticket.accepted
    return gateway.risk_context.decisions()[-1].decision


def test_standard_runtime_gate_decisions_match_across_actual_backends():
    decisions = (
        _bar_decision(),
        _l1_decision(),
        _network_decision(ExecutionBackend.DEMO),
        _network_decision(ExecutionBackend.LIVE),
    )

    assert tuple(item.backend for item in decisions) == (
        ExecutionBackend.BAR,
        ExecutionBackend.L1,
        ExecutionBackend.DEMO,
        ExecutionBackend.LIVE,
    )
    common = {
        (
            item.outcome,
            item.approved_quantity,
            item.approved_notional_amount,
            item.approved_risk_amount,
            item.exposure_path,
            item.risk_measure,
            bool(item.reservation_id),
        )
        for item in decisions
    }
    assert common == {
        (
            GateDecision.PASS,
            decisions[0].requested_quantity,
            decisions[0].requested_notional_amount,
            decisions[0].requested_risk_amount,
            decisions[0].exposure_path,
            decisions[0].risk_measure,
            True,
        )
    }


@pytest.mark.parametrize(
    ("environment", "backend"),
    [
        ("demo", ExecutionBackend.DEMO),
        ("live", ExecutionBackend.LIVE),
    ],
)
def test_live_session_exposes_risk_context_with_explicit_backend(
    environment: str,
    backend: ExecutionBackend,
):
    session = LiveRuntimeSession(
        "BTCUSDT",
        environment=environment,
        adapter=_OfflineAdapter(),
    )
    ticket = session.order_gateway.place(
        _common_intent(),
        now=1,
        reference_price=100.0,
    )

    assert not ticket.accepted
    assert ticket.reject_reason == "risk-snapshot-unavailable"
    assert session.ctx.risk is session.order_gateway.risk_context
    assert session.ctx.risk.decisions()[-1].decision.backend is backend


def test_live_session_rejects_non_network_runtime_environment():
    with pytest.raises(ValueError, match="environment must be demo or live"):
        LiveRuntimeSession(
            "BTCUSDT",
            environment="backtest",
            adapter=_OfflineAdapter(),
        )
