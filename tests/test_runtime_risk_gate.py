"""R6/R7 adapter-level canonical Gate assembly tests."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier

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
from liang.backtest.engine.runtime.risk_gate import (
    RuntimeRiskAccountFacts,
    RuntimeRiskFacts,
    RuntimeRiskGateController,
    RuntimeRiskLimits,
    RuntimeRiskStrategySpec,
)
from liang.backtest.engine.runtime.types import OrderIntent
from liang.risk import (
    ClipPolicy,
    ExecutionBackend,
    GateDecision,
    InstrumentTradingRules,
    OrderSide,
    PositionSide,
    RiskMode,
    RiskPreflight,
)


class _OfflineAdapter:
    pass


D = Decimal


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


def test_all_or_none_exposes_real_live_canonical_limits():
    gateway = LiveOrderGateway(
        _OfflineAdapter(),
        "BTCUSDT",
        dry_run=True,
        risk_limits=RuntimeRiskLimits(max_leverage=Decimal("7")),
    )

    assert gateway.risk_context.limits["maxLeverage"] == "7"


def test_live_risk_preview_is_bound_and_does_not_advance_snapshot_sequence():
    gateway = LiveOrderGateway(_OfflineAdapter(), "BTCUSDT", dry_run=True)
    before = gateway._risk_controller.checkpoint_state()

    first = gateway.risk_context.preview(_common_intent())
    second = gateway.risk_context.preview(_common_intent())
    after = gateway._risk_controller.checkpoint_state()

    assert isinstance(first, RiskPreflight)
    assert isinstance(second, RiskPreflight)
    assert before["initialized"] is False
    assert after["snapshotSequence"] == 0


def test_bar_and_l1_risk_preview_are_bound():
    rules = ExchangeRules(tick_size=1.0, step_size=1.0, min_notional=1.0)
    cost = CostModel(0.0, 0.0, "percent", 0.0)
    bar = BacktestOrderGateway(
        "BTCUSDT",
        FuturesAccount(
            initial_capital=1_000.0,
            leverage=1.0,
            max_position_fraction=1.0,
            max_total_exposure=1.0,
        ),
        leverage=1.0,
        broker=Broker(rules, cost),
    )
    bar.set_mark_prices({"BTCUSDT": 100.0})
    l1 = EventOrderGateway(
        "BTCUSDT",
        InstrumentPrecision.from_values(1.0, 1.0),
        ObservedFuturesAccount(1_000.0),
        L1EngineConfig(initial_capital=1_000.0, rules=rules, cost=cost),
    )

    assert isinstance(bar.risk_context.preview(_common_intent()), RiskPreflight)
    assert isinstance(l1.risk_context.preview(_common_intent()), RiskPreflight)


def _shared_controller(*, account_budget: str) -> RuntimeRiskGateController:
    strategies = (
        RuntimeRiskStrategySpec(
            strategy_id="alpha",
            risk_mode=RiskMode.DYNAMIC,
            clip_policy=ClipPolicy.ALL_OR_NONE,
            dynamic_risk_budget=D("100"),
        ),
        RuntimeRiskStrategySpec(
            strategy_id="beta",
            risk_mode=RiskMode.DYNAMIC,
            clip_policy=ClipPolicy.ALL_OR_NONE,
            dynamic_risk_budget=D("100"),
        ),
    )
    return RuntimeRiskGateController(
        backend=ExecutionBackend.BAR,
        symbols=("BTCUSDT",),
        strategy_id="alpha",
        risk_mode=RiskMode.DYNAMIC,
        clip_policy=ClipPolicy.ALL_OR_NONE,
        strategies=strategies,
        limits=RuntimeRiskLimits(
            max_leverage=D("10"),
            max_order_notional=D("1000"),
            max_symbol_notional=D("1000"),
            max_account_notional=D("1000"),
            dynamic_account_budget=D(account_budget),
            dynamic_strategy_budget=D("100"),
            dynamic_symbol_budget=D("100"),
        ),
    )


def _shared_facts() -> RuntimeRiskFacts:
    return RuntimeRiskFacts(
        account=RuntimeRiskAccountFacts(
            equity=D("1000"),
            wallet_balance=D("1000"),
            available_balance=D("1000"),
            initial_margin=D("0"),
            maintenance_margin=D("0"),
            updated_at_ms=1_000,
        ),
        positions=(),
        event_time_ms=1_000,
    )


def _authorize_shared(
    controller: RuntimeRiskGateController,
    *,
    strategy_id: str,
    suffix: str,
    quantity: str,
):
    return controller.authorize(
        engine_order_id=f"engine-{suffix}",
        client_order_id=f"client-{suffix}",
        strategy_id=strategy_id,
        symbol="BTCUSDT",
        side=OrderSide.BUY,
        position_side=PositionSide.BOTH,
        quantity=D(quantity),
        reference_price=D("100"),
        leverage=D("1"),
        reduce_only=False,
        liquidity_quantity_limit=D(quantity),
        trading_rules=InstrumentTradingRules(
            contract_multiplier=D("1"),
            quantity_step=D("0.1"),
            minimum_quantity=D("0.1"),
            minimum_notional_amount=D("1"),
        ),
        facts=_shared_facts(),
    )


def test_shared_controller_isolates_strategy_budget_exhaustion():
    controller = _shared_controller(account_budget="200")

    alpha = _authorize_shared(
        controller,
        strategy_id="alpha",
        suffix="alpha-full",
        quantity="1",
    )
    alpha_again = _authorize_shared(
        controller,
        strategy_id="alpha",
        suffix="alpha-over",
        quantity="0.1",
    )
    beta = _authorize_shared(
        controller,
        strategy_id="beta",
        suffix="beta-full",
        quantity="1",
    )

    assert alpha.accepted
    assert not alpha_again.accepted
    assert beta.accepted
    assert controller.context_for("alpha").read().profile.strategy_id == "alpha"
    assert controller.context_for("beta").read().profile.strategy_id == "beta"


def test_shared_controller_atomically_prevents_account_budget_double_spend():
    controller = _shared_controller(account_budget="100")
    barrier = Barrier(2)

    def authorize(strategy_id: str):
        barrier.wait()
        return _authorize_shared(
            controller,
            strategy_id=strategy_id,
            suffix=strategy_id,
            quantity="0.6",
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = tuple(pool.map(authorize, ("alpha", "beta")))

    assert sum(item.accepted for item in results) == 1
    account = next(
        item
        for item in controller.reconciler.ledger.budget_snapshots()
        if item.scope.value == "ACCOUNT"
    )
    assert account.reserved_risk_amount == D("60")
