"""Strict checkpoint and restore for the independent R2 risk ledger."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from typing import Any, Mapping

from .contracts import RiskDecision, RiskReservation, RiskScope, RiskSnapshot
from .errors import RiskLedgerError
from .ledger import RiskLedger, RiskLedgerRecord
from .ledger_events import ReservationEventType, RiskLedgerEvent
from .ledger_positions import (
    PositionRiskReconciliationEvent,
    PositionRiskUpdate,
)
from .serialization import contract_from_dict, contract_to_dict


RISK_LEDGER_CHECKPOINT_SCHEMA = "liang.risk.ledger"
RISK_LEDGER_CHECKPOINT_VERSION = 1


def dumps_ledger_checkpoint(ledger: RiskLedger) -> str:
    """Return a canonical checkpoint containing replayable immutable events."""
    if not isinstance(ledger, RiskLedger):
        raise RiskLedgerError("ledger must be RiskLedger")
    source_snapshot, ledger_sequence, events = ledger.checkpoint_view()
    payload = {
        "schema": RISK_LEDGER_CHECKPOINT_SCHEMA,
        "schema_version": RISK_LEDGER_CHECKPOINT_VERSION,
        "ledger_sequence": ledger_sequence,
        "source_snapshot": contract_to_dict(source_snapshot),
        "events": [_record_to_dict(event) for event in events],
    }
    return json.dumps(
        payload,
        allow_nan=False,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    )


def loads_ledger_checkpoint(text: str) -> RiskLedger:
    """Strictly decode and replay a version-one ledger checkpoint."""
    if type(text) is not str:
        raise RiskLedgerError("ledger checkpoint must be text")
    try:
        payload = json.loads(
            text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite_constant,
        )
    except json.JSONDecodeError as exc:
        raise RiskLedgerError(f"invalid ledger checkpoint JSON: {exc}") from exc
    if not isinstance(payload, Mapping):
        raise RiskLedgerError("ledger checkpoint must be an object")
    expected_keys = {
        "schema",
        "schema_version",
        "ledger_sequence",
        "source_snapshot",
        "events",
    }
    _require_exact_keys(payload, expected_keys, "ledger checkpoint")
    if payload["schema"] != RISK_LEDGER_CHECKPOINT_SCHEMA:
        raise RiskLedgerError("unsupported ledger checkpoint schema")
    if type(payload["schema_version"]) is not int:
        raise RiskLedgerError("ledger checkpoint version must be an integer")
    if payload["schema_version"] != RISK_LEDGER_CHECKPOINT_VERSION:
        raise RiskLedgerError(
            f"unsupported ledger checkpoint version: {payload['schema_version']}"
        )
    if type(payload["ledger_sequence"]) is not int or payload["ledger_sequence"] < 0:
        raise RiskLedgerError("ledger_sequence must be a non-negative integer")
    raw_events = payload["events"]
    if not isinstance(raw_events, list):
        raise RiskLedgerError("ledger checkpoint events must be an array")
    try:
        source_snapshot = contract_from_dict(
            payload["source_snapshot"],
            RiskSnapshot,
        )
        events = tuple(_record_from_dict(value) for value in raw_events)
    except (TypeError, ValueError) as exc:
        if isinstance(exc, RiskLedgerError):
            raise
        raise RiskLedgerError(f"invalid ledger checkpoint contract: {exc}") from exc
    assert isinstance(source_snapshot, RiskSnapshot)
    if payload["ledger_sequence"] != len(events):
        raise RiskLedgerError("ledger_sequence does not match event count")
    return RiskLedger.replay(source_snapshot, events)


def ledger_checkpoint_fingerprint(ledger: RiskLedger) -> str:
    return sha256(dumps_ledger_checkpoint(ledger).encode("utf-8")).hexdigest()


def _record_to_dict(event: RiskLedgerRecord) -> dict[str, Any]:
    if isinstance(event, PositionRiskReconciliationEvent):
        return {
            "record_type": "position_reconciliation",
            "event_id": event.event_id,
            "ledger_sequence": event.ledger_sequence,
            "source_version": event.source_version,
            "updates": [_position_update_to_dict(update) for update in event.updates],
            "occurred_at_ms": event.occurred_at_ms,
        }
    return {
        "record_type": "reservation",
        "event_id": event.event_id,
        "ledger_sequence": event.ledger_sequence,
        "event_type": event.event_type.value,
        "reservation_before_version": event.reservation_before_version,
        "reservation_after": contract_to_dict(event.reservation_after),
        "decision": (
            contract_to_dict(event.decision)
            if event.decision is not None
            else None
        ),
        "occurred_at_ms": event.occurred_at_ms,
    }


def _record_from_dict(value: Any) -> RiskLedgerRecord:
    if not isinstance(value, Mapping):
        raise RiskLedgerError("ledger event must be an object")
    record_type = value.get("record_type")
    if record_type == "position_reconciliation":
        return _position_event_from_dict(value)
    if record_type != "reservation":
        raise RiskLedgerError("unknown ledger record type")
    expected_keys = {
        "record_type",
        "event_id",
        "ledger_sequence",
        "event_type",
        "reservation_before_version",
        "reservation_after",
        "decision",
        "occurred_at_ms",
    }
    _require_exact_keys(value, expected_keys, "ledger event")
    event_id = value["event_id"]
    if type(event_id) is not str:
        raise RiskLedgerError("ledger event_id must be a string")
    if type(value["ledger_sequence"]) is not int:
        raise RiskLedgerError("ledger event sequence must be an integer")
    if type(value["event_type"]) is not str:
        raise RiskLedgerError("ledger event type must be a string")
    try:
        event_type = ReservationEventType(value["event_type"])
    except ValueError as exc:
        raise RiskLedgerError("unknown ledger event type") from exc
    before_version = value["reservation_before_version"]
    if before_version is not None and type(before_version) is not int:
        raise RiskLedgerError("reservation before version must be integer or null")
    if type(value["occurred_at_ms"]) is not int:
        raise RiskLedgerError("ledger event time must be an integer")
    try:
        reservation = contract_from_dict(
            value["reservation_after"],
            RiskReservation,
        )
        decision = (
            contract_from_dict(value["decision"], RiskDecision)
            if value["decision"] is not None
            else None
        )
        assert isinstance(reservation, RiskReservation)
        assert decision is None or isinstance(decision, RiskDecision)
        return RiskLedgerEvent(
            event_id=event_id,
            ledger_sequence=value["ledger_sequence"],
            event_type=event_type,
            reservation_before_version=before_version,
            reservation_after=reservation,
            decision=decision,
            occurred_at_ms=value["occurred_at_ms"],
        )
    except ValueError as exc:
        raise RiskLedgerError(f"invalid ledger event: {exc}") from exc


def _position_update_to_dict(update: PositionRiskUpdate) -> dict[str, Any]:
    return {
        "scope": update.scope.value,
        "account_id": update.account_id,
        "strategy_id": update.strategy_id,
        "symbol": update.symbol,
        "position_risk_amount": _decimal_text(update.position_risk_amount),
        "unprotected_position_risk_amount": _decimal_text(
            update.unprotected_position_risk_amount
        ),
        "gross_position_notional_amount": _decimal_text(
            update.gross_position_notional_amount
        ),
    }


def _position_event_from_dict(
    value: Mapping[str, Any],
) -> PositionRiskReconciliationEvent:
    expected_keys = {
        "record_type",
        "event_id",
        "ledger_sequence",
        "source_version",
        "updates",
        "occurred_at_ms",
    }
    _require_exact_keys(value, expected_keys, "position reconciliation event")
    if type(value["event_id"]) is not str:
        raise RiskLedgerError("position event_id must be a string")
    if type(value["ledger_sequence"]) is not int:
        raise RiskLedgerError("position event sequence must be an integer")
    if type(value["source_version"]) is not str:
        raise RiskLedgerError("position source_version must be a string")
    if not isinstance(value["updates"], list):
        raise RiskLedgerError("position event updates must be an array")
    if type(value["occurred_at_ms"]) is not int:
        raise RiskLedgerError("position event time must be an integer")
    updates = tuple(_position_update_from_dict(item) for item in value["updates"])
    try:
        return PositionRiskReconciliationEvent(
            event_id=value["event_id"],
            ledger_sequence=value["ledger_sequence"],
            source_version=value["source_version"],
            updates=updates,
            occurred_at_ms=value["occurred_at_ms"],
        )
    except ValueError as exc:
        raise RiskLedgerError(f"invalid position reconciliation event: {exc}") from exc


def _position_update_from_dict(value: Any) -> PositionRiskUpdate:
    if not isinstance(value, Mapping):
        raise RiskLedgerError("position update must be an object")
    expected_keys = {
        "scope",
        "account_id",
        "strategy_id",
        "symbol",
        "position_risk_amount",
        "unprotected_position_risk_amount",
        "gross_position_notional_amount",
    }
    _require_exact_keys(value, expected_keys, "position update")
    for field in ("scope", "account_id"):
        if type(value[field]) is not str:
            raise RiskLedgerError(f"position update {field} must be a string")
    for field in ("strategy_id", "symbol"):
        if value[field] is not None and type(value[field]) is not str:
            raise RiskLedgerError(f"position update {field} must be string or null")
    try:
        scope = RiskScope(value["scope"])
    except ValueError as exc:
        raise RiskLedgerError("unknown position update scope") from exc
    try:
        return PositionRiskUpdate(
            scope=scope,
            account_id=value["account_id"],
            strategy_id=value["strategy_id"],
            symbol=value["symbol"],
            position_risk_amount=_decimal_from_text(
                value["position_risk_amount"],
                "position_risk_amount",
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
    except ValueError as exc:
        raise RiskLedgerError(f"invalid position update: {exc}") from exc


def _decimal_text(value: Decimal) -> str:
    if not value.is_finite():
        raise RiskLedgerError("ledger Decimal values must be finite")
    if value == 0:
        return "0"
    rendered = format(value, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered


def _decimal_from_text(value: Any, label: str) -> Decimal:
    if type(value) is not str:
        raise RiskLedgerError(f"{label} must be a Decimal string")
    try:
        parsed = Decimal(value)
    except InvalidOperation as exc:
        raise RiskLedgerError(f"{label} is not a Decimal") from exc
    if not parsed.is_finite() or _decimal_text(parsed) != value:
        raise RiskLedgerError(f"{label} is not a canonical finite Decimal string")
    return parsed


def _require_exact_keys(
    value: Mapping[str, Any],
    expected: set[str],
    label: str,
) -> None:
    actual = set(value)
    if actual != expected:
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        raise RiskLedgerError(
            f"{label} fields differ: missing={missing}, extra={extra}"
        )


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise RiskLedgerError(f"duplicate ledger checkpoint field: {key}")
        result[key] = value
    return result


def _reject_non_finite_constant(value: str) -> None:
    raise RiskLedgerError(f"non-finite ledger checkpoint number is forbidden: {value}")


__all__ = [
    "RISK_LEDGER_CHECKPOINT_SCHEMA",
    "RISK_LEDGER_CHECKPOINT_VERSION",
    "dumps_ledger_checkpoint",
    "ledger_checkpoint_fingerprint",
    "loads_ledger_checkpoint",
]
