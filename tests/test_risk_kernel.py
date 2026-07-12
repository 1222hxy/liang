"""R1 pure-kernel rules, aggregation, state, and replay tests."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from hashlib import sha256

import pytest

from liang.risk import (
    AccountRiskSnapshot,
    ClipPolicy,
    DataQualitySnapshot,
    DataQualityStatus,
    DisasterState,
    DynamicRiskLevel,
    DynamicStateMultipliers,
    ExecutionBackend,
    ExposurePath,
    HardRiskLimits,
    InstrumentRiskSnapshot,
    MetricRiskRule,
    MetricUnit,
    OrderLifecycleStatus,
    OrderRiskSnapshot,
    OrderSide,
    PriceSource,
    RISK_REASON_CODE_REGISTRY,
    RISK_REASON_REGISTRY_VERSION,
    RiskBudgetPolicy,
    RiskBudgetSnapshot,
    RiskCostPolicy,
    RiskKernelInputError,
    RiskMetric,
    RiskMode,
    RiskPolicy,
    RiskRule,
    RiskRulePolicy,
    RiskScope,
    RiskSnapshot,
    RiskState,
    StrategyRiskProfile,
    aggregate_rule_results,
    dumps_contract,
    dumps_risk_evaluation,
    evaluate_risk,
    loads_contract,
    threshold_reason_code,
)


D = Decimal
DAY_MS = 86_400_000
T0 = 1_704_067_200_000  # 2024-01-01T00:00:00Z


_METRIC_UNITS = {
    RiskMetric.DRAWDOWN_RATIO: MetricUnit.RATIO,
    RiskMetric.DAILY_LOSS_RATIO: MetricUnit.RATIO,
    RiskMetric.CONSECUTIVE_LOSS_COUNT: MetricUnit.COUNT,
    RiskMetric.MARGIN_UTILIZATION_RATIO: MetricUnit.RATIO,
    RiskMetric.UNPROTECTED_RISK_RATIO: MetricUnit.RATIO,
    RiskMetric.MARKET_DATA_AGE_MS: MetricUnit.MILLISECONDS,
    RiskMetric.ACCOUNT_DATA_AGE_MS: MetricUnit.MILLISECONDS,
    RiskMetric.ORDER_DATA_AGE_MS: MetricUnit.MILLISECONDS,
    RiskMetric.UNKNOWN_ORDER_COUNT: MetricUnit.COUNT,
}


def _rule(
    metric: RiskMetric,
    *,
    rule_id: str | None = None,
    scope: RiskScope = RiskScope.ACCOUNT,
    caution: str | None = "0.05",
    deleverage: str | None = "0.1",
    locked: str | None = "0.15",
    recover: str | None = "0.03",
    hold_ms: int = 0,
    manual: bool = False,
) -> RiskRulePolicy:
    return RiskRulePolicy(
        rule_id=rule_id or metric.value.lower().replace("_", "-"),
        metric=metric,
        metric_unit=_METRIC_UNITS[metric],
        scope=scope,
        enabled=True,
        caution_at=D(caution) if caution is not None else None,
        deleverage_at=D(deleverage) if deleverage is not None else None,
        locked_at=D(locked) if locked is not None else None,
        recover_below=D(recover) if recover is not None else None,
        minimum_hold_ms=hold_ms,
        manual_recovery_required=manual,
    )


def _all_rules() -> tuple[RiskRulePolicy, ...]:
    return (
        _rule(RiskMetric.DRAWDOWN_RATIO, rule_id="drawdown"),
        _rule(
            RiskMetric.DAILY_LOSS_RATIO,
            rule_id="daily-loss",
            caution="0.03",
            deleverage="0.05",
            locked="0.08",
            recover="0.01",
        ),
        _rule(
            RiskMetric.CONSECUTIVE_LOSS_COUNT,
            rule_id="consecutive-losses",
            caution="2",
            deleverage="3",
            locked="4",
            recover="0",
            manual=True,
        ),
        _rule(
            RiskMetric.MARGIN_UTILIZATION_RATIO,
            rule_id="margin-pressure",
            caution="0.4",
            deleverage="0.6",
            locked="0.75",
            recover="0.3",
        ),
        _rule(
            RiskMetric.UNPROTECTED_RISK_RATIO,
            rule_id="unprotected-risk",
            caution="0.2",
            deleverage="0.4",
            locked="0.6",
            recover="0.1",
        ),
        _rule(
            RiskMetric.MARKET_DATA_AGE_MS,
            rule_id="market-data-age",
            caution="1000",
            deleverage="2000",
            locked="3000",
            recover="500",
        ),
        _rule(
            RiskMetric.ACCOUNT_DATA_AGE_MS,
            rule_id="account-data-age",
            caution="1000",
            deleverage="2000",
            locked="3000",
            recover="500",
        ),
        _rule(
            RiskMetric.ORDER_DATA_AGE_MS,
            rule_id="order-data-age",
            caution="1000",
            deleverage="2000",
            locked="3000",
            recover="500",
        ),
        _rule(
            RiskMetric.UNKNOWN_ORDER_COUNT,
            rule_id="unknown-orders",
            caution=None,
            deleverage=None,
            locked="1",
            recover="0",
            manual=True,
        ),
    )


def _policy(*rules: RiskRulePolicy) -> RiskPolicy:
    return RiskPolicy(
        policy_id="risk-policy",
        policy_version="r1-vector-1",
        model_version="risk-kernel-r1",
        created_at_ms=T0 - 1_000,
        risk_currency="USDT",
        timezone="UTC",
        default_risk_mode=RiskMode.DYNAMIC,
        default_clip_policy=ClipPolicy.AUTO,
        hard_limits=HardRiskLimits(
            max_leverage_multiple=D("20"),
            max_order_notional_amount=D("25000"),
            max_symbol_gross_notional_amount=D("50000"),
            max_account_gross_notional_amount=D("100000"),
            max_margin_utilization_ratio=D("0.8"),
            max_open_orders=20,
            max_snapshot_age_ms=5_000,
            halt_drawdown_ratio=D("0.5"),
            halt_margin_utilization_ratio=D("0.95"),
        ),
        budgets=RiskBudgetPolicy(
            account_risk_budget_amount=D("5000"),
            default_strategy_risk_budget_amount=D("2000"),
            default_symbol_risk_budget_amount=D("1000"),
            unprotected_budget_multiplier=D("0.25"),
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
        rules=rules or _all_rules(),
    )


def _state(
    *,
    level: DynamicRiskLevel = DynamicRiskLevel.NORMAL,
    disaster: DisasterState = DisasterState.CLEAR,
    high: str = "10000",
    day_start_equity: str = "10000",
    consecutive_losses: int = 0,
    evaluated_at_ms: int = T0,
    entered_at_ms: int = T0,
    hold_until_ms: int | None = None,
    manual: bool = False,
) -> RiskState:
    multiplier = {
        DynamicRiskLevel.NORMAL: D("1"),
        DynamicRiskLevel.CAUTION: D("0.5"),
        DynamicRiskLevel.DELEVERAGE: D("0.1"),
        DynamicRiskLevel.LOCKED: D("0"),
    }[level]
    restricted = level is not DynamicRiskLevel.NORMAL or disaster is DisasterState.HALTED
    return RiskState(
        state_id="state-seed",
        state_version=1,
        risk_currency="USDT",
        dynamic_level=level,
        dynamic_multiplier=multiplier,
        disaster_state=disaster,
        reason_codes=("seed-restriction",) if restricted else (),
        entered_at_ms=entered_at_ms,
        last_transition_at_ms=entered_at_ms,
        evaluated_at_ms=evaluated_at_ms,
        minimum_hold_until_ms=hold_until_ms,
        recovery_conditions=("seed-recovery",) if restricted else (),
        manual_recovery_required=manual,
        equity_high_watermark_amount=D(high),
        trading_day_start_ms=T0,
        trading_day_start_equity_amount=D(day_start_equity),
        consecutive_loss_count=consecutive_losses,
    )


def _unknown_order(*, now: int = T0 + 1_000, strategy_id: str = "alpha") -> OrderRiskSnapshot:
    return OrderRiskSnapshot(
        engine_order_id=f"eng-unknown-{strategy_id}",
        client_order_id=f"client-unknown-{strategy_id}",
        venue_order_id=None,
        strategy_id=strategy_id,
        symbol="BTCUSDT",
        side=OrderSide.BUY,
        status=OrderLifecycleStatus.UNKNOWN,
        exposure_path=ExposurePath.UNPROTECTED,
        requested_quantity=D("1"),
        approved_quantity=D("1"),
        filled_quantity=D("0"),
        remaining_quantity=D("1"),
        released_quantity=D("0"),
        protection_plan_id=None,
        reservation_id=f"reservation-{strategy_id}",
        reconciliation_required=True,
        order_version="unknown-1",
        updated_at_ms=now,
    )


def _snapshot(
    *,
    equity: str = "10000",
    initial_margin: str = "1000",
    unprotected_risk: str = "1000",
    ages: tuple[int | None, int | None, int | None] = (100, 100, 100),
    reconciled: bool = True,
    quality: DataQualityStatus = DataQualityStatus.HEALTHY,
    orders: tuple[OrderRiskSnapshot, ...] = (),
    state: RiskState | None = None,
    generated_at_ms: int = T0 + 1_000,
    snapshot_id: str = "snapshot-1",
    strategies: tuple[str, ...] = ("alpha",),
) -> RiskSnapshot:
    account = AccountRiskSnapshot(
        account_id="account-1",
        account_version="account-v1",
        equity_amount=D(equity),
        wallet_balance_amount=D("10000"),
        available_balance_amount=D("8000"),
        initial_margin_amount=D(initial_margin),
        maintenance_margin_amount=D("100"),
        gross_notional_amount=D("10000"),
        updated_at_ms=generated_at_ms,
        is_reconciled=reconciled,
    )
    profiles = tuple(
        StrategyRiskProfile(
            strategy_id=strategy_id,
            policy_id="risk-policy",
            policy_version="r1-vector-1",
            risk_mode=RiskMode.DYNAMIC,
            clip_policy=ClipPolicy.AUTO,
            dynamic_risk_budget_amount=D("1000"),
        )
        for strategy_id in strategies
    )
    budgets = (
        RiskBudgetSnapshot(
            scope=RiskScope.ACCOUNT,
            account_id=account.account_id,
            strategy_id=None,
            symbol=None,
            order_id=None,
            position_risk_amount=D("500"),
            reserved_risk_amount=D("100"),
            unprotected_risk_amount=D(unprotected_risk),
            gross_notional_amount=D("10000"),
            dynamic_risk_limit_amount=D("5000"),
            hard_notional_limit_amount=D("100000"),
            data_version="budget-v1",
            updated_at_ms=generated_at_ms,
        ),
    )
    reasons = () if quality is DataQualityStatus.HEALTHY else ("quality-not-healthy",)
    return RiskSnapshot(
        snapshot_id=snapshot_id,
        run_id="run-1",
        backend=ExecutionBackend.BAR,
        risk_currency="USDT",
        model_version="risk-kernel-r1",
        account=account,
        strategies=profiles,
        instruments=(
            InstrumentRiskSnapshot(
                symbol="BTCUSDT",
                mark_price=D("50000"),
                price_source=PriceSource.LAST,
                long_quantity=D("0.2"),
                short_quantity=D("0"),
                unprotected_quantity=D("0.02"),
                gross_notional_amount=D("10000"),
                market_version="market-v1",
                data_quality=quality,
                updated_at_ms=generated_at_ms,
            ),
        ),
        budgets=budgets,
        orders=orders,
        data_quality=DataQualitySnapshot(
            status=quality,
            market_data_age_ms=ages[0],
            account_data_age_ms=ages[1],
            order_data_age_ms=ages[2],
            reason_codes=reasons,
            source_version="quality-v1",
            as_of_ms=generated_at_ms,
        ),
        state=state or _state(),
        order_book_version="orders-v1",
        reconciliation_id="reconcile-v1" if reconciled else None,
        recovery_epoch=0,
        event_time_ms=generated_at_ms,
        generated_at_ms=generated_at_ms,
    )


def _advance(
    snapshot: RiskSnapshot,
    state: RiskState,
    *,
    after_ms: int,
    equity: str,
    snapshot_id: str,
    consecutive_losses: int | None = None,
) -> RiskSnapshot:
    now = snapshot.generated_at_ms + after_ms
    next_state = (
        replace(state, consecutive_loss_count=consecutive_losses)
        if consecutive_losses is not None
        else state
    )
    return replace(
        snapshot,
        snapshot_id=snapshot_id,
        account=replace(
            snapshot.account,
            equity_amount=D(equity),
            updated_at_ms=now,
        ),
        instruments=tuple(
            replace(item, updated_at_ms=now) for item in snapshot.instruments
        ),
        budgets=tuple(replace(item, updated_at_ms=now) for item in snapshot.budgets),
        orders=tuple(replace(item, updated_at_ms=now) for item in snapshot.orders),
        data_quality=replace(snapshot.data_quality, as_of_ms=now),
        state=next_state,
        order_book_version=f"orders-{snapshot_id}",
        event_time_ms=now,
        generated_at_ms=now,
    )


def _dynamic_result(evaluation, rule_id: str):
    return next(result for result in evaluation.dynamic_results if result.rule_id == rule_id)


def test_normal_evaluation_is_deterministic_pure_and_registered():
    policy = _policy()
    snapshot = _snapshot()
    before_policy = dumps_contract(policy)
    before_snapshot = dumps_contract(snapshot)

    first = evaluate_risk(policy, snapshot)
    second = evaluate_risk(policy, snapshot)

    assert first == second
    assert dumps_risk_evaluation(first) == dumps_risk_evaluation(second)
    assert dumps_contract(policy) == before_policy
    assert dumps_contract(snapshot) == before_snapshot
    assert first.combined_aggregation.required_dynamic_level is DynamicRiskLevel.NORMAL
    assert first.combined_aggregation.reject is False
    assert first.combined_aggregation.halt is False
    assert first.next_state.dynamic_level is DynamicRiskLevel.NORMAL
    assert first.next_state.state_version == 2
    assert first.reason_registry_version == RISK_REASON_REGISTRY_VERSION
    assert all(
        reason in RISK_REASON_CODE_REGISTRY
        for result in first.all_results
        for reason in result.reason_codes
    )

    higher_equity = evaluate_risk(_policy(), _snapshot(equity="11000"))
    assert higher_equity.next_state.equity_high_watermark_amount == D("11000")


@pytest.mark.parametrize(
    ("equity", "expected"),
    (
        ("9510", DynamicRiskLevel.NORMAL),
        ("9500", DynamicRiskLevel.CAUTION),
        ("9000", DynamicRiskLevel.DELEVERAGE),
        ("8500", DynamicRiskLevel.LOCKED),
    ),
)
def test_drawdown_threshold_boundaries_are_inclusive(equity, expected):
    policy = _policy(_rule(RiskMetric.DRAWDOWN_RATIO, rule_id="drawdown"))
    evaluation = evaluate_risk(policy, _snapshot(equity=equity))
    result = _dynamic_result(evaluation, "drawdown")
    assert result.required_dynamic_level is expected
    assert evaluation.dynamic_aggregation.required_dynamic_level is expected


def test_every_planned_dynamic_driver_produces_a_rule_result():
    policy = _policy()
    unknown = _unknown_order()
    cases = (
        ("drawdown", _snapshot(equity="9400"), DynamicRiskLevel.CAUTION),
        ("daily-loss", _snapshot(equity="9600"), DynamicRiskLevel.CAUTION),
        (
            "consecutive-losses",
            _snapshot(state=_state(consecutive_losses=2)),
            DynamicRiskLevel.CAUTION,
        ),
        (
            "margin-pressure",
            _snapshot(initial_margin="5000"),
            DynamicRiskLevel.CAUTION,
        ),
        (
            "unprotected-risk",
            _snapshot(unprotected_risk="2500"),
            DynamicRiskLevel.CAUTION,
        ),
        (
            "market-data-age",
            _snapshot(ages=(1500, 100, 100)),
            DynamicRiskLevel.CAUTION,
        ),
        (
            "account-data-age",
            _snapshot(ages=(100, 1500, 100)),
            DynamicRiskLevel.CAUTION,
        ),
        (
            "order-data-age",
            _snapshot(ages=(100, 100, 1500)),
            DynamicRiskLevel.CAUTION,
        ),
        (
            "unknown-orders",
            _snapshot(orders=(unknown,)),
            DynamicRiskLevel.LOCKED,
        ),
    )
    for rule_id, snapshot, expected in cases:
        result = _dynamic_result(evaluate_risk(policy, snapshot), rule_id)
        assert result.required_dynamic_level is expected, rule_id
        assert result.reason_codes


def test_multi_strategy_scope_attributes_unknown_order_without_cross_talk():
    policy = _policy(
        _rule(
            RiskMetric.UNKNOWN_ORDER_COUNT,
            rule_id="unknown-by-strategy",
            scope=RiskScope.STRATEGY,
            caution=None,
            deleverage=None,
            locked="1",
            recover="0",
        )
    )
    evaluation = evaluate_risk(
        policy,
        _snapshot(
            orders=(_unknown_order(strategy_id="alpha"),),
            strategies=("alpha", "beta"),
        ),
    )
    results = {
        result.scope_id: result.required_dynamic_level
        for result in evaluation.dynamic_results
    }
    assert results == {
        "alpha": DynamicRiskLevel.LOCKED,
        "beta": DynamicRiskLevel.NORMAL,
    }


def test_aggregation_takes_strictest_state_and_smallest_quantity_stably():
    evaluation = evaluate_risk(
        _policy(_rule(RiskMetric.DRAWDOWN_RATIO, rule_id="drawdown")),
        _snapshot(equity="9400"),
    )
    base = evaluation.dynamic_results[0]
    caution = replace(base, quantity_limit=D("5"))
    deleverage = replace(
        base,
        result_id="result-deleverage",
        rule_id="second-rule",
        required_dynamic_level=DynamicRiskLevel.DELEVERAGE,
        quantity_limit=D("2"),
        reason_codes=(
            threshold_reason_code(
                RiskMetric.DRAWDOWN_RATIO,
                DynamicRiskLevel.DELEVERAGE,
            ),
        ),
    )
    forward = aggregate_rule_results((caution, deleverage))
    reverse = aggregate_rule_results((deleverage, caution))
    assert forward == reverse
    assert forward.required_dynamic_level is DynamicRiskLevel.DELEVERAGE
    assert forward.quantity_limit == D("2")
    assert forward.decisive_rule_ids == ("second-rule",)


@pytest.mark.parametrize(
    "snapshot",
    (
        _snapshot(reconciled=False),
        _snapshot(ages=(None, 100, 100), quality=DataQualityStatus.DEGRADED),
        _snapshot(quality=DataQualityStatus.STALE),
        _snapshot(orders=(_unknown_order(),)),
    ),
)
def test_hard_snapshot_rules_fail_closed(snapshot):
    evaluation = evaluate_risk(_policy(), snapshot)
    assert evaluation.hard_aggregation.reject is True
    assert evaluation.combined_aggregation.required_dynamic_level is DynamicRiskLevel.LOCKED
    assert evaluation.next_state.dynamic_level is DynamicRiskLevel.LOCKED


def test_disaster_threshold_halts_and_halt_is_sticky():
    policy = _policy(_rule(RiskMetric.DRAWDOWN_RATIO, rule_id="drawdown"))
    breached = _snapshot(equity="4900")
    halted = evaluate_risk(policy, breached)
    assert halted.hard_aggregation.halt is True
    assert halted.next_state.disaster_state is DisasterState.HALTED
    assert halted.next_state.dynamic_level is DynamicRiskLevel.LOCKED

    recovered_snapshot = _advance(
        breached,
        halted.next_state,
        after_ms=10_000,
        equity="10000",
        snapshot_id="snapshot-recovered",
    )
    still_halted = evaluate_risk(
        policy,
        recovered_snapshot,
        manual_recovery_confirmed=True,
    )
    assert still_halted.next_state.disaster_state is DisasterState.HALTED
    assert "risk.state.halted_sticky" in still_halted.next_state.reason_codes
    assert "operator-clear-halt" in still_halted.next_state.recovery_conditions


def test_minimum_hold_then_automatic_recovery():
    policy = _policy(
        _rule(
            RiskMetric.DRAWDOWN_RATIO,
            rule_id="drawdown",
            hold_ms=5_000,
        )
    )
    breached = _snapshot(equity="8400")
    entered = evaluate_risk(policy, breached)
    assert entered.next_state.dynamic_level is DynamicRiskLevel.LOCKED
    assert entered.next_state.minimum_hold_until_ms == breached.generated_at_ms + 5_000

    early_snapshot = _advance(
        breached,
        entered.next_state,
        after_ms=1_000,
        equity="10000",
        snapshot_id="snapshot-early",
    )
    early = evaluate_risk(policy, early_snapshot)
    assert early.next_state.dynamic_level is DynamicRiskLevel.LOCKED
    assert "risk.state.minimum_hold" in early.next_state.reason_codes

    late_snapshot = _advance(
        early_snapshot,
        early.next_state,
        after_ms=5_000,
        equity="10000",
        snapshot_id="snapshot-late",
    )
    recovered = evaluate_risk(policy, late_snapshot)
    assert recovered.next_state.dynamic_level is DynamicRiskLevel.NORMAL
    assert recovered.next_state.reason_codes == ()


def test_manual_recovery_cannot_be_bypassed_by_metric_recovery():
    policy = _policy(
        _rule(
            RiskMetric.CONSECUTIVE_LOSS_COUNT,
            rule_id="consecutive-losses",
            caution="2",
            deleverage="3",
            locked="4",
            recover="0",
            manual=True,
        )
    )
    breached = _snapshot(state=_state(consecutive_losses=4))
    entered = evaluate_risk(policy, breached)
    assert entered.next_state.manual_recovery_required is True

    cleared_snapshot = _advance(
        breached,
        entered.next_state,
        after_ms=1_000,
        equity="10000",
        snapshot_id="snapshot-manual",
        consecutive_losses=0,
    )
    blocked = evaluate_risk(policy, cleared_snapshot)
    assert blocked.next_state.dynamic_level is DynamicRiskLevel.LOCKED
    assert "risk.state.manual_confirmation" in blocked.next_state.reason_codes

    confirmed = evaluate_risk(
        policy,
        cleared_snapshot,
        manual_recovery_confirmed=True,
    )
    assert confirmed.next_state.dynamic_level is DynamicRiskLevel.NORMAL


def test_recovery_band_prevents_threshold_flapping():
    policy = _policy(_rule(RiskMetric.DRAWDOWN_RATIO, rule_id="drawdown"))
    entered = evaluate_risk(policy, _snapshot(equity="9400"))
    assert entered.next_state.dynamic_level is DynamicRiskLevel.CAUTION

    in_band_snapshot = _advance(
        _snapshot(equity="9400"),
        entered.next_state,
        after_ms=1_000,
        equity="9600",
        snapshot_id="snapshot-band",
    )
    in_band = evaluate_risk(policy, in_band_snapshot)
    assert in_band.next_state.dynamic_level is DynamicRiskLevel.CAUTION
    assert _dynamic_result(in_band, "drawdown").reason_codes == (
        "risk.dynamic.recovery_band",
    )

    clear_snapshot = _advance(
        in_band_snapshot,
        in_band.next_state,
        after_ms=1_000,
        equity="9800",
        snapshot_id="snapshot-clear",
    )
    assert evaluate_risk(policy, clear_snapshot).next_state.dynamic_level is DynamicRiskLevel.NORMAL


def test_daily_loss_resets_at_policy_timezone_boundary():
    daily_rule = _rule(
        RiskMetric.DAILY_LOSS_RATIO,
        rule_id="daily-loss",
        caution="0.03",
        deleverage="0.05",
        locked="0.08",
        recover="0.01",
    )
    policy = _policy(daily_rule)
    same_day = evaluate_risk(policy, _snapshot(equity="9600"))
    assert _dynamic_result(same_day, "daily-loss").required_dynamic_level is DynamicRiskLevel.CAUTION

    next_day_snapshot = _snapshot(
        equity="9000",
        generated_at_ms=T0 + DAY_MS + 1_000,
        snapshot_id="snapshot-next-day",
    )
    next_day = evaluate_risk(policy, next_day_snapshot)
    assert _dynamic_result(next_day, "daily-loss").observed_value == D("0")
    assert next_day.next_state.trading_day_start_ms == T0 + DAY_MS
    assert next_day.next_state.trading_day_start_equity_amount == D("9000")


def test_missing_dynamic_budget_and_invalid_equity_never_default_safe():
    unprotected_policy = _policy(
        _rule(
            RiskMetric.UNPROTECTED_RISK_RATIO,
            rule_id="unprotected-risk",
            caution="0.2",
            deleverage="0.4",
            locked="0.6",
            recover="0.1",
        )
    )
    no_budget = replace(_snapshot(), budgets=())
    missing = evaluate_risk(unprotected_policy, no_budget)
    assert missing.dynamic_aggregation.reject is True
    assert _dynamic_result(missing, "unprotected-risk").reason_codes == (
        "risk.input.missing",
    )

    invalid_equity = evaluate_risk(_policy(), _snapshot(equity="0"))
    assert invalid_equity.hard_aggregation.halt is True
    assert invalid_equity.next_state.disaster_state is DisasterState.HALTED


def test_restart_round_trip_produces_identical_next_evidence():
    policy = _policy(_rule(RiskMetric.DRAWDOWN_RATIO, rule_id="drawdown"))
    first_snapshot = _snapshot(equity="9400")
    first = evaluate_risk(policy, first_snapshot)
    next_snapshot = _advance(
        first_snapshot,
        first.next_state,
        after_ms=1_000,
        equity="9600",
        snapshot_id="snapshot-after-restart",
    )
    restored = loads_contract(dumps_contract(next_snapshot), RiskSnapshot)
    assert evaluate_risk(policy, restored) == evaluate_risk(policy, next_snapshot)
    assert dumps_risk_evaluation(evaluate_risk(policy, restored)) == dumps_risk_evaluation(
        evaluate_risk(policy, next_snapshot)
    )


def test_kernel_rejects_contract_mismatch_future_inputs_and_time_travel():
    policy = _policy()
    snapshot = _snapshot()
    with pytest.raises(RiskKernelInputError, match="model versions differ"):
        evaluate_risk(replace(policy, model_version="other"), snapshot)
    with pytest.raises(RiskKernelInputError, match="one frozen policy"):
        evaluate_risk(
            replace(policy, policy_version="other"),
            snapshot,
        )
    with pytest.raises(RiskKernelInputError, match="timestamp is in the future"):
        evaluate_risk(
            policy,
            replace(
                snapshot,
                account=replace(
                    snapshot.account,
                    updated_at_ms=snapshot.generated_at_ms + 1,
                ),
            ),
        )
    with pytest.raises(RiskKernelInputError, match="move backward in time"):
        evaluate_risk(
            policy,
            replace(
                snapshot,
                state=replace(
                    snapshot.state,
                    evaluated_at_ms=snapshot.generated_at_ms + 1,
                ),
            ),
        )
    with pytest.raises(RiskKernelInputError, match="timezone is unavailable"):
        evaluate_risk(replace(policy, timezone="Mars/Olympus"), snapshot)


def test_metric_rule_implements_public_pure_rule_protocol():
    config = _rule(RiskMetric.DRAWDOWN_RATIO, rule_id="drawdown")
    rule = MetricRiskRule(config, "r1-vector-1", "UTC")
    assert isinstance(rule, RiskRule)
    assert rule.rule_id == "drawdown"
    assert rule.evaluate(_snapshot()) == rule.evaluate(_snapshot())


def test_evaluation_has_a_fixed_byte_vector():
    evaluation = evaluate_risk(_policy(), _snapshot())
    digest = sha256(dumps_risk_evaluation(evaluation).encode("utf-8")).hexdigest()
    assert digest == "76a7e2e45c3ad12419a0ce6c52a2bbfc0a1a864ba4d4f3ad88856de502ca8347"
