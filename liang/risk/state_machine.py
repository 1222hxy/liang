"""Deterministic rule aggregation and risk-state transitions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .contracts import (
    DisasterState,
    DynamicRiskLevel,
    RiskPolicy,
    RiskSnapshot,
    RiskState,
    RuleResult,
)
from .errors import RiskKernelInputError
from .reasons import RiskReasonCode


_LEVEL_RANK = {
    DynamicRiskLevel.NORMAL: 0,
    DynamicRiskLevel.CAUTION: 1,
    DynamicRiskLevel.DELEVERAGE: 2,
    DynamicRiskLevel.LOCKED: 3,
}


@dataclass(frozen=True, slots=True)
class RuleAggregation:
    required_dynamic_level: DynamicRiskLevel
    quantity_limit: Decimal | None
    reject: bool
    halt: bool
    reason_codes: tuple[str, ...]
    decisive_rule_ids: tuple[str, ...]
    result_ids: tuple[str, ...]


def aggregate_rule_results(
    results: tuple[RuleResult, ...],
) -> RuleAggregation:
    """Take the strictest state and smallest quantity while retaining evidence."""
    if not isinstance(results, tuple):
        raise RiskKernelInputError("rule results must be an immutable tuple")
    if any(not isinstance(result, RuleResult) for result in results):
        raise RiskKernelInputError("rule aggregation received a non-RuleResult value")
    ordered = tuple(sorted(results, key=lambda result: result.result_id))
    result_ids = tuple(result.result_id for result in ordered)
    if len(set(result_ids)) != len(result_ids):
        raise RiskKernelInputError("rule result ids must be unique")
    if ordered:
        if len({result.snapshot_id for result in ordered}) != 1:
            raise RiskKernelInputError("rule results must use one snapshot")
        if len({result.policy_version for result in ordered}) != 1:
            raise RiskKernelInputError("rule results must use one policy version")

    required_level = max(
        (result.required_dynamic_level for result in ordered if result.triggered),
        key=lambda level: _LEVEL_RANK[level],
        default=DynamicRiskLevel.NORMAL,
    )
    quantity_limits = tuple(
        result.quantity_limit
        for result in ordered
        if result.quantity_limit is not None
    )
    quantity_limit = min(quantity_limits) if quantity_limits else None
    reject = any(result.reject for result in ordered)
    halt = any(result.halt for result in ordered)
    reasons = tuple(
        sorted(
            {
                reason
                for result in ordered
                if result.triggered
                for reason in result.reason_codes
            }
        )
    )
    decisive: set[str] = set()
    for result in ordered:
        if not result.triggered and result.quantity_limit is None:
            continue
        if result.triggered and result.required_dynamic_level is required_level:
            decisive.add(result.rule_id)
        if halt and result.halt:
            decisive.add(result.rule_id)
        if reject and result.reject:
            decisive.add(result.rule_id)
        if quantity_limit is not None and result.quantity_limit == quantity_limit:
            decisive.add(result.rule_id)
    return RuleAggregation(
        required_dynamic_level=required_level,
        quantity_limit=quantity_limit,
        reject=reject,
        halt=halt,
        reason_codes=reasons,
        decisive_rule_ids=tuple(sorted(decisive)),
        result_ids=result_ids,
    )


def transition_risk_state(
    policy: RiskPolicy,
    snapshot: RiskSnapshot,
    aggregation: RuleAggregation,
    dynamic_results: tuple[RuleResult, ...],
    *,
    manual_recovery_confirmed: bool = False,
) -> RiskState:
    """Return the next state without changing the supplied snapshot."""
    if type(manual_recovery_confirmed) is not bool:
        raise RiskKernelInputError("manual_recovery_confirmed must be bool")
    previous = snapshot.state
    now = snapshot.generated_at_ms
    if now < previous.evaluated_at_ms:
        raise RiskKernelInputError("risk evaluation cannot move backward in time")
    if any(result.snapshot_id != snapshot.snapshot_id for result in dynamic_results):
        raise RiskKernelInputError("dynamic rule result snapshot mismatch")
    if any(result.policy_version != policy.policy_version for result in dynamic_results):
        raise RiskKernelInputError("dynamic rule result policy mismatch")

    target_level = aggregation.required_dynamic_level
    disaster_state = DisasterState.CLEAR
    supplemental_reasons: set[str] = set()
    held_for_recovery = False

    if previous.disaster_state is DisasterState.HALTED:
        disaster_state = DisasterState.HALTED
        target_level = max(
            (previous.dynamic_level, target_level),
            key=lambda level: _LEVEL_RANK[level],
        )
        supplemental_reasons.add(RiskReasonCode.STATE_HALTED_STICKY.value)
    elif aggregation.halt:
        disaster_state = DisasterState.HALTED
        target_level = DynamicRiskLevel.LOCKED

    new_level = target_level
    if (
        disaster_state is not DisasterState.HALTED
        and _LEVEL_RANK[target_level] < _LEVEL_RANK[previous.dynamic_level]
    ):
        hold_active = (
            previous.minimum_hold_until_ms is not None
            and now < previous.minimum_hold_until_ms
        )
        manual_blocked = (
            previous.manual_recovery_required
            and not manual_recovery_confirmed
        )
        if hold_active or manual_blocked:
            new_level = previous.dynamic_level
            held_for_recovery = True
        if hold_active:
            supplemental_reasons.add(RiskReasonCode.STATE_MINIMUM_HOLD.value)
        if manual_blocked:
            supplemental_reasons.add(
                RiskReasonCode.STATE_MANUAL_CONFIRMATION.value
            )

    transitioned = (
        new_level is not previous.dynamic_level
        or disaster_state is not previous.disaster_state
    )
    configs_by_id = {config.rule_id: config for config in policy.rules}
    active_dynamic_results = tuple(
        result
        for result in dynamic_results
        if result.triggered and result.rule_id in configs_by_id
    )
    active_configs = tuple(
        configs_by_id[result.rule_id]
        for result in active_dynamic_results
        if _LEVEL_RANK[result.required_dynamic_level] >= _LEVEL_RANK[new_level]
    )

    if new_level is DynamicRiskLevel.NORMAL:
        minimum_hold_until_ms = None
        manual_recovery_required = False
    elif transitioned:
        maximum_hold_ms = max(
            (config.minimum_hold_ms for config in active_configs),
            default=0,
        )
        minimum_hold_until_ms = (
            now + maximum_hold_ms if maximum_hold_ms > 0 else None
        )
        manual_recovery_required = any(
            config.manual_recovery_required for config in active_configs
        )
    else:
        minimum_hold_until_ms = previous.minimum_hold_until_ms
        manual_recovery_required = (
            previous.manual_recovery_required
            or any(config.manual_recovery_required for config in active_configs)
        )

    if held_for_recovery:
        minimum_hold_until_ms = previous.minimum_hold_until_ms
        manual_recovery_required = previous.manual_recovery_required

    reasons = set(aggregation.reason_codes) | supplemental_reasons
    if new_level is DynamicRiskLevel.NORMAL and disaster_state is DisasterState.CLEAR:
        reasons.clear()
    recovery_conditions = _recovery_conditions(
        policy,
        aggregation,
        active_dynamic_results,
        minimum_hold_until_ms=minimum_hold_until_ms,
        manual_recovery_required=manual_recovery_required,
        disaster_state=disaster_state,
    )
    day_start_ms, day_start_equity = _trading_day_state(policy, snapshot)
    state_version = previous.state_version + 1
    return RiskState(
        state_id=f"{snapshot.run_id}:risk-state:{state_version}",
        state_version=state_version,
        risk_currency=snapshot.risk_currency,
        dynamic_level=new_level,
        dynamic_multiplier=_state_multiplier(policy, new_level),
        disaster_state=disaster_state,
        reason_codes=tuple(sorted(reasons)),
        entered_at_ms=now if transitioned else previous.entered_at_ms,
        last_transition_at_ms=(
            now if transitioned else previous.last_transition_at_ms
        ),
        evaluated_at_ms=now,
        minimum_hold_until_ms=minimum_hold_until_ms,
        recovery_conditions=recovery_conditions,
        manual_recovery_required=manual_recovery_required,
        equity_high_watermark_amount=max(
            previous.equity_high_watermark_amount,
            snapshot.account.equity_amount,
        ),
        trading_day_start_ms=day_start_ms,
        trading_day_start_equity_amount=day_start_equity,
        consecutive_loss_count=previous.consecutive_loss_count,
    )


def _state_multiplier(policy: RiskPolicy, level: DynamicRiskLevel) -> Decimal:
    return {
        DynamicRiskLevel.NORMAL: policy.state_multipliers.normal,
        DynamicRiskLevel.CAUTION: policy.state_multipliers.caution,
        DynamicRiskLevel.DELEVERAGE: policy.state_multipliers.deleverage,
        DynamicRiskLevel.LOCKED: policy.state_multipliers.locked,
    }[level]


def _recovery_conditions(
    policy: RiskPolicy,
    aggregation: RuleAggregation,
    dynamic_results: tuple[RuleResult, ...],
    *,
    minimum_hold_until_ms: int | None,
    manual_recovery_required: bool,
    disaster_state: DisasterState,
) -> tuple[str, ...]:
    configs_by_id = {config.rule_id: config for config in policy.rules}
    conditions: set[str] = set()
    for result in dynamic_results:
        config = configs_by_id.get(result.rule_id)
        if config is not None and config.recover_below is not None:
            conditions.add(
                f"{config.rule_id}:at-or-below:{_decimal_text(config.recover_below)}"
            )
    if "hard.account-reconciled" in aggregation.decisive_rule_ids:
        conditions.add("account-reconciled")
    if "hard.data-quality" in aggregation.decisive_rule_ids:
        conditions.add("data-quality-healthy")
    if "hard.snapshot-age" in aggregation.decisive_rule_ids:
        conditions.add("snapshot-fresh")
    if "hard.unknown-orders" in aggregation.decisive_rule_ids:
        conditions.add("orders-reconciled")
    if minimum_hold_until_ms is not None:
        conditions.add(f"minimum-hold-until:{minimum_hold_until_ms}")
    if manual_recovery_required:
        conditions.add("manual-recovery-confirmed")
    if disaster_state is DisasterState.HALTED:
        conditions.add("operator-clear-halt")
    return tuple(sorted(conditions))


def _trading_day_state(
    policy: RiskPolicy,
    snapshot: RiskSnapshot,
) -> tuple[int, Decimal]:
    try:
        timezone = ZoneInfo(policy.timezone)
    except ZoneInfoNotFoundError as exc:
        raise RiskKernelInputError(
            f"policy timezone is unavailable: {policy.timezone}"
        ) from exc
    event_datetime = datetime.fromtimestamp(
        snapshot.event_time_ms / 1000,
        tz=timezone,
    )
    previous_datetime = datetime.fromtimestamp(
        snapshot.state.trading_day_start_ms / 1000,
        tz=timezone,
    )
    if event_datetime.date() == previous_datetime.date():
        return (
            snapshot.state.trading_day_start_ms,
            snapshot.state.trading_day_start_equity_amount,
        )
    midnight = event_datetime.replace(hour=0, minute=0, second=0, microsecond=0)
    return int(midnight.timestamp() * 1000), snapshot.account.equity_amount


def _decimal_text(value: Decimal) -> str:
    rendered = format(value, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered or "0"


__all__ = [
    "RuleAggregation",
    "aggregate_rule_results",
    "transition_risk_state",
]
