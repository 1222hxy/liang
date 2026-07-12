"""Pure reservation events and order-state transitions for the R2 ledger."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Context, Decimal, ROUND_HALF_EVEN
from enum import Enum

from .contracts import (
    OrderLifecycleStatus,
    ReservationStatus,
    RiskDecision,
    RiskReservation,
)
from .errors import RiskLedgerConflict, RiskLedgerError


_DECIMAL_CONTEXT = Context(prec=34, rounding=ROUND_HALF_EVEN)
_TERMINAL_ORDER_STATUSES = {
    OrderLifecycleStatus.FILLED,
    OrderLifecycleStatus.CANCELED,
    OrderLifecycleStatus.REJECTED,
    OrderLifecycleStatus.EXPIRED,
}
_RECONCILABLE_ORDER_STATUSES = {
    OrderLifecycleStatus.ACCEPTED,
    OrderLifecycleStatus.WORKING,
    OrderLifecycleStatus.PARTIALLY_FILLED,
    *_TERMINAL_ORDER_STATUSES,
}


class ReservationEventType(str, Enum):
    RESERVED = "RESERVED"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    WORKING = "WORKING"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELED = "CANCELED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    UNKNOWN = "UNKNOWN"
    RECONCILED = "RECONCILED"


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskLedgerEvent:
    event_id: str
    ledger_sequence: int
    event_type: ReservationEventType
    reservation_before_version: int | None
    reservation_after: RiskReservation
    decision: RiskDecision | None
    occurred_at_ms: int

    def __post_init__(self) -> None:
        _require_id(self.event_id, "event_id")
        if type(self.ledger_sequence) is not int or self.ledger_sequence <= 0:
            raise ValueError("ledger_sequence must be a positive integer")
        if not isinstance(self.event_type, ReservationEventType):
            raise ValueError("event_type must be ReservationEventType")
        if self.reservation_before_version is not None and (
            type(self.reservation_before_version) is not int
            or self.reservation_before_version <= 0
        ):
            raise ValueError("reservation_before_version must be positive when present")
        if not isinstance(self.reservation_after, RiskReservation):
            raise ValueError("reservation_after must be RiskReservation")
        if self.decision is not None and not isinstance(self.decision, RiskDecision):
            raise ValueError("decision must be RiskDecision when present")
        if type(self.occurred_at_ms) is not int or self.occurred_at_ms < 0:
            raise ValueError("occurred_at_ms must be a non-negative UTC epoch millisecond")
        if self.reservation_after.updated_at_ms != self.occurred_at_ms:
            raise ValueError("event time must equal reservation update time")
        if self.reservation_after.last_event_id != self.event_id:
            raise ValueError("event id must equal reservation last_event_id")

        if self.event_type is ReservationEventType.RESERVED:
            if self.reservation_before_version is not None:
                raise ValueError("RESERVED event cannot have a before version")
            if self.reservation_after.reservation_version != 1:
                raise ValueError("RESERVED event must create reservation version 1")
            if self.decision is None:
                raise ValueError("RESERVED event must retain its RiskDecision")
            if self.decision.decision_id != self.reservation_after.decision_id:
                raise ValueError("event decision does not match reservation")
        else:
            if self.reservation_before_version is None:
                raise ValueError("reservation update event requires a before version")
            if self.reservation_after.reservation_version != self.reservation_before_version + 1:
                raise ValueError("reservation version must advance exactly once")
            if self.decision is not None:
                raise ValueError("only RESERVED events embed a RiskDecision")
        _validate_event_status(self)


def transition_reservation(
    reservation: RiskReservation,
    *,
    event_id: str,
    order_status: OrderLifecycleStatus,
    cumulative_filled_quantity: Decimal,
    occurred_at_ms: int,
) -> tuple[RiskReservation, ReservationEventType]:
    """Apply one monotonic venue fact without releasing UNKNOWN risk."""
    if not isinstance(reservation, RiskReservation):
        raise RiskLedgerError("reservation must be RiskReservation")
    _require_id(event_id, "event_id")
    if not isinstance(order_status, OrderLifecycleStatus):
        raise RiskLedgerError("order_status must be OrderLifecycleStatus")
    if not isinstance(cumulative_filled_quantity, Decimal) or not cumulative_filled_quantity.is_finite():
        raise RiskLedgerError("cumulative_filled_quantity must be a finite Decimal")
    if cumulative_filled_quantity < 0:
        raise RiskLedgerError("cumulative_filled_quantity must be non-negative")
    if type(occurred_at_ms) is not int or occurred_at_ms < reservation.updated_at_ms:
        raise RiskLedgerError("reservation event time must be monotonic")
    if reservation.order_status in _TERMINAL_ORDER_STATUSES:
        raise RiskLedgerConflict("terminal reservation cannot transition again")
    if order_status in {OrderLifecycleStatus.DRAFT, OrderLifecycleStatus.SUBMITTING}:
        raise RiskLedgerError("venue update cannot move reservation to a local pre-ack state")
    was_unknown = reservation.order_status is OrderLifecycleStatus.UNKNOWN
    if was_unknown:
        if order_status not in _RECONCILABLE_ORDER_STATUSES | {OrderLifecycleStatus.UNKNOWN}:
            raise RiskLedgerError("UNKNOWN reservation requires a reconcilable order status")
        event_type = (
            ReservationEventType.UNKNOWN
            if order_status is OrderLifecycleStatus.UNKNOWN
            else ReservationEventType.RECONCILED
        )
    else:
        event_type = _event_type_for_status(order_status)

    if order_status is OrderLifecycleStatus.UNKNOWN:
        if cumulative_filled_quantity != reservation.filled_quantity:
            raise RiskLedgerError("UNKNOWN update cannot invent an unconfirmed fill")
        return (
            _replace_reservation(
                reservation,
                event_id=event_id,
                order_status=order_status,
                status=ReservationStatus.UNKNOWN,
                filled_quantity=reservation.filled_quantity,
                remaining_quantity=reservation.remaining_quantity,
                released_quantity=reservation.released_quantity,
                held_risk_amount=reservation.held_risk_amount,
                converted_risk_amount=reservation.converted_risk_amount,
                released_risk_amount=reservation.released_risk_amount,
                reconciliation_required=True,
                occurred_at_ms=occurred_at_ms,
            ),
            event_type,
        )

    if cumulative_filled_quantity < reservation.filled_quantity:
        raise RiskLedgerConflict("cumulative fill quantity cannot move backward")
    maximum_fill = reservation.approved_quantity - reservation.released_quantity
    if cumulative_filled_quantity > maximum_fill:
        raise RiskLedgerError("cumulative fill exceeds unreleased approved quantity")

    if order_status in {OrderLifecycleStatus.ACCEPTED, OrderLifecycleStatus.WORKING}:
        if cumulative_filled_quantity != reservation.filled_quantity:
            raise RiskLedgerError("fill progress requires PARTIALLY_FILLED or FILLED status")
        status = (
            ReservationStatus.PARTIALLY_CONVERTED
            if reservation.filled_quantity > 0
            else ReservationStatus.HELD
        )
        return (
            _replace_reservation(
                reservation,
                event_id=event_id,
                order_status=order_status,
                status=status,
                filled_quantity=reservation.filled_quantity,
                remaining_quantity=reservation.remaining_quantity,
                released_quantity=reservation.released_quantity,
                held_risk_amount=reservation.held_risk_amount,
                converted_risk_amount=reservation.converted_risk_amount,
                released_risk_amount=reservation.released_risk_amount,
                reconciliation_required=False,
                occurred_at_ms=occurred_at_ms,
            ),
            event_type,
        )

    if order_status is OrderLifecycleStatus.PARTIALLY_FILLED:
        fill_progressed = cumulative_filled_quantity > reservation.filled_quantity
        reconciled_same_partial = (
            was_unknown
            and cumulative_filled_quantity == reservation.filled_quantity
            and cumulative_filled_quantity > 0
        )
        if not (
            (fill_progressed or reconciled_same_partial)
            and cumulative_filled_quantity < maximum_fill
        ):
            raise RiskLedgerError("partial fill must increase fill while leaving active quantity")
        converted = _proportional_risk(reservation, cumulative_filled_quantity)
        released = reservation.released_risk_amount
        held = reservation.approved_risk_amount - converted - released
        remaining = (
            reservation.approved_quantity
            - cumulative_filled_quantity
            - reservation.released_quantity
        )
        return (
            _replace_reservation(
                reservation,
                event_id=event_id,
                order_status=order_status,
                status=ReservationStatus.PARTIALLY_CONVERTED,
                filled_quantity=cumulative_filled_quantity,
                remaining_quantity=remaining,
                released_quantity=reservation.released_quantity,
                held_risk_amount=held,
                converted_risk_amount=converted,
                released_risk_amount=released,
                reconciliation_required=False,
                occurred_at_ms=occurred_at_ms,
            ),
            event_type,
        )

    if order_status is OrderLifecycleStatus.FILLED:
        if reservation.released_quantity != 0:
            raise RiskLedgerConflict("released quantity cannot later fill")
        if cumulative_filled_quantity != reservation.approved_quantity:
            raise RiskLedgerError("FILLED must consume the complete approved quantity")
        return (
            _replace_reservation(
                reservation,
                event_id=event_id,
                order_status=order_status,
                status=ReservationStatus.CONVERTED,
                filled_quantity=cumulative_filled_quantity,
                remaining_quantity=Decimal(0),
                released_quantity=Decimal(0),
                held_risk_amount=Decimal(0),
                converted_risk_amount=reservation.approved_risk_amount,
                released_risk_amount=Decimal(0),
                reconciliation_required=False,
                occurred_at_ms=occurred_at_ms,
            ),
            event_type,
        )

    if order_status in {
        OrderLifecycleStatus.CANCELED,
        OrderLifecycleStatus.REJECTED,
        OrderLifecycleStatus.EXPIRED,
    }:
        if reservation.released_quantity != 0:
            raise RiskLedgerConflict("terminal release cannot be applied twice")
        converted = _proportional_risk(reservation, cumulative_filled_quantity)
        released_quantity = reservation.approved_quantity - cumulative_filled_quantity
        released_risk = reservation.approved_risk_amount - converted
        status = (
            ReservationStatus.RELEASED
            if cumulative_filled_quantity == 0
            else ReservationStatus.PARTIALLY_CONVERTED
        )
        return (
            _replace_reservation(
                reservation,
                event_id=event_id,
                order_status=order_status,
                status=status,
                filled_quantity=cumulative_filled_quantity,
                remaining_quantity=Decimal(0),
                released_quantity=released_quantity,
                held_risk_amount=Decimal(0),
                converted_risk_amount=converted,
                released_risk_amount=released_risk,
                reconciliation_required=False,
                occurred_at_ms=occurred_at_ms,
            ),
            event_type,
        )
    raise RiskLedgerError(f"unsupported reservation order status: {order_status.value}")


def _replace_reservation(
    reservation: RiskReservation,
    *,
    event_id: str,
    order_status: OrderLifecycleStatus,
    status: ReservationStatus,
    filled_quantity: Decimal,
    remaining_quantity: Decimal,
    released_quantity: Decimal,
    held_risk_amount: Decimal,
    converted_risk_amount: Decimal,
    released_risk_amount: Decimal,
    reconciliation_required: bool,
    occurred_at_ms: int,
) -> RiskReservation:
    return RiskReservation(
        reservation_id=reservation.reservation_id,
        decision_id=reservation.decision_id,
        engine_order_id=reservation.engine_order_id,
        account_id=reservation.account_id,
        strategy_id=reservation.strategy_id,
        symbol=reservation.symbol,
        status=status,
        order_status=order_status,
        exposure_path=reservation.exposure_path,
        risk_currency=reservation.risk_currency,
        approved_quantity=reservation.approved_quantity,
        filled_quantity=filled_quantity,
        remaining_quantity=remaining_quantity,
        released_quantity=released_quantity,
        approved_risk_amount=reservation.approved_risk_amount,
        held_risk_amount=held_risk_amount,
        converted_risk_amount=converted_risk_amount,
        released_risk_amount=released_risk_amount,
        protection_plan_id=reservation.protection_plan_id,
        reconciliation_required=reconciliation_required,
        reservation_version=reservation.reservation_version + 1,
        last_event_id=event_id,
        created_at_ms=reservation.created_at_ms,
        updated_at_ms=occurred_at_ms,
    )


def _proportional_risk(
    reservation: RiskReservation,
    filled_quantity: Decimal,
) -> Decimal:
    if filled_quantity == reservation.approved_quantity:
        return reservation.approved_risk_amount
    ratio = _DECIMAL_CONTEXT.divide(
        filled_quantity,
        reservation.approved_quantity,
    )
    return _DECIMAL_CONTEXT.multiply(reservation.approved_risk_amount, ratio)


def _event_type_for_status(status: OrderLifecycleStatus) -> ReservationEventType:
    return {
        OrderLifecycleStatus.ACCEPTED: ReservationEventType.ACKNOWLEDGED,
        OrderLifecycleStatus.WORKING: ReservationEventType.WORKING,
        OrderLifecycleStatus.PARTIALLY_FILLED: ReservationEventType.PARTIALLY_FILLED,
        OrderLifecycleStatus.FILLED: ReservationEventType.FILLED,
        OrderLifecycleStatus.CANCELED: ReservationEventType.CANCELED,
        OrderLifecycleStatus.REJECTED: ReservationEventType.REJECTED,
        OrderLifecycleStatus.EXPIRED: ReservationEventType.EXPIRED,
        OrderLifecycleStatus.UNKNOWN: ReservationEventType.UNKNOWN,
    }[status]


def _validate_event_status(event: RiskLedgerEvent) -> None:
    status = event.reservation_after.order_status
    expected = {
        ReservationEventType.RESERVED: OrderLifecycleStatus.SUBMITTING,
        ReservationEventType.ACKNOWLEDGED: OrderLifecycleStatus.ACCEPTED,
        ReservationEventType.WORKING: OrderLifecycleStatus.WORKING,
        ReservationEventType.PARTIALLY_FILLED: OrderLifecycleStatus.PARTIALLY_FILLED,
        ReservationEventType.FILLED: OrderLifecycleStatus.FILLED,
        ReservationEventType.CANCELED: OrderLifecycleStatus.CANCELED,
        ReservationEventType.REJECTED: OrderLifecycleStatus.REJECTED,
        ReservationEventType.EXPIRED: OrderLifecycleStatus.EXPIRED,
        ReservationEventType.UNKNOWN: OrderLifecycleStatus.UNKNOWN,
    }
    if event.event_type is ReservationEventType.RECONCILED:
        if status is OrderLifecycleStatus.UNKNOWN:
            raise ValueError("RECONCILED event must resolve UNKNOWN status")
    elif status is not expected[event.event_type]:
        raise ValueError("reservation order status does not match event type")


def _require_id(value: str, label: str) -> None:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError(f"{label} must be a non-empty trimmed string")


__all__ = [
    "ReservationEventType",
    "RiskLedgerEvent",
    "transition_reservation",
]
