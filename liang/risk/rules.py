"""Pure risk rules: immutable snapshots in, immutable RuleResult values out."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Context, Decimal, InvalidOperation, ROUND_HALF_EVEN
from typing import Protocol, runtime_checkable
from zoneinfo import ZoneInfo

from .contracts import (
    DataQualityStatus,
    DynamicRiskLevel,
    MetricUnit,
    OrderLifecycleStatus,
    OrderRiskSnapshot,
    RiskBudgetSnapshot,
    RiskMetric,
    RiskPolicy,
    RiskRulePolicy,
    RiskScope,
    RiskSnapshot,
    RuleResult,
)
from .reasons import RiskReasonCode, threshold_reason_code


_DECIMAL_CONTEXT = Context(prec=34, rounding=ROUND_HALF_EVEN)
@runtime_checkable
class RiskRule(Protocol):
    """Side-effect-free protocol implemented by every R1 dynamic rule."""

    @property
    def rule_id(self) -> str: ...

    def evaluate(self, snapshot: RiskSnapshot) -> tuple[RuleResult, ...]: ...


@dataclass(frozen=True, slots=True)
class _Observation:
    scope_id: str
    value: Decimal | None
    error: RiskReasonCode | None = None


@dataclass(frozen=True, slots=True)
class MetricRiskRule:
    """A configured threshold rule over one canonical RiskMetric."""

    config: RiskRulePolicy
    policy_version: str
    timezone: str

    @property
    def rule_id(self) -> str:
        return self.config.rule_id

    def evaluate(self, snapshot: RiskSnapshot) -> tuple[RuleResult, ...]:
        if not self.config.enabled:
            return ()
        results = tuple(
            self._result(snapshot, observation)
            for observation in _observe(self.config, snapshot, self.timezone)
        )
        return tuple(sorted(results, key=lambda result: result.result_id))

    def _result(
        self,
        snapshot: RiskSnapshot,
        observation: _Observation,
    ) -> RuleResult:
        if observation.error is not None or observation.value is None:
            reason = (
                observation.error.value
                if observation.error is not None
                else RiskReasonCode.INPUT_MISSING.value
            )
            return RuleResult(
                result_id=_result_id(snapshot, self.rule_id, observation.scope_id),
                rule_id=self.rule_id,
                scope=self.config.scope,
                scope_id=observation.scope_id,
                hard_gate=False,
                triggered=True,
                required_dynamic_level=DynamicRiskLevel.LOCKED,
                quantity_limit=None,
                reject=True,
                halt=False,
                reason_codes=(reason,),
                observed_value=None,
                threshold_value=None,
                metric_unit=None,
                metric_currency=None,
                snapshot_id=snapshot.snapshot_id,
                policy_version=self.policy_version,
                evaluated_at_ms=snapshot.generated_at_ms,
            )

        level, threshold, recovery_band = _classify_threshold(
            self.config,
            observation.value,
            previous_level=snapshot.state.dynamic_level,
        )
        triggered = level is not DynamicRiskLevel.NORMAL
        reason_codes: tuple[str, ...] = ()
        if triggered:
            reason_codes = (
                RiskReasonCode.DYNAMIC_RECOVERY_BAND.value
                if recovery_band
                else threshold_reason_code(self.config.metric, level),
            )
        return RuleResult(
            result_id=_result_id(snapshot, self.rule_id, observation.scope_id),
            rule_id=self.rule_id,
            scope=self.config.scope,
            scope_id=observation.scope_id,
            hard_gate=False,
            triggered=triggered,
            required_dynamic_level=level,
            quantity_limit=None,
            reject=level is DynamicRiskLevel.LOCKED,
            halt=False,
            reason_codes=reason_codes,
            observed_value=observation.value,
            threshold_value=threshold,
            metric_unit=self.config.metric_unit,
            metric_currency=None,
            snapshot_id=snapshot.snapshot_id,
            policy_version=self.policy_version,
            evaluated_at_ms=snapshot.generated_at_ms,
        )


def evaluate_dynamic_rules(
    policy: RiskPolicy,
    snapshot: RiskSnapshot,
) -> tuple[RuleResult, ...]:
    """Evaluate every enabled policy rule without mutating policy or snapshot."""
    results = (
        result
        for config in policy.rules
        for result in MetricRiskRule(
            config,
            policy.policy_version,
            policy.timezone,
        ).evaluate(snapshot)
    )
    return tuple(sorted(results, key=lambda result: result.result_id))


def evaluate_hard_rules(
    policy: RiskPolicy,
    snapshot: RiskSnapshot,
) -> tuple[RuleResult, ...]:
    """Evaluate mandatory snapshot and disaster rules for every strategy mode."""
    account = snapshot.account
    equity_valid = account.equity_amount > 0
    invalid_equity = _hard_result(
        policy=policy,
        snapshot=snapshot,
        rule_id="hard.invalid-equity",
        triggered=not equity_valid,
        reason=RiskReasonCode.DISASTER_INVALID_EQUITY,
        halt=not equity_valid,
        observed=account.equity_amount,
        threshold=Decimal(0),
        unit=MetricUnit.AMOUNT,
        currency=snapshot.risk_currency,
    )
    account_reconciled = _hard_result(
        policy=policy,
        snapshot=snapshot,
        rule_id="hard.account-reconciled",
        triggered=not account.is_reconciled,
        reason=RiskReasonCode.ACCOUNT_UNRECONCILED,
    )
    unavailable_data = snapshot.data_quality.status in {
        DataQualityStatus.STALE,
        DataQualityStatus.UNAVAILABLE,
    }
    data_quality = _hard_result(
        policy=policy,
        snapshot=snapshot,
        rule_id="hard.data-quality",
        triggered=unavailable_data,
        reason=RiskReasonCode.DATA_QUALITY_UNAVAILABLE,
    )

    ages = (
        snapshot.data_quality.market_data_age_ms,
        snapshot.data_quality.account_data_age_ms,
        snapshot.data_quality.order_data_age_ms,
    )
    if any(age is None for age in ages):
        snapshot_age = _hard_result(
            policy=policy,
            snapshot=snapshot,
            rule_id="hard.snapshot-age",
            triggered=True,
            reason=RiskReasonCode.INPUT_MISSING,
        )
    else:
        observed_age = Decimal(max(age for age in ages if age is not None))
        maximum_age = Decimal(policy.hard_limits.max_snapshot_age_ms)
        snapshot_age = _hard_result(
            policy=policy,
            snapshot=snapshot,
            rule_id="hard.snapshot-age",
            triggered=observed_age > maximum_age,
            reason=RiskReasonCode.SNAPSHOT_STALE,
            observed=observed_age,
            threshold=maximum_age,
            unit=MetricUnit.MILLISECONDS,
        )

    unknown_count = Decimal(
        sum(
            order.status is OrderLifecycleStatus.UNKNOWN
            or order.reconciliation_required
            for order in snapshot.orders
        )
    )
    unknown_orders = _hard_result(
        policy=policy,
        snapshot=snapshot,
        rule_id="hard.unknown-orders",
        triggered=unknown_count > 0,
        reason=RiskReasonCode.UNKNOWN_ORDER,
        observed=unknown_count,
        threshold=Decimal(0),
        unit=MetricUnit.COUNT,
    )

    margin_ratio = _safe_ratio(account.initial_margin_amount, account.equity_amount)
    if margin_ratio is None:
        margin_limit = _hard_result(
            policy=policy,
            snapshot=snapshot,
            rule_id="hard.margin-utilization",
            triggered=True,
            reason=RiskReasonCode.INPUT_INVALID,
        )
        disaster_margin = _hard_result(
            policy=policy,
            snapshot=snapshot,
            rule_id="hard.disaster-margin",
            triggered=True,
            reason=RiskReasonCode.DISASTER_INVALID_EQUITY,
            halt=True,
        )
    else:
        margin_limit = _hard_result(
            policy=policy,
            snapshot=snapshot,
            rule_id="hard.margin-utilization",
            triggered=margin_ratio >= policy.hard_limits.max_margin_utilization_ratio,
            reason=RiskReasonCode.MARGIN_LIMIT,
            observed=margin_ratio,
            threshold=policy.hard_limits.max_margin_utilization_ratio,
            unit=MetricUnit.RATIO,
        )
        disaster_margin = _hard_result(
            policy=policy,
            snapshot=snapshot,
            rule_id="hard.disaster-margin",
            triggered=margin_ratio >= policy.hard_limits.halt_margin_utilization_ratio,
            reason=RiskReasonCode.DISASTER_MARGIN,
            halt=margin_ratio >= policy.hard_limits.halt_margin_utilization_ratio,
            observed=margin_ratio,
            threshold=policy.hard_limits.halt_margin_utilization_ratio,
            unit=MetricUnit.RATIO,
        )

    drawdown_ratio = _drawdown_ratio(snapshot)
    if drawdown_ratio is None:
        disaster_drawdown = _hard_result(
            policy=policy,
            snapshot=snapshot,
            rule_id="hard.disaster-drawdown",
            triggered=True,
            reason=RiskReasonCode.INPUT_INVALID,
            halt=True,
        )
    else:
        disaster_drawdown = _hard_result(
            policy=policy,
            snapshot=snapshot,
            rule_id="hard.disaster-drawdown",
            triggered=drawdown_ratio >= policy.hard_limits.halt_drawdown_ratio,
            reason=RiskReasonCode.DISASTER_DRAWDOWN,
            halt=drawdown_ratio >= policy.hard_limits.halt_drawdown_ratio,
            observed=drawdown_ratio,
            threshold=policy.hard_limits.halt_drawdown_ratio,
            unit=MetricUnit.RATIO,
        )

    return tuple(
        sorted(
            (
                invalid_equity,
                account_reconciled,
                data_quality,
                snapshot_age,
                unknown_orders,
                margin_limit,
                disaster_drawdown,
                disaster_margin,
            ),
            key=lambda result: result.result_id,
        )
    )


def _observe(
    config: RiskRulePolicy,
    snapshot: RiskSnapshot,
    timezone: str,
) -> tuple[_Observation, ...]:
    scope_ids = _scope_ids(config.scope, snapshot)
    return tuple(
        _observe_one(config.metric, config.scope, scope_id, snapshot, timezone)
        for scope_id in scope_ids
    )


def _scope_ids(scope: RiskScope, snapshot: RiskSnapshot) -> tuple[str, ...]:
    if scope is RiskScope.ACCOUNT:
        return (snapshot.account.account_id,)
    if scope is RiskScope.STRATEGY:
        return tuple(sorted(profile.strategy_id for profile in snapshot.strategies))
    if scope is RiskScope.SYMBOL:
        return tuple(sorted(instrument.symbol for instrument in snapshot.instruments))
    return tuple(sorted(order.engine_order_id for order in snapshot.orders))


def _observe_one(
    metric: RiskMetric,
    scope: RiskScope,
    scope_id: str,
    snapshot: RiskSnapshot,
    timezone: str,
) -> _Observation:
    if metric is RiskMetric.DRAWDOWN_RATIO:
        value = _drawdown_ratio(snapshot)
        return _observation(scope_id, value)
    if metric is RiskMetric.DAILY_LOSS_RATIO:
        value = (
            _loss_ratio(
                snapshot.state.trading_day_start_equity_amount,
                snapshot.account.equity_amount,
            )
            if _same_local_day(
                snapshot.state.trading_day_start_ms,
                snapshot.event_time_ms,
                timezone,
            )
            else Decimal(0)
        )
        return _observation(scope_id, value)
    if metric is RiskMetric.CONSECUTIVE_LOSS_COUNT:
        return _Observation(scope_id, Decimal(snapshot.state.consecutive_loss_count))
    if metric is RiskMetric.MARGIN_UTILIZATION_RATIO:
        value = _safe_ratio(
            snapshot.account.initial_margin_amount,
            snapshot.account.equity_amount,
        )
        return _observation(scope_id, value)
    if metric is RiskMetric.UNPROTECTED_RISK_RATIO:
        budgets = _matching_budgets(scope, scope_id, snapshot)
        if not budgets:
            return _Observation(scope_id, None, RiskReasonCode.INPUT_MISSING)
        numerator = sum(
            (budget.unprotected_risk_amount for budget in budgets),
            start=Decimal(0),
        )
        value = _safe_ratio(numerator, snapshot.account.equity_amount)
        return _observation(scope_id, value)
    if metric is RiskMetric.MARKET_DATA_AGE_MS:
        return _age_observation(scope_id, snapshot.data_quality.market_data_age_ms)
    if metric is RiskMetric.ACCOUNT_DATA_AGE_MS:
        return _age_observation(scope_id, snapshot.data_quality.account_data_age_ms)
    if metric is RiskMetric.ORDER_DATA_AGE_MS:
        return _age_observation(scope_id, snapshot.data_quality.order_data_age_ms)
    if metric is RiskMetric.UNKNOWN_ORDER_COUNT:
        count = sum(
            order.status is OrderLifecycleStatus.UNKNOWN
            or order.reconciliation_required
            for order in snapshot.orders
            if _order_in_scope(order, scope, scope_id, snapshot)
        )
        return _Observation(scope_id, Decimal(count))
    return _Observation(scope_id, None, RiskReasonCode.INPUT_MISSING)


def _matching_budgets(
    scope: RiskScope,
    scope_id: str,
    snapshot: RiskSnapshot,
) -> tuple[RiskBudgetSnapshot, ...]:
    matches: list[RiskBudgetSnapshot] = []
    for budget in snapshot.budgets:
        if budget.scope is not scope:
            continue
        if scope is RiskScope.ACCOUNT and budget.account_id == scope_id:
            matches.append(budget)
        elif scope is RiskScope.STRATEGY and budget.strategy_id == scope_id:
            matches.append(budget)
        elif scope is RiskScope.SYMBOL and budget.symbol == scope_id:
            matches.append(budget)
        elif scope is RiskScope.ORDER and budget.order_id == scope_id:
            matches.append(budget)
    return tuple(matches)


def _order_in_scope(
    order: OrderRiskSnapshot,
    scope: RiskScope,
    scope_id: str,
    snapshot: RiskSnapshot,
) -> bool:
    if scope is RiskScope.ACCOUNT:
        return scope_id == snapshot.account.account_id
    if scope is RiskScope.STRATEGY:
        return order.strategy_id == scope_id
    if scope is RiskScope.SYMBOL:
        return order.symbol == scope_id
    return order.engine_order_id == scope_id


def _classify_threshold(
    config: RiskRulePolicy,
    observed: Decimal,
    *,
    previous_level: DynamicRiskLevel,
) -> tuple[DynamicRiskLevel, Decimal, bool]:
    thresholds = (
        (DynamicRiskLevel.CAUTION, config.caution_at),
        (DynamicRiskLevel.DELEVERAGE, config.deleverage_at),
        (DynamicRiskLevel.LOCKED, config.locked_at),
    )
    level = DynamicRiskLevel.NORMAL
    crossed_threshold: Decimal | None = None
    for candidate_level, threshold in thresholds:
        if threshold is not None and observed >= threshold:
            level = candidate_level
            crossed_threshold = threshold
    if (
        level is DynamicRiskLevel.NORMAL
        and previous_level is not DynamicRiskLevel.NORMAL
        and config.recover_below is not None
        and observed > config.recover_below
    ):
        return DynamicRiskLevel.CAUTION, config.recover_below, True
    if crossed_threshold is not None:
        return level, crossed_threshold, False
    next_threshold = next(
        (threshold for _, threshold in thresholds if threshold is not None),
        config.recover_below,
    )
    if next_threshold is None:
        raise ValueError("enabled risk rule has no threshold")
    return level, next_threshold, False


def _hard_result(
    *,
    policy: RiskPolicy,
    snapshot: RiskSnapshot,
    rule_id: str,
    triggered: bool,
    reason: RiskReasonCode,
    halt: bool = False,
    observed: Decimal | None = None,
    threshold: Decimal | None = None,
    unit: MetricUnit | None = None,
    currency: str | None = None,
) -> RuleResult:
    if (observed is None) is not (threshold is None):
        raise ValueError("hard rule observed and threshold values must be paired")
    return RuleResult(
        result_id=_result_id(snapshot, rule_id, snapshot.account.account_id),
        rule_id=rule_id,
        scope=RiskScope.ACCOUNT,
        scope_id=snapshot.account.account_id,
        hard_gate=True,
        triggered=triggered,
        required_dynamic_level=(
            DynamicRiskLevel.LOCKED if triggered else DynamicRiskLevel.NORMAL
        ),
        quantity_limit=None,
        reject=triggered,
        halt=halt,
        reason_codes=(reason.value,) if triggered else (),
        observed_value=observed,
        threshold_value=threshold,
        metric_unit=unit,
        metric_currency=currency,
        snapshot_id=snapshot.snapshot_id,
        policy_version=policy.policy_version,
        evaluated_at_ms=snapshot.generated_at_ms,
    )


def _result_id(snapshot: RiskSnapshot, rule_id: str, scope_id: str) -> str:
    return f"{snapshot.snapshot_id}:{rule_id}:{scope_id}"


def _drawdown_ratio(snapshot: RiskSnapshot) -> Decimal | None:
    high = max(
        snapshot.state.equity_high_watermark_amount,
        snapshot.account.equity_amount,
    )
    return _loss_ratio(high, snapshot.account.equity_amount)


def _loss_ratio(start: Decimal, current: Decimal) -> Decimal | None:
    if start <= 0 or current <= 0:
        return None
    loss = max(start - current, Decimal(0))
    return _safe_ratio(loss, start)


def _safe_ratio(numerator: Decimal, denominator: Decimal) -> Decimal | None:
    if numerator < 0 or denominator <= 0:
        return None
    try:
        return _DECIMAL_CONTEXT.divide(numerator, denominator)
    except (InvalidOperation, ZeroDivisionError):
        return None


def _observation(scope_id: str, value: Decimal | None) -> _Observation:
    if value is None:
        return _Observation(scope_id, None, RiskReasonCode.INPUT_INVALID)
    return _Observation(scope_id, value)


def _age_observation(scope_id: str, value: int | None) -> _Observation:
    if value is None:
        return _Observation(scope_id, None, RiskReasonCode.INPUT_MISSING)
    return _Observation(scope_id, Decimal(value))


def _same_local_day(start_ms: int, event_ms: int, timezone: str) -> bool:
    tz = ZoneInfo(timezone)
    start = datetime.fromtimestamp(start_ms / 1000, tz=tz)
    event = datetime.fromtimestamp(event_ms / 1000, tz=tz)
    return start.date() == event.date()


__all__ = [
    "MetricRiskRule",
    "RiskRule",
    "evaluate_dynamic_rules",
    "evaluate_hard_rules",
]
