"""Timestamp-based order command latency."""

from __future__ import annotations

from dataclasses import dataclass

from .types import EffectiveCommandType, EffectiveOrderCommand


@dataclass(frozen=True, slots=True)
class EventLatencyModel:
    submit_latency_ms: float = 0.0
    cancel_latency_ms: float = 0.0

    def effective_command(
        self,
        *,
        command_id: str,
        order_id: str,
        command_type: EffectiveCommandType,
        submitted_at_ns: int,
        sequence_id: int,
    ) -> EffectiveOrderCommand:
        delay_ms = (
            self.submit_latency_ms
            if command_type is EffectiveCommandType.ACTIVATE
            else self.cancel_latency_ms
        )
        delay_ns = max(0, int(float(delay_ms) * 1_000_000))
        return EffectiveOrderCommand(
            command_id=command_id,
            order_id=order_id,
            command_type=command_type,
            submitted_at_ns=submitted_at_ns,
            effective_at_ns=submitted_at_ns + delay_ns,
            sequence_id=sequence_id,
        )


@dataclass(frozen=True, slots=True)
class BarLatencyAdapter:
    latency_bars: int = 0

    def effective_bar_index(self, submitted_bar_index: int) -> int:
        return submitted_bar_index + max(0, int(self.latency_bars)) + 1


__all__ = ["BarLatencyAdapter", "EventLatencyModel"]
