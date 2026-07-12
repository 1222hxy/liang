"""Strict adapter from Bundle risk declarations to platform risk profiles."""

from __future__ import annotations

from decimal import Decimal

from ..risk.contracts import ClipPolicy, RiskMode, StrategyRiskProfile
from .contracts import RiskDeclaration


_RISK_MODES = {
    "dynamic": RiskMode.DYNAMIC,
    "guardrail_only": RiskMode.GUARDRAIL_ONLY,
}
_CLIP_POLICIES = {
    "auto": ClipPolicy.AUTO,
    "all_or_none": ClipPolicy.ALL_OR_NONE,
}


def risk_mode_from_manifest(value: str) -> RiskMode:
    """Map an exact manifest spelling without aliases or normalization."""
    if type(value) is not str or value not in _RISK_MODES:
        raise ValueError(f"unsupported Bundle risk mode: {value!r}")
    return _RISK_MODES[value]


def clip_policy_from_manifest(value: str) -> ClipPolicy:
    """Map an exact manifest spelling without aliases or normalization."""
    if type(value) is not str or value not in _CLIP_POLICIES:
        raise ValueError(f"unsupported Bundle clip policy: {value!r}")
    return _CLIP_POLICIES[value]


def build_strategy_risk_profile(
    *,
    strategy_id: str,
    declaration: RiskDeclaration,
    policy_id: str,
    policy_version: str,
    resolved_dynamic_risk_budget_amount: Decimal | None,
) -> StrategyRiskProfile:
    """Combine author-owned preferences with platform-owned policy facts.

    Only the two fields in ``RiskDeclaration`` originate in the Bundle. Policy
    identity and the resolved dynamic budget must be supplied by the platform.
    The target risk contract performs the remaining identifier and amount
    validation.
    """
    if not isinstance(declaration, RiskDeclaration):
        raise TypeError("declaration must be a parsed RiskDeclaration")
    return StrategyRiskProfile(
        strategy_id=strategy_id,
        policy_id=policy_id,
        policy_version=policy_version,
        risk_mode=risk_mode_from_manifest(declaration.mode),
        clip_policy=clip_policy_from_manifest(declaration.clip_policy),
        dynamic_risk_budget_amount=resolved_dynamic_risk_budget_amount,
    )


__all__ = [
    "build_strategy_risk_profile",
    "clip_policy_from_manifest",
    "risk_mode_from_manifest",
]
