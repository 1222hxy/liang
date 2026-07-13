"""Exchange-neutral request and result types for the R3 risk Gate."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum

from .contracts import (
    ClipPolicy,
    ExposurePath,
    GateDecision,
    OrderSide,
    PositionSide,
    ProtectionPlan,
    RiskDecision,
    RiskMeasure,
    RiskMode,
    RiskScope,
    RiskSnapshot,
    RuleResult,
)
from .kernel import RiskEvaluation
from .ledger_events import RiskLedgerEvent


class GateReasonCode(str, Enum):
    HARD_RULE_BLOCKED = "risk.gate.hard_rule_blocked"
    DISASTER_HALTED = "risk.gate.disaster_halted"
    SNAPSHOT_STALE = "risk.gate.snapshot_stale"
    DYNAMIC_STATE_LIMIT = "risk.gate.dynamic_state_limit"
    DYNAMIC_BUDGET_LIMIT = "risk.gate.dynamic_budget_limit"
    UNPROTECTED_BUDGET_LIMIT = "risk.gate.unprotected_budget_limit"
    MAX_ORDER_NOTIONAL = "risk.gate.max_order_notional"
    MAX_SYMBOL_GROSS = "risk.gate.max_symbol_gross"
    MAX_ACCOUNT_GROSS = "risk.gate.max_account_gross"
    MARGIN_ROOM = "risk.gate.margin_room"
    MAX_MARGIN_UTILIZATION = "risk.gate.max_margin_utilization"
    MAX_OPEN_ORDERS = "risk.gate.max_open_orders"
    LIQUIDITY_ROOM = "risk.gate.liquidity_room"
    PROTECTION_COVERAGE = "risk.gate.protection_coverage"
    PROTECTION_INVALID_FALLBACK = "risk.gate.protection_invalid_fallback"
    LEVERAGE_LIMIT = "risk.gate.leverage_limit"
    QUANTITY_STEP = "risk.gate.quantity_step"
    MIN_QUANTITY = "risk.gate.min_quantity"
    MIN_NOTIONAL = "risk.gate.min_notional"
    ALL_OR_NONE = "risk.gate.all_or_none"
    REDUCE_CLAMP = "risk.gate.reduce_clamp"
    REVERSAL_CLAMP = "risk.gate.reversal_clamp"
    NO_REDUCIBLE_POSITION = "risk.gate.no_reducible_position"


@dataclass(frozen=True, slots=True, kw_only=True)
class InstrumentTradingRules:
    contract_multiplier: Decimal
    quantity_step: Decimal
    minimum_quantity: Decimal
    minimum_notional_amount: Decimal

    def __post_init__(self) -> None:
        for label, value in (
            ("contract_multiplier", self.contract_multiplier),
            ("quantity_step", self.quantity_step),
            ("minimum_quantity", self.minimum_quantity),
            ("minimum_notional_amount", self.minimum_notional_amount),
        ):
            if not isinstance(value, Decimal) or not value.is_finite() or value <= 0:
                raise ValueError(f"{label} must be a positive finite Decimal")


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskOrderIntent:
    intent_id: str
    engine_order_id: str
    reservation_id: str
    account_id: str
    strategy_id: str
    symbol: str
    side: OrderSide
    position_side: PositionSide
    quantity: Decimal
    reference_price: Decimal
    leverage_multiple: Decimal
    reduce_only: bool
    risk_mode: RiskMode
    clip_policy: ClipPolicy
    liquidity_quantity_limit: Decimal
    protection_plan: ProtectionPlan | None
    audit_reason: str
    submitted_at_ms: int

    def __post_init__(self) -> None:
        for label, value in (
            ("intent_id", self.intent_id),
            ("engine_order_id", self.engine_order_id),
            ("reservation_id", self.reservation_id),
            ("account_id", self.account_id),
            ("strategy_id", self.strategy_id),
            ("audit_reason", self.audit_reason),
        ):
            _require_id(value, label)
        _require_id(self.symbol, "symbol")
        if self.symbol != self.symbol.upper():
            raise ValueError("symbol must use canonical uppercase spelling")
        if not isinstance(self.side, OrderSide):
            raise ValueError("side must be OrderSide")
        if not isinstance(self.position_side, PositionSide):
            raise ValueError("position_side must be PositionSide")
        for label, value in (
            ("quantity", self.quantity),
            ("reference_price", self.reference_price),
            ("leverage_multiple", self.leverage_multiple),
            ("liquidity_quantity_limit", self.liquidity_quantity_limit),
        ):
            if not isinstance(value, Decimal) or not value.is_finite() or value <= 0:
                raise ValueError(f"{label} must be a positive finite Decimal")
        if type(self.reduce_only) is not bool:
            raise ValueError("reduce_only must be bool")
        if not isinstance(self.risk_mode, RiskMode):
            raise ValueError("risk_mode must be RiskMode")
        if not isinstance(self.clip_policy, ClipPolicy):
            raise ValueError("clip_policy must be ClipPolicy")
        if self.protection_plan is not None and not isinstance(
            self.protection_plan,
            ProtectionPlan,
        ):
            raise ValueError("protection_plan must be ProtectionPlan when present")
        if type(self.submitted_at_ms) is not int or self.submitted_at_ms < 0:
            raise ValueError("submitted_at_ms must be a non-negative UTC epoch millisecond")


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskGateRequest:
    snapshot: RiskSnapshot
    evaluation: RiskEvaluation
    intent: RiskOrderIntent
    trading_rules: InstrumentTradingRules
    constraints: tuple["RiskGateConstraint", ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.snapshot, RiskSnapshot):
            raise ValueError("snapshot must be RiskSnapshot")
        if not isinstance(self.evaluation, RiskEvaluation):
            raise ValueError("evaluation must be RiskEvaluation")
        if not isinstance(self.intent, RiskOrderIntent):
            raise ValueError("intent must be RiskOrderIntent")
        if not isinstance(self.trading_rules, InstrumentTradingRules):
            raise ValueError("trading_rules must be InstrumentTradingRules")
        if not isinstance(self.constraints, tuple) or any(
            not isinstance(item, RiskGateConstraint) for item in self.constraints
        ):
            raise ValueError("constraints must contain RiskGateConstraint values")


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskGateConstraint:
    """Adapter/runtime fact that narrows quantity without becoming a second Gate."""

    rule_id: str
    quantity_limit: Decimal
    scope: RiskScope
    scope_id: str
    halt: bool = False

    def __post_init__(self) -> None:
        _require_id(self.rule_id, "rule_id")
        if (
            not isinstance(self.quantity_limit, Decimal)
            or not self.quantity_limit.is_finite()
            or self.quantity_limit < 0
        ):
            raise ValueError("quantity_limit must be a non-negative finite Decimal")
        if not isinstance(self.scope, RiskScope):
            raise ValueError("scope must be RiskScope")
        _require_id(self.scope_id, "scope_id")
        if type(self.halt) is not bool:
            raise ValueError("halt must be bool")


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskPreflight:
    outcome: GateDecision
    exposure_path: ExposurePath
    risk_measure: RiskMeasure
    requested_quantity: Decimal
    approved_quantity: Decimal
    reducing_quantity: Decimal
    requested_opening_quantity: Decimal
    approved_opening_quantity: Decimal
    requested_notional_amount: Decimal
    approved_notional_amount: Decimal
    requested_risk_amount: Decimal
    approved_risk_amount: Decimal
    protection_plan_id: str | None
    reason_codes: tuple[str, ...]
    decisive_rule_id: str | None
    rule_results: tuple[RuleResult, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskGatePlacement:
    preflight: RiskPreflight
    decision: RiskDecision
    reservation_event: RiskLedgerEvent | None


def _require_id(value: str, label: str) -> None:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError(f"{label} must be a non-empty trimmed string")


__all__ = [
    "GateReasonCode",
    "InstrumentTradingRules",
    "RiskGatePlacement",
    "RiskGateConstraint",
    "RiskGateRequest",
    "RiskOrderIntent",
    "RiskPreflight",
]
