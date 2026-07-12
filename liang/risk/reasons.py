"""Stable reason-code registry for the pure risk kernel."""

from __future__ import annotations

from enum import Enum

from .contracts import DynamicRiskLevel, RiskMetric


RISK_REASON_REGISTRY_VERSION = 1


class RiskReasonCode(str, Enum):
    INPUT_MISSING = "risk.input.missing"
    INPUT_INVALID = "risk.input.invalid"
    ACCOUNT_UNRECONCILED = "risk.hard.account_unreconciled"
    DATA_QUALITY_UNAVAILABLE = "risk.hard.data_quality_unavailable"
    SNAPSHOT_STALE = "risk.hard.snapshot_stale"
    UNKNOWN_ORDER = "risk.hard.unknown_order"
    MARGIN_LIMIT = "risk.hard.margin_limit"
    DISASTER_DRAWDOWN = "risk.disaster.drawdown"
    DISASTER_MARGIN = "risk.disaster.margin"
    DISASTER_INVALID_EQUITY = "risk.disaster.invalid_equity"
    DYNAMIC_RECOVERY_BAND = "risk.dynamic.recovery_band"
    STATE_MINIMUM_HOLD = "risk.state.minimum_hold"
    STATE_MANUAL_CONFIRMATION = "risk.state.manual_confirmation"
    STATE_HALTED_STICKY = "risk.state.halted_sticky"


def threshold_reason_code(
    metric: RiskMetric,
    level: DynamicRiskLevel,
) -> str:
    """Return the registered reason for one configured metric threshold."""
    if not isinstance(metric, RiskMetric):
        raise ValueError("metric must be RiskMetric")
    if level not in {
        DynamicRiskLevel.CAUTION,
        DynamicRiskLevel.DELEVERAGE,
        DynamicRiskLevel.LOCKED,
    }:
        raise ValueError("threshold reason requires a restricted dynamic level")
    return f"risk.dynamic.{metric.value.lower()}.{level.value.lower()}"


_THRESHOLD_REASON_CODES = frozenset(
    threshold_reason_code(metric, level)
    for metric in RiskMetric
    for level in (
        DynamicRiskLevel.CAUTION,
        DynamicRiskLevel.DELEVERAGE,
        DynamicRiskLevel.LOCKED,
    )
)

RISK_REASON_CODE_REGISTRY = frozenset(
    code.value for code in RiskReasonCode
) | _THRESHOLD_REASON_CODES


def is_registered_reason_code(value: str) -> bool:
    return value in RISK_REASON_CODE_REGISTRY


__all__ = [
    "RISK_REASON_CODE_REGISTRY",
    "RISK_REASON_REGISTRY_VERSION",
    "RiskReasonCode",
    "is_registered_reason_code",
    "threshold_reason_code",
]
