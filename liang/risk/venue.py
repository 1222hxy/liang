"""Adapter-neutral venue facts and deterministic R6 risk reconciliation.

The Gate owns approval and reservation.  Venue adapters own execution facts.
This module is the boundary between them: unordered pull/stream observations are
first normalized into comparable facts and only then materialized into a fresh
``RiskLedger``.  Re-materialization makes equivalent fact sets converge even
when delivery order differs or a fill arrives after a terminal order update.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Context, Decimal, ROUND_HALF_EVEN
from enum import Enum
from hashlib import sha256
import json
from threading import RLock
from typing import Any, Mapping

from .contracts import (
    ExposurePath,
    OrderLifecycleStatus,
    ProtectionFailureAction,
    ProtectionPlan,
    ProtectionStatus,
    RiskDecision,
    RiskReservation,
    RiskScope,
    RiskSnapshot,
)
from .errors import RiskLedgerConflict, RiskLedgerError
from .ledger import RiskLedger
from .ledger_events import ReservationEventType, RiskLedgerEvent
from .ledger_positions import PositionRiskUpdate, position_update_key
from .serialization import contract_from_dict, contract_to_dict


_DECIMAL_CONTEXT = Context(prec=34, rounding=ROUND_HALF_EVEN)
_TERMINAL_STATUSES = {
    OrderLifecycleStatus.FILLED,
    OrderLifecycleStatus.CANCELED,
    OrderLifecycleStatus.REJECTED,
    OrderLifecycleStatus.EXPIRED,
}
_VENUE_STATUSES = {
    OrderLifecycleStatus.ACCEPTED,
    OrderLifecycleStatus.WORKING,
    OrderLifecycleStatus.PARTIALLY_FILLED,
    OrderLifecycleStatus.FILLED,
    OrderLifecycleStatus.CANCELED,
    OrderLifecycleStatus.REJECTED,
    OrderLifecycleStatus.EXPIRED,
    OrderLifecycleStatus.UNKNOWN,
}


class VenueFactDisposition(str, Enum):
    APPLIED = "APPLIED"
    DUPLICATE = "DUPLICATE"
    STALE = "STALE"
    EVIDENCE_ONLY = "EVIDENCE_ONLY"


@dataclass(frozen=True, slots=True, order=True, kw_only=True)
class VenueCursor:
    """Comparable location within one adapter-neutral source stream."""

    source_id: str
    source_epoch: int
    source_sequence: int

    def __post_init__(self) -> None:
        _require_id(self.source_id, "source_id")
        if type(self.source_epoch) is not int or self.source_epoch < 0:
            raise ValueError("source_epoch must be a non-negative integer")
        if type(self.source_sequence) is not int or self.source_sequence < 0:
            raise ValueError("source_sequence must be a non-negative integer")

    @property
    def comparable_key(self) -> tuple[int, int]:
        return self.source_epoch, self.source_sequence


@dataclass(frozen=True, slots=True, kw_only=True)
class VenueOrderFact:
    fact_id: str
    cursor: VenueCursor
    reconciliation_id: str
    reservation_id: str
    engine_order_id: str
    status: OrderLifecycleStatus
    cumulative_filled_quantity: Decimal
    fill_sequence: int
    occurred_at_ms: int
    venue_order_id: str | None = None

    def __post_init__(self) -> None:
        for label, value in (
            ("fact_id", self.fact_id),
            ("reconciliation_id", self.reconciliation_id),
            ("reservation_id", self.reservation_id),
            ("engine_order_id", self.engine_order_id),
        ):
            _require_id(value, label)
        if not isinstance(self.cursor, VenueCursor):
            raise ValueError("cursor must be VenueCursor")
        if self.status not in _VENUE_STATUSES:
            raise ValueError("order fact must carry a venue-visible status")
        _require_nonnegative_decimal(
            self.cumulative_filled_quantity,
            "cumulative_filled_quantity",
        )
        if type(self.fill_sequence) is not int or self.fill_sequence < 0:
            raise ValueError("fill_sequence must be a non-negative integer")
        _require_timestamp(self.occurred_at_ms, "occurred_at_ms")
        if self.venue_order_id is not None:
            _require_id(self.venue_order_id, "venue_order_id")


@dataclass(frozen=True, slots=True, kw_only=True)
class VenuePositionFact:
    """One atomic account position snapshot and its included-fill watermark."""

    fact_id: str
    cursor: VenueCursor
    reconciliation_id: str
    fill_watermark: int
    updates: tuple[PositionRiskUpdate, ...]
    occurred_at_ms: int
    complete: bool = True

    def __post_init__(self) -> None:
        _require_id(self.fact_id, "fact_id")
        _require_id(self.reconciliation_id, "reconciliation_id")
        if not isinstance(self.cursor, VenueCursor):
            raise ValueError("cursor must be VenueCursor")
        if type(self.fill_watermark) is not int or self.fill_watermark < 0:
            raise ValueError("fill_watermark must be a non-negative integer")
        if not isinstance(self.updates, tuple) or not self.updates:
            raise ValueError("position fact updates must be a non-empty tuple")
        if any(not isinstance(item, PositionRiskUpdate) for item in self.updates):
            raise ValueError("position fact contains an invalid update")
        keys = tuple(position_update_key(item) for item in self.updates)
        if len(set(keys)) != len(keys):
            raise ValueError("position fact update keys must be unique")
        _require_timestamp(self.occurred_at_ms, "occurred_at_ms")
        if type(self.complete) is not bool:
            raise ValueError("complete must be bool")


@dataclass(frozen=True, slots=True, kw_only=True)
class ProtectionPlanFact:
    fact_id: str
    cursor: VenueCursor
    reconciliation_id: str
    plan: ProtectionPlan
    occurred_at_ms: int

    def __post_init__(self) -> None:
        _require_id(self.fact_id, "fact_id")
        _require_id(self.reconciliation_id, "reconciliation_id")
        if not isinstance(self.cursor, VenueCursor):
            raise ValueError("cursor must be VenueCursor")
        if not isinstance(self.plan, ProtectionPlan):
            raise ValueError("plan must be ProtectionPlan")
        _require_timestamp(self.occurred_at_ms, "occurred_at_ms")


@dataclass(frozen=True, slots=True, kw_only=True)
class ProtectionAllocation:
    reservation_id: str
    requested_quantity: Decimal
    covered_quantity: Decimal
    uncovered_quantity: Decimal
    effective_plan_id: str | None
    migrated_unprotected_risk_amount: Decimal
    failure_action: ProtectionFailureAction | None


@dataclass(frozen=True, slots=True, kw_only=True)
class ProtectionReconciliation:
    allocations: tuple[ProtectionAllocation, ...]
    effective_plan_ids: tuple[str, ...]
    lock_new_risk: bool
    halt: bool
    reason_codes: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class VenueReconciliationResult:
    ledger: RiskLedger
    protection: ProtectionReconciliation
    latest_cursor: VenueCursor | None
    reconciliation_id: str | None
    reconciliation_complete: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class _RegisteredReservation:
    decision: RiskDecision
    engine_order_id: str
    protection_plan: ProtectionPlan | None


@dataclass(frozen=True, slots=True, kw_only=True)
class _CanonicalOrder:
    reservation_id: str
    engine_order_id: str
    status: OrderLifecycleStatus
    cumulative_filled_quantity: Decimal
    fill_cursor: tuple[int, int]
    occurred_at_ms: int
    fingerprint: str


class VenueRiskReconciler:
    """Canonical materializer for one account and one venue source stream."""

    def __init__(self, source_snapshot: RiskSnapshot, *, source_id: str):
        if not isinstance(source_snapshot, RiskSnapshot):
            raise RiskLedgerError("source_snapshot must be RiskSnapshot")
        _require_id(source_id, "source_id")
        self._source_snapshot = source_snapshot
        self._source_id = source_id
        self._registrations: dict[str, _RegisteredReservation] = {}
        self._facts: dict[str, VenueOrderFact | VenuePositionFact | ProtectionPlanFact] = {}
        self._order_cursor_keys: dict[tuple[str, int, int], str] = {}
        self._protection_cursor_keys: dict[tuple[str, int, int], str] = {}
        self._ledger = RiskLedger(source_snapshot)
        self._result = VenueReconciliationResult(
            ledger=self._ledger,
            protection=_empty_protection_reconciliation(),
            latest_cursor=None,
            reconciliation_id=source_snapshot.reconciliation_id,
            reconciliation_complete=source_snapshot.account.is_reconciled,
        )
        self._lock = RLock()

    @property
    def source_snapshot(self) -> RiskSnapshot:
        return self._source_snapshot

    @property
    def source_id(self) -> str:
        return self._source_id

    @property
    def ledger(self) -> RiskLedger:
        with self._lock:
            return self._ledger

    @property
    def result(self) -> VenueReconciliationResult:
        with self._lock:
            return self._result

    def facts(self) -> tuple[VenueOrderFact | VenuePositionFact | ProtectionPlanFact, ...]:
        with self._lock:
            return tuple(self._facts[key] for key in sorted(self._facts))

    def registrations(self) -> tuple[_RegisteredReservation, ...]:
        with self._lock:
            return tuple(self._registrations[key] for key in sorted(self._registrations))

    def register_reservation(
        self,
        event: RiskLedgerEvent,
        *,
        protection_plan: ProtectionPlan | None = None,
    ) -> VenueReconciliationResult:
        """Capture a Gate reservation before any venue acknowledgement is applied."""
        if not isinstance(event, RiskLedgerEvent) or event.event_type is not ReservationEventType.RESERVED:
            raise RiskLedgerError("register_reservation requires a RESERVED ledger event")
        if event.decision is None:
            raise RiskLedgerError("reservation event is missing its decision")
        decision = event.decision
        if decision.exposure_path is ExposurePath.PROTECTED:
            if (
                protection_plan is None
                or protection_plan.plan_id != decision.protection_plan_id
                or not protection_plan.qualifies_for_protected_path
            ):
                raise RiskLedgerError(
                    "protected reservation requires its qualifying ProtectionPlan"
                )
        elif protection_plan is not None:
            raise RiskLedgerError("unprotected reservation cannot register a protection plan")
        registration = _RegisteredReservation(
            decision=decision,
            engine_order_id=event.reservation_after.engine_order_id,
            protection_plan=protection_plan,
        )
        reservation_id = event.reservation_after.reservation_id
        with self._lock:
            existing = self._registrations.get(reservation_id)
            if existing is not None and existing != registration:
                raise RiskLedgerConflict(f"reservation registration collision: {reservation_id}")
            self._registrations[reservation_id] = registration
            if protection_plan is not None:
                initial = ProtectionPlanFact(
                    fact_id=f"gate-plan:{protection_plan.plan_id}:{protection_plan.updated_at_ms}",
                    cursor=VenueCursor(
                        source_id=self._source_id,
                        source_epoch=self._source_snapshot.recovery_epoch,
                        source_sequence=0,
                    ),
                    reconciliation_id=(
                        self._source_snapshot.reconciliation_id or "gate-reservation"
                    ),
                    plan=protection_plan,
                    occurred_at_ms=max(
                        event.occurred_at_ms,
                        protection_plan.updated_at_ms,
                    ),
                )
                self._facts.setdefault(initial.fact_id, initial)
            self._rematerialize()
            return self._result

    def ingest(
        self,
        fact: VenueOrderFact | VenuePositionFact | ProtectionPlanFact,
    ) -> VenueFactDisposition:
        if not isinstance(fact, (VenueOrderFact, VenuePositionFact, ProtectionPlanFact)):
            raise RiskLedgerError("unsupported venue fact")
        if fact.cursor.source_id != self._source_id:
            raise RiskLedgerConflict("venue fact belongs to a different source stream")
        with self._lock:
            existing = self._facts.get(fact.fact_id)
            if existing is not None:
                if existing == fact:
                    return VenueFactDisposition.DUPLICATE
                raise RiskLedgerConflict(f"venue fact_id collision: {fact.fact_id}")
            self._validate_cursor_collision(fact)
            self._facts[fact.fact_id] = fact
            self._rematerialize()
            if isinstance(fact, VenuePositionFact) and not fact.complete:
                return VenueFactDisposition.EVIDENCE_ONLY
            if self._fact_is_stale(fact):
                return VenueFactDisposition.STALE
            return VenueFactDisposition.APPLIED

    def checkpoint(self) -> str:
        with self._lock:
            payload = {
                "schema": "liang.risk.venue-reconciliation",
                "schema_version": 1,
                "source_id": self._source_id,
                "source_snapshot": contract_to_dict(self._source_snapshot),
                "registrations": [
                    _registration_to_dict(self._registrations[key])
                    for key in sorted(self._registrations)
                ],
                "facts": [
                    _fact_to_dict(self._facts[key])
                    for key in sorted(self._facts)
                ],
            }
            return json.dumps(
                payload,
                allow_nan=False,
                ensure_ascii=True,
                sort_keys=True,
                separators=(",", ":"),
            )

    def fingerprint(self) -> str:
        return sha256(self.checkpoint().encode("utf-8")).hexdigest()

    @classmethod
    def restore(cls, text: str) -> "VenueRiskReconciler":
        if type(text) is not str:
            raise RiskLedgerError("venue checkpoint must be text")
        try:
            payload = json.loads(
                text,
                object_pairs_hook=_reject_duplicate_keys,
                parse_constant=_reject_non_finite_constant,
            )
        except (json.JSONDecodeError, ValueError) as exc:
            raise RiskLedgerError(f"invalid venue checkpoint JSON: {exc}") from exc
        if not isinstance(payload, Mapping):
            raise RiskLedgerError("venue checkpoint must be an object")
        _require_exact_keys(
            payload,
            {"schema", "schema_version", "source_id", "source_snapshot", "registrations", "facts"},
            "venue checkpoint",
        )
        if payload["schema"] != "liang.risk.venue-reconciliation" or payload["schema_version"] != 1:
            raise RiskLedgerError("unsupported venue checkpoint schema or version")
        try:
            snapshot = contract_from_dict(payload["source_snapshot"], RiskSnapshot)
            assert isinstance(snapshot, RiskSnapshot)
            reconciler = cls(snapshot, source_id=str(payload["source_id"]))
            registrations = payload["registrations"]
            facts = payload["facts"]
            if not isinstance(registrations, list) or not isinstance(facts, list):
                raise RiskLedgerError("venue checkpoint arrays are invalid")
            with reconciler._lock:
                for raw in registrations:
                    registration = _registration_from_dict(raw)
                    reservation_id = registration.decision.reservation_id
                    assert reservation_id is not None
                    if reservation_id in reconciler._registrations:
                        raise RiskLedgerConflict("duplicate venue checkpoint reservation")
                    reconciler._registrations[reservation_id] = registration
                for raw in facts:
                    fact = _fact_from_dict(raw)
                    if fact.fact_id in reconciler._facts:
                        raise RiskLedgerConflict("duplicate venue checkpoint fact")
                    reconciler._validate_cursor_collision(fact)
                    reconciler._facts[fact.fact_id] = fact
                reconciler._rematerialize()
            return reconciler
        except (TypeError, ValueError) as exc:
            if isinstance(exc, RiskLedgerError):
                raise
            raise RiskLedgerError(f"invalid venue checkpoint contract: {exc}") from exc

    def _validate_cursor_collision(
        self,
        fact: VenueOrderFact | VenuePositionFact | ProtectionPlanFact,
    ) -> None:
        if isinstance(fact, VenueOrderFact):
            key = (
                fact.reservation_id,
                fact.cursor.source_epoch,
                fact.cursor.source_sequence,
            )
            existing = self._order_cursor_keys.get(key)
            if existing is not None and existing != fact.fact_id:
                raise RiskLedgerConflict("conflicting order facts share one source cursor")
            self._order_cursor_keys[key] = fact.fact_id
        elif isinstance(fact, ProtectionPlanFact):
            key = (
                fact.plan.plan_id,
                fact.cursor.source_epoch,
                fact.cursor.source_sequence,
            )
            existing = self._protection_cursor_keys.get(key)
            if existing is not None and existing != fact.fact_id:
                raise RiskLedgerConflict("conflicting protection facts share one source cursor")
            self._protection_cursor_keys[key] = fact.fact_id

    def _fact_is_stale(
        self,
        fact: VenueOrderFact | VenuePositionFact | ProtectionPlanFact,
    ) -> bool:
        if isinstance(fact, VenuePositionFact):
            latest = _latest_complete_position(self._facts.values())
            return latest is not None and latest.fact_id != fact.fact_id
        if isinstance(fact, VenueOrderFact):
            latest_key = max(
                item.cursor.comparable_key
                for item in self._facts.values()
                if isinstance(item, VenueOrderFact)
                and item.reservation_id == fact.reservation_id
            )
            return fact.cursor.comparable_key < latest_key
        latest_key = max(
            item.cursor.comparable_key
            for item in self._facts.values()
            if isinstance(item, ProtectionPlanFact)
            and item.plan.plan_id == fact.plan.plan_id
        )
        return fact.cursor.comparable_key < latest_key

    def _rematerialize(self) -> None:
        ledger = RiskLedger(self._source_snapshot)
        current_time = self._source_snapshot.generated_at_ms
        for reservation_id in sorted(self._registrations):
            registration = self._registrations[reservation_id]
            decision = registration.decision
            current_time = max(current_time, decision.decided_at_ms)
            ledger.reserve(
                decision,
                engine_order_id=registration.engine_order_id,
                event_id=f"venue-reserve:{reservation_id}",
                occurred_at_ms=current_time,
            )

        canonical_orders = _canonical_orders(
            self._registrations,
            self._facts.values(),
        )
        latest_observed_position = _latest_position(self._facts.values())
        latest_position = _latest_complete_position(self._facts.values())
        watermark = (
            None
            if latest_position is None
            else (latest_position.cursor.source_epoch, latest_position.fill_watermark)
        )
        before_position = tuple(
            item
            for item in canonical_orders
            if watermark is not None and item.fill_cursor <= watermark
        )
        after_position = tuple(
            item
            for item in canonical_orders
            if watermark is None or item.fill_cursor > watermark
        )
        for item in before_position:
            current_time = _apply_order(ledger, item, current_time)
        if latest_position is not None:
            current_time = max(current_time, latest_position.occurred_at_ms)
            ledger.reconcile_position_risk(
                event_id=f"venue-position:{latest_position.fact_id}",
                source_version=(
                    f"{self._source_id}:{latest_position.cursor.source_epoch}:"
                    f"{latest_position.cursor.source_sequence}:"
                    f"{latest_position.fill_watermark}"
                ),
                updates=latest_position.updates,
                occurred_at_ms=current_time,
            )
        for item in after_position:
            current_time = _apply_order(ledger, item, current_time)

        protection = _reconcile_protection(
            ledger,
            self._registrations,
            self._facts.values(),
        )
        if any(
            item.migrated_unprotected_risk_amount > 0
            for item in protection.allocations
        ):
            current_time += 1
            updates = _protection_position_updates(ledger, protection)
            ledger.reconcile_position_risk(
                event_id=f"venue-protection:{_protection_fingerprint(protection)}",
                source_version=f"protection:{_protection_fingerprint(protection)}",
                updates=updates,
                occurred_at_ms=current_time,
            )

        latest_cursor = _latest_cursor(self._facts.values())
        self._ledger = ledger
        self._result = VenueReconciliationResult(
            ledger=ledger,
            protection=protection,
            latest_cursor=latest_cursor,
            reconciliation_id=(
                latest_observed_position.reconciliation_id
                if latest_observed_position is not None
                else self._source_snapshot.reconciliation_id
            ),
            reconciliation_complete=(
                latest_observed_position.complete
                if latest_observed_position is not None
                else self._source_snapshot.account.is_reconciled
            ),
        )


def _canonical_orders(
    registrations: Mapping[str, _RegisteredReservation],
    facts: Any,
) -> tuple[_CanonicalOrder, ...]:
    grouped: dict[str, list[VenueOrderFact]] = {}
    for fact in facts:
        if isinstance(fact, VenueOrderFact):
            registration = registrations.get(fact.reservation_id)
            if registration is None:
                continue
            if registration.engine_order_id != fact.engine_order_id:
                raise RiskLedgerConflict("venue order fact engine_order_id mismatch")
            grouped.setdefault(fact.reservation_id, []).append(fact)
    result: list[_CanonicalOrder] = []
    for reservation_id, rows in grouped.items():
        registration = registrations[reservation_id]
        approved = registration.decision.approved_quantity
        cumulative = max(row.cumulative_filled_quantity for row in rows)
        if cumulative > approved:
            raise RiskLedgerConflict("venue cumulative fill exceeds approved quantity")
        latest = max(rows, key=lambda row: (*row.cursor.comparable_key, row.fact_id))
        terminals = [row for row in rows if row.status in _TERMINAL_STATUSES]
        terminal = (
            max(terminals, key=lambda row: (*row.cursor.comparable_key, row.fact_id))
            if terminals
            else None
        )
        if cumulative == approved:
            status = OrderLifecycleStatus.FILLED
        elif terminal is not None:
            status = terminal.status
        elif cumulative > 0:
            status = OrderLifecycleStatus.PARTIALLY_FILLED
        else:
            status = latest.status
        fill_rows = [
            row for row in rows
            if row.cumulative_filled_quantity == cumulative
        ]
        fill_row = max(
            fill_rows,
            key=lambda row: (
                row.cursor.source_epoch,
                row.fill_sequence,
                row.cursor.source_sequence,
                row.fact_id,
            ),
        )
        normalized = {
            "reservation_id": reservation_id,
            "engine_order_id": registration.engine_order_id,
            "status": status.value,
            "cumulative_filled_quantity": _decimal_text(cumulative),
            "fill_cursor": [fill_row.cursor.source_epoch, fill_row.fill_sequence],
        }
        fingerprint = sha256(
            json.dumps(normalized, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()[:20]
        result.append(
            _CanonicalOrder(
                reservation_id=reservation_id,
                engine_order_id=registration.engine_order_id,
                status=status,
                cumulative_filled_quantity=cumulative,
                fill_cursor=(fill_row.cursor.source_epoch, fill_row.fill_sequence),
                occurred_at_ms=max(row.occurred_at_ms for row in rows),
                fingerprint=fingerprint,
            )
        )
    return tuple(sorted(result, key=lambda item: item.reservation_id))


def _apply_order(
    ledger: RiskLedger,
    order: _CanonicalOrder,
    current_time: int,
) -> int:
    occurred_at_ms = max(current_time, order.occurred_at_ms)
    ledger.record_order_state(
        reservation_id=order.reservation_id,
        event_id=f"venue-order:{order.reservation_id}:{order.fingerprint}",
        order_status=order.status,
        cumulative_filled_quantity=order.cumulative_filled_quantity,
        occurred_at_ms=occurred_at_ms,
    )
    return occurred_at_ms


def _latest_complete_position(facts: Any) -> VenuePositionFact | None:
    candidates = [
        fact for fact in facts
        if isinstance(fact, VenuePositionFact) and fact.complete
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda fact: (*fact.cursor.comparable_key, fact.fact_id))


def _latest_position(facts: Any) -> VenuePositionFact | None:
    candidates = [fact for fact in facts if isinstance(fact, VenuePositionFact)]
    if not candidates:
        return None
    return max(candidates, key=lambda fact: (*fact.cursor.comparable_key, fact.fact_id))


def _latest_cursor(facts: Any) -> VenueCursor | None:
    candidates = [fact.cursor for fact in facts]
    if not candidates:
        return None
    return max(candidates, key=lambda cursor: cursor.comparable_key)


def _reconcile_protection(
    ledger: RiskLedger,
    registrations: Mapping[str, _RegisteredReservation],
    facts: Any,
) -> ProtectionReconciliation:
    latest_plans: dict[str, ProtectionPlan] = {}
    latest_keys: dict[str, tuple[int, int, str]] = {}
    for registration in registrations.values():
        plan = registration.protection_plan
        if plan is not None:
            latest_plans[plan.plan_id] = plan
            latest_keys[plan.plan_id] = (-1, -1, plan.plan_id)
    for fact in facts:
        if not isinstance(fact, ProtectionPlanFact):
            continue
        key = (*fact.cursor.comparable_key, fact.fact_id)
        if key > latest_keys.get(fact.plan.plan_id, (-1, -1, "")):
            latest_keys[fact.plan.plan_id] = key
            latest_plans[fact.plan.plan_id] = fact.plan
    roots = _protection_roots(latest_plans)
    chains: dict[str, list[ProtectionPlan]] = {}
    for plan in latest_plans.values():
        chains.setdefault(roots[plan.plan_id], []).append(plan)
    for plans in chains.values():
        plans.sort(key=lambda plan: (plan.replacement_sequence, plan.plan_id))

    reservations = {item.reservation_id: item for item in ledger.reservations()}
    chain_reservations: dict[str, list[tuple[_RegisteredReservation, RiskReservation]]] = {}
    allocations: list[ProtectionAllocation] = []
    for reservation_id, registration in registrations.items():
        if registration.decision.exposure_path is not ExposurePath.PROTECTED:
            continue
        reservation = reservations[reservation_id]
        plan_id = registration.decision.protection_plan_id
        assert plan_id is not None
        root = roots.get(plan_id, plan_id)
        chain_reservations.setdefault(root, []).append((registration, reservation))

    effective_ids: list[str] = []
    reason_codes: set[str] = set()
    lock_new_risk = False
    halt = False
    for root in sorted(chain_reservations):
        plans = chains.get(root, [])
        latest = plans[-1] if plans else None
        active = _effective_plan(plans)
        if active is not None:
            effective_ids.append(active.plan_id)
            remaining_coverage = active.covered_quantity
            failure_action = active.failure_action
        else:
            remaining_coverage = Decimal(0)
            failure_action = (
                latest.failure_action
                if latest is not None
                else ProtectionFailureAction.MARK_UNPROTECTED
            )
        for registration, reservation in sorted(
            chain_reservations[root],
            key=lambda item: item[1].reservation_id,
        ):
            requested = reservation.filled_quantity
            covered = min(requested, remaining_coverage)
            remaining_coverage = max(
                _DECIMAL_CONTEXT.subtract(remaining_coverage, covered),
                Decimal(0),
            )
            uncovered = _DECIMAL_CONTEXT.subtract(requested, covered)
            migrated = Decimal(0)
            action: ProtectionFailureAction | None = None
            if uncovered > 0:
                action = failure_action
                reason_codes.add("risk.protection.coverage_lost")
                if action is ProtectionFailureAction.MARK_UNPROTECTED:
                    migrated = _proportional_amount(
                        reservation.converted_risk_amount,
                        uncovered,
                        requested,
                    )
                elif action is ProtectionFailureAction.LOCK_NEW_RISK:
                    lock_new_risk = True
                elif action is ProtectionFailureAction.HALT:
                    halt = True
                    lock_new_risk = True
            allocations.append(
                ProtectionAllocation(
                    reservation_id=reservation.reservation_id,
                    requested_quantity=requested,
                    covered_quantity=covered,
                    uncovered_quantity=uncovered,
                    effective_plan_id=active.plan_id if active is not None else None,
                    migrated_unprotected_risk_amount=migrated,
                    failure_action=action,
                )
            )
    return ProtectionReconciliation(
        allocations=tuple(sorted(allocations, key=lambda item: item.reservation_id)),
        effective_plan_ids=tuple(sorted(effective_ids)),
        lock_new_risk=lock_new_risk,
        halt=halt,
        reason_codes=tuple(sorted(reason_codes)),
    )


def _protection_roots(plans: Mapping[str, ProtectionPlan]) -> dict[str, str]:
    roots: dict[str, str] = {}
    for plan_id in sorted(plans):
        seen: set[str] = set()
        current = plan_id
        while True:
            if current in seen:
                raise RiskLedgerConflict("ProtectionPlan replacement cycle")
            seen.add(current)
            plan = plans.get(current)
            if plan is None or plan.replaces_plan_id is None:
                root = current
                break
            parent = plans.get(plan.replaces_plan_id)
            if parent is None:
                raise RiskLedgerConflict("ProtectionPlan replacement parent is missing")
            if plan.replacement_sequence <= parent.replacement_sequence:
                raise RiskLedgerConflict("ProtectionPlan replacement sequence did not advance")
            current = parent.plan_id
        for item in seen:
            roots[item] = root
    return roots


def _effective_plan(plans: list[ProtectionPlan]) -> ProtectionPlan | None:
    if not plans:
        return None
    latest = plans[-1]
    if latest.status is ProtectionStatus.ACTIVE and latest.qualifies_for_protected_path:
        return latest
    if latest.status in {ProtectionStatus.PROPOSED, ProtectionStatus.SUBMITTING}:
        prior = [
            plan for plan in plans[:-1]
            if plan.status is ProtectionStatus.ACTIVE and plan.qualifies_for_protected_path
        ]
        return prior[-1] if prior else None
    return None


def _protection_position_updates(
    ledger: RiskLedger,
    protection: ProtectionReconciliation,
) -> tuple[PositionRiskUpdate, ...]:
    migrated_by_reservation = {
        item.reservation_id: item.migrated_unprotected_risk_amount
        for item in protection.allocations
        if item.migrated_unprotected_risk_amount > 0
    }
    reservations = {item.reservation_id: item for item in ledger.reservations()}
    decisions = {
        event.reservation_after.reservation_id: event.decision
        for event in ledger.events()
        if isinstance(event, RiskLedgerEvent)
        and event.event_type is ReservationEventType.RESERVED
        and event.decision is not None
    }
    updates: list[PositionRiskUpdate] = []
    for budget in ledger.budget_snapshots():
        if budget.scope is RiskScope.ORDER:
            continue
        matching = [
            reservation
            for reservation in reservations.values()
            if _budget_matches_reservation(budget, reservation)
        ]
        held_unprotected = sum(
            (
                reservation.held_risk_amount
                for reservation in matching
                if reservation.exposure_path is ExposurePath.UNPROTECTED
            ),
            Decimal(0),
        )
        pending_notional = sum(
            (
                _pending_notional_for(
                    reservation,
                    decisions[reservation.reservation_id],
                )
                for reservation in matching
            ),
            Decimal(0),
        )
        migrated = sum(
            (
                amount
                for reservation_id, amount in migrated_by_reservation.items()
                if _budget_matches_reservation(budget, reservations[reservation_id])
            ),
            Decimal(0),
        )
        updates.append(
            PositionRiskUpdate(
                scope=budget.scope,
                account_id=budget.account_id,
                strategy_id=budget.strategy_id,
                symbol=budget.symbol,
                position_risk_amount=budget.position_risk_amount,
                unprotected_position_risk_amount=min(
                    budget.position_risk_amount,
                    max(
                        _DECIMAL_CONTEXT.subtract(
                            budget.unprotected_risk_amount,
                            held_unprotected,
                        ),
                        Decimal(0),
                    ) + migrated,
                ),
                gross_position_notional_amount=max(
                    _DECIMAL_CONTEXT.subtract(
                        budget.gross_notional_amount,
                        pending_notional,
                    ),
                    Decimal(0),
                ),
            )
        )
    return tuple(sorted(updates, key=position_update_key))


def _budget_matches_reservation(budget: Any, reservation: RiskReservation) -> bool:
    if budget.account_id != reservation.account_id:
        return False
    if budget.scope is RiskScope.ACCOUNT:
        return True
    if budget.scope is RiskScope.STRATEGY:
        return budget.strategy_id == reservation.strategy_id
    if budget.scope is RiskScope.SYMBOL:
        return (
            budget.symbol == reservation.symbol
            and budget.strategy_id in {None, reservation.strategy_id}
        )
    return False


def _pending_notional_for(
    reservation: RiskReservation,
    decision: RiskDecision,
) -> Decimal:
    active_quantity = _DECIMAL_CONTEXT.subtract(
        reservation.approved_quantity,
        reservation.released_quantity,
    )
    if active_quantity <= reservation.filled_quantity:
        return Decimal(0)
    pending_quantity = _DECIMAL_CONTEXT.subtract(
        active_quantity,
        reservation.filled_quantity,
    )
    return _proportional_amount(
        decision.approved_notional_amount,
        pending_quantity,
        reservation.approved_quantity,
    )


def _proportional_amount(
    total: Decimal,
    part: Decimal,
    whole: Decimal,
) -> Decimal:
    if total == 0 or part == 0 or whole == 0:
        return Decimal(0)
    if part == whole:
        return total
    return _DECIMAL_CONTEXT.multiply(total, _DECIMAL_CONTEXT.divide(part, whole))


def _protection_fingerprint(value: ProtectionReconciliation) -> str:
    payload = {
        "allocations": [
            {
                "reservation_id": item.reservation_id,
                "covered": _decimal_text(item.covered_quantity),
                "uncovered": _decimal_text(item.uncovered_quantity),
                "migrated": _decimal_text(item.migrated_unprotected_risk_amount),
                "effective_plan_id": item.effective_plan_id,
                "failure_action": (
                    item.failure_action.value if item.failure_action is not None else None
                ),
            }
            for item in value.allocations
        ],
        "effective_plan_ids": list(value.effective_plan_ids),
        "lock_new_risk": value.lock_new_risk,
        "halt": value.halt,
    }
    return sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:20]


def _empty_protection_reconciliation() -> ProtectionReconciliation:
    return ProtectionReconciliation(
        allocations=(),
        effective_plan_ids=(),
        lock_new_risk=False,
        halt=False,
        reason_codes=(),
    )


def _registration_to_dict(value: _RegisteredReservation) -> dict[str, Any]:
    return {
        "decision": contract_to_dict(value.decision),
        "engine_order_id": value.engine_order_id,
        "protection_plan": (
            contract_to_dict(value.protection_plan)
            if value.protection_plan is not None
            else None
        ),
    }


def _registration_from_dict(value: Any) -> _RegisteredReservation:
    if not isinstance(value, Mapping):
        raise RiskLedgerError("venue registration must be an object")
    _require_exact_keys(
        value,
        {"decision", "engine_order_id", "protection_plan"},
        "venue registration",
    )
    decision = contract_from_dict(value["decision"], RiskDecision)
    plan = (
        contract_from_dict(value["protection_plan"], ProtectionPlan)
        if value["protection_plan"] is not None
        else None
    )
    assert isinstance(decision, RiskDecision)
    assert plan is None or isinstance(plan, ProtectionPlan)
    return _RegisteredReservation(
        decision=decision,
        engine_order_id=str(value["engine_order_id"]),
        protection_plan=plan,
    )


def _fact_to_dict(
    fact: VenueOrderFact | VenuePositionFact | ProtectionPlanFact,
) -> dict[str, Any]:
    common = {
        "fact_id": fact.fact_id,
        "cursor": {
            "source_id": fact.cursor.source_id,
            "source_epoch": fact.cursor.source_epoch,
            "source_sequence": fact.cursor.source_sequence,
        },
        "reconciliation_id": fact.reconciliation_id,
        "occurred_at_ms": fact.occurred_at_ms,
    }
    if isinstance(fact, VenueOrderFact):
        return {
            **common,
            "fact_type": "order",
            "reservation_id": fact.reservation_id,
            "engine_order_id": fact.engine_order_id,
            "venue_order_id": fact.venue_order_id,
            "status": fact.status.value,
            "cumulative_filled_quantity": _decimal_text(
                fact.cumulative_filled_quantity
            ),
            "fill_sequence": fact.fill_sequence,
        }
    if isinstance(fact, VenuePositionFact):
        return {
            **common,
            "fact_type": "position",
            "fill_watermark": fact.fill_watermark,
            "updates": [_position_update_to_dict(item) for item in fact.updates],
            "complete": fact.complete,
        }
    return {
        **common,
        "fact_type": "protection",
        "plan": contract_to_dict(fact.plan),
    }


def _fact_from_dict(value: Any) -> VenueOrderFact | VenuePositionFact | ProtectionPlanFact:
    if not isinstance(value, Mapping):
        raise RiskLedgerError("venue fact must be an object")
    fact_type = value.get("fact_type")
    cursor = _cursor_from_dict(value.get("cursor"))
    common = {
        "fact_id": str(value.get("fact_id")),
        "cursor": cursor,
        "reconciliation_id": str(value.get("reconciliation_id")),
        "occurred_at_ms": value.get("occurred_at_ms"),
    }
    if fact_type == "order":
        expected = {
            "fact_type", "fact_id", "cursor", "reconciliation_id", "reservation_id",
            "engine_order_id", "venue_order_id", "status", "cumulative_filled_quantity",
            "fill_sequence", "occurred_at_ms",
        }
        _require_exact_keys(value, expected, "venue order fact")
        return VenueOrderFact(
            **common,
            reservation_id=str(value["reservation_id"]),
            engine_order_id=str(value["engine_order_id"]),
            venue_order_id=(
                str(value["venue_order_id"])
                if value["venue_order_id"] is not None
                else None
            ),
            status=OrderLifecycleStatus(str(value["status"])),
            cumulative_filled_quantity=_decimal_from_text(
                value["cumulative_filled_quantity"],
                "cumulative_filled_quantity",
            ),
            fill_sequence=value["fill_sequence"],
        )
    if fact_type == "position":
        expected = {
            "fact_type", "fact_id", "cursor", "reconciliation_id", "fill_watermark",
            "updates", "occurred_at_ms", "complete",
        }
        _require_exact_keys(value, expected, "venue position fact")
        if not isinstance(value["updates"], list):
            raise RiskLedgerError("venue position updates must be an array")
        return VenuePositionFact(
            **common,
            fill_watermark=value["fill_watermark"],
            updates=tuple(_position_update_from_dict(item) for item in value["updates"]),
            complete=value["complete"],
        )
    if fact_type == "protection":
        expected = {
            "fact_type", "fact_id", "cursor", "reconciliation_id", "plan", "occurred_at_ms",
        }
        _require_exact_keys(value, expected, "venue protection fact")
        plan = contract_from_dict(value["plan"], ProtectionPlan)
        assert isinstance(plan, ProtectionPlan)
        return ProtectionPlanFact(**common, plan=plan)
    raise RiskLedgerError("unknown venue fact type")


def _cursor_from_dict(value: Any) -> VenueCursor:
    if not isinstance(value, Mapping):
        raise RiskLedgerError("venue cursor must be an object")
    _require_exact_keys(
        value,
        {"source_id", "source_epoch", "source_sequence"},
        "venue cursor",
    )
    return VenueCursor(
        source_id=str(value["source_id"]),
        source_epoch=value["source_epoch"],
        source_sequence=value["source_sequence"],
    )


def _position_update_to_dict(value: PositionRiskUpdate) -> dict[str, Any]:
    return {
        "scope": value.scope.value,
        "account_id": value.account_id,
        "strategy_id": value.strategy_id,
        "symbol": value.symbol,
        "position_risk_amount": _decimal_text(value.position_risk_amount),
        "unprotected_position_risk_amount": _decimal_text(
            value.unprotected_position_risk_amount
        ),
        "gross_position_notional_amount": _decimal_text(
            value.gross_position_notional_amount
        ),
    }


def _position_update_from_dict(value: Any) -> PositionRiskUpdate:
    if not isinstance(value, Mapping):
        raise RiskLedgerError("venue position update must be an object")
    _require_exact_keys(
        value,
        {
            "scope", "account_id", "strategy_id", "symbol", "position_risk_amount",
            "unprotected_position_risk_amount", "gross_position_notional_amount",
        },
        "venue position update",
    )
    return PositionRiskUpdate(
        scope=RiskScope(str(value["scope"])),
        account_id=str(value["account_id"]),
        strategy_id=(str(value["strategy_id"]) if value["strategy_id"] is not None else None),
        symbol=(str(value["symbol"]) if value["symbol"] is not None else None),
        position_risk_amount=_decimal_from_text(
            value["position_risk_amount"], "position_risk_amount"
        ),
        unprotected_position_risk_amount=_decimal_from_text(
            value["unprotected_position_risk_amount"],
            "unprotected_position_risk_amount",
        ),
        gross_position_notional_amount=_decimal_from_text(
            value["gross_position_notional_amount"],
            "gross_position_notional_amount",
        ),
    )


def _decimal_text(value: Decimal) -> str:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise RiskLedgerError("venue Decimal values must be finite")
    if value == 0:
        return "0"
    rendered = format(value, "f")
    return rendered.rstrip("0").rstrip(".") if "." in rendered else rendered


def _decimal_from_text(value: Any, label: str) -> Decimal:
    if type(value) is not str:
        raise RiskLedgerError(f"{label} must be a Decimal string")
    try:
        parsed = Decimal(value)
    except Exception as exc:  # Decimal exposes several context-specific exceptions
        raise RiskLedgerError(f"{label} is not a Decimal") from exc
    if not parsed.is_finite():
        raise RiskLedgerError(f"{label} must be finite")
    return parsed


def _require_nonnegative_decimal(value: Decimal, label: str) -> None:
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
        raise ValueError(f"{label} must be a non-negative finite Decimal")


def _require_timestamp(value: int, label: str) -> None:
    if type(value) is not int or value < 0:
        raise ValueError(f"{label} must be a non-negative UTC epoch millisecond")


def _require_id(value: str, label: str) -> None:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError(f"{label} must be a non-empty trimmed string")


def _require_exact_keys(
    value: Mapping[str, Any],
    expected: set[str],
    label: str,
) -> None:
    actual = set(value)
    if actual != expected:
        raise RiskLedgerError(
            f"{label} fields differ: missing={sorted(expected - actual)}, "
            f"extra={sorted(actual - expected)}"
        )


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _reject_non_finite_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON number is not allowed: {value}")


__all__ = [
    "ProtectionAllocation",
    "ProtectionPlanFact",
    "ProtectionReconciliation",
    "VenueCursor",
    "VenueFactDisposition",
    "VenueOrderFact",
    "VenuePositionFact",
    "VenueReconciliationResult",
    "VenueRiskReconciler",
]
