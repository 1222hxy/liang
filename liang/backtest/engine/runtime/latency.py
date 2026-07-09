"""Pluggable order-latency policy for the runtime backtest gateway.

Latency is about *when* an accepted order first becomes eligible for matching.
It is deliberately separate from the matcher, which only decides *whether and
how* an eligible order fills against the current bar.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .types import OrderIntent


class LatencyEngine(Protocol):
    """Compute the first bar index where a submitted order may be matched."""

    def earliest_match_index(self, *, submitted_bar_index: int, intent: OrderIntent) -> int: ...


@dataclass
class BarLatencyEngine:
    """Bar-counted latency policy.

    Orders are submitted after the strategy sees bar ``t``'s close, so the
    baseline earliest match is bar ``t+1``. ``latency_bars`` adds extra bars on
    top of that baseline; ``0`` preserves the legacy next-open causality.
    """

    latency_bars: int = 0

    def earliest_match_index(self, *, submitted_bar_index: int, intent: OrderIntent) -> int:
        del intent
        return submitted_bar_index + 1 + max(0, int(self.latency_bars))


__all__ = ["BarLatencyEngine", "LatencyEngine"]
