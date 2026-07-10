"""Event-interface adapter for the fast BarTouch matching mode."""

from __future__ import annotations

from dataclasses import dataclass

from .commands import apply_commands
from .events import BarLiquidityPulse, MarketEvent
from .types import (
    EffectiveOrderCommand,
    LiquidityOrder,
    MatchResult,
    MatchSlice,
    MatchingState,
    OrderTransition,
)


@dataclass(slots=True)
class BarTouchLiquidityMatcher:
    max_participation: float = 1.0
    market_fill_policy: str = "bar_participation"

    def __post_init__(self) -> None:
        if self.market_fill_policy not in {"bar_participation", "unlimited_fast"}:
            raise ValueError("unknown market_fill_policy")

    def on_event(
        self,
        event: MarketEvent,
        commands: list[EffectiveOrderCommand],
        state: MatchingState,
    ) -> MatchResult:
        result = MatchResult()
        result.transitions.extend(apply_commands(commands, state, event_id=event.event_id))
        if not isinstance(event, BarLiquidityPulse):
            return result

        capacity = max(0, int(event.volume_lots * min(max(self.max_participation, 0.0), 1.0)))
        candidates: list[tuple[LiquidityOrder, int, bool, frozenset[str]]] = []
        for order in state.active_orders(event.symbol):
            match = self._candidate(order, event)
            if match is None:
                conditional_ready = order.order_type not in {
                    "STOP",
                    "STOP_MARKET",
                    "TAKE_PROFIT",
                    "TAKE_PROFIT_MARKET",
                } or order.triggered
                marketable = (
                    order.price_ticks is not None
                    and (
                        order.price_ticks >= event.open_ticks
                        if order.side == "BUY"
                        else order.price_ticks <= event.open_ticks
                    )
                )
                if conditional_ready and order.post_only and not order.resting and marketable:
                    _terminate(order, "REJECTED")
                    result.transitions.append(
                        OrderTransition(
                            order.order_id,
                            "REJECTED",
                            "post-only-would-take",
                            event.event_id,
                        )
                    )
                elif (
                    conditional_ready
                    and order.time_in_force.upper() in {"IOC", "FOK"}
                ):
                    _terminate(order, "EXPIRED")
                    result.transitions.append(
                        OrderTransition(
                            order.order_id,
                            "EXPIRED",
                            "immediate-order-unfilled",
                            event.event_id,
                        )
                    )
                elif order.order_type in {"LIMIT", "STOP", "TAKE_PROFIT"}:
                    order.resting = True
                    result.transitions.append(OrderTransition(order.order_id, "WORKING", "rest", event.event_id))
                continue
            candidates.append((order, *match))

        for order, execution_ticks, is_maker, flags in _ordered_candidates(candidates):
            bypass = self.market_fill_policy == "unlimited_fast" and order.order_type in {
                "MARKET", "STOP_MARKET", "TAKE_PROFIT_MARKET",
            }
            executable = state.executable_lots(order)
            available = executable if bypass else capacity
            if order.time_in_force.upper() == "FOK" and (
                executable < order.remaining_lots
                or available < order.remaining_lots
            ):
                _terminate(order, "EXPIRED")
                result.transitions.append(OrderTransition(order.order_id, "EXPIRED", "FOK-unfilled", event.event_id))
                continue
            quantity = min(executable, available)
            if quantity <= 0:
                if state.executable_lots(order) == 0:
                    _terminate(order, "EXPIRED")
                    result.transitions.append(
                        OrderTransition(
                            order.order_id,
                            "EXPIRED",
                            "reduction-limit-exhausted",
                            event.event_id,
                        )
                    )
                elif order.order_type in {"MARKET", "STOP_MARKET", "TAKE_PROFIT_MARKET"} or order.time_in_force.upper() in {"IOC", "FOK"}:
                    _terminate(order, "EXPIRED")
                    result.transitions.append(OrderTransition(order.order_id, "EXPIRED", "liquidity-exhausted", event.event_id))
                else:
                    order.resting = True
                    result.transitions.append(OrderTransition(order.order_id, "WORKING", "zero-capacity", event.event_id))
                continue
            state.consume_execution(order, quantity)
            before = available if bypass else capacity
            if not bypass:
                capacity -= quantity
            after = before - quantity
            order.executed_lots += quantity
            result.slices.append(
                MatchSlice(
                    order_id=order.order_id,
                    event_id=event.event_id,
                    quantity_lots=quantity,
                    reference_price_ticks=execution_ticks,
                    execution_price_ticks=execution_ticks,
                    liquidity="maker" if is_maker else "taker",
                    capacity_before_lots=before,
                    capacity_after_lots=after,
                    model_flags=flags,
                )
            )
            if order.remaining_lots == 0:
                _terminate(order, "FILLED")
                result.transitions.append(OrderTransition(order.order_id, "FILLED", "fill", event.event_id))
            elif state.executable_lots(order) == 0:
                _terminate(order, "EXPIRED")
                result.transitions.append(
                    OrderTransition(
                        order.order_id,
                        "EXPIRED",
                        "reduction-limit-exhausted",
                        event.event_id,
                    )
                )
            elif order.order_type in {"MARKET", "STOP_MARKET", "TAKE_PROFIT_MARKET"} or order.time_in_force.upper() == "IOC":
                _terminate(order, "EXPIRED")
                result.transitions.append(OrderTransition(order.order_id, "EXPIRED", "remainder-expired", event.event_id))
            else:
                order.resting = True
                result.transitions.append(OrderTransition(order.order_id, "PARTIALLY_FILLED", "partial", event.event_id))
        return result

    def _candidate(
        self,
        order: LiquidityOrder,
        event: BarLiquidityPulse,
    ) -> tuple[int, bool, frozenset[str]] | None:
        otype = order.order_type
        flags = {"bar_touch", "bar_path_unresolved"}
        if otype in {"STOP_MARKET", "TAKE_PROFIT_MARKET", "STOP", "TAKE_PROFIT"} and not order.triggered:
            if not _bar_triggered(order, event):
                return None
            order.triggered = True
            flags.add("conditional-triggered")
        if otype in {"MARKET", "STOP_MARKET", "TAKE_PROFIT_MARKET"}:
            price = event.open_ticks if _open_crosses_trigger(order, event) else (order.trigger_ticks or event.open_ticks)
            return price, False, frozenset(flags)
        if order.price_ticks is None:
            return None
        marketable = (
            order.price_ticks >= event.open_ticks
            if order.side == "BUY"
            else order.price_ticks <= event.open_ticks
        )
        crossed = (
            event.low_ticks <= order.price_ticks
            if order.side == "BUY"
            else event.high_ticks >= order.price_ticks
        )
        if not (marketable or crossed):
            return None
        if order.post_only and not order.resting and marketable:
            return None
        is_maker = not (marketable and not order.resting)
        execution = order.price_ticks if is_maker else event.open_ticks
        return execution, is_maker, frozenset(flags)


def _terminate(order: LiquidityOrder, status: str) -> None:
    order.active = False
    order.resting = False
    order.terminal_status = status
    order.queue_ahead_lots = None


def _bar_triggered(order: LiquidityOrder, event: BarLiquidityPulse) -> bool:
    if order.trigger_ticks is None:
        return False
    if order.order_type in {"STOP", "STOP_MARKET"}:
        return event.high_ticks >= order.trigger_ticks if order.side == "BUY" else event.low_ticks <= order.trigger_ticks
    return event.low_ticks <= order.trigger_ticks if order.side == "BUY" else event.high_ticks >= order.trigger_ticks


def _open_crosses_trigger(order: LiquidityOrder, event: BarLiquidityPulse) -> bool:
    if order.trigger_ticks is None:
        return False
    if order.order_type in {"STOP", "STOP_MARKET"}:
        return event.open_ticks >= order.trigger_ticks if order.side == "BUY" else event.open_ticks <= order.trigger_ticks
    return event.open_ticks <= order.trigger_ticks if order.side == "BUY" else event.open_ticks >= order.trigger_ticks


def _ordered_candidates(
    candidates: list[tuple[LiquidityOrder, int, bool, frozenset[str]]],
) -> list[tuple[LiquidityOrder, int, bool, frozenset[str]]]:
    takers = sorted(
        (item for item in candidates if not item[2]),
        key=lambda item: (item[0].accepted_at_ns, item[0].sequence_id),
    )
    makers = sorted(
        (item for item in candidates if item[2]),
        key=lambda item: (
            0 if item[0].side == "BUY" else 1,
            -(item[0].price_ticks or 0) if item[0].side == "BUY" else (item[0].price_ticks or 0),
            item[0].accepted_at_ns,
            item[0].sequence_id,
        ),
    )
    return takers + makers


__all__ = ["BarTouchLiquidityMatcher"]
