"""R6 venue-fact convergence, watermark, and protection lifecycle tests."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

from liang.risk import (
    ExecutionBackend,
    GateDecision,
    OrderLifecycleStatus,
    PositionRiskUpdate,
    PositionSide,
    PriceSource,
    ProtectionExecutionType,
    ProtectionFailureAction,
    ProtectionOwner,
    ProtectionPlan,
    ProtectionPlanFact,
    ProtectionStatus,
    RiskGate,
    RiskGateRequest,
    RiskScope,
    VenueCursor,
    VenueFactDisposition,
    VenueOrderFact,
    VenuePositionFact,
    VenueRiskReconciler,
    capabilities_for,
    evaluate_risk,
    ledger_checkpoint_fingerprint,
)

from risk_testkit import D, T0, make_intent, make_policy, make_snapshot, make_trading_rules


def _reconciler_with_reservation(
    *,
    suffix: str = "one",
    quantity: str = "5",
    protection: ProtectionPlan | None = None,
    backend: ExecutionBackend = ExecutionBackend.BAR,
):
    policy = make_policy()
    snapshot = replace(make_snapshot(), backend=backend)
    reconciler = VenueRiskReconciler(snapshot, source_id=f"{backend.value.lower()}-source")
    intent = make_intent(snapshot, suffix=suffix, quantity=quantity)
    if protection is not None:
        intent = replace(intent, protection_plan=protection)
    gate = RiskGate(policy, reconciler.ledger)
    placement = gate.evaluate_and_reserve(
        RiskGateRequest(
            snapshot=snapshot,
            evaluation=evaluate_risk(policy, snapshot),
            intent=intent,
            trading_rules=make_trading_rules(),
        ),
        decision_id=f"decision-{suffix}",
        reservation_event_id=f"reserve-{suffix}",
    )
    assert placement.decision.outcome in {GateDecision.PASS, GateDecision.CLIP}
    assert placement.reservation_event is not None
    reconciler.register_reservation(
        placement.reservation_event,
        protection_plan=protection,
    )
    return reconciler, placement


def _cursor(reconciler: VenueRiskReconciler, sequence: int, *, epoch: int = 0) -> VenueCursor:
    return VenueCursor(
        source_id=reconciler.source_id,
        source_epoch=epoch,
        source_sequence=sequence,
    )


def _order_fact(
    reconciler: VenueRiskReconciler,
    placement,
    *,
    fact_id: str,
    sequence: int,
    fill_sequence: int,
    status: OrderLifecycleStatus,
    filled: Decimal,
    occurred_at_ms: int,
) -> VenueOrderFact:
    decision = placement.decision
    assert decision.reservation_id is not None
    return VenueOrderFact(
        fact_id=fact_id,
        cursor=_cursor(reconciler, sequence),
        reconciliation_id="reconcile-r6",
        reservation_id=decision.reservation_id,
        engine_order_id=placement.reservation_event.reservation_after.engine_order_id,
        status=status,
        cumulative_filled_quantity=filled,
        fill_sequence=fill_sequence,
        occurred_at_ms=occurred_at_ms,
        venue_order_id="venue-1",
    )


def _position_updates(snapshot, *, risk: Decimal, notional: Decimal) -> tuple[PositionRiskUpdate, ...]:
    return tuple(
        PositionRiskUpdate(
            scope=budget.scope,
            account_id=budget.account_id,
            strategy_id=budget.strategy_id,
            symbol=budget.symbol,
            position_risk_amount=risk,
            unprotected_position_risk_amount=risk,
            gross_position_notional_amount=notional,
        )
        for budget in snapshot.budgets
        if budget.scope is not RiskScope.ORDER
    )


def _budget(reconciler: VenueRiskReconciler, scope: RiskScope):
    matches = [
        item for item in reconciler.ledger.budget_snapshots()
        if item.scope is scope
    ]
    assert matches
    return matches[0]


def test_fill_and_position_snapshot_permutations_converge_byte_for_byte():
    left, left_placement = _reconciler_with_reservation(suffix="left")
    right, right_placement = _reconciler_with_reservation(suffix="right")
    # Normalize the independently generated ids so both streams describe the
    # same reservation and therefore can be compared byte-for-byte.
    right = VenueRiskReconciler(left.source_snapshot, source_id=left.source_id)
    right.register_reservation(left_placement.reservation_event)
    decision = left_placement.decision
    fill = _order_fact(
        left,
        left_placement,
        fact_id="fill-10",
        sequence=11,
        fill_sequence=10,
        status=OrderLifecycleStatus.FILLED,
        filled=decision.approved_quantity,
        occurred_at_ms=T0 + 20,
    )
    position = VenuePositionFact(
        fact_id="position-10",
        cursor=_cursor(left, 12),
        reconciliation_id="reconcile-r6",
        fill_watermark=10,
        updates=_position_updates(
            left.source_snapshot,
            risk=decision.approved_risk_amount,
            notional=decision.approved_notional_amount,
        ),
        occurred_at_ms=T0 + 21,
    )

    left.ingest(fill)
    left.ingest(position)
    right.ingest(position)
    right.ingest(fill)

    assert left.fingerprint() == right.fingerprint()
    assert ledger_checkpoint_fingerprint(left.ledger) == ledger_checkpoint_fingerprint(right.ledger)
    account = _budget(left, RiskScope.ACCOUNT)
    assert account.position_risk_amount == decision.approved_risk_amount
    assert account.reserved_risk_amount == D("0")
    assert account.gross_notional_amount == decision.approved_notional_amount


def test_stale_position_sequence_cannot_erase_newer_confirmed_risk():
    reconciler, placement = _reconciler_with_reservation()
    decision = placement.decision
    newer = VenuePositionFact(
        fact_id="position-new",
        cursor=_cursor(reconciler, 20),
        reconciliation_id="reconcile-new",
        fill_watermark=15,
        updates=_position_updates(
            reconciler.source_snapshot,
            risk=decision.approved_risk_amount,
            notional=decision.approved_notional_amount,
        ),
        occurred_at_ms=T0 + 30,
    )
    stale = VenuePositionFact(
        fact_id="position-old",
        cursor=_cursor(reconciler, 10),
        reconciliation_id="reconcile-old",
        fill_watermark=5,
        updates=_position_updates(
            reconciler.source_snapshot,
            risk=D("0"),
            notional=D("0"),
        ),
        occurred_at_ms=T0 + 40,
    )

    assert reconciler.ingest(newer) is VenueFactDisposition.APPLIED
    before = ledger_checkpoint_fingerprint(reconciler.ledger)
    assert reconciler.ingest(stale) is VenueFactDisposition.STALE
    assert ledger_checkpoint_fingerprint(reconciler.ledger) == before
    assert _budget(reconciler, RiskScope.ACCOUNT).position_risk_amount == decision.approved_risk_amount


def test_terminal_cancel_absorbs_late_fill_without_releasing_converted_risk():
    reconciler, placement = _reconciler_with_reservation(quantity="5")
    canceled = _order_fact(
        reconciler,
        placement,
        fact_id="cancel-5",
        sequence=5,
        fill_sequence=0,
        status=OrderLifecycleStatus.CANCELED,
        filled=D("0"),
        occurred_at_ms=T0 + 10,
    )
    late_fill = _order_fact(
        reconciler,
        placement,
        fact_id="late-fill-6",
        sequence=6,
        fill_sequence=6,
        status=OrderLifecycleStatus.PARTIALLY_FILLED,
        filled=D("1"),
        occurred_at_ms=T0 + 11,
    )

    reconciler.ingest(canceled)
    reconciler.ingest(late_fill)

    reservation = reconciler.ledger.reservations()[0]
    assert reservation.order_status is OrderLifecycleStatus.CANCELED
    assert reservation.filled_quantity == D("1")
    assert reservation.remaining_quantity == D("0")
    assert reservation.converted_risk_amount > 0
    assert reservation.released_risk_amount > 0


def test_incomplete_reconciliation_is_evidence_only_and_does_not_move_balances():
    reconciler, _ = _reconciler_with_reservation()
    incomplete = VenuePositionFact(
        fact_id="partial-pull",
        cursor=_cursor(reconciler, 4),
        reconciliation_id="partial-boundary",
        fill_watermark=0,
        updates=_position_updates(
            reconciler.source_snapshot,
            risk=D("900"),
            notional=D("900"),
        ),
        occurred_at_ms=T0 + 10,
        complete=False,
    )
    before = ledger_checkpoint_fingerprint(reconciler.ledger)
    assert reconciler.ingest(incomplete) is VenueFactDisposition.EVIDENCE_ONLY
    assert ledger_checkpoint_fingerprint(reconciler.ledger) == before
    assert not reconciler.result.reconciliation_complete


def _active_plan(
    *,
    plan_id: str = "plan-a",
    covered_quantity: str = "5",
    failure_action: ProtectionFailureAction = ProtectionFailureAction.MARK_UNPROTECTED,
    replaces_plan_id: str | None = None,
    replacement_sequence: int = 0,
) -> ProtectionPlan:
    return ProtectionPlan(
        plan_id=plan_id,
        strategy_id="alpha",
        symbol="BTCUSDT",
        backend=ExecutionBackend.BAR,
        position_side=PositionSide.LONG,
        execution_type=ProtectionExecutionType.STOP_MARKET,
        owner=ProtectionOwner.RUNTIME,
        trigger_price=D("90"),
        limit_price=None,
        price_source=PriceSource.LAST,
        covered_quantity=D(covered_quantity),
        status=ProtectionStatus.ACTIVE,
        reduce_only=True,
        executable=True,
        quantity_bound=True,
        auditable=True,
        capability_version=capabilities_for(ExecutionBackend.BAR).capability_version,
        execution_ref=f"exec-{plan_id}",
        audit_ref=f"audit-{plan_id}",
        replaces_plan_id=replaces_plan_id,
        replacement_sequence=replacement_sequence,
        failure_action=failure_action,
        created_at_ms=T0,
        updated_at_ms=T0 + replacement_sequence,
        confirmed_at_ms=T0 + replacement_sequence,
    )


def test_failed_protection_immediately_migrates_position_to_unprotected_risk():
    plan = _active_plan()
    reconciler, placement = _reconciler_with_reservation(protection=plan)
    decision = placement.decision
    reconciler.ingest(
        _order_fact(
            reconciler,
            placement,
            fact_id="protected-fill",
            sequence=1,
            fill_sequence=1,
            status=OrderLifecycleStatus.FILLED,
            filled=decision.approved_quantity,
            occurred_at_ms=T0 + 10,
        )
    )
    assert _budget(reconciler, RiskScope.ACCOUNT).unprotected_risk_amount == 0
    failed = replace(
        plan,
        status=ProtectionStatus.FAILED,
        executable=False,
        updated_at_ms=T0 + 20,
    )
    reconciler.ingest(
        ProtectionPlanFact(
            fact_id="plan-failed",
            cursor=_cursor(reconciler, 2),
            reconciliation_id="protection-r6",
            plan=failed,
            occurred_at_ms=T0 + 20,
        )
    )

    account = _budget(reconciler, RiskScope.ACCOUNT)
    assert account.unprotected_risk_amount == account.position_risk_amount
    allocation = reconciler.result.protection.allocations[0]
    assert allocation.uncovered_quantity == decision.approved_quantity
    assert allocation.migrated_unprotected_risk_amount == decision.approved_risk_amount


def test_replacement_chain_moves_coverage_and_failure_action_can_halt():
    original = _active_plan(failure_action=ProtectionFailureAction.HALT)
    reconciler, placement = _reconciler_with_reservation(protection=original)
    reconciler.ingest(
        _order_fact(
            reconciler,
            placement,
            fact_id="fill-before-replace",
            sequence=1,
            fill_sequence=1,
            status=OrderLifecycleStatus.FILLED,
            filled=placement.decision.approved_quantity,
            occurred_at_ms=T0 + 10,
        )
    )
    replacement = _active_plan(
        plan_id="plan-b",
        replaces_plan_id=original.plan_id,
        replacement_sequence=1,
        failure_action=ProtectionFailureAction.HALT,
    )
    reconciler.ingest(
        ProtectionPlanFact(
            fact_id="replacement-active",
            cursor=_cursor(reconciler, 2),
            reconciliation_id="replace-r6",
            plan=replacement,
            occurred_at_ms=T0 + 20,
        )
    )
    assert reconciler.result.protection.effective_plan_ids == ("plan-b",)
    assert reconciler.result.protection.allocations[0].effective_plan_id == "plan-b"

    unknown = replace(
        replacement,
        status=ProtectionStatus.UNKNOWN,
        executable=False,
        updated_at_ms=T0 + 30,
    )
    reconciler.ingest(
        ProtectionPlanFact(
            fact_id="replacement-unknown",
            cursor=_cursor(reconciler, 3),
            reconciliation_id="replace-r6",
            plan=unknown,
            occurred_at_ms=T0 + 30,
        )
    )
    assert reconciler.result.protection.halt
    assert reconciler.result.protection.lock_new_risk


def test_canonical_checkpoint_round_trip_preserves_materialized_fingerprint():
    reconciler, placement = _reconciler_with_reservation()
    reconciler.ingest(
        _order_fact(
            reconciler,
            placement,
            fact_id="checkpoint-partial",
            sequence=1,
            fill_sequence=1,
            status=OrderLifecycleStatus.PARTIALLY_FILLED,
            filled=D("2"),
            occurred_at_ms=T0 + 10,
        )
    )
    restored = VenueRiskReconciler.restore(reconciler.checkpoint())
    assert restored.checkpoint() == reconciler.checkpoint()
    assert restored.fingerprint() == reconciler.fingerprint()
    assert ledger_checkpoint_fingerprint(restored.ledger) == ledger_checkpoint_fingerprint(
        reconciler.ledger
    )


def test_common_unprotected_gate_semantics_match_all_backends():
    decisions = []
    for backend in ExecutionBackend:
        reconciler, placement = _reconciler_with_reservation(
            suffix=backend.value.lower(),
            backend=backend,
        )
        decisions.append(
            (
                placement.decision.outcome,
                placement.decision.approved_quantity,
                placement.decision.approved_notional_amount,
                placement.decision.approved_risk_amount,
                bool(reconciler.ledger.reservations()),
            )
        )
    assert len(set(decisions)) == 1
