"""Backend-neutral execution port and canonical event guards."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from decimal import Decimal
import json
from typing import Any, Protocol, runtime_checkable

from .types import FillEvent, OrderEvent, OrderIntent
from .config import RunConfig


CanonicalExecutionEvent = OrderEvent | FillEvent


class DriverContractError(RuntimeError):
    """Raised when a driver produces an unverifiable execution fact."""


@dataclass(frozen=True, slots=True)
class GateApprovalIdentity:
    """The immutable, single-use identity carried across the driver boundary."""

    decision_id: str
    engine_order_id: str
    intent_id: str
    approved_quantity: Decimal

    def __post_init__(self) -> None:
        for label, value in (
            ("decision_id", self.decision_id),
            ("engine_order_id", self.engine_order_id),
            ("intent_id", self.intent_id),
        ):
            if type(value) is not str or not value.strip():
                raise ValueError(f"{label} must be a non-empty string")
        if (
            not isinstance(self.approved_quantity, Decimal)
            or not self.approved_quantity.is_finite()
            or self.approved_quantity < 0
        ):
            raise ValueError("approved_quantity must be a non-negative finite Decimal")

    @classmethod
    def from_authorization(cls, authorization: Any) -> "GateApprovalIdentity":
        decision = getattr(authorization, "decision", None)
        intent = getattr(authorization, "intent", None)
        if decision is None or intent is None or getattr(authorization, "accepted", False) is not True:
            raise DriverContractError("OrderCommand requires an accepted canonical Gate approval")
        return cls(
            decision_id=str(decision.decision_id),
            engine_order_id=str(intent.engine_order_id),
            intent_id=str(intent.intent_id),
            approved_quantity=Decimal(decision.approved_quantity),
        )


@dataclass(frozen=True, slots=True)
class OrderCommand:
    """A validated order command ready for exactly one driver submission."""

    command_id: str
    engine_order_id: str
    client_order_id: str
    intent: OrderIntent
    approval: GateApprovalIdentity
    submitted_at: int
    sequence: int

    def __post_init__(self) -> None:
        if not self.command_id or not self.client_order_id or not self.engine_order_id:
            raise ValueError("OrderCommand ids must be non-empty")
        if self.approval.engine_order_id != self.engine_order_id:
            raise ValueError("OrderCommand engine id differs from its Gate approval")
        if type(self.submitted_at) is not int or self.submitted_at < 0:
            raise ValueError("OrderCommand submitted_at must be non-negative")
        if type(self.sequence) is not int or self.sequence <= 0:
            raise ValueError("OrderCommand sequence must be positive")
        quantity = Decimal(str(self.intent.quantity or 0))
        if quantity != self.approval.approved_quantity:
            raise ValueError("OrderCommand quantity differs from its Gate approval")


class GateApprovalConsumer:
    """Fail-closed registry preventing a Gate decision from being submitted twice."""

    def __init__(self) -> None:
        self._consumed: dict[str, str] = {}

    def consume(self, command: OrderCommand) -> None:
        decision_id = command.approval.decision_id
        previous = self._consumed.get(decision_id)
        if previous is not None:
            raise DriverContractError(
                "canonical Gate approval was already consumed by " + previous
            )
        self._consumed[decision_id] = command.command_id

    def snapshot(self) -> dict[str, Any]:
        return {
            "version": 1,
            "consumed": dict(sorted(self._consumed.items())),
        }

    def restore(self, snapshot: Mapping[str, Any]) -> None:
        if snapshot.get("version") != 1 or not isinstance(snapshot.get("consumed"), Mapping):
            raise DriverContractError("invalid Gate approval consumer checkpoint")
        consumed = {
            str(key): str(value)
            for key, value in snapshot["consumed"].items()
        }
        if any(not key or not value for key, value in consumed.items()):
            raise DriverContractError("invalid consumed Gate approval identity")
        self._consumed = consumed


class CanonicalEventDecoder:
    """Validate monotonic, idempotent canonical events from any driver."""

    def __init__(self) -> None:
        self._last_sequence = 0
        self._fingerprints: dict[str, str] = {}

    def decode(self, event: CanonicalExecutionEvent) -> CanonicalExecutionEvent | None:
        if not isinstance(event, (OrderEvent, FillEvent)):
            raise DriverContractError("driver output must be OrderEvent or FillEvent")
        sequence = int(event.sequence)
        source_id = str(event.source_event_id or "")
        if sequence <= 0 or not source_id:
            raise DriverContractError("canonical driver events require sequence and source_event_id")
        fingerprint = _event_fingerprint(event)
        previous = self._fingerprints.get(source_id)
        if previous is not None:
            if previous == fingerprint:
                return None
            raise DriverContractError("driver source_event_id identifies conflicting facts")
        if sequence <= self._last_sequence:
            raise DriverContractError("driver event sequence is duplicate or out of order")
        self._fingerprints[source_id] = fingerprint
        self._last_sequence = sequence
        return event

    def snapshot(self) -> dict[str, Any]:
        return {
            "version": 1,
            "lastSequence": self._last_sequence,
            "fingerprints": dict(sorted(self._fingerprints.items())),
        }

    def restore(self, snapshot: Mapping[str, Any]) -> None:
        if snapshot.get("version") != 1:
            raise DriverContractError("unsupported canonical decoder checkpoint")
        sequence = snapshot.get("lastSequence")
        fingerprints = snapshot.get("fingerprints")
        if (
            isinstance(sequence, bool)
            or not isinstance(sequence, int)
            or sequence < 0
            or not isinstance(fingerprints, Mapping)
        ):
            raise DriverContractError("invalid canonical decoder checkpoint")
        self._last_sequence = sequence
        self._fingerprints = {
            str(key): str(value) for key, value in fingerprints.items()
        }


@runtime_checkable
class ExecutionDriver(Protocol):
    """Internal port shared by replay matchers and venue adapters."""

    def advance(self, event: Any) -> tuple[CanonicalExecutionEvent, ...]: ...

    def submit(self, command: OrderCommand) -> tuple[CanonicalExecutionEvent, ...]: ...

    def cancel(self, client_order_id: str, *, now: int) -> tuple[CanonicalExecutionEvent, ...]: ...

    def snapshot(self) -> Mapping[str, Any]: ...

    def restore(self, snapshot: Mapping[str, Any]) -> None: ...


class _PortDriver:
    """Callback adapter used while legacy gateway names remain public."""

    driver_kind = "execution"
    allowed_modes: frozenset[str] = frozenset()

    def __init__(
        self,
        run_config: RunConfig,
        *,
        model: str,
        advance_callback: Callable[[Any], tuple[CanonicalExecutionEvent, ...]] | None = None,
        submit_callback: Callable[[OrderCommand], tuple[CanonicalExecutionEvent, ...]] | None = None,
        cancel_callback: Callable[[str, int], tuple[CanonicalExecutionEvent, ...]] | None = None,
        snapshot_callback: Callable[[], Mapping[str, Any]] | None = None,
        restore_callback: Callable[[Mapping[str, Any]], None] | None = None,
    ) -> None:
        if not isinstance(run_config, RunConfig):
            raise TypeError("execution driver requires RunConfig")
        if run_config.execution_mode not in self.allowed_modes:
            raise ValueError(
                f"{self.driver_kind} driver does not support "
                f"{run_config.execution_mode} execution mode"
            )
        if not str(model).strip():
            raise ValueError("execution driver model must be non-empty")
        self.run_config = run_config
        self.model = str(model)
        self._advance_callback = advance_callback
        self._submit_callback = submit_callback
        self._cancel_callback = cancel_callback
        self._snapshot_callback = snapshot_callback
        self._restore_callback = restore_callback
        self._decoder = CanonicalEventDecoder()
        self._approvals = GateApprovalConsumer()

    def advance(self, event: Any) -> tuple[CanonicalExecutionEvent, ...]:
        if self._advance_callback is None:
            if isinstance(event, (OrderEvent, FillEvent)):
                return self._decode((event,))
            return ()
        return self._decode(self._advance_callback(event))

    def submit(self, command: OrderCommand) -> tuple[CanonicalExecutionEvent, ...]:
        self._approvals.consume(command)
        if self._submit_callback is None:
            return ()
        return self._decode(self._submit_callback(command))

    def cancel(
        self,
        client_order_id: str,
        *,
        now: int,
    ) -> tuple[CanonicalExecutionEvent, ...]:
        if self._cancel_callback is None:
            return ()
        return self._decode(self._cancel_callback(str(client_order_id), int(now)))

    def snapshot(self) -> Mapping[str, Any]:
        return {
            "version": 1,
            "kind": self.driver_kind,
            "model": self.model,
            "runConfig": self.run_config.to_dict(),
            "decoder": self._decoder.snapshot(),
            "approvals": self._approvals.snapshot(),
            "state": dict(self._snapshot_callback() if self._snapshot_callback else {}),
        }

    def restore(self, snapshot: Mapping[str, Any]) -> None:
        identity = (
            snapshot.get("version"),
            snapshot.get("kind"),
            snapshot.get("model"),
            snapshot.get("runConfig"),
        )
        expected = (1, self.driver_kind, self.model, self.run_config.to_dict())
        if identity != expected:
            raise DriverContractError("execution driver checkpoint identity mismatch")
        decoder = snapshot.get("decoder")
        approvals = snapshot.get("approvals")
        state = snapshot.get("state")
        if not isinstance(decoder, Mapping) or not isinstance(approvals, Mapping):
            raise DriverContractError("execution driver checkpoint is incomplete")
        if not isinstance(state, Mapping):
            raise DriverContractError("execution driver state must be an object")
        self._decoder.restore(decoder)
        self._approvals.restore(approvals)
        if self._restore_callback is not None:
            self._restore_callback(state)

    def descriptor(self) -> dict[str, Any]:
        return {
            "contractVersion": 1,
            "kind": self.driver_kind,
            "model": self.model,
            "executionMode": self.run_config.execution_mode,
        }

    def _decode(
        self,
        events: tuple[CanonicalExecutionEvent, ...],
    ) -> tuple[CanonicalExecutionEvent, ...]:
        values = []
        for event in events:
            decoded = self._decoder.decode(event)
            if decoded is not None:
                values.append(decoded)
        return tuple(values)


class ReplayDriver(_PortDriver):
    driver_kind = "replay"
    allowed_modes = frozenset({"bar", "l1"})


class VenueDriver(_PortDriver):
    driver_kind = "venue"
    allowed_modes = frozenset({"demo", "live"})


def _event_fingerprint(event: CanonicalExecutionEvent) -> str:
    payload = asdict(event)
    payload.pop("order_view", None)
    return json.dumps(
        payload,
        allow_nan=False,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


__all__ = [
    "CanonicalEventDecoder",
    "CanonicalExecutionEvent",
    "DriverContractError",
    "ExecutionDriver",
    "GateApprovalConsumer",
    "GateApprovalIdentity",
    "OrderCommand",
    "ReplayDriver",
    "VenueDriver",
]
