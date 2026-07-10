"""Deterministic scheduling and application of effective order commands."""

from __future__ import annotations

from dataclasses import dataclass, field

from .types import EffectiveCommandType, EffectiveOrderCommand, MatchingState, OrderTransition


@dataclass(slots=True)
class CommandQueue:
    _pending: list[EffectiveOrderCommand] = field(default_factory=list)

    def put(self, command: EffectiveOrderCommand) -> None:
        self._pending.append(command)

    def drain(self, effective_at_or_before_ns: int) -> list[EffectiveOrderCommand]:
        ready = [
            command
            for command in self._pending
            if command.effective_at_ns <= effective_at_or_before_ns
        ]
        self._pending = [
            command
            for command in self._pending
            if command.effective_at_ns > effective_at_or_before_ns
        ]
        return sorted(ready, key=lambda item: (item.effective_at_ns, item.sequence_id))


def apply_commands(
    commands: list[EffectiveOrderCommand],
    state: MatchingState,
    *,
    event_id: str,
) -> list[OrderTransition]:
    transitions: list[OrderTransition] = []
    for command in sorted(commands, key=lambda item: (item.effective_at_ns, item.sequence_id)):
        order = state.orders.get(command.order_id)
        if order is None:
            continue
        if command.command_type is EffectiveCommandType.ACTIVATE:
            if order.activation_applied:
                continue
            order.activation_applied = True
            if order.terminal_status is None and order.remaining_lots > 0:
                order.accepted_at_ns = command.effective_at_ns
                order.active = True
                order.book_entry_event_id = event_id
                transitions.append(OrderTransition(order.order_id, "ACCEPTED", "activate", event_id))
        elif (
            command.command_type is EffectiveCommandType.CANCEL
            and order.terminal_status is None
            and order.remaining_lots > 0
        ):
            order.active = False
            order.resting = False
            order.terminal_status = "CANCELED"
            transitions.append(OrderTransition(order.order_id, "CANCELED", "cancel-effective", event_id))
    return transitions


__all__ = ["CommandQueue", "apply_commands"]
