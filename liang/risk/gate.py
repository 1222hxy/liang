"""R3 Gate orchestration: latest sizing decision plus atomic R2 reservation."""

from __future__ import annotations

from decimal import Decimal

from .capabilities import capabilities_for
from .contracts import (
    ExposurePath,
    GateDecision,
    RiskBudgetSnapshot,
    RiskDecision,
    RiskPolicy,
)
from .errors import RiskGateInputError
from .gate_types import RiskGatePlacement, RiskGateRequest, RiskPreflight
from .ledger import RiskLedger
from .sizing import calculate_preflight


class RiskGate:
    """Owns final Gate decisions; preflight remains explicitly non-authoritative."""

    def __init__(self, policy: RiskPolicy, ledger: RiskLedger):
        if not isinstance(policy, RiskPolicy):
            raise RiskGateInputError("policy must be RiskPolicy")
        if not isinstance(ledger, RiskLedger):
            raise RiskGateInputError("ledger must be RiskLedger")
        self._policy = policy
        self._ledger = ledger

    @property
    def policy(self) -> RiskPolicy:
        return self._policy

    def budget_snapshots(self) -> tuple[RiskBudgetSnapshot, ...]:
        """Expose immutable current balances without exposing ledger mutation APIs."""
        return self._ledger.budget_snapshots()

    def preflight(self, request: RiskGateRequest) -> RiskPreflight:
        """Return a pure estimate; this does not grant permission or reserve risk."""
        return calculate_preflight(
            self._policy,
            request,
            budgets=self._ledger.budget_snapshots(),
            reservations=self._ledger.reservations(),
        )

    def evaluate_and_reserve(
        self,
        request: RiskGateRequest,
        *,
        decision_id: str,
        reservation_event_id: str,
    ) -> RiskGatePlacement:
        """Recalculate from current ledger balances and reserve before returning."""
        if type(decision_id) is not str or not decision_id.strip():
            raise RiskGateInputError("decision_id must be a non-empty string")
        if type(reservation_event_id) is not str or not reservation_event_id.strip():
            raise RiskGateInputError("reservation_event_id must be a non-empty string")

        def place() -> RiskGatePlacement:
            preflight = calculate_preflight(
                self._policy,
                request,
                budgets=self._ledger.budget_snapshots(),
                reservations=self._ledger.reservations(),
            )
            decision = _risk_decision(
                self._policy,
                request,
                preflight,
                decision_id=decision_id,
            )
            reservation_event = None
            if (
                decision.outcome in {GateDecision.PASS, GateDecision.CLIP}
                and decision.exposure_path is not ExposurePath.REDUCING
            ):
                reservation_event = self._ledger.reserve(
                    decision,
                    engine_order_id=request.intent.engine_order_id,
                    event_id=reservation_event_id,
                    occurred_at_ms=request.intent.submitted_at_ms,
                )
            return RiskGatePlacement(
                preflight=preflight,
                decision=decision,
                reservation_event=reservation_event,
            )

        return self._ledger.run_atomically(place)


def _risk_decision(
    policy: RiskPolicy,
    request: RiskGateRequest,
    preflight: RiskPreflight,
    *,
    decision_id: str,
) -> RiskDecision:
    intent = request.intent
    approved_risk_increase = (
        preflight.outcome in {GateDecision.PASS, GateDecision.CLIP}
        and preflight.exposure_path is not ExposurePath.REDUCING
    )
    return RiskDecision(
        decision_id=decision_id,
        intent_id=intent.intent_id,
        account_id=intent.account_id,
        strategy_id=intent.strategy_id,
        symbol=intent.symbol,
        backend=request.snapshot.backend,
        risk_mode=intent.risk_mode,
        clip_policy=intent.clip_policy,
        outcome=preflight.outcome,
        exposure_path=preflight.exposure_path,
        risk_measure=preflight.risk_measure,
        risk_currency=request.snapshot.risk_currency,
        requested_quantity=preflight.requested_quantity,
        approved_quantity=preflight.approved_quantity,
        requested_notional_amount=preflight.requested_notional_amount,
        approved_notional_amount=preflight.approved_notional_amount,
        requested_risk_amount=preflight.requested_risk_amount,
        approved_risk_amount=preflight.approved_risk_amount,
        reserved_risk_amount=(
            preflight.approved_risk_amount
            if approved_risk_increase
            else Decimal(0)
        ),
        protection_plan_id=preflight.protection_plan_id,
        reservation_id=(intent.reservation_id if approved_risk_increase else None),
        decisive_rule_id=preflight.decisive_rule_id,
        reason_codes=preflight.reason_codes,
        rule_results=preflight.rule_results,
        snapshot_id=request.snapshot.snapshot_id,
        policy_id=policy.policy_id,
        policy_version=policy.policy_version,
        model_version=policy.model_version,
        capability_version=capabilities_for(
            request.snapshot.backend
        ).capability_version,
        decided_at_ms=intent.submitted_at_ms,
    )


__all__ = ["RiskGate"]
