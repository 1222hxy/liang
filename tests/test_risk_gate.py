"""R3 protected/unprotected sizing, clipping, and atomic Gate tests."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal
from hashlib import sha256
from threading import Barrier

from liang.risk import (
    BAR_RISK_CAPABILITIES,
    AccountRiskSnapshot,
    ClipPolicy,
    DataQualitySnapshot,
    DataQualityStatus,
    DisasterState,
    DynamicRiskLevel,
    DynamicStateMultipliers,
    ExecutionBackend,
    ExposurePath,
    GateDecision,
    GateReasonCode,
    HardRiskLimits,
    InstrumentRiskSnapshot,
    InstrumentTradingRules,
    OrderSide,
    PositionSide,
    PriceSource,
    ProtectionExecutionType,
    ProtectionFailureAction,
    ProtectionOwner,
    ProtectionPlan,
    ProtectionStatus,
    RiskBudgetPolicy,
    RiskBudgetSnapshot,
    RiskCostPolicy,
    RiskGate,
    RiskGateConstraint,
    RiskGateRequest,
    RiskLedger,
    RiskMeasure,
    RiskMode,
    RiskOrderIntent,
    RiskPolicy,
    RiskScope,
    RiskSnapshot,
    RiskState,
    StrategyRiskProfile,
    dumps_contract,
    evaluate_risk,
)


D = Decimal
T0 = 1_704_067_200_000


def _policy(
    *,
    max_order_notional: str = "10000",
    max_symbol_gross: str = "20000",
    max_account_gross: str = "50000",
    unprotected_multiplier: str = "1",
    max_open_orders: int = 20,
    max_margin_utilization: str = "0.8",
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
            max_margin_utilization_ratio=D(max_margin_utilization),
            max_open_orders=max_open_orders,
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


def _state() -> RiskState:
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
        evaluated_at_ms=T0,
        minimum_hold_until_ms=None,
        recovery_conditions=(),
        manual_recovery_required=False,
        equity_high_watermark_amount=D("10000"),
        trading_day_start_ms=T0,
        trading_day_start_equity_amount=D("10000"),
        consecutive_loss_count=0,
    )


def _snapshot(
    *,
    mode: RiskMode = RiskMode.DYNAMIC,
    clip_policy: ClipPolicy = ClipPolicy.AUTO,
    budget_limit: str | None = "1000",
    long_quantity: str = "0",
    short_quantity: str = "0",
    gross_notional: str = "0",
    initial_margin: str = "1000",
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
            data_version="account-budget-v1",
            updated_at_ms=T0,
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
            data_version="strategy-budget-v1",
            updated_at_ms=T0,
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
            data_version="symbol-budget-v1",
            updated_at_ms=T0,
        ),
    )
    return RiskSnapshot(
        snapshot_id="gate-snapshot-1",
        run_id="gate-run-1",
        backend=ExecutionBackend.BAR,
        risk_currency="USDT",
        model_version="risk-kernel-r1",
        account=AccountRiskSnapshot(
            account_id="account-1",
            account_version="account-v1",
            equity_amount=D("10000"),
            wallet_balance_amount=D("10000"),
            available_balance_amount=D("9000"),
            initial_margin_amount=D(initial_margin),
            maintenance_margin_amount=D("100"),
            gross_notional_amount=D(gross_notional),
            updated_at_ms=T0,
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
                market_version="market-v1",
                data_quality=DataQualityStatus.HEALTHY,
                updated_at_ms=T0,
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
            source_version="quality-v1",
            as_of_ms=T0,
        ),
        state=_state(),
        order_book_version="orders-v1",
        reconciliation_id="reconcile-v1" if reconciled else None,
        recovery_epoch=0,
        event_time_ms=T0,
        generated_at_ms=T0,
    )


def _protection(*, trigger: str = "90", coverage: str = "20") -> ProtectionPlan:
    return ProtectionPlan(
        plan_id="protection-1",
        strategy_id="alpha",
        symbol="BTCUSDT",
        backend=ExecutionBackend.BAR,
        position_side=PositionSide.LONG,
        execution_type=ProtectionExecutionType.STOP_MARKET,
        owner=ProtectionOwner.RUNTIME,
        trigger_price=D(trigger),
        limit_price=None,
        price_source=PriceSource.LAST,
        covered_quantity=D(coverage),
        status=ProtectionStatus.ACTIVE,
        reduce_only=True,
        executable=True,
        quantity_bound=True,
        auditable=True,
        capability_version=BAR_RISK_CAPABILITIES.capability_version,
        execution_ref="engine-stop-1",
        audit_ref="stop-event-1",
        replaces_plan_id=None,
        replacement_sequence=0,
        failure_action=ProtectionFailureAction.MARK_UNPROTECTED,
        created_at_ms=T0,
        updated_at_ms=T0,
        confirmed_at_ms=T0,
    )


def _request(
    policy: RiskPolicy,
    snapshot: RiskSnapshot,
    *,
    suffix: str,
    quantity: str = "5",
    side: OrderSide = OrderSide.BUY,
    position_side: PositionSide = PositionSide.LONG,
    reduce_only: bool = False,
    leverage: str = "5",
    liquidity: str = "100",
    protection: ProtectionPlan | None = None,
    trading_rules: InstrumentTradingRules | None = None,
) -> RiskGateRequest:
    evaluation = evaluate_risk(policy, snapshot)
    profile = snapshot.strategies[0]
    return RiskGateRequest(
        snapshot=snapshot,
        evaluation=evaluation,
        intent=RiskOrderIntent(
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
            protection_plan=protection,
            audit_reason="strategy-signal",
            submitted_at_ms=T0 + 1,
        ),
        trading_rules=trading_rules
        or InstrumentTradingRules(
            contract_multiplier=D("1"),
            quantity_step=D("0.1"),
            minimum_quantity=D("0.1"),
            minimum_notional_amount=D("10"),
        ),
    )


def _gate(policy: RiskPolicy, snapshot: RiskSnapshot):
    ledger = RiskLedger(snapshot)
    return RiskGate(policy, ledger), ledger


def test_preflight_has_no_side_effect_then_place_reserves_unprotected_risk():
    policy = _policy()
    snapshot = _snapshot()
    gate, ledger = _gate(policy, snapshot)
    request = _request(policy, snapshot, suffix="pass")
    preflight = gate.preflight(request)
    assert preflight.outcome is GateDecision.PASS
    assert preflight.exposure_path is ExposurePath.UNPROTECTED
    assert preflight.requested_risk_amount == D("500")
    assert ledger.events() == ()

    placement = gate.evaluate_and_reserve(
        request,
        decision_id="decision-pass",
        reservation_event_id="event-reserve-pass",
    )
    assert placement.decision.outcome is GateDecision.PASS
    assert placement.reservation_event is not None
    assert placement.decision.reserved_risk_amount == D("500")
    assert ledger.get_reservation("reservation-pass") is not None


def test_auto_clips_to_strictest_hard_and_dynamic_limit():
    policy = _policy(max_order_notional="1000")
    snapshot = _snapshot()
    gate, ledger = _gate(policy, snapshot)
    request = _request(policy, snapshot, suffix="clip", quantity="15")
    placement = gate.evaluate_and_reserve(
        request,
        decision_id="decision-clip",
        reservation_event_id="event-reserve-clip",
    )
    decision = placement.decision
    assert decision.outcome is GateDecision.CLIP
    assert decision.approved_quantity == D("10")
    assert decision.approved_risk_amount == D("1000")
    assert GateReasonCode.MAX_ORDER_NOTIONAL.value in decision.reason_codes
    assert GateReasonCode.UNPROTECTED_BUDGET_LIMIT.value in decision.reason_codes
    assert ledger.get_reservation("reservation-clip").approved_quantity == D("10")


def test_all_or_none_turns_any_clip_into_reject_without_reservation():
    policy = _policy(max_order_notional="1000")
    snapshot = _snapshot(clip_policy=ClipPolicy.ALL_OR_NONE)
    gate, ledger = _gate(policy, snapshot)
    placement = gate.evaluate_and_reserve(
        _request(policy, snapshot, suffix="aon", quantity="15"),
        decision_id="decision-aon",
        reservation_event_id="event-aon",
    )
    assert placement.decision.outcome is GateDecision.REJECT
    assert placement.decision.approved_quantity == 0
    assert GateReasonCode.ALL_OR_NONE.value in placement.decision.reason_codes
    assert placement.reservation_event is None
    assert ledger.events() == ()


def test_valid_protection_uses_maximum_loss_instead_of_notional():
    policy = _policy()
    snapshot = _snapshot()
    gate, _ = _gate(policy, snapshot)
    placement = gate.evaluate_and_reserve(
        _request(
            policy,
            snapshot,
            suffix="protected",
            quantity="15",
            protection=_protection(),
        ),
        decision_id="decision-protected",
        reservation_event_id="event-protected",
    )
    decision = placement.decision
    assert decision.outcome is GateDecision.PASS
    assert decision.exposure_path is ExposurePath.PROTECTED
    assert decision.risk_measure is RiskMeasure.MAXIMUM_LOSS
    assert decision.requested_risk_amount == D("159.000")
    assert decision.requested_notional_amount == D("1500")


def test_invalid_protection_falls_back_to_conservative_unprotected_path():
    policy = _policy()
    snapshot = _snapshot()
    gate, _ = _gate(policy, snapshot)
    placement = gate.evaluate_and_reserve(
        _request(
            policy,
            snapshot,
            suffix="bad-protection",
            quantity="15",
            protection=_protection(trigger="110"),
        ),
        decision_id="decision-bad-protection",
        reservation_event_id="event-bad-protection",
    )
    assert placement.decision.exposure_path is ExposurePath.UNPROTECTED
    assert placement.decision.outcome is GateDecision.CLIP
    assert placement.decision.approved_quantity == D("10")
    assert (
        GateReasonCode.PROTECTION_INVALID_FALLBACK.value
        in placement.decision.reason_codes
    )


def test_protection_coverage_is_a_quantity_cap():
    policy = _policy()
    snapshot = _snapshot()
    gate, _ = _gate(policy, snapshot)
    decision = gate.evaluate_and_reserve(
        _request(
            policy,
            snapshot,
            suffix="coverage",
            quantity="5",
            protection=_protection(coverage="3"),
        ),
        decision_id="decision-coverage",
        reservation_event_id="event-coverage",
    ).decision
    assert decision.outcome is GateDecision.CLIP
    assert decision.approved_quantity == D("3")
    assert GateReasonCode.PROTECTION_COVERAGE.value in decision.reason_codes


def test_step_minimum_quantity_and_minimum_notional_fail_safely():
    policy = _policy()
    snapshot = _snapshot()
    gate, _ = _gate(policy, snapshot)
    stepped = gate.preflight(
        _request(policy, snapshot, suffix="step", quantity="5", liquidity="1.27")
    )
    assert stepped.approved_quantity == D("1.2")
    assert GateReasonCode.QUANTITY_STEP.value in stepped.reason_codes

    below_quantity = gate.preflight(
        _request(policy, snapshot, suffix="min-qty", quantity="1", liquidity="0.04")
    )
    assert below_quantity.outcome is GateDecision.REJECT
    assert GateReasonCode.MIN_QUANTITY.value in below_quantity.reason_codes

    below_notional = gate.preflight(
        _request(
            policy,
            snapshot,
            suffix="min-notional",
            quantity="1",
            trading_rules=InstrumentTradingRules(
                contract_multiplier=D("1"),
                quantity_step=D("0.1"),
                minimum_quantity=D("0.1"),
                minimum_notional_amount=D("150"),
            ),
        )
    )
    assert below_notional.outcome is GateDecision.REJECT
    assert GateReasonCode.MIN_NOTIONAL.value in below_notional.reason_codes


def test_leverage_and_account_gross_caps_are_hard():
    policy = _policy(max_account_gross="10000")
    snapshot = _snapshot(gross_notional="9500")
    gate, _ = _gate(policy, snapshot)
    gross_clip = gate.preflight(
        _request(policy, snapshot, suffix="gross", quantity="10")
    )
    assert gross_clip.approved_quantity == D("5")
    assert GateReasonCode.MAX_ACCOUNT_GROSS.value in gross_clip.reason_codes

    leverage_reject = gate.preflight(
        _request(policy, snapshot, suffix="leverage", leverage="21")
    )
    assert leverage_reject.outcome is GateDecision.REJECT
    assert GateReasonCode.LEVERAGE_LIMIT.value in leverage_reject.reason_codes


def test_hard_snapshot_block_never_blocks_legal_reduce_only():
    policy = _policy()
    snapshot = _snapshot(long_quantity="3", reconciled=False)
    gate, ledger = _gate(policy, snapshot)
    opening = gate.preflight(_request(policy, snapshot, suffix="blocked-open"))
    assert opening.outcome is GateDecision.REJECT
    assert GateReasonCode.HARD_RULE_BLOCKED.value in opening.reason_codes

    reduce_request = _request(
        policy,
        snapshot,
        suffix="reduce",
        quantity="5",
        side=OrderSide.SELL,
        reduce_only=True,
    )
    reduced = gate.evaluate_and_reserve(
        reduce_request,
        decision_id="decision-reduce",
        reservation_event_id="event-reduce-unused",
    )
    assert reduced.decision.outcome is GateDecision.CLIP
    assert reduced.decision.approved_quantity == D("3")
    assert reduced.decision.exposure_path is ExposurePath.REDUCING
    assert reduced.reservation_event is None
    assert ledger.events() == ()


def test_reduce_only_clamp_overrides_all_or_none_without_reversal():
    policy = _policy()
    snapshot = _snapshot(
        clip_policy=ClipPolicy.ALL_OR_NONE,
        long_quantity="3",
    )
    gate, _ = _gate(policy, snapshot)
    decision = gate.evaluate_and_reserve(
        _request(
            policy,
            snapshot,
            suffix="reduce-aon",
            quantity="5",
            side=OrderSide.SELL,
            reduce_only=True,
        ),
        decision_id="decision-reduce-aon",
        reservation_event_id="event-reduce-aon-unused",
    ).decision
    assert decision.outcome is GateDecision.CLIP
    assert decision.approved_quantity == D("3")
    assert decision.reserved_risk_amount == 0


def test_reduce_only_cannot_bypass_runtime_hard_constraint():
    policy = _policy()
    snapshot = _snapshot(long_quantity="5")
    gate, ledger = _gate(policy, snapshot)
    request = _request(
        policy,
        snapshot,
        suffix="reduce-runtime-block",
        quantity="4",
        side=OrderSide.SELL,
        reduce_only=True,
    )
    request = replace(
        request,
        constraints=(
            RiskGateConstraint(
                rule_id="runtime.constraint.close-quantity-exceeds-position",
                quantity_limit=D("0"),
                scope=RiskScope.ORDER,
                scope_id=request.intent.intent_id,
            ),
        ),
    )

    placement = gate.evaluate_and_reserve(
        request,
        decision_id="decision-reduce-runtime-block",
        reservation_event_id="event-reduce-runtime-block-unused",
    )

    assert placement.decision.outcome is GateDecision.REJECT
    assert placement.decision.approved_quantity == 0
    assert GateReasonCode.HARD_RULE_BLOCKED.value in placement.decision.reason_codes
    assert placement.reservation_event is None
    assert ledger.events() == ()


def test_reversal_is_clamped_to_flat_or_rejected_for_all_or_none():
    policy = _policy()
    auto_snapshot = _snapshot(long_quantity="3")
    auto_gate, _ = _gate(policy, auto_snapshot)
    auto = auto_gate.evaluate_and_reserve(
        _request(
            policy,
            auto_snapshot,
            suffix="reverse-auto",
            quantity="5",
            side=OrderSide.SELL,
        ),
        decision_id="decision-reverse-auto",
        reservation_event_id="event-reverse-auto-unused",
    ).decision
    assert auto.outcome is GateDecision.CLIP
    assert auto.approved_quantity == D("3")
    assert auto.exposure_path is ExposurePath.REDUCING
    assert GateReasonCode.REVERSAL_CLAMP.value in auto.reason_codes

    aon_snapshot = _snapshot(
        clip_policy=ClipPolicy.ALL_OR_NONE,
        long_quantity="3",
    )
    aon_gate, _ = _gate(policy, aon_snapshot)
    aon = aon_gate.evaluate_and_reserve(
        _request(
            policy,
            aon_snapshot,
            suffix="reverse-aon",
            quantity="5",
            side=OrderSide.SELL,
        ),
        decision_id="decision-reverse-aon",
        reservation_event_id="event-reverse-aon-unused",
    ).decision
    assert aon.outcome is GateDecision.REJECT
    assert aon.approved_quantity == 0


def test_guardrail_only_skips_dynamic_budget_but_keeps_hard_caps():
    policy = _policy()
    snapshot = _snapshot(
        mode=RiskMode.GUARDRAIL_ONLY,
        budget_limit=None,
    )
    gate, ledger = _gate(policy, snapshot)
    decision = gate.evaluate_and_reserve(
        _request(policy, snapshot, suffix="guardrail", quantity="5"),
        decision_id="decision-guardrail",
        reservation_event_id="event-guardrail",
    ).decision
    assert decision.outcome is GateDecision.PASS
    assert decision.risk_mode is RiskMode.GUARDRAIL_ONLY
    assert ledger.get_reservation("reservation-guardrail") is not None


def test_guardrail_only_cannot_bypass_sticky_disaster_halt():
    policy = _policy()
    base = _snapshot(mode=RiskMode.GUARDRAIL_ONLY, budget_limit=None)
    halted = replace(
        base,
        state=replace(
            base.state,
            disaster_state=DisasterState.HALTED,
            reason_codes=("risk.state.halted_sticky",),
        ),
    )
    gate, ledger = _gate(policy, halted)
    decision = gate.evaluate_and_reserve(
        _request(policy, halted, suffix="halted-guardrail"),
        decision_id="decision-halted-guardrail",
        reservation_event_id="event-halted-guardrail",
    ).decision
    assert decision.outcome is GateDecision.REJECT
    assert GateReasonCode.DISASTER_HALTED.value in decision.reason_codes
    assert ledger.events() == ()


def test_snapshot_age_is_a_hard_gate_not_a_reusable_permission():
    policy = _policy()
    snapshot = _snapshot()
    gate, _ = _gate(policy, snapshot)
    request = _request(policy, snapshot, suffix="stale")
    stale = replace(
        request,
        intent=replace(
            request.intent,
            submitted_at_ms=snapshot.generated_at_ms + 5_001,
        ),
    )
    result = gate.preflight(stale)
    assert result.outcome is GateDecision.REJECT
    assert GateReasonCode.SNAPSHOT_STALE.value in result.reason_codes


def test_projected_margin_utilization_clips_before_policy_limit():
    policy = _policy(max_margin_utilization="0.8")
    snapshot = _snapshot(initial_margin="7900")
    gate, _ = _gate(policy, snapshot)
    result = gate.preflight(
        _request(policy, snapshot, suffix="projected-margin", quantity="10")
    )
    assert result.outcome is GateDecision.CLIP
    assert result.approved_quantity == D("5")
    assert GateReasonCode.MAX_MARGIN_UTILIZATION.value in result.reason_codes


def test_max_open_orders_counts_atomic_gate_reservations():
    policy = _policy(max_open_orders=1)
    snapshot = _snapshot()
    gate, ledger = _gate(policy, snapshot)
    requests = tuple(
        _request(policy, snapshot, suffix=f"open-slot-{suffix}", quantity="1")
        for suffix in ("a", "b")
    )
    barrier = Barrier(2)

    def place(index: int):
        barrier.wait()
        suffix = "a" if index == 0 else "b"
        return gate.evaluate_and_reserve(
            requests[index],
            decision_id=f"decision-open-slot-{suffix}",
            reservation_event_id=f"event-open-slot-{suffix}",
        ).decision

    with ThreadPoolExecutor(max_workers=2) as executor:
        decisions = tuple(executor.map(place, (0, 1)))
    assert {item.outcome for item in decisions} == {
        GateDecision.PASS,
        GateDecision.REJECT,
    }
    rejected = next(item for item in decisions if item.outcome is GateDecision.REJECT)
    assert GateReasonCode.MAX_OPEN_ORDERS.value in rejected.reason_codes
    assert len(ledger.reservations()) == 1


def test_protection_coverage_is_consumed_across_atomic_reservations():
    policy = _policy()
    snapshot = _snapshot()
    gate, _ = _gate(policy, snapshot)
    protection = _protection(coverage="5")
    requests = tuple(
        _request(
            policy,
            snapshot,
            suffix=f"shared-protection-{suffix}",
            quantity="3",
            protection=protection,
        )
        for suffix in ("a", "b")
    )
    barrier = Barrier(2)

    def place(index: int):
        barrier.wait()
        suffix = "a" if index == 0 else "b"
        return gate.evaluate_and_reserve(
            requests[index],
            decision_id=f"decision-shared-protection-{suffix}",
            reservation_event_id=f"event-shared-protection-{suffix}",
        ).decision

    with ThreadPoolExecutor(max_workers=2) as executor:
        decisions = tuple(executor.map(place, (0, 1)))
    assert {item.outcome for item in decisions} == {
        GateDecision.PASS,
        GateDecision.CLIP,
    }
    assert sum((item.approved_quantity for item in decisions), D("0")) == D("5")
    clipped = next(item for item in decisions if item.outcome is GateDecision.CLIP)
    assert GateReasonCode.PROTECTION_COVERAGE.value in clipped.reason_codes


def test_projected_margin_room_is_consumed_atomically():
    policy = _policy(max_margin_utilization="0.8")
    snapshot = _snapshot(initial_margin="7900")
    gate, ledger = _gate(policy, snapshot)
    requests = tuple(
        _request(policy, snapshot, suffix=f"margin-race-{suffix}", quantity="5")
        for suffix in ("a", "b")
    )
    barrier = Barrier(2)

    def place(index: int):
        barrier.wait()
        suffix = "a" if index == 0 else "b"
        return gate.evaluate_and_reserve(
            requests[index],
            decision_id=f"decision-margin-race-{suffix}",
            reservation_event_id=f"event-margin-race-{suffix}",
        ).decision

    with ThreadPoolExecutor(max_workers=2) as executor:
        decisions = tuple(executor.map(place, (0, 1)))
    assert {item.outcome for item in decisions} == {
        GateDecision.PASS,
        GateDecision.REJECT,
    }
    assert len(ledger.reservations()) == 1


def test_one_way_both_orders_reduce_opposite_leg_before_opening():
    policy = _policy()
    long_snapshot = _snapshot(long_quantity="10")
    long_gate, _ = _gate(policy, long_snapshot)
    sell_reduce = long_gate.evaluate_and_reserve(
        _request(
            policy,
            long_snapshot,
            suffix="both-sell-reduce",
            quantity="5",
            side=OrderSide.SELL,
            position_side=PositionSide.BOTH,
        ),
        decision_id="decision-both-sell-reduce",
        reservation_event_id="event-both-sell-reduce-unused",
    ).decision
    assert sell_reduce.exposure_path is ExposurePath.REDUCING
    assert sell_reduce.outcome is GateDecision.PASS

    short_snapshot = _snapshot(short_quantity="10")
    sell_gate, sell_ledger = _gate(policy, short_snapshot)
    sell_open = sell_gate.evaluate_and_reserve(
        _request(
            policy,
            short_snapshot,
            suffix="both-sell-open",
            quantity="5",
            side=OrderSide.SELL,
            position_side=PositionSide.BOTH,
        ),
        decision_id="decision-both-sell-open",
        reservation_event_id="event-both-sell-open",
    ).decision
    assert sell_open.exposure_path is ExposurePath.UNPROTECTED
    assert sell_ledger.get_reservation("reservation-both-sell-open") is not None

    buy_gate, _ = _gate(policy, short_snapshot)
    buy_reduce = buy_gate.evaluate_and_reserve(
        _request(
            policy,
            short_snapshot,
            suffix="both-buy-reduce",
            quantity="5",
            side=OrderSide.BUY,
            position_side=PositionSide.BOTH,
        ),
        decision_id="decision-both-buy-reduce",
        reservation_event_id="event-both-buy-reduce-unused",
    ).decision
    assert buy_reduce.exposure_path is ExposurePath.REDUCING


def test_gate_recalculation_and_reservation_are_atomic_under_competition():
    policy = _policy()
    snapshot = _snapshot(clip_policy=ClipPolicy.ALL_OR_NONE)
    gate, ledger = _gate(policy, snapshot)
    requests = (
        _request(policy, snapshot, suffix="concurrent-a", quantity="6"),
        _request(policy, snapshot, suffix="concurrent-b", quantity="6"),
    )
    barrier = Barrier(2)

    def place(index: int):
        barrier.wait()
        suffix = "a" if index == 0 else "b"
        return gate.evaluate_and_reserve(
            requests[index],
            decision_id=f"decision-concurrent-{suffix}",
            reservation_event_id=f"event-concurrent-{suffix}",
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        placements = tuple(executor.map(place, (0, 1)))
    assert {item.decision.outcome for item in placements} == {
        GateDecision.PASS,
        GateDecision.REJECT,
    }
    assert len(ledger.reservations()) == 1
    assert ledger.budget_snapshots()[0].used_risk_amount <= D("1000")


def test_gate_decision_has_a_fixed_contract_vector():
    policy = _policy()
    snapshot = _snapshot()
    gate, _ = _gate(policy, snapshot)
    decision = gate.evaluate_and_reserve(
        _request(policy, snapshot, suffix="vector", quantity="5"),
        decision_id="decision-vector",
        reservation_event_id="event-vector",
    ).decision
    digest = sha256(dumps_contract(decision).encode("utf-8")).hexdigest()
    assert digest == "60cf514a7f9ec40fd8156081189de955cbbe087c5202966945ac8f823b6f0ef4"
