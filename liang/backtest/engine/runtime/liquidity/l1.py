"""Observed L1 matcher driven by BBO, trade, and mark-price events."""

from __future__ import annotations

from dataclasses import dataclass

from .commands import apply_commands
from .events import BboUpdate, MarketEvent, MarkPriceUpdate, TradeTick
from .types import (
    EffectiveOrderCommand,
    LiquidityOrder,
    MatchResult,
    MatchSlice,
    MatchingState,
    OrderTransition,
)


_MARKET_TYPES = frozenset({"MARKET", "STOP_MARKET", "TAKE_PROFIT_MARKET"})
_LIMIT_TYPES = frozenset({"LIMIT", "STOP", "TAKE_PROFIT"})
_CONDITIONAL_TYPES = frozenset({"STOP_MARKET", "TAKE_PROFIT_MARKET", "STOP", "TAKE_PROFIT"})


@dataclass(slots=True)
class _BboCapacity:
    update_id: int
    bid_lots: int
    ask_lots: int


@dataclass(slots=True)
class L1ObservedLiquidityMatcher:
    visible_queue_multiplier: float = 1.0

    def on_event(
        self,
        event: MarketEvent,
        commands: list[EffectiveOrderCommand],
        state: MatchingState,
    ) -> MatchResult:
        result = MatchResult()
        result.transitions.extend(apply_commands(commands, state, event_id=event.event_id))
        self._initialize_activated_orders(event.symbol, state, result, event.event_id)

        if isinstance(event, BboUpdate):
            state.metadata[f"bbo:{event.symbol}"] = event
            state.metadata[f"bbo-capacity:{event.symbol}"] = _BboCapacity(
                event.update_id,
                max(event.bid_quantity_lots, 0),
                max(event.ask_quantity_lots, 0),
            )
            self._initialize_queues(event.symbol, state)
            self._match_takers(event, state, result)
        elif isinstance(event, TradeTick):
            self._initialize_queues(event.symbol, state)
            state.metadata[f"last:{event.symbol}"] = event.price_ticks
            self._trigger_conditionals(event.symbol, event.price_ticks, "LAST_PRICE", state, result, event)
            self._match_takers(event, state, result)
            self._match_passive_trade(event, state, result)
            self._consume_observed_trade_capacity(event, state)
        elif isinstance(event, MarkPriceUpdate):
            self._initialize_queues(event.symbol, state)
            state.metadata[f"mark:{event.symbol}"] = event.price_ticks
            self._trigger_conditionals(event.symbol, event.price_ticks, "MARK_PRICE", state, result, event)
            self._match_takers(event, state, result)
        return result

    def _initialize_activated_orders(
        self,
        symbol: str,
        state: MatchingState,
        result: MatchResult,
        event_id: str,
    ) -> None:
        for transition in list(result.transitions):
            if transition.status != "ACCEPTED":
                continue
            order = state.orders.get(transition.order_id)
            if order is None or order.symbol != symbol:
                continue
            if order.order_type in _CONDITIONAL_TYPES:
                continue
            if order.order_type in _LIMIT_TYPES:
                order.resting = True
                result.transitions.append(OrderTransition(order.order_id, "WORKING", "rest", event_id))

    def _initialize_queues(self, symbol: str, state: MatchingState) -> None:
        bbo = state.metadata.get(f"bbo:{symbol}")
        if not isinstance(bbo, BboUpdate):
            return
        for order in state.active_orders(symbol):
            if (
                not order.resting
                or order.price_ticks is None
                or order.queue_ahead_lots is not None
            ):
                continue
            key = _queue_key(order)
            existing = [
                candidate
                for candidate in state.active_orders(symbol)
                if candidate is not order
                and candidate.resting
                and candidate.side == order.side
                and candidate.price_ticks == order.price_ticks
                and candidate.queue_ahead_lots is not None
            ]
            if existing and key in state.metadata:
                order.queue_ahead_lots = int(state.metadata[key])
                continue
            visible = 0
            if order.side == "BUY" and order.price_ticks == bbo.bid_price_ticks:
                visible = bbo.bid_quantity_lots
            elif order.side == "SELL" and order.price_ticks == bbo.ask_price_ticks:
                visible = bbo.ask_quantity_lots
            elif order.side == "BUY" and bbo.bid_price_ticks < order.price_ticks < bbo.ask_price_ticks:
                visible = 0
            elif order.side == "SELL" and bbo.bid_price_ticks < order.price_ticks < bbo.ask_price_ticks:
                visible = 0
            else:
                continue
            queue = max(0, int(visible * max(self.visible_queue_multiplier, 0.0)))
            state.metadata[key] = queue
            order.queue_ahead_lots = queue

    def _trigger_conditionals(
        self,
        symbol: str,
        price_ticks: int,
        working_type: str,
        state: MatchingState,
        result: MatchResult,
        event: MarketEvent,
    ) -> None:
        for order in _price_time_orders(state.active_orders(symbol)):
            if order.triggered or order.order_type not in _CONDITIONAL_TYPES:
                continue
            if order.working_type.upper() != working_type:
                continue
            if not _triggered(order, price_ticks):
                continue
            order.triggered = True
            order.resting = order.order_type in {"STOP", "TAKE_PROFIT"}
            result.transitions.append(
                OrderTransition(order.order_id, "TRIGGERED", working_type.lower(), event.event_id)
            )
        self._initialize_queues(symbol, state)

    def _match_takers(
        self,
        event: MarketEvent,
        state: MatchingState,
        result: MatchResult,
    ) -> None:
        bbo = state.metadata.get(f"bbo:{event.symbol}")
        capacity = state.metadata.get(f"bbo-capacity:{event.symbol}")
        if not isinstance(bbo, BboUpdate) or not isinstance(capacity, _BboCapacity):
            return
        candidates = [
            order
            for order in state.active_orders(event.symbol)
            if _is_taker_candidate(order, bbo)
        ]
        candidates.sort(key=lambda order: (order.accepted_at_ns, order.sequence_id))
        for order in candidates:
            available = capacity.ask_lots if order.side == "BUY" else capacity.bid_lots
            reference = bbo.ask_price_ticks if order.side == "BUY" else bbo.bid_price_ticks
            tif = order.time_in_force.upper()
            if order.post_only:
                order.active = False
                result.transitions.append(
                    OrderTransition(order.order_id, "REJECTED", "post-only-would-take", event.event_id)
                )
                continue
            if tif == "FOK" and available < order.remaining_lots:
                order.active = False
                result.transitions.append(
                    OrderTransition(order.order_id, "EXPIRED", "FOK-liquidity-exhausted", event.event_id)
                )
                continue
            quantity = min(order.remaining_lots, available)
            if quantity > 0:
                before = available
                after = available - quantity
                if order.side == "BUY":
                    capacity.ask_lots = after
                else:
                    capacity.bid_lots = after
                execution = reference
                if order.price_ticks is not None:
                    execution = (
                        min(execution, order.price_ticks)
                        if order.side == "BUY"
                        else max(execution, order.price_ticks)
                    )
                order.executed_lots += quantity
                result.slices.append(
                    MatchSlice(
                        order_id=order.order_id,
                        event_id=event.event_id,
                        quantity_lots=quantity,
                        reference_price_ticks=reference,
                        execution_price_ticks=execution,
                        liquidity="taker",
                        capacity_before_lots=before,
                        capacity_after_lots=after,
                        model_flags=frozenset({"l1_observed"}),
                    )
                )
            if order.remaining_lots == 0:
                order.active = False
                result.transitions.append(OrderTransition(order.order_id, "FILLED", "taker", event.event_id))
            elif order.order_type in _MARKET_TYPES or tif == "IOC":
                order.active = False
                result.transitions.append(
                    OrderTransition(order.order_id, "EXPIRED", "visible-liquidity-exhausted", event.event_id)
                )
            else:
                order.resting = True
                order.queue_ahead_lots = 0
                state.metadata[_queue_key(order)] = 0
                status = "PARTIALLY_FILLED" if order.executed_lots > 0 else "WORKING"
                result.transitions.append(OrderTransition(order.order_id, status, "remainder-rests", event.event_id))

    def _match_passive_trade(
        self,
        event: TradeTick,
        state: MatchingState,
        result: MatchResult,
    ) -> None:
        passive_side = "BUY" if event.aggressor_side.upper() == "SELL" else "SELL"
        candidates = [
            order
            for order in state.active_orders(event.symbol)
            if order.resting
            and order.price_ticks is not None
            and order.side == passive_side
            and _trade_reaches_order(event.price_ticks, order)
        ]
        candidates = _price_time_orders(candidates)
        trade_remaining = max(event.quantity_lots, 0)
        for order in candidates:
            if trade_remaining <= 0:
                break
            key = _queue_key(order)
            queue_before = int(state.metadata.get(key, order.queue_ahead_lots or 0))
            queue_after = max(queue_before - trade_remaining, 0)
            consumed_ahead = queue_before - queue_after
            trade_remaining -= consumed_ahead
            state.metadata[key] = queue_after
            order.queue_ahead_lots = queue_after
            if trade_remaining <= 0:
                continue
            quantity = min(order.remaining_lots, trade_remaining)
            if quantity <= 0:
                continue
            before = trade_remaining
            trade_remaining -= quantity
            order.executed_lots += quantity
            result.slices.append(
                MatchSlice(
                    order_id=order.order_id,
                    event_id=event.event_id,
                    quantity_lots=quantity,
                    reference_price_ticks=event.price_ticks,
                    execution_price_ticks=order.price_ticks,
                    liquidity="maker",
                    capacity_before_lots=before,
                    capacity_after_lots=trade_remaining,
                    queue_before_lots=queue_before,
                    queue_after_lots=queue_after,
                    model_flags=frozenset({"l1_observed", "queue_ahead"}),
                )
            )
            if order.remaining_lots == 0:
                order.active = False
                result.transitions.append(OrderTransition(order.order_id, "FILLED", "passive-trade", event.event_id))
            else:
                result.transitions.append(
                    OrderTransition(order.order_id, "PARTIALLY_FILLED", "passive-trade", event.event_id)
                )

    @staticmethod
    def _consume_observed_trade_capacity(event: TradeTick, state: MatchingState) -> None:
        capacity = state.metadata.get(f"bbo-capacity:{event.symbol}")
        if not isinstance(capacity, _BboCapacity):
            return
        quantity = max(event.quantity_lots, 0)
        if event.aggressor_side.upper() == "BUY":
            capacity.ask_lots = max(capacity.ask_lots - quantity, 0)
        elif event.aggressor_side.upper() == "SELL":
            capacity.bid_lots = max(capacity.bid_lots - quantity, 0)


def _queue_key(order: LiquidityOrder) -> str:
    return f"queue:{order.symbol}:{order.side}:{order.price_ticks}"


def _conditional_ready(order: LiquidityOrder) -> bool:
    return order.order_type not in _CONDITIONAL_TYPES or order.triggered


def _is_taker_candidate(order: LiquidityOrder, bbo: BboUpdate) -> bool:
    if not _conditional_ready(order):
        return False
    if order.order_type in _MARKET_TYPES:
        return True
    if order.order_type not in _LIMIT_TYPES or order.price_ticks is None:
        return False
    return (
        order.price_ticks >= bbo.ask_price_ticks
        if order.side == "BUY"
        else order.price_ticks <= bbo.bid_price_ticks
    )


def _triggered(order: LiquidityOrder, price_ticks: int) -> bool:
    trigger = order.trigger_ticks
    if trigger is None:
        return False
    if order.order_type in {"STOP", "STOP_MARKET"}:
        return price_ticks >= trigger if order.side == "BUY" else price_ticks <= trigger
    return price_ticks <= trigger if order.side == "BUY" else price_ticks >= trigger


def _trade_reaches_order(trade_ticks: int, order: LiquidityOrder) -> bool:
    if order.price_ticks is None:
        return False
    return trade_ticks == order.price_ticks


def _price_time_orders(orders: list[LiquidityOrder]) -> list[LiquidityOrder]:
    return sorted(
        orders,
        key=lambda order: (
            0 if order.side == "BUY" else 1,
            -(order.price_ticks or 0) if order.side == "BUY" else (order.price_ticks or 0),
            order.accepted_at_ns,
            order.sequence_id,
        ),
    )


__all__ = ["L1ObservedLiquidityMatcher"]
