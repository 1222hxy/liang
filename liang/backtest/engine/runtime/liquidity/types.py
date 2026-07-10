"""Order commands, matching state, slices, and lifecycle transitions."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Protocol

from .events import MarketEvent


class EffectiveCommandType(str, Enum):
    ACTIVATE = "activate"
    CANCEL = "cancel"


@dataclass(frozen=True, slots=True)
class EffectiveOrderCommand:
    command_id: str
    order_id: str
    command_type: EffectiveCommandType
    submitted_at_ns: int
    effective_at_ns: int
    sequence_id: int


@dataclass(slots=True)
class LiquidityOrder:
    order_id: str
    symbol: str
    side: str
    order_type: str
    quantity_lots: int
    accepted_at_ns: int
    sequence_id: int
    price_ticks: int | None = None
    trigger_ticks: int | None = None
    working_type: str = "LAST_PRICE"
    time_in_force: str = "GTC"
    position_side: str = "BOTH"
    post_only: bool = False
    reduce_only: bool = False
    close_position: bool = False
    executed_lots: int = 0
    active: bool = False
    triggered: bool = False
    resting: bool = False
    queue_ahead_lots: int | None = None
    activation_applied: bool = False
    terminal_status: str | None = None
    book_entry_event_id: str | None = None
    execution_limit_lots: int | None = None

    @property
    def remaining_lots(self) -> int:
        return max(self.quantity_lots - self.executed_lots, 0)

    @property
    def executable_remaining_lots(self) -> int:
        remaining = self.remaining_lots
        if self.execution_limit_lots is None:
            return remaining
        return min(remaining, max(self.execution_limit_lots - self.executed_lots, 0))


@dataclass(frozen=True, slots=True)
class MatchSlice:
    order_id: str
    event_id: str
    quantity_lots: int
    reference_price_ticks: int
    execution_price_ticks: int
    liquidity: str
    capacity_before_lots: int
    capacity_after_lots: int
    queue_before_lots: int | None = None
    queue_after_lots: int | None = None
    model_flags: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class OrderTransition:
    order_id: str
    status: str
    reason: str
    event_id: str


@dataclass(slots=True)
class MatchResult:
    slices: list[MatchSlice] = field(default_factory=list)
    transitions: list[OrderTransition] = field(default_factory=list)

    def extend(self, other: "MatchResult") -> None:
        self.slices.extend(other.slices)
        self.transitions.extend(other.transitions)


@dataclass(slots=True)
class MatchingState:
    orders: dict[str, LiquidityOrder] = field(default_factory=dict)
    metadata: dict[str, object] = field(default_factory=dict)

    def active_orders(self, symbol: str) -> list[LiquidityOrder]:
        return [
            order
            for order in self.orders.values()
            if order.symbol == symbol and order.active and order.remaining_lots > 0
        ]


class LiquidityMatcher(Protocol):
    def on_event(
        self,
        event: MarketEvent,
        commands: list[EffectiveOrderCommand],
        state: MatchingState,
    ) -> MatchResult: ...


__all__ = [
    "EffectiveCommandType",
    "EffectiveOrderCommand",
    "LiquidityMatcher",
    "LiquidityOrder",
    "MatchResult",
    "MatchSlice",
    "MatchingState",
    "OrderTransition",
]
