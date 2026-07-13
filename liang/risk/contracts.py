"""Version-one domain contracts for Liang's target risk system.

The standard runtime does not consume these types yet.  They freeze the public
risk language for the pure kernel and the later coordinated runtime cutover.
All monetary values are quote-currency amounts, ratios are decimal fractions,
quantities are base-asset units, and timestamps are UTC epoch milliseconds.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Context, Decimal, ROUND_HALF_EVEN
from enum import Enum


_DECIMAL_CONTEXT = Context(prec=34, rounding=ROUND_HALF_EVEN)


class RiskMode(str, Enum):
    DYNAMIC = "dynamic"
    GUARDRAIL_ONLY = "guardrail_only"


class ClipPolicy(str, Enum):
    AUTO = "auto"
    ALL_OR_NONE = "all_or_none"


class GateDecision(str, Enum):
    PASS = "PASS"
    CLIP = "CLIP"
    REJECT = "REJECT"


class DynamicRiskLevel(str, Enum):
    NORMAL = "NORMAL"
    CAUTION = "CAUTION"
    DELEVERAGE = "DELEVERAGE"
    LOCKED = "LOCKED"


class DisasterState(str, Enum):
    CLEAR = "CLEAR"
    HALTED = "HALTED"


class ExposurePath(str, Enum):
    REDUCING = "REDUCING"
    PROTECTED = "PROTECTED"
    UNPROTECTED = "UNPROTECTED"


class RiskMeasure(str, Enum):
    NONE = "NONE"
    MAXIMUM_LOSS = "MAXIMUM_LOSS"
    NOMINAL_EXPOSURE = "NOMINAL_EXPOSURE"


class ExecutionBackend(str, Enum):
    BAR = "BAR"
    L1 = "L1"
    DEMO = "DEMO"
    LIVE = "LIVE"


class PriceSource(str, Enum):
    LAST = "LAST"
    MARK = "MARK"
    INDEX = "INDEX"
    MODEL = "MODEL"


class DataQualityStatus(str, Enum):
    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"
    STALE = "STALE"
    UNAVAILABLE = "UNAVAILABLE"


class RiskScope(str, Enum):
    ACCOUNT = "ACCOUNT"
    STRATEGY = "STRATEGY"
    SYMBOL = "SYMBOL"
    ORDER = "ORDER"


class MetricUnit(str, Enum):
    RATIO = "RATIO"
    AMOUNT = "AMOUNT"
    QUANTITY = "QUANTITY"
    COUNT = "COUNT"
    MILLISECONDS = "MILLISECONDS"


class RiskMetric(str, Enum):
    DRAWDOWN_RATIO = "DRAWDOWN_RATIO"
    DAILY_LOSS_RATIO = "DAILY_LOSS_RATIO"
    CONSECUTIVE_LOSS_COUNT = "CONSECUTIVE_LOSS_COUNT"
    MARGIN_UTILIZATION_RATIO = "MARGIN_UTILIZATION_RATIO"
    UNPROTECTED_RISK_RATIO = "UNPROTECTED_RISK_RATIO"
    MARKET_DATA_AGE_MS = "MARKET_DATA_AGE_MS"
    ACCOUNT_DATA_AGE_MS = "ACCOUNT_DATA_AGE_MS"
    ORDER_DATA_AGE_MS = "ORDER_DATA_AGE_MS"
    UNKNOWN_ORDER_COUNT = "UNKNOWN_ORDER_COUNT"


class OrderSide(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class PositionSide(str, Enum):
    LONG = "LONG"
    SHORT = "SHORT"
    BOTH = "BOTH"


class OrderLifecycleStatus(str, Enum):
    DRAFT = "DRAFT"
    SUBMITTING = "SUBMITTING"
    ACCEPTED = "ACCEPTED"
    WORKING = "WORKING"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELED = "CANCELED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    UNKNOWN = "UNKNOWN"


class ProtectionExecutionType(str, Enum):
    STOP_MARKET = "STOP_MARKET"
    STOP_LIMIT = "STOP_LIMIT"


class ProtectionOwner(str, Enum):
    RUNTIME = "RUNTIME"
    VENUE = "VENUE"


class ProtectionStatus(str, Enum):
    PROPOSED = "PROPOSED"
    SUBMITTING = "SUBMITTING"
    ACTIVE = "ACTIVE"
    REPLACING = "REPLACING"
    TRIGGERED = "TRIGGERED"
    CANCELED = "CANCELED"
    FAILED = "FAILED"
    EXPIRED = "EXPIRED"
    UNKNOWN = "UNKNOWN"


class ProtectionFailureAction(str, Enum):
    MARK_UNPROTECTED = "MARK_UNPROTECTED"
    LOCK_NEW_RISK = "LOCK_NEW_RISK"
    HALT = "HALT"


class ReservationStatus(str, Enum):
    PENDING = "PENDING"
    HELD = "HELD"
    PARTIALLY_CONVERTED = "PARTIALLY_CONVERTED"
    CONVERTED = "CONVERTED"
    RELEASED = "RELEASED"
    UNKNOWN = "UNKNOWN"


class ProtectionSupportLevel(str, Enum):
    MODELED = "MODELED"
    NATIVE = "NATIVE"
    UNSUPPORTED = "UNSUPPORTED"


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

_ACCOUNT_ONLY_METRICS = {
    RiskMetric.DRAWDOWN_RATIO,
    RiskMetric.DAILY_LOSS_RATIO,
    RiskMetric.CONSECUTIVE_LOSS_COUNT,
    RiskMetric.MARGIN_UTILIZATION_RATIO,
    RiskMetric.MARKET_DATA_AGE_MS,
    RiskMetric.ACCOUNT_DATA_AGE_MS,
    RiskMetric.ORDER_DATA_AGE_MS,
}


def _require_identifier(value: str, label: str) -> None:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError(f"{label} must be a non-empty trimmed string")


def _require_symbol(value: str) -> None:
    _require_identifier(value, "symbol")
    if value != value.upper():
        raise ValueError("symbol must use canonical uppercase spelling")


def _require_currency(value: str) -> None:
    _require_identifier(value, "risk_currency")
    if value != value.upper():
        raise ValueError("risk_currency must use canonical uppercase spelling")


def _require_enum(value: object, expected: type[Enum], label: str) -> None:
    if not isinstance(value, expected):
        raise ValueError(f"{label} must be {expected.__name__}")


def _require_decimal(value: Decimal, label: str) -> None:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ValueError(f"{label} must be a finite Decimal")


def _require_nonnegative(value: Decimal, label: str) -> None:
    _require_decimal(value, label)
    if value < 0:
        raise ValueError(f"{label} must be non-negative")


def _require_positive(value: Decimal, label: str) -> None:
    _require_decimal(value, label)
    if value <= 0:
        raise ValueError(f"{label} must be positive")


def _require_ratio(value: Decimal, label: str, *, allow_zero: bool = True) -> None:
    _require_decimal(value, label)
    lower_ok = value >= 0 if allow_zero else value > 0
    if not lower_ok or value > 1:
        qualifier = "[0, 1]" if allow_zero else "(0, 1]"
        raise ValueError(f"{label} must be within {qualifier}")


def _require_timestamp(value: int, label: str) -> None:
    if type(value) is not int or value < 0:
        raise ValueError(f"{label} must be a non-negative UTC epoch millisecond")


def _require_optional_timestamp(value: int | None, label: str) -> None:
    if value is not None:
        _require_timestamp(value, label)


def _require_count(value: int, label: str, *, positive: bool = False) -> None:
    minimum = 1 if positive else 0
    if type(value) is not int or value < minimum:
        qualifier = "positive" if positive else "non-negative"
        raise ValueError(f"{label} must be a {qualifier} integer")


def _require_bool(value: bool, label: str) -> None:
    if type(value) is not bool:
        raise ValueError(f"{label} must be bool")


def _require_tuple(value: tuple[object, ...], label: str) -> None:
    if not isinstance(value, tuple):
        raise ValueError(f"{label} must be a tuple to remain immutable")


def _require_strings(value: tuple[str, ...], label: str) -> None:
    _require_tuple(value, label)
    for item in value:
        _require_identifier(item, f"{label} item")
    if len(set(value)) != len(value):
        raise ValueError(f"{label} must not contain duplicates")


@dataclass(frozen=True, slots=True, kw_only=True)
class HardRiskLimits:
    max_leverage_multiple: Decimal
    max_order_notional_amount: Decimal
    max_symbol_gross_notional_amount: Decimal
    max_account_gross_notional_amount: Decimal
    max_margin_utilization_ratio: Decimal
    max_open_orders: int
    max_snapshot_age_ms: int
    halt_drawdown_ratio: Decimal
    halt_margin_utilization_ratio: Decimal

    def __post_init__(self) -> None:
        _require_positive(self.max_leverage_multiple, "max_leverage_multiple")
        _require_positive(
            self.max_order_notional_amount,
            "max_order_notional_amount",
        )
        _require_positive(
            self.max_symbol_gross_notional_amount,
            "max_symbol_gross_notional_amount",
        )
        _require_positive(
            self.max_account_gross_notional_amount,
            "max_account_gross_notional_amount",
        )
        _require_ratio(
            self.max_margin_utilization_ratio,
            "max_margin_utilization_ratio",
            allow_zero=False,
        )
        _require_count(self.max_open_orders, "max_open_orders", positive=True)
        _require_count(self.max_snapshot_age_ms, "max_snapshot_age_ms", positive=True)
        _require_ratio(self.halt_drawdown_ratio, "halt_drawdown_ratio", allow_zero=False)
        _require_ratio(
            self.halt_margin_utilization_ratio,
            "halt_margin_utilization_ratio",
            allow_zero=False,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskBudgetPolicy:
    account_risk_budget_amount: Decimal
    default_strategy_risk_budget_amount: Decimal
    default_symbol_risk_budget_amount: Decimal
    unprotected_budget_multiplier: Decimal

    def __post_init__(self) -> None:
        _require_positive(self.account_risk_budget_amount, "account_risk_budget_amount")
        _require_positive(
            self.default_strategy_risk_budget_amount,
            "default_strategy_risk_budget_amount",
        )
        _require_positive(
            self.default_symbol_risk_budget_amount,
            "default_symbol_risk_budget_amount",
        )
        if self.default_strategy_risk_budget_amount > self.account_risk_budget_amount:
            raise ValueError("default strategy budget cannot exceed account budget")
        if self.default_symbol_risk_budget_amount > self.default_strategy_risk_budget_amount:
            raise ValueError("default symbol budget cannot exceed default strategy budget")
        _require_ratio(
            self.unprotected_budget_multiplier,
            "unprotected_budget_multiplier",
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskCostPolicy:
    round_trip_fee_ratio: Decimal
    round_trip_slippage_ratio: Decimal
    gap_latency_buffer_ratio: Decimal

    def __post_init__(self) -> None:
        _require_nonnegative(self.round_trip_fee_ratio, "round_trip_fee_ratio")
        _require_nonnegative(
            self.round_trip_slippage_ratio,
            "round_trip_slippage_ratio",
        )
        _require_nonnegative(
            self.gap_latency_buffer_ratio,
            "gap_latency_buffer_ratio",
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class DynamicStateMultipliers:
    normal: Decimal
    caution: Decimal
    deleverage: Decimal
    locked: Decimal

    def __post_init__(self) -> None:
        for label, value in (
            ("normal", self.normal),
            ("caution", self.caution),
            ("deleverage", self.deleverage),
            ("locked", self.locked),
        ):
            _require_ratio(value, label)
        if self.normal != 1:
            raise ValueError("normal multiplier must equal 1")
        if self.locked != 0:
            raise ValueError("locked multiplier must equal 0")
        if not self.normal >= self.caution >= self.deleverage >= self.locked:
            raise ValueError("state multipliers must decrease with severity")


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskRulePolicy:
    rule_id: str
    metric: RiskMetric
    metric_unit: MetricUnit
    scope: RiskScope
    enabled: bool
    caution_at: Decimal | None
    deleverage_at: Decimal | None
    locked_at: Decimal | None
    recover_below: Decimal | None
    minimum_hold_ms: int
    manual_recovery_required: bool

    def __post_init__(self) -> None:
        _require_identifier(self.rule_id, "rule_id")
        _require_enum(self.metric, RiskMetric, "metric")
        _require_enum(self.metric_unit, MetricUnit, "metric_unit")
        _require_enum(self.scope, RiskScope, "scope")
        _require_bool(self.enabled, "enabled")
        if self.metric_unit is not _METRIC_UNITS[self.metric]:
            raise ValueError(f"{self.metric.value} requires unit {_METRIC_UNITS[self.metric].value}")
        if self.metric in _ACCOUNT_ONLY_METRICS and self.scope is not RiskScope.ACCOUNT:
            raise ValueError(f"{self.metric.value} only supports ACCOUNT scope in v1")
        thresholds = (
            ("caution_at", self.caution_at),
            ("deleverage_at", self.deleverage_at),
            ("locked_at", self.locked_at),
        )
        present: list[Decimal] = []
        for label, value in thresholds:
            if value is not None:
                _require_nonnegative(value, label)
                present.append(value)
        if self.enabled and not present:
            raise ValueError("enabled rule must define at least one state threshold")
        if any(left > right for left, right in zip(present, present[1:])):
            raise ValueError("rule thresholds must increase with severity")
        if self.recover_below is not None:
            _require_nonnegative(self.recover_below, "recover_below")
            if present and self.recover_below > present[0]:
                raise ValueError("recover_below cannot exceed the first trigger threshold")
        _require_count(self.minimum_hold_ms, "minimum_hold_ms")
        _require_bool(self.manual_recovery_required, "manual_recovery_required")


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskPolicy:
    policy_id: str
    policy_version: str
    model_version: str
    created_at_ms: int
    risk_currency: str
    timezone: str
    default_risk_mode: RiskMode
    default_clip_policy: ClipPolicy
    hard_limits: HardRiskLimits
    budgets: RiskBudgetPolicy
    costs: RiskCostPolicy
    state_multipliers: DynamicStateMultipliers
    rules: tuple[RiskRulePolicy, ...]

    def __post_init__(self) -> None:
        _require_identifier(self.policy_id, "policy_id")
        _require_identifier(self.policy_version, "policy_version")
        _require_identifier(self.model_version, "model_version")
        _require_timestamp(self.created_at_ms, "created_at_ms")
        _require_currency(self.risk_currency)
        _require_identifier(self.timezone, "timezone")
        _require_enum(self.default_risk_mode, RiskMode, "default_risk_mode")
        _require_enum(self.default_clip_policy, ClipPolicy, "default_clip_policy")
        if not isinstance(self.hard_limits, HardRiskLimits):
            raise ValueError("hard_limits must be HardRiskLimits")
        if not isinstance(self.budgets, RiskBudgetPolicy):
            raise ValueError("budgets must be RiskBudgetPolicy")
        if not isinstance(self.costs, RiskCostPolicy):
            raise ValueError("costs must be RiskCostPolicy")
        if not isinstance(self.state_multipliers, DynamicStateMultipliers):
            raise ValueError("state_multipliers must be DynamicStateMultipliers")
        _require_tuple(self.rules, "rules")
        if any(not isinstance(rule, RiskRulePolicy) for rule in self.rules):
            raise ValueError("rules must contain RiskRulePolicy values")
        rule_ids = tuple(rule.rule_id for rule in self.rules)
        if len(set(rule_ids)) != len(rule_ids):
            raise ValueError("rule_id values must be unique within a policy")


@dataclass(frozen=True, slots=True, kw_only=True)
class StrategyRiskProfile:
    strategy_id: str
    policy_id: str
    policy_version: str
    risk_mode: RiskMode
    clip_policy: ClipPolicy
    dynamic_risk_budget_amount: Decimal | None

    def __post_init__(self) -> None:
        _require_identifier(self.strategy_id, "strategy_id")
        _require_identifier(self.policy_id, "policy_id")
        _require_identifier(self.policy_version, "policy_version")
        _require_enum(self.risk_mode, RiskMode, "risk_mode")
        _require_enum(self.clip_policy, ClipPolicy, "clip_policy")
        if self.risk_mode is RiskMode.DYNAMIC:
            if self.dynamic_risk_budget_amount is None:
                raise ValueError("dynamic strategy requires a resolved risk budget")
            _require_positive(
                self.dynamic_risk_budget_amount,
                "dynamic_risk_budget_amount",
            )
        elif self.dynamic_risk_budget_amount is not None:
            raise ValueError("guardrail_only strategy cannot carry a dynamic risk budget")


@dataclass(frozen=True, slots=True, kw_only=True)
class AccountRiskSnapshot:
    account_id: str
    account_version: str
    equity_amount: Decimal
    wallet_balance_amount: Decimal
    available_balance_amount: Decimal
    initial_margin_amount: Decimal
    maintenance_margin_amount: Decimal
    gross_notional_amount: Decimal
    updated_at_ms: int
    is_reconciled: bool

    def __post_init__(self) -> None:
        _require_identifier(self.account_id, "account_id")
        _require_identifier(self.account_version, "account_version")
        _require_decimal(self.equity_amount, "equity_amount")
        _require_decimal(self.wallet_balance_amount, "wallet_balance_amount")
        _require_decimal(self.available_balance_amount, "available_balance_amount")
        _require_nonnegative(self.initial_margin_amount, "initial_margin_amount")
        _require_nonnegative(self.maintenance_margin_amount, "maintenance_margin_amount")
        _require_nonnegative(self.gross_notional_amount, "gross_notional_amount")
        _require_timestamp(self.updated_at_ms, "updated_at_ms")
        _require_bool(self.is_reconciled, "is_reconciled")


@dataclass(frozen=True, slots=True, kw_only=True)
class InstrumentRiskSnapshot:
    symbol: str
    mark_price: Decimal | None
    price_source: PriceSource | None
    long_quantity: Decimal
    short_quantity: Decimal
    unprotected_quantity: Decimal
    gross_notional_amount: Decimal
    market_version: str
    data_quality: DataQualityStatus
    updated_at_ms: int

    def __post_init__(self) -> None:
        _require_symbol(self.symbol)
        if (self.mark_price is None) is not (self.price_source is None):
            raise ValueError("mark_price and price_source must be present together")
        if self.mark_price is not None:
            _require_positive(self.mark_price, "mark_price")
            _require_enum(self.price_source, PriceSource, "price_source")
        _require_nonnegative(self.long_quantity, "long_quantity")
        _require_nonnegative(self.short_quantity, "short_quantity")
        _require_nonnegative(self.unprotected_quantity, "unprotected_quantity")
        if self.unprotected_quantity > self.long_quantity + self.short_quantity:
            raise ValueError("unprotected quantity cannot exceed gross position quantity")
        _require_nonnegative(self.gross_notional_amount, "gross_notional_amount")
        _require_identifier(self.market_version, "market_version")
        _require_enum(self.data_quality, DataQualityStatus, "data_quality")
        _require_timestamp(self.updated_at_ms, "updated_at_ms")


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskBudgetSnapshot:
    scope: RiskScope
    account_id: str
    strategy_id: str | None
    symbol: str | None
    order_id: str | None
    position_risk_amount: Decimal
    reserved_risk_amount: Decimal
    unprotected_risk_amount: Decimal
    gross_notional_amount: Decimal
    dynamic_risk_limit_amount: Decimal | None
    hard_notional_limit_amount: Decimal | None
    data_version: str
    updated_at_ms: int

    def __post_init__(self) -> None:
        _require_enum(self.scope, RiskScope, "scope")
        _require_identifier(self.account_id, "account_id")
        for label, value in (
            ("strategy_id", self.strategy_id),
            ("symbol", self.symbol),
            ("order_id", self.order_id),
        ):
            if value is not None:
                if label == "symbol":
                    _require_symbol(value)
                else:
                    _require_identifier(value, label)
        if self.scope is RiskScope.ACCOUNT and any(
            value is not None for value in (self.strategy_id, self.symbol, self.order_id)
        ):
            raise ValueError("account scope cannot include strategy, symbol, or order")
        if self.scope is RiskScope.STRATEGY and (
            self.strategy_id is None or self.symbol is not None or self.order_id is not None
        ):
            raise ValueError("strategy scope requires only strategy_id")
        if self.scope is RiskScope.SYMBOL and (
            self.symbol is None or self.order_id is not None
        ):
            raise ValueError("symbol scope requires symbol and cannot include order_id")
        if self.scope is RiskScope.ORDER and any(
            value is None for value in (self.strategy_id, self.symbol, self.order_id)
        ):
            raise ValueError("order scope requires strategy_id, symbol, and order_id")
        for label, value in (
            ("position_risk_amount", self.position_risk_amount),
            ("reserved_risk_amount", self.reserved_risk_amount),
            ("unprotected_risk_amount", self.unprotected_risk_amount),
            ("gross_notional_amount", self.gross_notional_amount),
        ):
            _require_nonnegative(value, label)
        if self.dynamic_risk_limit_amount is not None:
            _require_positive(self.dynamic_risk_limit_amount, "dynamic_risk_limit_amount")
        if self.hard_notional_limit_amount is not None:
            _require_positive(self.hard_notional_limit_amount, "hard_notional_limit_amount")
        _require_identifier(self.data_version, "data_version")
        _require_timestamp(self.updated_at_ms, "updated_at_ms")

    @property
    def used_risk_amount(self) -> Decimal:
        return _DECIMAL_CONTEXT.add(
            self.position_risk_amount,
            self.reserved_risk_amount,
        )

    @property
    def remaining_risk_amount(self) -> Decimal | None:
        if self.dynamic_risk_limit_amount is None:
            return None
        return max(
            _DECIMAL_CONTEXT.subtract(
                self.dynamic_risk_limit_amount,
                self.used_risk_amount,
            ),
            Decimal(0),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class OrderRiskSnapshot:
    engine_order_id: str
    client_order_id: str
    venue_order_id: str | None
    strategy_id: str
    symbol: str
    side: OrderSide
    status: OrderLifecycleStatus
    exposure_path: ExposurePath
    requested_quantity: Decimal
    approved_quantity: Decimal
    filled_quantity: Decimal
    remaining_quantity: Decimal
    released_quantity: Decimal
    protection_plan_id: str | None
    reservation_id: str | None
    reconciliation_required: bool
    order_version: str
    updated_at_ms: int

    def __post_init__(self) -> None:
        _require_identifier(self.engine_order_id, "engine_order_id")
        _require_identifier(self.client_order_id, "client_order_id")
        if self.venue_order_id is not None:
            _require_identifier(self.venue_order_id, "venue_order_id")
        _require_identifier(self.strategy_id, "strategy_id")
        _require_symbol(self.symbol)
        _require_enum(self.side, OrderSide, "side")
        _require_enum(self.status, OrderLifecycleStatus, "status")
        _require_enum(self.exposure_path, ExposurePath, "exposure_path")
        _require_positive(self.requested_quantity, "requested_quantity")
        for label, value in (
            ("approved_quantity", self.approved_quantity),
            ("filled_quantity", self.filled_quantity),
            ("remaining_quantity", self.remaining_quantity),
            ("released_quantity", self.released_quantity),
        ):
            _require_nonnegative(value, label)
        if self.approved_quantity > self.requested_quantity:
            raise ValueError("approved quantity cannot exceed requested quantity")
        if self.filled_quantity + self.remaining_quantity + self.released_quantity != self.approved_quantity:
            raise ValueError("filled, remaining, and released quantities must conserve approval")
        if self.protection_plan_id is not None:
            _require_identifier(self.protection_plan_id, "protection_plan_id")
        if self.exposure_path is ExposurePath.PROTECTED and self.protection_plan_id is None:
            raise ValueError("protected order requires protection_plan_id")
        if self.reservation_id is not None:
            _require_identifier(self.reservation_id, "reservation_id")
        _require_bool(self.reconciliation_required, "reconciliation_required")
        if self.status is OrderLifecycleStatus.UNKNOWN and not self.reconciliation_required:
            raise ValueError("UNKNOWN order must require reconciliation")
        if self.status in {
            OrderLifecycleStatus.FILLED,
            OrderLifecycleStatus.CANCELED,
            OrderLifecycleStatus.REJECTED,
            OrderLifecycleStatus.EXPIRED,
        } and self.remaining_quantity != 0:
            raise ValueError("terminal order cannot retain remaining quantity")
        _require_identifier(self.order_version, "order_version")
        _require_timestamp(self.updated_at_ms, "updated_at_ms")


@dataclass(frozen=True, slots=True, kw_only=True)
class DataQualitySnapshot:
    status: DataQualityStatus
    market_data_age_ms: int | None
    account_data_age_ms: int | None
    order_data_age_ms: int | None
    reason_codes: tuple[str, ...]
    source_version: str
    as_of_ms: int

    def __post_init__(self) -> None:
        _require_enum(self.status, DataQualityStatus, "status")
        for label, value in (
            ("market_data_age_ms", self.market_data_age_ms),
            ("account_data_age_ms", self.account_data_age_ms),
            ("order_data_age_ms", self.order_data_age_ms),
        ):
            if value is not None:
                _require_count(value, label)
        _require_strings(self.reason_codes, "reason_codes")
        if self.status is not DataQualityStatus.HEALTHY and not self.reason_codes:
            raise ValueError("non-healthy data quality requires a reason code")
        _require_identifier(self.source_version, "source_version")
        _require_timestamp(self.as_of_ms, "as_of_ms")


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskState:
    state_id: str
    state_version: int
    risk_currency: str
    dynamic_level: DynamicRiskLevel
    dynamic_multiplier: Decimal
    disaster_state: DisasterState
    reason_codes: tuple[str, ...]
    entered_at_ms: int
    last_transition_at_ms: int
    evaluated_at_ms: int
    minimum_hold_until_ms: int | None
    recovery_conditions: tuple[str, ...]
    manual_recovery_required: bool
    equity_high_watermark_amount: Decimal
    trading_day_start_ms: int
    trading_day_start_equity_amount: Decimal
    consecutive_loss_count: int

    def __post_init__(self) -> None:
        _require_identifier(self.state_id, "state_id")
        _require_count(self.state_version, "state_version", positive=True)
        _require_currency(self.risk_currency)
        _require_enum(self.dynamic_level, DynamicRiskLevel, "dynamic_level")
        _require_ratio(self.dynamic_multiplier, "dynamic_multiplier")
        if self.dynamic_level is DynamicRiskLevel.NORMAL and self.dynamic_multiplier != 1:
            raise ValueError("NORMAL state multiplier must equal 1")
        if self.dynamic_level is DynamicRiskLevel.LOCKED and self.dynamic_multiplier != 0:
            raise ValueError("LOCKED state multiplier must equal 0")
        _require_enum(self.disaster_state, DisasterState, "disaster_state")
        _require_strings(self.reason_codes, "reason_codes")
        if (
            self.dynamic_level is not DynamicRiskLevel.NORMAL
            or self.disaster_state is DisasterState.HALTED
        ) and not self.reason_codes:
            raise ValueError("restricted or halted state requires a reason code")
        _require_timestamp(self.entered_at_ms, "entered_at_ms")
        _require_timestamp(self.last_transition_at_ms, "last_transition_at_ms")
        _require_timestamp(self.evaluated_at_ms, "evaluated_at_ms")
        if not self.entered_at_ms <= self.last_transition_at_ms <= self.evaluated_at_ms:
            raise ValueError("state timestamps must be monotonic")
        _require_optional_timestamp(self.minimum_hold_until_ms, "minimum_hold_until_ms")
        if self.minimum_hold_until_ms is not None and self.minimum_hold_until_ms < self.entered_at_ms:
            raise ValueError("minimum hold cannot end before state entry")
        _require_strings(self.recovery_conditions, "recovery_conditions")
        _require_bool(self.manual_recovery_required, "manual_recovery_required")
        _require_nonnegative(
            self.equity_high_watermark_amount,
            "equity_high_watermark_amount",
        )
        _require_timestamp(self.trading_day_start_ms, "trading_day_start_ms")
        if self.trading_day_start_ms > self.evaluated_at_ms:
            raise ValueError("trading day cannot start after evaluation")
        _require_decimal(
            self.trading_day_start_equity_amount,
            "trading_day_start_equity_amount",
        )
        _require_count(self.consecutive_loss_count, "consecutive_loss_count")


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskSnapshot:
    snapshot_id: str
    run_id: str
    backend: ExecutionBackend
    risk_currency: str
    model_version: str
    account: AccountRiskSnapshot
    strategies: tuple[StrategyRiskProfile, ...]
    instruments: tuple[InstrumentRiskSnapshot, ...]
    budgets: tuple[RiskBudgetSnapshot, ...]
    orders: tuple[OrderRiskSnapshot, ...]
    data_quality: DataQualitySnapshot
    state: RiskState
    order_book_version: str
    reconciliation_id: str | None
    recovery_epoch: int
    event_time_ms: int
    generated_at_ms: int

    def __post_init__(self) -> None:
        _require_identifier(self.snapshot_id, "snapshot_id")
        _require_identifier(self.run_id, "run_id")
        _require_enum(self.backend, ExecutionBackend, "backend")
        _require_currency(self.risk_currency)
        _require_identifier(self.model_version, "model_version")
        if not isinstance(self.account, AccountRiskSnapshot):
            raise ValueError("account must be AccountRiskSnapshot")
        typed_collections = (
            ("strategies", self.strategies, StrategyRiskProfile),
            ("instruments", self.instruments, InstrumentRiskSnapshot),
            ("budgets", self.budgets, RiskBudgetSnapshot),
            ("orders", self.orders, OrderRiskSnapshot),
        )
        for label, values, expected in typed_collections:
            _require_tuple(values, label)
            if any(not isinstance(value, expected) for value in values):
                raise ValueError(f"{label} contains an invalid value")
        if not isinstance(self.data_quality, DataQualitySnapshot):
            raise ValueError("data_quality must be DataQualitySnapshot")
        if not isinstance(self.state, RiskState):
            raise ValueError("state must be RiskState")
        if self.state.risk_currency != self.risk_currency:
            raise ValueError("state and snapshot risk currencies must match")
        strategy_ids = tuple(item.strategy_id for item in self.strategies)
        symbols = tuple(item.symbol for item in self.instruments)
        order_ids = tuple(item.engine_order_id for item in self.orders)
        for label, values in (
            ("strategy_id", strategy_ids),
            ("symbol", symbols),
            ("engine_order_id", order_ids),
        ):
            if len(set(values)) != len(values):
                raise ValueError(f"{label} values must be unique within a snapshot")
        known_strategies = set(strategy_ids)
        known_symbols = set(symbols)
        if any(order.strategy_id not in known_strategies for order in self.orders):
            raise ValueError("order references an unknown strategy")
        if any(order.symbol not in known_symbols for order in self.orders):
            raise ValueError("order references an unknown symbol")
        for budget in self.budgets:
            if budget.account_id != self.account.account_id:
                raise ValueError("budget account does not match snapshot account")
            if budget.strategy_id is not None and budget.strategy_id not in known_strategies:
                raise ValueError("budget references an unknown strategy")
            if budget.symbol is not None and budget.symbol not in known_symbols:
                raise ValueError("budget references an unknown symbol")
        _require_identifier(self.order_book_version, "order_book_version")
        if self.reconciliation_id is not None:
            _require_identifier(self.reconciliation_id, "reconciliation_id")
        _require_count(self.recovery_epoch, "recovery_epoch")
        _require_timestamp(self.event_time_ms, "event_time_ms")
        _require_timestamp(self.generated_at_ms, "generated_at_ms")
        if self.generated_at_ms < self.event_time_ms:
            raise ValueError("snapshot cannot be generated before its event time")


@dataclass(frozen=True, slots=True, kw_only=True)
class ProtectionPlan:
    plan_id: str
    strategy_id: str
    symbol: str
    backend: ExecutionBackend
    position_side: PositionSide
    execution_type: ProtectionExecutionType
    owner: ProtectionOwner
    trigger_price: Decimal
    limit_price: Decimal | None
    price_source: PriceSource
    covered_quantity: Decimal
    status: ProtectionStatus
    reduce_only: bool
    executable: bool
    quantity_bound: bool
    auditable: bool
    capability_version: str
    execution_ref: str | None
    audit_ref: str | None
    replaces_plan_id: str | None
    replacement_sequence: int
    failure_action: ProtectionFailureAction
    created_at_ms: int
    updated_at_ms: int
    confirmed_at_ms: int | None

    def __post_init__(self) -> None:
        _require_identifier(self.plan_id, "plan_id")
        _require_identifier(self.strategy_id, "strategy_id")
        _require_symbol(self.symbol)
        _require_enum(self.backend, ExecutionBackend, "backend")
        _require_enum(self.position_side, PositionSide, "position_side")
        if self.position_side is PositionSide.BOTH:
            raise ValueError("protection plan must bind one directional position side")
        _require_enum(self.execution_type, ProtectionExecutionType, "execution_type")
        _require_enum(self.owner, ProtectionOwner, "owner")
        _require_positive(self.trigger_price, "trigger_price")
        if self.execution_type is ProtectionExecutionType.STOP_LIMIT:
            if self.limit_price is None:
                raise ValueError("STOP_LIMIT protection requires limit_price")
            _require_positive(self.limit_price, "limit_price")
        elif self.limit_price is not None:
            raise ValueError("limit_price is capability-gated to STOP_LIMIT")
        _require_enum(self.price_source, PriceSource, "price_source")
        _require_positive(self.covered_quantity, "covered_quantity")
        _require_enum(self.status, ProtectionStatus, "status")
        for label, value in (
            ("reduce_only", self.reduce_only),
            ("executable", self.executable),
            ("quantity_bound", self.quantity_bound),
            ("auditable", self.auditable),
        ):
            _require_bool(value, label)
        _require_identifier(self.capability_version, "capability_version")
        for label, value in (
            ("execution_ref", self.execution_ref),
            ("audit_ref", self.audit_ref),
            ("replaces_plan_id", self.replaces_plan_id),
        ):
            if value is not None:
                _require_identifier(value, label)
        if self.replaces_plan_id == self.plan_id:
            raise ValueError("a protection plan cannot replace itself")
        _require_count(self.replacement_sequence, "replacement_sequence")
        if self.replaces_plan_id is None and self.replacement_sequence != 0:
            raise ValueError("initial protection plan must use replacement_sequence=0")
        if self.replaces_plan_id is not None and self.replacement_sequence == 0:
            raise ValueError("replacement protection plan requires a positive sequence")
        _require_enum(self.failure_action, ProtectionFailureAction, "failure_action")
        _require_timestamp(self.created_at_ms, "created_at_ms")
        _require_timestamp(self.updated_at_ms, "updated_at_ms")
        _require_optional_timestamp(self.confirmed_at_ms, "confirmed_at_ms")
        if self.updated_at_ms < self.created_at_ms:
            raise ValueError("protection update cannot predate creation")
        if self.confirmed_at_ms is not None and not (
            self.created_at_ms <= self.confirmed_at_ms <= self.updated_at_ms
        ):
            raise ValueError("protection confirmation timestamp is out of range")
        if self.status is ProtectionStatus.ACTIVE and not all(
            (
                self.reduce_only,
                self.executable,
                self.quantity_bound,
                self.auditable,
                self.execution_ref,
                self.audit_ref,
                self.confirmed_at_ms is not None,
            )
        ):
            raise ValueError("ACTIVE protection must be executable, bound, confirmed, and auditable")

    @property
    def qualifies_for_protected_path(self) -> bool:
        return self.status is ProtectionStatus.ACTIVE and all(
            (
                self.reduce_only,
                self.executable,
                self.quantity_bound,
                self.auditable,
                self.execution_ref,
                self.audit_ref,
                self.confirmed_at_ms is not None,
            )
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class RuleResult:
    result_id: str
    rule_id: str
    scope: RiskScope
    scope_id: str
    hard_gate: bool
    triggered: bool
    required_dynamic_level: DynamicRiskLevel
    quantity_limit: Decimal | None
    reject: bool
    halt: bool
    reason_codes: tuple[str, ...]
    observed_value: Decimal | None
    threshold_value: Decimal | None
    metric_unit: MetricUnit | None
    metric_currency: str | None
    snapshot_id: str
    policy_version: str
    evaluated_at_ms: int

    def __post_init__(self) -> None:
        _require_identifier(self.result_id, "result_id")
        _require_identifier(self.rule_id, "rule_id")
        _require_enum(self.scope, RiskScope, "scope")
        _require_identifier(self.scope_id, "scope_id")
        _require_bool(self.hard_gate, "hard_gate")
        _require_bool(self.triggered, "triggered")
        _require_enum(
            self.required_dynamic_level,
            DynamicRiskLevel,
            "required_dynamic_level",
        )
        if self.quantity_limit is not None:
            _require_nonnegative(self.quantity_limit, "quantity_limit")
        _require_bool(self.reject, "reject")
        _require_bool(self.halt, "halt")
        if (self.reject or self.halt) and not self.triggered:
            raise ValueError("rejecting or halting rule result must be triggered")
        _require_strings(self.reason_codes, "reason_codes")
        if self.triggered and not self.reason_codes:
            raise ValueError("triggered rule result requires a reason code")
        paired_values = (self.observed_value, self.threshold_value)
        if (paired_values[0] is None) is not (paired_values[1] is None):
            raise ValueError("observed and threshold values must be present together")
        for label, value in (
            ("observed_value", self.observed_value),
            ("threshold_value", self.threshold_value),
        ):
            if value is not None:
                _require_decimal(value, label)
        if paired_values[0] is None:
            if self.metric_unit is not None or self.metric_currency is not None:
                raise ValueError("metric metadata requires observed values")
        else:
            _require_enum(self.metric_unit, MetricUnit, "metric_unit")
            if self.metric_unit is MetricUnit.AMOUNT:
                if self.metric_currency is None:
                    raise ValueError("amount metric requires metric_currency")
                _require_currency(self.metric_currency)
            elif self.metric_currency is not None:
                raise ValueError("metric_currency is only valid for amount metrics")
        _require_identifier(self.snapshot_id, "snapshot_id")
        _require_identifier(self.policy_version, "policy_version")
        _require_timestamp(self.evaluated_at_ms, "evaluated_at_ms")


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskDecision:
    decision_id: str
    intent_id: str
    account_id: str
    strategy_id: str
    symbol: str
    backend: ExecutionBackend
    risk_mode: RiskMode
    clip_policy: ClipPolicy
    outcome: GateDecision
    exposure_path: ExposurePath
    risk_measure: RiskMeasure
    risk_currency: str
    requested_quantity: Decimal
    approved_quantity: Decimal
    requested_notional_amount: Decimal
    approved_notional_amount: Decimal
    requested_risk_amount: Decimal
    approved_risk_amount: Decimal
    reserved_risk_amount: Decimal
    protection_plan_id: str | None
    reservation_id: str | None
    decisive_rule_id: str | None
    reason_codes: tuple[str, ...]
    rule_results: tuple[RuleResult, ...]
    snapshot_id: str
    policy_id: str
    policy_version: str
    model_version: str
    capability_version: str
    decided_at_ms: int

    def __post_init__(self) -> None:
        for label, value in (
            ("decision_id", self.decision_id),
            ("intent_id", self.intent_id),
            ("account_id", self.account_id),
            ("strategy_id", self.strategy_id),
        ):
            _require_identifier(value, label)
        _require_symbol(self.symbol)
        _require_enum(self.backend, ExecutionBackend, "backend")
        _require_enum(self.risk_mode, RiskMode, "risk_mode")
        _require_enum(self.clip_policy, ClipPolicy, "clip_policy")
        _require_enum(self.outcome, GateDecision, "outcome")
        _require_enum(self.exposure_path, ExposurePath, "exposure_path")
        _require_enum(self.risk_measure, RiskMeasure, "risk_measure")
        _require_currency(self.risk_currency)
        _require_positive(self.requested_quantity, "requested_quantity")
        _require_nonnegative(self.approved_quantity, "approved_quantity")
        if self.approved_quantity > self.requested_quantity:
            raise ValueError("approved quantity cannot exceed requested quantity")
        for label, value in (
            ("requested_notional_amount", self.requested_notional_amount),
            ("approved_notional_amount", self.approved_notional_amount),
            ("requested_risk_amount", self.requested_risk_amount),
            ("approved_risk_amount", self.approved_risk_amount),
            ("reserved_risk_amount", self.reserved_risk_amount),
        ):
            _require_nonnegative(value, label)
        if self.approved_notional_amount > self.requested_notional_amount:
            raise ValueError("approved notional cannot exceed requested notional")
        if self.approved_risk_amount > self.requested_risk_amount:
            raise ValueError("approved risk cannot exceed requested risk")
        if self.reserved_risk_amount > self.approved_risk_amount:
            raise ValueError("reserved risk cannot exceed approved risk")
        if _DECIMAL_CONTEXT.multiply(
            self.approved_notional_amount,
            self.requested_quantity,
        ) != _DECIMAL_CONTEXT.multiply(
            self.requested_notional_amount,
            self.approved_quantity,
        ):
            raise ValueError("approved notional must scale with approved quantity")
        if _DECIMAL_CONTEXT.multiply(
            self.approved_risk_amount,
            self.requested_quantity,
        ) != _DECIMAL_CONTEXT.multiply(
            self.requested_risk_amount,
            self.approved_quantity,
        ):
            raise ValueError("approved risk must scale with approved quantity")
        if self.outcome is GateDecision.PASS and self.approved_quantity != self.requested_quantity:
            raise ValueError("PASS must approve the full requested quantity")
        if self.outcome is GateDecision.CLIP:
            if not 0 < self.approved_quantity < self.requested_quantity:
                raise ValueError("CLIP must approve a positive smaller quantity")
            if (
                self.clip_policy is ClipPolicy.ALL_OR_NONE
                and self.exposure_path is not ExposurePath.REDUCING
            ):
                raise ValueError("all_or_none policy cannot produce CLIP")
        if self.outcome is GateDecision.REJECT and any(
            value != 0
            for value in (
                self.approved_quantity,
                self.approved_notional_amount,
                self.approved_risk_amount,
                self.reserved_risk_amount,
            )
        ):
            raise ValueError("REJECT cannot approve quantity, notional, or risk")
        if self.exposure_path is ExposurePath.REDUCING:
            if self.risk_measure is not RiskMeasure.NONE or any(
                value != 0
                for value in (
                    self.requested_risk_amount,
                    self.approved_risk_amount,
                    self.reserved_risk_amount,
                )
            ):
                raise ValueError("reducing decisions do not consume risk budget")
        elif self.exposure_path is ExposurePath.PROTECTED:
            if self.risk_measure is not RiskMeasure.MAXIMUM_LOSS:
                raise ValueError("protected path must use maximum-loss measurement")
            if self.protection_plan_id is None:
                raise ValueError("protected decision requires protection_plan_id")
        elif self.risk_measure is not RiskMeasure.NOMINAL_EXPOSURE:
            raise ValueError("unprotected path must use nominal-exposure measurement")
        if self.protection_plan_id is not None:
            _require_identifier(self.protection_plan_id, "protection_plan_id")
        if self.reservation_id is not None:
            _require_identifier(self.reservation_id, "reservation_id")
        if self.outcome in {GateDecision.PASS, GateDecision.CLIP} and (
            self.exposure_path is not ExposurePath.REDUCING
            and self.reservation_id is None
        ):
            raise ValueError("approved risk-increasing decision requires reservation_id")
        if (
            self.outcome in {GateDecision.PASS, GateDecision.CLIP}
            and self.exposure_path is not ExposurePath.REDUCING
            and self.reserved_risk_amount != self.approved_risk_amount
        ):
            raise ValueError("approved risk-increasing decision must reserve full risk")
        if self.outcome is GateDecision.REJECT and self.reservation_id is not None:
            raise ValueError("rejected decision cannot have a reservation")
        if self.decisive_rule_id is not None:
            _require_identifier(self.decisive_rule_id, "decisive_rule_id")
        _require_strings(self.reason_codes, "reason_codes")
        if self.outcome is not GateDecision.PASS and not self.reason_codes:
            raise ValueError("CLIP or REJECT requires a reason code")
        _require_tuple(self.rule_results, "rule_results")
        if any(not isinstance(result, RuleResult) for result in self.rule_results):
            raise ValueError("rule_results must contain RuleResult values")
        result_rule_ids = {result.rule_id for result in self.rule_results}
        if self.decisive_rule_id is not None and self.decisive_rule_id not in result_rule_ids:
            raise ValueError("decisive_rule_id must reference an included rule result")
        for label, value in (
            ("snapshot_id", self.snapshot_id),
            ("policy_id", self.policy_id),
            ("policy_version", self.policy_version),
            ("model_version", self.model_version),
            ("capability_version", self.capability_version),
        ):
            _require_identifier(value, label)
        if any(result.snapshot_id != self.snapshot_id for result in self.rule_results):
            raise ValueError("rule result snapshot must match decision snapshot")
        if any(result.policy_version != self.policy_version for result in self.rule_results):
            raise ValueError("rule result policy must match decision policy")
        _require_timestamp(self.decided_at_ms, "decided_at_ms")


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskReservation:
    reservation_id: str
    decision_id: str
    engine_order_id: str
    account_id: str
    strategy_id: str
    symbol: str
    status: ReservationStatus
    order_status: OrderLifecycleStatus
    exposure_path: ExposurePath
    risk_currency: str
    approved_quantity: Decimal
    filled_quantity: Decimal
    remaining_quantity: Decimal
    released_quantity: Decimal
    approved_risk_amount: Decimal
    held_risk_amount: Decimal
    converted_risk_amount: Decimal
    released_risk_amount: Decimal
    protection_plan_id: str | None
    reconciliation_required: bool
    reservation_version: int
    last_event_id: str
    created_at_ms: int
    updated_at_ms: int

    def __post_init__(self) -> None:
        for label, value in (
            ("reservation_id", self.reservation_id),
            ("decision_id", self.decision_id),
            ("engine_order_id", self.engine_order_id),
            ("account_id", self.account_id),
            ("strategy_id", self.strategy_id),
        ):
            _require_identifier(value, label)
        _require_symbol(self.symbol)
        _require_enum(self.status, ReservationStatus, "status")
        _require_enum(self.order_status, OrderLifecycleStatus, "order_status")
        _require_enum(self.exposure_path, ExposurePath, "exposure_path")
        if self.exposure_path is ExposurePath.REDUCING:
            raise ValueError("reducing orders do not create risk reservations")
        _require_currency(self.risk_currency)
        _require_positive(self.approved_quantity, "approved_quantity")
        for label, value in (
            ("filled_quantity", self.filled_quantity),
            ("remaining_quantity", self.remaining_quantity),
            ("released_quantity", self.released_quantity),
            ("approved_risk_amount", self.approved_risk_amount),
            ("held_risk_amount", self.held_risk_amount),
            ("converted_risk_amount", self.converted_risk_amount),
            ("released_risk_amount", self.released_risk_amount),
        ):
            _require_nonnegative(value, label)
        if self.filled_quantity + self.remaining_quantity + self.released_quantity != self.approved_quantity:
            raise ValueError("reservation quantities must conserve approved quantity")
        if self.held_risk_amount + self.converted_risk_amount + self.released_risk_amount != self.approved_risk_amount:
            raise ValueError("reservation risk amounts must conserve approved risk")
        if self.protection_plan_id is not None:
            _require_identifier(self.protection_plan_id, "protection_plan_id")
        if self.exposure_path is ExposurePath.PROTECTED and self.protection_plan_id is None:
            raise ValueError("protected reservation requires protection_plan_id")
        _require_bool(self.reconciliation_required, "reconciliation_required")
        if (
            self.status is ReservationStatus.UNKNOWN
            or self.order_status is OrderLifecycleStatus.UNKNOWN
        ) and not self.reconciliation_required:
            raise ValueError("unknown reservation or order must require reconciliation")
        if self.order_status in {
            OrderLifecycleStatus.FILLED,
            OrderLifecycleStatus.CANCELED,
            OrderLifecycleStatus.REJECTED,
            OrderLifecycleStatus.EXPIRED,
        } and (self.remaining_quantity != 0 or self.held_risk_amount != 0):
            raise ValueError("terminal order cannot retain quantity or held risk")
        if self.status is ReservationStatus.HELD and (
            self.filled_quantity != 0
            or self.remaining_quantity != self.approved_quantity
            or self.held_risk_amount != self.approved_risk_amount
        ):
            raise ValueError("HELD reservation must retain the full approval")
        if self.status is ReservationStatus.CONVERTED and (
            self.filled_quantity != self.approved_quantity
            or self.converted_risk_amount != self.approved_risk_amount
        ):
            raise ValueError("CONVERTED reservation must fully convert approval")
        if self.status is ReservationStatus.RELEASED and (
            self.released_quantity != self.approved_quantity
            or self.released_risk_amount != self.approved_risk_amount
        ):
            raise ValueError("RELEASED reservation must fully release approval")
        _require_count(self.reservation_version, "reservation_version", positive=True)
        _require_identifier(self.last_event_id, "last_event_id")
        _require_timestamp(self.created_at_ms, "created_at_ms")
        _require_timestamp(self.updated_at_ms, "updated_at_ms")
        if self.updated_at_ms < self.created_at_ms:
            raise ValueError("reservation update cannot predate creation")


@dataclass(frozen=True, slots=True, kw_only=True)
class ProtectionCapability:
    execution_type: ProtectionExecutionType
    support_level: ProtectionSupportLevel
    owner: ProtectionOwner | None
    price_sources: tuple[PriceSource, ...]
    quantity_bound: bool
    auditable: bool
    limitation_code: str

    def __post_init__(self) -> None:
        _require_enum(self.execution_type, ProtectionExecutionType, "execution_type")
        _require_enum(self.support_level, ProtectionSupportLevel, "support_level")
        if self.owner is not None:
            _require_enum(self.owner, ProtectionOwner, "owner")
        _require_tuple(self.price_sources, "price_sources")
        if any(not isinstance(source, PriceSource) for source in self.price_sources):
            raise ValueError("price_sources must contain PriceSource values")
        if len(set(self.price_sources)) != len(self.price_sources):
            raise ValueError("price_sources must not contain duplicates")
        _require_bool(self.quantity_bound, "quantity_bound")
        _require_bool(self.auditable, "auditable")
        _require_identifier(self.limitation_code, "limitation_code")
        if self.support_level is ProtectionSupportLevel.UNSUPPORTED:
            if self.owner is not None or self.price_sources or self.quantity_bound or self.auditable:
                raise ValueError("unsupported protection cannot claim execution capabilities")
        elif self.owner is None or not self.price_sources:
            raise ValueError("supported protection requires owner and price sources")

    @property
    def qualifies_for_protected_path(self) -> bool:
        return (
            self.support_level is not ProtectionSupportLevel.UNSUPPORTED
            and self.quantity_bound
            and self.auditable
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class BackendRiskCapabilities:
    backend: ExecutionBackend
    capability_version: str
    protection_capabilities: tuple[ProtectionCapability, ...]

    def __post_init__(self) -> None:
        _require_enum(self.backend, ExecutionBackend, "backend")
        _require_identifier(self.capability_version, "capability_version")
        _require_tuple(self.protection_capabilities, "protection_capabilities")
        if any(
            not isinstance(capability, ProtectionCapability)
            for capability in self.protection_capabilities
        ):
            raise ValueError("protection_capabilities contains an invalid value")
        execution_types = tuple(
            capability.execution_type for capability in self.protection_capabilities
        )
        if len(set(execution_types)) != len(execution_types):
            raise ValueError("backend capability must declare each execution type once")


__all__ = [
    "AccountRiskSnapshot",
    "BackendRiskCapabilities",
    "ClipPolicy",
    "DataQualitySnapshot",
    "DataQualityStatus",
    "DisasterState",
    "DynamicRiskLevel",
    "DynamicStateMultipliers",
    "ExecutionBackend",
    "ExposurePath",
    "GateDecision",
    "HardRiskLimits",
    "InstrumentRiskSnapshot",
    "MetricUnit",
    "OrderLifecycleStatus",
    "OrderRiskSnapshot",
    "OrderSide",
    "PositionSide",
    "PriceSource",
    "ProtectionCapability",
    "ProtectionExecutionType",
    "ProtectionFailureAction",
    "ProtectionOwner",
    "ProtectionPlan",
    "ProtectionStatus",
    "ProtectionSupportLevel",
    "ReservationStatus",
    "RiskBudgetPolicy",
    "RiskBudgetSnapshot",
    "RiskCostPolicy",
    "RiskDecision",
    "RiskMeasure",
    "RiskMetric",
    "RiskMode",
    "RiskPolicy",
    "RiskReservation",
    "RiskRulePolicy",
    "RiskScope",
    "RiskSnapshot",
    "RiskState",
    "RuleResult",
    "StrategyRiskProfile",
]
