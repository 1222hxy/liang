"""Shared frozen R0-R4 fixtures for focused risk tests."""

from __future__ import annotations

from decimal import Decimal

from liang.risk import (
    AccountRiskSnapshot,
    ClipPolicy,
    DataQualitySnapshot,
    DataQualityStatus,
    DisasterState,
    DynamicRiskLevel,
    DynamicStateMultipliers,
    ExecutionBackend,
    HardRiskLimits,
    InstrumentRiskSnapshot,
    InstrumentTradingRules,
    OrderSide,
    PositionSide,
    PriceSource,
    RiskBudgetPolicy,
    RiskBudgetSnapshot,
    RiskCostPolicy,
    RiskGate,
    RiskLedger,
    RiskMode,
    RiskOrderIntent,
    RiskPolicy,
    RiskScope,
    RiskSnapshot,
    RiskState,
    StrategyRiskProfile,
)


D = Decimal
T0 = 1_704_067_200_000


def make_policy(
    *,
    max_order_notional: str = "10000",
    max_symbol_gross: str = "20000",
    max_account_gross: str = "50000",
    unprotected_multiplier: str = "1",
) -> RiskPolicy:
    return RiskPolicy(
        policy_id="gate-policy",
        policy_version="gate-v1",
        model_version="risk-kernel-r1",
        created_at_ms=T0 - 1,
        risk_currency="USDT",
        timezone="UTC",
        default_risk_mode=RiskMode.DYNAMIC,
        default_clip_policy=ClipPolicy.AUTO,
        hard_limits=HardRiskLimits(
            max_leverage_multiple=D("20"),
            max_order_notional_amount=D(max_order_notional),
            max_symbol_gross_notional_amount=D(max_symbol_gross),
            max_account_gross_notional_amount=D(max_account_gross),
            max_margin_utilization_ratio=D("0.8"),
            max_open_orders=20,
            max_snapshot_age_ms=5_000,
            halt_drawdown_ratio=D("0.5"),
            halt_margin_utilization_ratio=D("0.95"),
        ),
        budgets=RiskBudgetPolicy(
            account_risk_budget_amount=D("1000"),
            default_strategy_risk_budget_amount=D("1000"),
            default_symbol_risk_budget_amount=D("1000"),
            unprotected_budget_multiplier=D(unprotected_multiplier),
        ),
        costs=RiskCostPolicy(
            round_trip_fee_ratio=D("0.001"),
            round_trip_slippage_ratio=D("0.002"),
            gap_latency_buffer_ratio=D("0.003"),
        ),
        state_multipliers=DynamicStateMultipliers(
            normal=D("1"),
            caution=D("0.5"),
            deleverage=D("0.1"),
            locked=D("0"),
        ),
        rules=(),
    )


def make_state(*, evaluated_at_ms: int = T0) -> RiskState:
    return RiskState(
        state_id="gate-state-1",
        state_version=1,
        risk_currency="USDT",
        dynamic_level=DynamicRiskLevel.NORMAL,
        dynamic_multiplier=D("1"),
        disaster_state=DisasterState.CLEAR,
        reason_codes=(),
        entered_at_ms=T0,
        last_transition_at_ms=T0,
        evaluated_at_ms=evaluated_at_ms,
        minimum_hold_until_ms=None,
        recovery_conditions=(),
        manual_recovery_required=False,
        equity_high_watermark_amount=D("10000"),
        trading_day_start_ms=T0,
        trading_day_start_equity_amount=D("10000"),
        consecutive_loss_count=0,
    )


def make_snapshot(
    *,
    snapshot_id: str = "gate-snapshot-1",
    generated_at_ms: int = T0,
    mode: RiskMode = RiskMode.DYNAMIC,
    clip_policy: ClipPolicy = ClipPolicy.AUTO,
    budget_limit: str | None = "1000",
    long_quantity: str = "0",
    short_quantity: str = "0",
    gross_notional: str = "0",
    available_balance: str = "9000",
    reconciled: bool = True,
) -> RiskSnapshot:
    dynamic_budget = D(budget_limit) if budget_limit is not None else None
    budgets = (
        RiskBudgetSnapshot(
            scope=RiskScope.ACCOUNT,
            account_id="account-1",
            strategy_id=None,
            symbol=None,
            order_id=None,
            position_risk_amount=D("0"),
            reserved_risk_amount=D("0"),
            unprotected_risk_amount=D("0"),
            gross_notional_amount=D(gross_notional),
            dynamic_risk_limit_amount=dynamic_budget,
            hard_notional_limit_amount=D("50000"),
            data_version=f"account-budget-{snapshot_id}",
            updated_at_ms=generated_at_ms,
        ),
        RiskBudgetSnapshot(
            scope=RiskScope.STRATEGY,
            account_id="account-1",
            strategy_id="alpha",
            symbol=None,
            order_id=None,
            position_risk_amount=D("0"),
            reserved_risk_amount=D("0"),
            unprotected_risk_amount=D("0"),
            gross_notional_amount=D(gross_notional),
            dynamic_risk_limit_amount=dynamic_budget,
            hard_notional_limit_amount=D("50000"),
            data_version=f"strategy-budget-{snapshot_id}",
            updated_at_ms=generated_at_ms,
        ),
        RiskBudgetSnapshot(
            scope=RiskScope.SYMBOL,
            account_id="account-1",
            strategy_id="alpha",
            symbol="BTCUSDT",
            order_id=None,
            position_risk_amount=D("0"),
            reserved_risk_amount=D("0"),
            unprotected_risk_amount=D("0"),
            gross_notional_amount=D(gross_notional),
            dynamic_risk_limit_amount=dynamic_budget,
            hard_notional_limit_amount=D("20000"),
            data_version=f"symbol-budget-{snapshot_id}",
            updated_at_ms=generated_at_ms,
        ),
    )
    return RiskSnapshot(
        snapshot_id=snapshot_id,
        run_id="gate-run-1",
        backend=ExecutionBackend.BAR,
        risk_currency="USDT",
        model_version="risk-kernel-r1",
        account=AccountRiskSnapshot(
            account_id="account-1",
            account_version=f"account-{snapshot_id}",
            equity_amount=D("10000"),
            wallet_balance_amount=D("10000"),
            available_balance_amount=D(available_balance),
            initial_margin_amount=D("1000"),
            maintenance_margin_amount=D("100"),
            gross_notional_amount=D(gross_notional),
            updated_at_ms=generated_at_ms,
            is_reconciled=reconciled,
        ),
        strategies=(
            StrategyRiskProfile(
                strategy_id="alpha",
                policy_id="gate-policy",
                policy_version="gate-v1",
                risk_mode=mode,
                clip_policy=clip_policy,
                dynamic_risk_budget_amount=(
                    D("1000") if mode is RiskMode.DYNAMIC else None
                ),
            ),
        ),
        instruments=(
            InstrumentRiskSnapshot(
                symbol="BTCUSDT",
                mark_price=D("100"),
                price_source=PriceSource.LAST,
                long_quantity=D(long_quantity),
                short_quantity=D(short_quantity),
                unprotected_quantity=D("0"),
                gross_notional_amount=D(gross_notional),
                market_version=f"market-{snapshot_id}",
                data_quality=DataQualityStatus.HEALTHY,
                updated_at_ms=generated_at_ms,
            ),
        ),
        budgets=budgets,
        orders=(),
        data_quality=DataQualitySnapshot(
            status=DataQualityStatus.HEALTHY,
            market_data_age_ms=0,
            account_data_age_ms=0,
            order_data_age_ms=0,
            reason_codes=(),
            source_version=f"quality-{snapshot_id}",
            as_of_ms=generated_at_ms,
        ),
        state=make_state(evaluated_at_ms=generated_at_ms),
        order_book_version=f"orders-{snapshot_id}",
        reconciliation_id=(
            f"reconcile-{snapshot_id}" if reconciled else None
        ),
        recovery_epoch=0,
        event_time_ms=generated_at_ms,
        generated_at_ms=generated_at_ms,
    )


def make_intent(
    snapshot: RiskSnapshot,
    *,
    suffix: str,
    quantity: str = "5",
    side: OrderSide = OrderSide.BUY,
    position_side: PositionSide = PositionSide.LONG,
    reduce_only: bool = False,
    leverage: str = "5",
    liquidity: str = "100",
    audit_reason: str = "strategy-signal",
) -> RiskOrderIntent:
    profile = snapshot.strategies[0]
    return RiskOrderIntent(
        intent_id=f"intent-{suffix}",
        engine_order_id=f"engine-{suffix}",
        reservation_id=f"reservation-{suffix}",
        account_id="account-1",
        strategy_id="alpha",
        symbol="BTCUSDT",
        side=side,
        position_side=position_side,
        quantity=D(quantity),
        reference_price=D("100"),
        leverage_multiple=D(leverage),
        reduce_only=reduce_only,
        risk_mode=profile.risk_mode,
        clip_policy=profile.clip_policy,
        liquidity_quantity_limit=D(liquidity),
        protection_plan=None,
        audit_reason=audit_reason,
        submitted_at_ms=max(snapshot.generated_at_ms, T0 + 10) + 1,
    )


def make_trading_rules() -> InstrumentTradingRules:
    return InstrumentTradingRules(
        contract_multiplier=D("1"),
        quantity_step=D("0.1"),
        minimum_quantity=D("0.1"),
        minimum_notional_amount=D("10"),
    )


def make_gate(
    policy: RiskPolicy,
    snapshot: RiskSnapshot,
) -> tuple[RiskGate, RiskLedger]:
    ledger = RiskLedger(snapshot)
    return RiskGate(policy, ledger), ledger


__all__ = [
    "D",
    "T0",
    "make_gate",
    "make_intent",
    "make_policy",
    "make_snapshot",
    "make_state",
    "make_trading_rules",
]
