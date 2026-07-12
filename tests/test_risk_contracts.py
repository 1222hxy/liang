"""R0 contract tests for the target risk system (not runtime integration)."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
from decimal import Decimal

import pytest

from liang.risk import (
    BAR_RISK_CAPABILITIES,
    DEMO_RISK_CAPABILITIES,
    RISK_BACKEND_CAPABILITY_MATRIX,
    AccountRiskSnapshot,
    BackendRiskCapabilities,
    ClipPolicy,
    DataQualitySnapshot,
    DataQualityStatus,
    DisasterState,
    DynamicRiskLevel,
    DynamicStateMultipliers,
    ExecutionBackend,
    ExposurePath,
    GateDecision,
    HardRiskLimits,
    InstrumentRiskSnapshot,
    MetricUnit,
    OrderLifecycleStatus,
    OrderRiskSnapshot,
    OrderSide,
    PositionSide,
    PriceSource,
    ProtectionExecutionType,
    ProtectionFailureAction,
    ProtectionOwner,
    ProtectionPlan,
    ProtectionStatus,
    ReservationStatus,
    RiskBudgetPolicy,
    RiskBudgetSnapshot,
    RiskContractError,
    RiskCostPolicy,
    RiskDecision,
    RiskMeasure,
    RiskMetric,
    RiskMode,
    RiskPolicy,
    RiskReservation,
    RiskRulePolicy,
    RiskScope,
    RiskSnapshot,
    RiskState,
    RuleResult,
    StrategyRiskProfile,
    contract_from_dict,
    contract_to_dict,
    dumps_contract,
    loads_contract,
    protection_plan_is_supported,
)


D = Decimal
T0 = 1_700_000_000_000


def _policy() -> RiskPolicy:
    return RiskPolicy(
        policy_id="core-risk",
        policy_version="2026-07-12.1",
        model_version="risk-kernel-r0",
        created_at_ms=T0,
        risk_currency="USDT",
        timezone="Asia/Hong_Kong",
        default_risk_mode=RiskMode.DYNAMIC,
        default_clip_policy=ClipPolicy.AUTO,
        hard_limits=HardRiskLimits(
            max_leverage_multiple=D("20"),
            max_order_notional_amount=D("25000"),
            max_symbol_gross_notional_amount=D("50000"),
            max_account_gross_notional_amount=D("100000"),
            max_margin_utilization_ratio=D("0.7"),
            max_open_orders=20,
            max_snapshot_age_ms=5_000,
            halt_drawdown_ratio=D("0.3"),
            halt_margin_utilization_ratio=D("0.9"),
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
        rules=(
            RiskRulePolicy(
                rule_id="drawdown",
                metric=RiskMetric.DRAWDOWN_RATIO,
                metric_unit=MetricUnit.RATIO,
                scope=RiskScope.ACCOUNT,
                enabled=True,
                caution_at=D("0.05"),
                deleverage_at=D("0.1"),
                locked_at=D("0.15"),
                recover_below=D("0.03"),
                minimum_hold_ms=60_000,
                manual_recovery_required=False,
            ),
            RiskRulePolicy(
                rule_id="unknown-orders",
                metric=RiskMetric.UNKNOWN_ORDER_COUNT,
                metric_unit=MetricUnit.COUNT,
                scope=RiskScope.ACCOUNT,
                enabled=True,
                caution_at=None,
                deleverage_at=None,
                locked_at=D("1"),
                recover_below=D("0"),
                minimum_hold_ms=0,
                manual_recovery_required=True,
            ),
        ),
    )


def _state() -> RiskState:
    return RiskState(
        state_id="state-7",
        state_version=7,
        risk_currency="USDT",
        dynamic_level=DynamicRiskLevel.CAUTION,
        dynamic_multiplier=D("0.5"),
        disaster_state=DisasterState.CLEAR,
        reason_codes=("drawdown-caution",),
        entered_at_ms=T0,
        last_transition_at_ms=T0,
        evaluated_at_ms=T0 + 2_000,
        minimum_hold_until_ms=T0 + 60_000,
        recovery_conditions=("drawdown-below-0.03", "hold-period-complete"),
        manual_recovery_required=False,
        equity_high_watermark_amount=D("10500"),
        trading_day_start_ms=T0 - 1_000,
        trading_day_start_equity_amount=D("10000"),
        consecutive_loss_count=2,
    )


def _snapshot() -> RiskSnapshot:
    account = AccountRiskSnapshot(
        account_id="account-demo-1",
        account_version="acct-9",
        equity_amount=D("9800"),
        wallet_balance_amount=D("10000"),
        available_balance_amount=D("8000"),
        initial_margin_amount=D("1800"),
        maintenance_margin_amount=D("300"),
        gross_notional_amount=D("30000"),
        updated_at_ms=T0 + 1_000,
        is_reconciled=False,
    )
    strategies = (
        StrategyRiskProfile(
            strategy_id="alpha",
            policy_id="core-risk",
            policy_version="2026-07-12.1",
            risk_mode=RiskMode.DYNAMIC,
            clip_policy=ClipPolicy.AUTO,
            dynamic_risk_budget_amount=D("1200"),
        ),
        StrategyRiskProfile(
            strategy_id="beta",
            policy_id="core-risk",
            policy_version="2026-07-12.1",
            risk_mode=RiskMode.GUARDRAIL_ONLY,
            clip_policy=ClipPolicy.ALL_OR_NONE,
            dynamic_risk_budget_amount=None,
        ),
    )
    instruments = (
        InstrumentRiskSnapshot(
            symbol="BTCUSDT",
            mark_price=D("50000"),
            price_source=PriceSource.MARK,
            long_quantity=D("0.2"),
            short_quantity=D("0"),
            unprotected_quantity=D("0.1"),
            gross_notional_amount=D("10000"),
            market_version="btc-mark-10",
            data_quality=DataQualityStatus.HEALTHY,
            updated_at_ms=T0 + 1_000,
        ),
        InstrumentRiskSnapshot(
            symbol="ETHUSDT",
            mark_price=D("2000"),
            price_source=PriceSource.MARK,
            long_quantity=D("0"),
            short_quantity=D("10"),
            unprotected_quantity=D("10"),
            gross_notional_amount=D("20000"),
            market_version="eth-mark-4",
            data_quality=DataQualityStatus.HEALTHY,
            updated_at_ms=T0 + 1_000,
        ),
    )
    budgets = (
        RiskBudgetSnapshot(
            scope=RiskScope.ACCOUNT,
            account_id=account.account_id,
            strategy_id=None,
            symbol=None,
            order_id=None,
            position_risk_amount=D("700"),
            reserved_risk_amount=D("300"),
            unprotected_risk_amount=D("20000"),
            gross_notional_amount=D("30000"),
            dynamic_risk_limit_amount=D("5000"),
            hard_notional_limit_amount=D("100000"),
            data_version="ledger-11",
            updated_at_ms=T0 + 1_000,
        ),
        RiskBudgetSnapshot(
            scope=RiskScope.ORDER,
            account_id=account.account_id,
            strategy_id="alpha",
            symbol="BTCUSDT",
            order_id="eng-btc-1",
            position_risk_amount=D("0"),
            reserved_risk_amount=D("200"),
            unprotected_risk_amount=D("4000"),
            gross_notional_amount=D("4000"),
            dynamic_risk_limit_amount=D("200"),
            hard_notional_limit_amount=D("25000"),
            data_version="reservation-3",
            updated_at_ms=T0 + 1_000,
        ),
    )
    orders = (
        OrderRiskSnapshot(
            engine_order_id="eng-btc-1",
            client_order_id="client-btc-1",
            venue_order_id="venue-btc-1",
            strategy_id="alpha",
            symbol="BTCUSDT",
            side=OrderSide.BUY,
            status=OrderLifecycleStatus.PARTIALLY_FILLED,
            exposure_path=ExposurePath.UNPROTECTED,
            requested_quantity=D("0.1"),
            approved_quantity=D("0.08"),
            filled_quantity=D("0.03"),
            remaining_quantity=D("0.05"),
            released_quantity=D("0"),
            protection_plan_id=None,
            reservation_id="reservation-1",
            reconciliation_required=False,
            order_version="order-3",
            updated_at_ms=T0 + 1_000,
        ),
        OrderRiskSnapshot(
            engine_order_id="eng-eth-2",
            client_order_id="client-eth-2",
            venue_order_id=None,
            strategy_id="beta",
            symbol="ETHUSDT",
            side=OrderSide.SELL,
            status=OrderLifecycleStatus.UNKNOWN,
            exposure_path=ExposurePath.UNPROTECTED,
            requested_quantity=D("2"),
            approved_quantity=D("1"),
            filled_quantity=D("0"),
            remaining_quantity=D("1"),
            released_quantity=D("0"),
            protection_plan_id=None,
            reservation_id="reservation-2",
            reconciliation_required=True,
            order_version="order-unknown-1",
            updated_at_ms=T0 + 1_000,
        ),
    )
    return RiskSnapshot(
        snapshot_id="snapshot-12",
        run_id="run-1",
        backend=ExecutionBackend.DEMO,
        risk_currency="USDT",
        model_version="risk-kernel-r0",
        account=account,
        strategies=strategies,
        instruments=instruments,
        budgets=budgets,
        orders=orders,
        data_quality=DataQualitySnapshot(
            status=DataQualityStatus.DEGRADED,
            market_data_age_ms=50,
            account_data_age_ms=1_000,
            order_data_age_ms=None,
            reason_codes=("unknown-order-state",),
            source_version="quality-5",
            as_of_ms=T0 + 2_000,
        ),
        state=_state(),
        order_book_version="orders-10",
        reconciliation_id="reconcile-4",
        recovery_epoch=2,
        event_time_ms=T0 + 2_000,
        generated_at_ms=T0 + 2_001,
    )


def _protection_plan(*, replaces: str | None = None) -> ProtectionPlan:
    return ProtectionPlan(
        plan_id="protect-2" if replaces else "protect-1",
        strategy_id="alpha",
        symbol="BTCUSDT",
        backend=ExecutionBackend.BAR,
        position_side=PositionSide.LONG,
        execution_type=ProtectionExecutionType.STOP_MARKET,
        owner=ProtectionOwner.RUNTIME,
        trigger_price=D("48000"),
        limit_price=None,
        price_source=PriceSource.LAST,
        covered_quantity=D("0.08"),
        status=ProtectionStatus.ACTIVE,
        reduce_only=True,
        executable=True,
        quantity_bound=True,
        auditable=True,
        capability_version=BAR_RISK_CAPABILITIES.capability_version,
        execution_ref="engine-stop-2" if replaces else "engine-stop-1",
        audit_ref="event-stop-2" if replaces else "event-stop-1",
        replaces_plan_id=replaces,
        replacement_sequence=1 if replaces else 0,
        failure_action=ProtectionFailureAction.MARK_UNPROTECTED,
        created_at_ms=T0,
        updated_at_ms=T0 + 1_000,
        confirmed_at_ms=T0 + 500,
    )


def _rule_result() -> RuleResult:
    return RuleResult(
        result_id="result-order-notional-1",
        rule_id="max-order-notional",
        scope=RiskScope.ORDER,
        scope_id="intent-1",
        hard_gate=True,
        triggered=True,
        required_dynamic_level=DynamicRiskLevel.NORMAL,
        quantity_limit=D("5"),
        reject=False,
        halt=False,
        reason_codes=("max-order-notional-clipped",),
        observed_value=D("1000"),
        threshold_value=D("500"),
        metric_unit=MetricUnit.AMOUNT,
        metric_currency="USDT",
        snapshot_id="snapshot-12",
        policy_version="2026-07-12.1",
        evaluated_at_ms=T0 + 2_001,
    )


def _decision() -> RiskDecision:
    result = _rule_result()
    return RiskDecision(
        decision_id="decision-1",
        intent_id="intent-1",
        account_id="account-demo-1",
        strategy_id="alpha",
        symbol="BTCUSDT",
        backend=ExecutionBackend.DEMO,
        risk_mode=RiskMode.DYNAMIC,
        clip_policy=ClipPolicy.AUTO,
        outcome=GateDecision.CLIP,
        exposure_path=ExposurePath.UNPROTECTED,
        risk_measure=RiskMeasure.NOMINAL_EXPOSURE,
        risk_currency="USDT",
        requested_quantity=D("10"),
        approved_quantity=D("5"),
        requested_notional_amount=D("1000"),
        approved_notional_amount=D("500"),
        requested_risk_amount=D("1000"),
        approved_risk_amount=D("500"),
        reserved_risk_amount=D("500"),
        protection_plan_id=None,
        reservation_id="reservation-1",
        decisive_rule_id=result.rule_id,
        reason_codes=("max-order-notional-clipped",),
        rule_results=(result,),
        snapshot_id="snapshot-12",
        policy_id="core-risk",
        policy_version="2026-07-12.1",
        model_version="risk-kernel-r0",
        capability_version=DEMO_RISK_CAPABILITIES.capability_version,
        decided_at_ms=T0 + 2_001,
    )


def _reservation() -> RiskReservation:
    return RiskReservation(
        reservation_id="reservation-1",
        decision_id="decision-1",
        engine_order_id="eng-btc-1",
        account_id="account-demo-1",
        strategy_id="alpha",
        symbol="BTCUSDT",
        status=ReservationStatus.PARTIALLY_CONVERTED,
        order_status=OrderLifecycleStatus.PARTIALLY_FILLED,
        exposure_path=ExposurePath.UNPROTECTED,
        risk_currency="USDT",
        approved_quantity=D("8"),
        filled_quantity=D("3"),
        remaining_quantity=D("5"),
        released_quantity=D("0"),
        approved_risk_amount=D("400"),
        held_risk_amount=D("250"),
        converted_risk_amount=D("150"),
        released_risk_amount=D("0"),
        protection_plan_id=None,
        reconciliation_required=False,
        reservation_version=3,
        last_event_id="order-partial-3",
        created_at_ms=T0,
        updated_at_ms=T0 + 1_000,
    )


@pytest.mark.parametrize(
    "contract",
    (
        _policy(),
        _snapshot(),
        _protection_plan(),
        _rule_result(),
        _decision(),
        _reservation(),
        _state(),
        BAR_RISK_CAPABILITIES,
    ),
)
def test_public_contracts_round_trip_with_exact_type(contract):
    encoded = dumps_contract(contract)
    restored = loads_contract(encoded, type(contract))
    assert restored == contract
    assert dumps_contract(restored) == encoded


def test_snapshot_expresses_multi_strategy_partial_unknown_and_recovery_state():
    snapshot = _snapshot()
    assert {item.strategy_id for item in snapshot.strategies} == {"alpha", "beta"}
    assert {item.symbol for item in snapshot.instruments} == {"BTCUSDT", "ETHUSDT"}
    assert snapshot.orders[0].status is OrderLifecycleStatus.PARTIALLY_FILLED
    assert snapshot.orders[0].filled_quantity == D("0.03")
    assert snapshot.orders[1].status is OrderLifecycleStatus.UNKNOWN
    assert snapshot.orders[1].reconciliation_required is True
    assert snapshot.recovery_epoch == 2
    assert snapshot.state.minimum_hold_until_ms == T0 + 60_000
    assert snapshot.state.consecutive_loss_count == 2


def test_contracts_are_deeply_immutable_by_shape():
    policy = _policy()
    with pytest.raises(FrozenInstanceError):
        policy.policy_id = "changed"  # type: ignore[misc]
    with pytest.raises(ValueError, match="tuple"):
        replace(policy, rules=list(policy.rules))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Decimal"):
        replace(policy.hard_limits, max_leverage_multiple=20.0)  # type: ignore[arg-type]


def test_policy_units_and_state_threshold_order_are_enforced():
    rule = _policy().rules[0]
    with pytest.raises(ValueError, match="requires unit RATIO"):
        replace(rule, metric_unit=MetricUnit.AMOUNT)
    with pytest.raises(ValueError, match="only supports ACCOUNT scope"):
        replace(rule, scope=RiskScope.STRATEGY)
    with pytest.raises(ValueError, match="increase with severity"):
        replace(rule, caution_at=D("0.2"), locked_at=D("0.1"))
    with pytest.raises(ValueError, match="guardrail_only"):
        replace(
            _snapshot().strategies[0],
            risk_mode=RiskMode.GUARDRAIL_ONLY,
        )


def test_protection_replacement_is_explicit_and_backend_gated():
    first = _protection_plan()
    replacement = _protection_plan(replaces=first.plan_id)
    assert replacement.replaces_plan_id == first.plan_id
    assert replacement.replacement_sequence == 1
    assert replacement.qualifies_for_protected_path is True
    assert protection_plan_is_supported(replacement) is True

    demo_claim = replace(
        replacement,
        backend=ExecutionBackend.DEMO,
        owner=ProtectionOwner.VENUE,
        capability_version=DEMO_RISK_CAPABILITIES.capability_version,
    )
    assert demo_claim.qualifies_for_protected_path is True
    assert protection_plan_is_supported(demo_claim) is False

    stale_capability = replace(replacement, capability_version="bar-old")
    assert protection_plan_is_supported(stale_capability) is False


def test_backend_matrix_declares_every_backend_and_execution_type():
    assert {item.backend for item in RISK_BACKEND_CAPABILITY_MATRIX} == set(
        ExecutionBackend
    )
    for backend in RISK_BACKEND_CAPABILITY_MATRIX:
        assert isinstance(backend, BackendRiskCapabilities)
        assert {item.execution_type for item in backend.protection_capabilities} == set(
            ProtectionExecutionType
        )


def test_unknown_reservation_retains_risk_until_reconciliation():
    unknown = replace(
        _reservation(),
        status=ReservationStatus.UNKNOWN,
        order_status=OrderLifecycleStatus.UNKNOWN,
        reconciliation_required=True,
        reservation_version=4,
        last_event_id="submission-timeout-4",
    )
    assert unknown.remaining_quantity == D("5")
    assert unknown.held_risk_amount == D("250")
    with pytest.raises(ValueError, match="must require reconciliation"):
        replace(unknown, reconciliation_required=False)


def test_partial_fill_can_release_only_the_confirmed_canceled_remainder():
    canceled = replace(
        _reservation(),
        order_status=OrderLifecycleStatus.CANCELED,
        remaining_quantity=D("0"),
        released_quantity=D("5"),
        held_risk_amount=D("0"),
        released_risk_amount=D("250"),
        reservation_version=4,
        last_event_id="cancel-confirmed-4",
    )
    assert canceled.converted_risk_amount + canceled.released_risk_amount == D("400")
    with pytest.raises(ValueError, match="conserve approved risk"):
        replace(canceled, released_risk_amount=D("249"))


def test_clip_and_all_or_none_invariants_are_frozen():
    decision = _decision()
    assert decision.outcome is GateDecision.CLIP
    with pytest.raises(ValueError, match="all_or_none"):
        replace(decision, clip_policy=ClipPolicy.ALL_OR_NONE)
    with pytest.raises(ValueError, match="REJECT cannot approve"):
        replace(decision, outcome=GateDecision.REJECT)


def test_decoder_rejects_future_versions_unknown_fields_and_json_numbers():
    envelope = contract_to_dict(_policy())

    future = deepcopy(envelope)
    future["schema_version"] = 2
    with pytest.raises(RiskContractError, match="unsupported risk contract version"):
        contract_from_dict(future)

    extra = deepcopy(envelope)
    extra["payload"]["future_field"] = "x"
    with pytest.raises(RiskContractError, match=r"extra=\['future_field'\]"):
        contract_from_dict(extra)

    missing = deepcopy(envelope)
    del missing["payload"]["timezone"]
    with pytest.raises(RiskContractError, match=r"missing=\['timezone'\]"):
        contract_from_dict(missing)

    unknown_enum = deepcopy(envelope)
    unknown_enum["payload"]["default_risk_mode"] = "optional"
    with pytest.raises(RiskContractError, match="unknown RiskMode"):
        contract_from_dict(unknown_enum)

    numeric_decimal = deepcopy(envelope)
    numeric_decimal["payload"]["hard_limits"]["max_leverage_multiple"] = 20.0
    with pytest.raises(RiskContractError, match="Decimal must be encoded as a string"):
        contract_from_dict(numeric_decimal)

    noncanonical_decimal = deepcopy(envelope)
    noncanonical_decimal["payload"]["hard_limits"]["max_leverage_multiple"] = "20.0"
    with pytest.raises(RiskContractError, match="canonical finite Decimal"):
        contract_from_dict(noncanonical_decimal)


def test_decoder_rejects_duplicate_fields_and_wrong_expected_type():
    with pytest.raises(RiskContractError, match="duplicate JSON field"):
        loads_contract('{"schema":"liang.risk","schema":"liang.risk"}')
    with pytest.raises(RiskContractError, match="expected RiskState"):
        loads_contract(dumps_contract(_policy()), RiskState)


def test_state_has_a_stable_canonical_serialization_vector():
    encoded = dumps_contract(_state())
    assert encoded == (
        '{"contract_type":"RiskState","payload":{'
        '"consecutive_loss_count":2,"disaster_state":"CLEAR",'
        '"dynamic_level":"CAUTION","dynamic_multiplier":"0.5",'
        '"entered_at_ms":1700000000000,"equity_high_watermark_amount":"10500",'
        '"evaluated_at_ms":1700000002000,"last_transition_at_ms":1700000000000,'
        '"manual_recovery_required":false,"minimum_hold_until_ms":1700000060000,'
        '"reason_codes":["drawdown-caution"],'
        '"recovery_conditions":["drawdown-below-0.03","hold-period-complete"],'
        '"risk_currency":"USDT","state_id":"state-7","state_version":7,'
        '"trading_day_start_equity_amount":"10000",'
        '"trading_day_start_ms":1699999999000},'
        '"schema":"liang.risk","schema_version":1}'
    )
