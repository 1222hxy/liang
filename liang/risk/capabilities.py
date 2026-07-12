"""Frozen R0 protection capabilities for each standard execution backend."""

from __future__ import annotations

from .contracts import (
    BackendRiskCapabilities,
    ExecutionBackend,
    PriceSource,
    ProtectionCapability,
    ProtectionExecutionType,
    ProtectionOwner,
    ProtectionPlan,
    ProtectionSupportLevel,
)


def _modeled(
    execution_type: ProtectionExecutionType,
    *price_sources: PriceSource,
) -> ProtectionCapability:
    return ProtectionCapability(
        execution_type=execution_type,
        support_level=ProtectionSupportLevel.MODELED,
        owner=ProtectionOwner.RUNTIME,
        price_sources=price_sources,
        quantity_bound=True,
        auditable=True,
        limitation_code="modeled-execution-no-venue-guarantee",
    )


def _unsupported(
    execution_type: ProtectionExecutionType,
    limitation_code: str,
) -> ProtectionCapability:
    return ProtectionCapability(
        execution_type=execution_type,
        support_level=ProtectionSupportLevel.UNSUPPORTED,
        owner=None,
        price_sources=(),
        quantity_bound=False,
        auditable=False,
        limitation_code=limitation_code,
    )


BAR_RISK_CAPABILITIES = BackendRiskCapabilities(
    backend=ExecutionBackend.BAR,
    capability_version="bar-protection-r0-v1",
    protection_capabilities=(
        _modeled(ProtectionExecutionType.STOP_MARKET, PriceSource.LAST),
        _modeled(ProtectionExecutionType.STOP_LIMIT, PriceSource.LAST),
    ),
)

L1_RISK_CAPABILITIES = BackendRiskCapabilities(
    backend=ExecutionBackend.L1,
    capability_version="l1-protection-r0-v1",
    protection_capabilities=(
        _modeled(
            ProtectionExecutionType.STOP_MARKET,
            PriceSource.LAST,
            PriceSource.MARK,
        ),
        _modeled(
            ProtectionExecutionType.STOP_LIMIT,
            PriceSource.LAST,
            PriceSource.MARK,
        ),
    ),
)

_LIVE_STANDARD_LIMITATION = "standard-live-gateway-market-limit-only"

DEMO_RISK_CAPABILITIES = BackendRiskCapabilities(
    backend=ExecutionBackend.DEMO,
    capability_version="demo-protection-r0-v1",
    protection_capabilities=(
        _unsupported(ProtectionExecutionType.STOP_MARKET, _LIVE_STANDARD_LIMITATION),
        _unsupported(ProtectionExecutionType.STOP_LIMIT, _LIVE_STANDARD_LIMITATION),
    ),
)

LIVE_RISK_CAPABILITIES = BackendRiskCapabilities(
    backend=ExecutionBackend.LIVE,
    capability_version="live-protection-r0-v1",
    protection_capabilities=(
        _unsupported(ProtectionExecutionType.STOP_MARKET, _LIVE_STANDARD_LIMITATION),
        _unsupported(ProtectionExecutionType.STOP_LIMIT, _LIVE_STANDARD_LIMITATION),
    ),
)

RISK_BACKEND_CAPABILITY_MATRIX = (
    BAR_RISK_CAPABILITIES,
    L1_RISK_CAPABILITIES,
    DEMO_RISK_CAPABILITIES,
    LIVE_RISK_CAPABILITIES,
)

_CAPABILITIES_BY_BACKEND = {
    capabilities.backend: capabilities
    for capabilities in RISK_BACKEND_CAPABILITY_MATRIX
}


def capabilities_for(backend: ExecutionBackend) -> BackendRiskCapabilities:
    """Return the frozen R0 declaration for one backend."""
    if not isinstance(backend, ExecutionBackend):
        raise ValueError("backend must be ExecutionBackend")
    return _CAPABILITIES_BY_BACKEND[backend]


def protection_plan_is_supported(plan: ProtectionPlan) -> bool:
    """Return whether a plan may qualify for the protected sizing path.

    This only checks the frozen contract and backend capability evidence.  It
    does not activate a plan, place an order, or grant an execution permit.
    """
    if not isinstance(plan, ProtectionPlan) or not plan.qualifies_for_protected_path:
        return False
    backend = capabilities_for(plan.backend)
    if plan.capability_version != backend.capability_version:
        return False
    capability = next(
        (
            item
            for item in backend.protection_capabilities
            if item.execution_type is plan.execution_type
        ),
        None,
    )
    return bool(
        capability is not None
        and capability.qualifies_for_protected_path
        and capability.owner is plan.owner
        and plan.price_source in capability.price_sources
        and plan.quantity_bound
        and plan.auditable
    )


__all__ = [
    "BAR_RISK_CAPABILITIES",
    "DEMO_RISK_CAPABILITIES",
    "L1_RISK_CAPABILITIES",
    "LIVE_RISK_CAPABILITIES",
    "RISK_BACKEND_CAPABILITY_MATRIX",
    "capabilities_for",
    "protection_plan_is_supported",
]
