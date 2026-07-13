"""Pure R3 protected/unprotected sizing and safe clipping."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Context, Decimal, ROUND_DOWN, ROUND_HALF_EVEN

from .capabilities import protection_plan_is_supported
from .contracts import (
    ClipPolicy,
    DisasterState,
    DynamicRiskLevel,
    ExposurePath,
    GateDecision,
    MetricUnit,
    OrderLifecycleStatus,
    OrderSide,
    PositionSide,
    ProtectionPlan,
    RiskBudgetSnapshot,
    RiskMeasure,
    RiskMode,
    RiskPolicy,
    RiskReservation,
    RiskScope,
    RuleResult,
)
from .errors import RiskGateInputError
from .gate_types import (
    GateReasonCode,
    RiskGateRequest,
    RiskOrderIntent,
    RiskPreflight,
)


_DECIMAL_CONTEXT = Context(prec=34, rounding=ROUND_HALF_EVEN)


@dataclass(frozen=True, slots=True)
class _QuantityCap:
    rule_id: str
    quantity: Decimal
    reason: GateReasonCode
    hard_gate: bool
    scope: RiskScope
    scope_id: str
    halt: bool = False


def calculate_preflight(
    policy: RiskPolicy,
    request: RiskGateRequest,
    *,
    budgets: tuple[RiskBudgetSnapshot, ...],
    reservations: tuple[RiskReservation, ...],
) -> RiskPreflight:
    """Calculate a deterministic maximum order quantity without reserving it."""
    _validate_request(policy, request, budgets, reservations)
    intent = request.intent
    snapshot = request.snapshot
    rules = request.trading_rules
    instrument = next(
        item for item in snapshot.instruments if item.symbol == intent.symbol
    )
    reducing_requested, opening_requested = _classify_quantity(
        intent.side,
        intent.position_side,
        intent.quantity,
        long_quantity=instrument.long_quantity,
        short_quantity=instrument.short_quantity,
    )
    if intent.reduce_only:
        return _reduce_only_preflight(
            policy,
            request,
            reducible_quantity=reducing_requested,
        )
    if reducing_requested > 0 and opening_requested > 0:
        return _reversal_preflight(
            policy,
            request,
            reducing_quantity=reducing_requested,
        )
    if opening_requested == 0:
        return _reducing_preflight(
            policy,
            request,
            reducing_quantity=reducing_requested,
        )

    protection, protection_reason = _qualifying_protection(request)
    exposure_path = (
        ExposurePath.PROTECTED
        if protection is not None
        else ExposurePath.UNPROTECTED
    )
    risk_measure = (
        RiskMeasure.MAXIMUM_LOSS
        if protection is not None
        else RiskMeasure.NOMINAL_EXPOSURE
    )
    unit_notional = rules.contract_multiplier * intent.reference_price
    risk_per_unit = _risk_per_unit(
        policy,
        request,
        protection=protection,
    )
    caps = _quantity_caps(
        policy,
        request,
        budgets=budgets,
        reservations=reservations,
        opening_requested=opening_requested,
        unit_notional=unit_notional,
        risk_per_unit=risk_per_unit,
        protection=protection,
    )
    continuous_opening = min(
        (opening_requested, *(cap.quantity for cap in caps)),
    )
    approved_opening = _floor_to_step(
        max(continuous_opening, Decimal(0)),
        rules.quantity_step,
    )
    post_cap_reasons: list[GateReasonCode] = []
    if approved_opening < continuous_opening:
        post_cap_reasons.append(GateReasonCode.QUANTITY_STEP)
    if 0 < continuous_opening and approved_opening < rules.minimum_quantity:
        approved_opening = Decimal(0)
        post_cap_reasons.append(GateReasonCode.MIN_QUANTITY)
    if (
        approved_opening > 0
        and approved_opening * unit_notional < rules.minimum_notional_amount
    ):
        approved_opening = Decimal(0)
        post_cap_reasons.append(GateReasonCode.MIN_NOTIONAL)

    reducing_approved = _floor_to_step(
        reducing_requested,
        rules.quantity_step,
    )
    approved_total = reducing_approved + approved_opening
    all_or_none_reject = (
        intent.clip_policy is ClipPolicy.ALL_OR_NONE
        and approved_total < intent.quantity
    )
    if all_or_none_reject:
        approved_total = Decimal(0)
        approved_opening = Decimal(0)
        reducing_approved = Decimal(0)
        post_cap_reasons.append(GateReasonCode.ALL_OR_NONE)

    if approved_total == 0:
        outcome = GateDecision.REJECT
    elif approved_total < intent.quantity:
        outcome = GateDecision.CLIP
    else:
        outcome = GateDecision.PASS

    triggered_caps = tuple(
        cap for cap in caps if cap.quantity < opening_requested
    )
    result_values = [
        _cap_result(
            policy,
            request,
            cap,
            opening_requested=opening_requested,
        )
        for cap in caps
    ]
    if protection_reason is not None:
        result_values.append(
            _reason_result(
                policy,
                request,
                rule_id="gate.protection-validation",
                reason=protection_reason,
                hard_gate=False,
            )
        )
    for reason in post_cap_reasons:
        result_values.append(
            _reason_result(
                policy,
                request,
                rule_id=f"gate.{reason.value.rsplit('.', 1)[-1]}",
                reason=reason,
                hard_gate=True,
                reject=reason in {
                    GateReasonCode.MIN_QUANTITY,
                    GateReasonCode.MIN_NOTIONAL,
                    GateReasonCode.ALL_OR_NONE,
                },
            )
        )
    rule_results = tuple(sorted(result_values, key=lambda result: result.result_id))
    reasons = {
        reason.value for cap in triggered_caps for reason in (cap.reason,)
    }
    reasons.update(reason.value for reason in post_cap_reasons)
    if protection_reason is not None:
        reasons.add(protection_reason.value)
    decisive_rule_id = _decisive_rule_id(
        triggered_caps,
        post_cap_reasons,
    )

    final_path = exposure_path
    final_measure = risk_measure
    final_protection_id = protection.plan_id if protection is not None else None
    requested_risk = opening_requested * risk_per_unit
    approved_risk = approved_opening * risk_per_unit
    if approved_opening == 0 and reducing_approved > 0:
        final_path = ExposurePath.REDUCING
        final_measure = RiskMeasure.NONE
        final_protection_id = None
        requested_risk = Decimal(0)
        approved_risk = Decimal(0)
    return RiskPreflight(
        outcome=outcome,
        exposure_path=final_path,
        risk_measure=final_measure,
        requested_quantity=intent.quantity,
        approved_quantity=approved_total,
        reducing_quantity=reducing_approved,
        requested_opening_quantity=opening_requested,
        approved_opening_quantity=approved_opening,
        requested_notional_amount=intent.quantity * unit_notional,
        approved_notional_amount=approved_total * unit_notional,
        requested_risk_amount=requested_risk,
        approved_risk_amount=approved_risk,
        protection_plan_id=final_protection_id,
        reason_codes=tuple(sorted(reasons)),
        decisive_rule_id=decisive_rule_id,
        rule_results=rule_results,
    )


def _validate_request(
    policy: RiskPolicy,
    request: RiskGateRequest,
    budgets: tuple[RiskBudgetSnapshot, ...],
    reservations: tuple[RiskReservation, ...],
) -> None:
    snapshot = request.snapshot
    evaluation = request.evaluation
    intent = request.intent
    if not isinstance(policy, RiskPolicy):
        raise RiskGateInputError("policy must be RiskPolicy")
    if not isinstance(budgets, tuple) or any(
        not isinstance(budget, RiskBudgetSnapshot) for budget in budgets
    ):
        raise RiskGateInputError("budgets must be a tuple of RiskBudgetSnapshot")
    if not isinstance(reservations, tuple) or any(
        not isinstance(item, RiskReservation) for item in reservations
    ):
        raise RiskGateInputError(
            "reservations must be a tuple of RiskReservation"
        )
    if evaluation.snapshot_id != snapshot.snapshot_id:
        raise RiskGateInputError("risk evaluation snapshot mismatch")
    if evaluation.policy_id != policy.policy_id or evaluation.policy_version != policy.policy_version:
        raise RiskGateInputError("risk evaluation policy mismatch")
    if intent.account_id != snapshot.account.account_id:
        raise RiskGateInputError("intent account mismatch")
    profile = next(
        (item for item in snapshot.strategies if item.strategy_id == intent.strategy_id),
        None,
    )
    if profile is None:
        raise RiskGateInputError("intent strategy is absent from risk snapshot")
    if profile.risk_mode is not intent.risk_mode:
        raise RiskGateInputError("intent risk mode differs from frozen strategy mode")
    if profile.clip_policy is not intent.clip_policy:
        raise RiskGateInputError("intent clip policy differs from frozen strategy policy")
    if intent.symbol not in {item.symbol for item in snapshot.instruments}:
        raise RiskGateInputError("intent symbol is absent from risk snapshot")
    if intent.submitted_at_ms < snapshot.generated_at_ms:
        raise RiskGateInputError("intent cannot predate its risk snapshot")


def _classify_quantity(
    side: OrderSide,
    position_side: PositionSide,
    quantity: Decimal,
    *,
    long_quantity: Decimal,
    short_quantity: Decimal,
) -> tuple[Decimal, Decimal]:
    if position_side is PositionSide.BOTH:
        reducible = short_quantity if side is OrderSide.BUY else long_quantity
        reducing = min(quantity, reducible)
        return reducing, quantity - reducing
    increases = (
        side is OrderSide.BUY and position_side is PositionSide.LONG
    ) or (
        side is OrderSide.SELL and position_side is PositionSide.SHORT
    )
    if increases:
        return Decimal(0), quantity
    reducible = (
        long_quantity
        if position_side is PositionSide.LONG
        else short_quantity
    )
    reducing = min(quantity, reducible)
    return reducing, quantity - reducing


def _reduce_only_preflight(
    policy: RiskPolicy,
    request: RiskGateRequest,
    *,
    reducible_quantity: Decimal,
) -> RiskPreflight:
    intent = request.intent
    reducible = min(intent.quantity, reducible_quantity)
    constraint_caps = tuple(
        _QuantityCap(
            constraint.rule_id,
            constraint.quantity_limit,
            GateReasonCode.HARD_RULE_BLOCKED,
            True,
            constraint.scope,
            constraint.scope_id,
            halt=constraint.halt,
        )
        for constraint in request.constraints
    )
    constrained = min(
        (reducible, *(cap.quantity for cap in constraint_caps)),
    )
    approved = _floor_to_step(
        constrained,
        request.trading_rules.quantity_step,
    )
    triggered_constraints = tuple(
        cap for cap in constraint_caps if cap.quantity < reducible
    )
    reason_values = {
        GateReasonCode.HARD_RULE_BLOCKED.value
        for _ in triggered_constraints
    }
    if approved == 0:
        outcome = GateDecision.REJECT
        if reducible == 0:
            reason_values.add(GateReasonCode.NO_REDUCIBLE_POSITION.value)
    elif approved < intent.quantity:
        outcome = GateDecision.CLIP
        if reducible < intent.quantity:
            reason_values.add(GateReasonCode.REDUCE_CLAMP.value)
    else:
        outcome = GateDecision.PASS
    reasons = tuple(sorted(reason_values))
    result = _reason_result(
        policy,
        request,
        rule_id="gate.reduce-clamp",
        reason=(
            GateReasonCode.NO_REDUCIBLE_POSITION
            if reducible == 0
            else GateReasonCode.REDUCE_CLAMP
        ),
        hard_gate=True,
        reject=reducible == 0,
        triggered=reducible < intent.quantity,
    )
    constraint_results = tuple(
        _cap_result(
            policy,
            request,
            cap,
            opening_requested=reducible,
        )
        for cap in constraint_caps
    )
    unit_notional = (
        request.trading_rules.contract_multiplier * intent.reference_price
    )
    return RiskPreflight(
        outcome=outcome,
        exposure_path=ExposurePath.REDUCING,
        risk_measure=RiskMeasure.NONE,
        requested_quantity=intent.quantity,
        approved_quantity=approved,
        reducing_quantity=approved,
        requested_opening_quantity=Decimal(0),
        approved_opening_quantity=Decimal(0),
        requested_notional_amount=intent.quantity * unit_notional,
        approved_notional_amount=approved * unit_notional,
        requested_risk_amount=Decimal(0),
        approved_risk_amount=Decimal(0),
        protection_plan_id=None,
        reason_codes=reasons,
        decisive_rule_id=(
            sorted(cap.rule_id for cap in triggered_constraints)[0]
            if triggered_constraints
            else result.rule_id if result.triggered else None
        ),
        rule_results=tuple(
            sorted((result, *constraint_results), key=lambda item: item.result_id)
        ),
    )


def _reducing_preflight(
    policy: RiskPolicy,
    request: RiskGateRequest,
    *,
    reducing_quantity: Decimal,
) -> RiskPreflight:
    return _reduce_only_preflight(
        policy,
        request,
        reducible_quantity=reducing_quantity,
    )


def _reversal_preflight(
    policy: RiskPolicy,
    request: RiskGateRequest,
    *,
    reducing_quantity: Decimal,
) -> RiskPreflight:
    intent = request.intent
    all_or_none = intent.clip_policy is ClipPolicy.ALL_OR_NONE
    approved = (
        Decimal(0)
        if all_or_none
        else _floor_to_step(
            reducing_quantity,
            request.trading_rules.quantity_step,
        )
    )
    reason = (
        GateReasonCode.ALL_OR_NONE
        if all_or_none
        else GateReasonCode.REVERSAL_CLAMP
    )
    result = _reason_result(
        policy,
        request,
        rule_id=("gate.all_or_none" if all_or_none else "gate.reversal_clamp"),
        reason=reason,
        hard_gate=True,
        reject=all_or_none,
    )
    unit_notional = (
        request.trading_rules.contract_multiplier * intent.reference_price
    )
    return RiskPreflight(
        outcome=(GateDecision.REJECT if all_or_none else GateDecision.CLIP),
        exposure_path=ExposurePath.REDUCING,
        risk_measure=RiskMeasure.NONE,
        requested_quantity=intent.quantity,
        approved_quantity=approved,
        reducing_quantity=approved,
        requested_opening_quantity=intent.quantity - reducing_quantity,
        approved_opening_quantity=Decimal(0),
        requested_notional_amount=intent.quantity * unit_notional,
        approved_notional_amount=approved * unit_notional,
        requested_risk_amount=Decimal(0),
        approved_risk_amount=Decimal(0),
        protection_plan_id=None,
        reason_codes=(reason.value,),
        decisive_rule_id=result.rule_id,
        rule_results=(result,),
    )


def _qualifying_protection(
    request: RiskGateRequest,
) -> tuple[ProtectionPlan | None, GateReasonCode | None]:
    intent = request.intent
    plan = intent.protection_plan
    if plan is None:
        return None, None
    expected_position_side = (
        PositionSide.LONG
        if intent.position_side is PositionSide.BOTH and intent.side is OrderSide.BUY
        else PositionSide.SHORT
        if intent.position_side is PositionSide.BOTH
        else intent.position_side
    )
    matches = (
        plan.strategy_id == intent.strategy_id
        and plan.symbol == intent.symbol
        and plan.backend is request.snapshot.backend
        and plan.position_side is expected_position_side
        and protection_plan_is_supported(plan)
    )
    stop_is_protective = (
        expected_position_side is PositionSide.LONG
        and plan.trigger_price < intent.reference_price
    ) or (
        expected_position_side is PositionSide.SHORT
        and plan.trigger_price > intent.reference_price
    )
    if not matches or not stop_is_protective:
        return None, GateReasonCode.PROTECTION_INVALID_FALLBACK
    return plan, None


def _risk_per_unit(
    policy: RiskPolicy,
    request: RiskGateRequest,
    *,
    protection: ProtectionPlan | None,
) -> Decimal:
    intent = request.intent
    multiplier = request.trading_rules.contract_multiplier
    unit_notional = intent.reference_price * multiplier
    if protection is None:
        return unit_notional
    price_distance = abs(intent.reference_price - protection.trigger_price)
    cost_ratio = (
        policy.costs.round_trip_fee_ratio
        + policy.costs.round_trip_slippage_ratio
        + policy.costs.gap_latency_buffer_ratio
    )
    return price_distance * multiplier + unit_notional * cost_ratio


def _quantity_caps(
    policy: RiskPolicy,
    request: RiskGateRequest,
    *,
    budgets: tuple[RiskBudgetSnapshot, ...],
    reservations: tuple[RiskReservation, ...],
    opening_requested: Decimal,
    unit_notional: Decimal,
    risk_per_unit: Decimal,
    protection: ProtectionPlan | None,
) -> tuple[_QuantityCap, ...]:
    intent = request.intent
    snapshot = request.snapshot
    caps: list[_QuantityCap] = []
    caps.extend(
        _QuantityCap(
            constraint.rule_id,
            constraint.quantity_limit,
            GateReasonCode.HARD_RULE_BLOCKED,
            True,
            constraint.scope,
            constraint.scope_id,
            halt=constraint.halt,
        )
        for constraint in request.constraints
    )
    account_budget = _one_budget(
        budgets,
        scope=RiskScope.ACCOUNT,
        account_id=intent.account_id,
    )
    if request.evaluation.hard_aggregation.reject:
        caps.append(
            _QuantityCap(
                "gate.hard-rules",
                Decimal(0),
                GateReasonCode.HARD_RULE_BLOCKED,
                True,
                RiskScope.ACCOUNT,
                intent.account_id,
                halt=request.evaluation.hard_aggregation.halt,
            )
        )
    if request.evaluation.next_state.disaster_state is DisasterState.HALTED:
        caps.append(
            _QuantityCap(
                "gate.disaster-halted",
                Decimal(0),
                GateReasonCode.DISASTER_HALTED,
                True,
                RiskScope.ACCOUNT,
                intent.account_id,
                halt=True,
            )
        )
    if (
        intent.submitted_at_ms - snapshot.generated_at_ms
        > policy.hard_limits.max_snapshot_age_ms
    ):
        caps.append(
            _QuantityCap(
                "gate.snapshot-stale",
                Decimal(0),
                GateReasonCode.SNAPSHOT_STALE,
                True,
                RiskScope.ACCOUNT,
                intent.account_id,
            )
        )
    active_order_ids = _active_order_ids(snapshot, reservations)
    if len(active_order_ids) >= policy.hard_limits.max_open_orders:
        caps.append(
            _QuantityCap(
                "gate.max-open-orders",
                Decimal(0),
                GateReasonCode.MAX_OPEN_ORDERS,
                True,
                RiskScope.ACCOUNT,
                intent.account_id,
            )
        )
    if intent.leverage_multiple > policy.hard_limits.max_leverage_multiple:
        caps.append(
            _QuantityCap(
                "gate.max-leverage",
                Decimal(0),
                GateReasonCode.LEVERAGE_LIMIT,
                True,
                RiskScope.ORDER,
                intent.intent_id,
            )
        )
    caps.extend(
        (
            _QuantityCap(
                "gate.max-order-notional",
                _safe_divide(
                    policy.hard_limits.max_order_notional_amount,
                    unit_notional,
                ),
                GateReasonCode.MAX_ORDER_NOTIONAL,
                True,
                RiskScope.ORDER,
                intent.intent_id,
            ),
            _QuantityCap(
                "gate.margin-room",
                _safe_divide(
                    max(snapshot.account.available_balance_amount, Decimal(0))
                    * intent.leverage_multiple,
                    unit_notional,
                ),
                GateReasonCode.MARGIN_ROOM,
                True,
                RiskScope.ACCOUNT,
                intent.account_id,
            ),
            _QuantityCap(
                "gate.liquidity-room",
                intent.liquidity_quantity_limit,
                GateReasonCode.LIQUIDITY_ROOM,
                True,
                RiskScope.SYMBOL,
                intent.symbol,
            ),
        )
    )
    pending_notional = max(
        _DECIMAL_CONTEXT.subtract(
            account_budget.gross_notional_amount,
            snapshot.account.gross_notional_amount,
        ),
        Decimal(0),
    )
    projected_margin_before_order = _DECIMAL_CONTEXT.add(
        snapshot.account.initial_margin_amount,
        pending_notional,
    )
    maximum_margin = _DECIMAL_CONTEXT.multiply(
        max(snapshot.account.equity_amount, Decimal(0)),
        policy.hard_limits.max_margin_utilization_ratio,
    )
    margin_utilization_room = max(
        _DECIMAL_CONTEXT.subtract(
            maximum_margin,
            projected_margin_before_order,
        ),
        Decimal(0),
    )
    caps.append(
        _QuantityCap(
            "gate.max-margin-utilization",
            _safe_divide(
                _DECIMAL_CONTEXT.multiply(
                    margin_utilization_room,
                    intent.leverage_multiple,
                ),
                unit_notional,
            ),
            GateReasonCode.MAX_MARGIN_UTILIZATION,
            True,
            RiskScope.ACCOUNT,
            intent.account_id,
        )
    )
    symbol_budgets = tuple(
        budget
        for budget in budgets
        if budget.scope is RiskScope.SYMBOL
        and budget.account_id == intent.account_id
        and budget.symbol == intent.symbol
        and budget.strategy_id in {None, intent.strategy_id}
    )
    instrument = next(
        item for item in snapshot.instruments if item.symbol == intent.symbol
    )
    current_account_gross = max(
        snapshot.account.gross_notional_amount,
        account_budget.gross_notional_amount,
    )
    current_symbol_gross = max(
        (instrument.gross_notional_amount, *(item.gross_notional_amount for item in symbol_budgets)),
    )
    caps.extend(
        (
            _QuantityCap(
                "gate.max-account-gross",
                _safe_divide(
                    max(
                        policy.hard_limits.max_account_gross_notional_amount
                        - current_account_gross,
                        Decimal(0),
                    ),
                    unit_notional,
                ),
                GateReasonCode.MAX_ACCOUNT_GROSS,
                True,
                RiskScope.ACCOUNT,
                intent.account_id,
            ),
            _QuantityCap(
                "gate.max-symbol-gross",
                _safe_divide(
                    max(
                        policy.hard_limits.max_symbol_gross_notional_amount
                        - current_symbol_gross,
                        Decimal(0),
                    ),
                    unit_notional,
                ),
                GateReasonCode.MAX_SYMBOL_GROSS,
                True,
                RiskScope.SYMBOL,
                intent.symbol,
            ),
        )
    )
    if protection is not None:
        already_bound = Decimal(0)
        for reservation in reservations:
            if (
                reservation.protection_plan_id == protection.plan_id
                and reservation.account_id == intent.account_id
                and reservation.strategy_id == intent.strategy_id
                and reservation.symbol == intent.symbol
            ):
                already_bound = _DECIMAL_CONTEXT.add(
                    already_bound,
                    _DECIMAL_CONTEXT.subtract(
                        reservation.approved_quantity,
                        reservation.released_quantity,
                    ),
                )
        caps.append(
            _QuantityCap(
                "gate.protection-coverage",
                max(
                    _DECIMAL_CONTEXT.subtract(
                        protection.covered_quantity,
                        already_bound,
                    ),
                    Decimal(0),
                ),
                GateReasonCode.PROTECTION_COVERAGE,
                False,
                RiskScope.ORDER,
                intent.intent_id,
            )
        )
    if intent.risk_mode is RiskMode.DYNAMIC:
        dynamic_factor = request.evaluation.next_state.dynamic_multiplier
        if protection is None:
            dynamic_factor *= policy.budgets.unprotected_budget_multiplier
        dynamic_room = _dynamic_risk_room(
            budgets,
            intent=request.intent,
            factor=dynamic_factor,
        )
        caps.append(
            _QuantityCap(
                "gate.dynamic-budget",
                _safe_divide(dynamic_room, risk_per_unit),
                (
                    GateReasonCode.UNPROTECTED_BUDGET_LIMIT
                    if protection is None
                    else GateReasonCode.DYNAMIC_BUDGET_LIMIT
                ),
                False,
                RiskScope.STRATEGY,
                intent.strategy_id,
            )
        )
        if request.evaluation.next_state.dynamic_level is DynamicRiskLevel.LOCKED:
            caps.append(
                _QuantityCap(
                    "gate.dynamic-state",
                    Decimal(0),
                    GateReasonCode.DYNAMIC_STATE_LIMIT,
                    False,
                    RiskScope.STRATEGY,
                    intent.strategy_id,
                )
            )
    return tuple(caps)


def _active_order_ids(
    snapshot,
    reservations: tuple[RiskReservation, ...],
) -> frozenset[str]:
    terminal = {
        OrderLifecycleStatus.FILLED,
        OrderLifecycleStatus.CANCELED,
        OrderLifecycleStatus.REJECTED,
        OrderLifecycleStatus.EXPIRED,
    }
    return frozenset(
        {
            item.engine_order_id
            for item in snapshot.orders
            if item.status not in terminal
        }
        | {
            item.engine_order_id
            for item in reservations
            if item.order_status not in terminal
        }
    )


def _dynamic_risk_room(
    budgets: tuple[RiskBudgetSnapshot, ...],
    *,
    intent: RiskOrderIntent,
    factor: Decimal,
) -> Decimal:
    account_id = intent.account_id
    strategy_id = intent.strategy_id
    symbol = intent.symbol
    applicable = tuple(
        budget
        for budget in budgets
        if (
            budget.scope is RiskScope.ACCOUNT
            and budget.account_id == account_id
        )
        or (
            budget.scope is RiskScope.STRATEGY
            and budget.account_id == account_id
            and budget.strategy_id == strategy_id
        )
        or (
            budget.scope is RiskScope.SYMBOL
            and budget.account_id == account_id
            and budget.symbol == symbol
            and budget.strategy_id in {None, strategy_id}
        )
    )
    scopes = {budget.scope for budget in applicable}
    if not {RiskScope.ACCOUNT, RiskScope.STRATEGY, RiskScope.SYMBOL}.issubset(scopes):
        return Decimal(0)
    rooms: list[Decimal] = []
    for budget in applicable:
        if budget.dynamic_risk_limit_amount is None:
            return Decimal(0)
        effective_limit = budget.dynamic_risk_limit_amount * factor
        rooms.append(max(effective_limit - budget.used_risk_amount, Decimal(0)))
    return min(rooms)


def _one_budget(
    budgets: tuple[RiskBudgetSnapshot, ...],
    *,
    scope: RiskScope,
    account_id: str,
) -> RiskBudgetSnapshot:
    matches = tuple(
        budget
        for budget in budgets
        if budget.scope is scope and budget.account_id == account_id
    )
    if len(matches) != 1:
        raise RiskGateInputError(f"Gate requires exactly one {scope.value} budget")
    return matches[0]


def _cap_result(
    policy: RiskPolicy,
    request: RiskGateRequest,
    cap: _QuantityCap,
    *,
    opening_requested: Decimal,
) -> RuleResult:
    triggered = cap.quantity < opening_requested
    return RuleResult(
        result_id=f"{request.snapshot.snapshot_id}:{cap.rule_id}:{request.intent.intent_id}",
        rule_id=cap.rule_id,
        scope=cap.scope,
        scope_id=cap.scope_id,
        hard_gate=cap.hard_gate,
        triggered=triggered,
        required_dynamic_level=(
            DynamicRiskLevel.LOCKED
            if cap.quantity == 0 and triggered
            else DynamicRiskLevel.NORMAL
        ),
        quantity_limit=max(cap.quantity, Decimal(0)),
        reject=cap.quantity == 0 and triggered,
        halt=cap.halt and triggered,
        reason_codes=(cap.reason.value,) if triggered else (),
        observed_value=opening_requested,
        threshold_value=max(cap.quantity, Decimal(0)),
        metric_unit=MetricUnit.QUANTITY,
        metric_currency=None,
        snapshot_id=request.snapshot.snapshot_id,
        policy_version=policy.policy_version,
        evaluated_at_ms=request.intent.submitted_at_ms,
    )


def _reason_result(
    policy: RiskPolicy,
    request: RiskGateRequest,
    *,
    rule_id: str,
    reason: GateReasonCode,
    hard_gate: bool,
    reject: bool = False,
    triggered: bool = True,
) -> RuleResult:
    return RuleResult(
        result_id=f"{request.snapshot.snapshot_id}:{rule_id}:{request.intent.intent_id}",
        rule_id=rule_id,
        scope=RiskScope.ORDER,
        scope_id=request.intent.intent_id,
        hard_gate=hard_gate,
        triggered=triggered,
        required_dynamic_level=(
            DynamicRiskLevel.LOCKED if reject else DynamicRiskLevel.NORMAL
        ),
        quantity_limit=None,
        reject=reject,
        halt=False,
        reason_codes=(reason.value,) if triggered else (),
        observed_value=None,
        threshold_value=None,
        metric_unit=None,
        metric_currency=None,
        snapshot_id=request.snapshot.snapshot_id,
        policy_version=policy.policy_version,
        evaluated_at_ms=request.intent.submitted_at_ms,
    )


def _decisive_rule_id(
    caps: tuple[_QuantityCap, ...],
    post_cap_reasons: list[GateReasonCode],
) -> str | None:
    if GateReasonCode.ALL_OR_NONE in post_cap_reasons:
        return "gate.all_or_none"
    if GateReasonCode.MIN_NOTIONAL in post_cap_reasons:
        return "gate.min_notional"
    if GateReasonCode.MIN_QUANTITY in post_cap_reasons:
        return "gate.min_quantity"
    if GateReasonCode.QUANTITY_STEP in post_cap_reasons:
        return "gate.quantity_step"
    if not caps:
        return None
    minimum = min(cap.quantity for cap in caps)
    return sorted(cap.rule_id for cap in caps if cap.quantity == minimum)[0]


def _floor_to_step(value: Decimal, step: Decimal) -> Decimal:
    lots = (value / step).to_integral_value(rounding=ROUND_DOWN)
    return lots * step


def _safe_divide(numerator: Decimal, denominator: Decimal) -> Decimal:
    if numerator <= 0:
        return Decimal(0)
    return _DECIMAL_CONTEXT.divide(numerator, denominator)


__all__ = ["calculate_preflight"]
