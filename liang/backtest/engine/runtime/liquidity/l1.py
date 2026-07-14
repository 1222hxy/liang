"""Observed L1 matcher driven by BBO, trade, and mark-price events."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from typing import Any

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
class _QueueLevel:
    ahead_lots: int
    order_ids: set[str] = field(default_factory=set)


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
        self._prune_queue_levels(event.symbol, state)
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
        self._expire_unmatched_immediate_orders(event, state, result)
        self._expire_capped_remainders(event, state, result)
        self._prune_queue_levels(event.symbol, state)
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
            if (
                order is None
                or order.symbol != symbol
                or not order.active
                or order.terminal_status is not None
            ):
                continue
            if order.order_type in _CONDITIONAL_TYPES:
                continue
            if (
                order.order_type in _LIMIT_TYPES
                and order.time_in_force.upper() not in {"IOC", "FOK"}
            ):
                order.resting = True
                result.transitions.append(OrderTransition(order.order_id, "WORKING", "rest", event_id))

    def _initialize_queues(self, symbol: str, state: MatchingState) -> None:
        bbo = state.metadata.get(f"bbo:{symbol}")
        if not isinstance(bbo, BboUpdate):
            return
        for order in state.active_orders(symbol):
            if not order.resting or order.price_ticks is None:
                continue
            key = _queue_key(order)
            existing = state.metadata.get(key)
            if isinstance(existing, _QueueLevel):
                existing.order_ids.add(order.order_id)
                self._sync_queue_level(key, existing, state)
                continue
            if isinstance(existing, int):
                level = _QueueLevel(max(existing, 0), {order.order_id})
                state.metadata[key] = level
                self._sync_queue_level(key, level, state)
                continue
            visible = _visible_queue_lots(order, bbo)
            if visible is None:
                continue
            queue = max(0, int(visible * max(self.visible_queue_multiplier, 0.0)))
            level = _QueueLevel(queue, {order.order_id})
            state.metadata[key] = level
            self._sync_queue_level(key, level, state)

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
            order.book_entry_event_id = event.event_id
            order.resting = (
                order.order_type in {"STOP", "TAKE_PROFIT"}
                and order.time_in_force.upper() not in {"IOC", "FOK"}
            )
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
            if _is_taker_candidate(order, bbo, event.event_id)
        ]
        candidates.sort(key=lambda order: (order.accepted_at_ns, order.sequence_id))
        for order in candidates:
            available = max(capacity.ask_lots if order.side == "BUY" else capacity.bid_lots, 0)
            reference = bbo.ask_price_ticks if order.side == "BUY" else bbo.bid_price_ticks
            tif = order.time_in_force.upper()
            if order.post_only:
                self._terminate_order(order, "REJECTED", state)
                result.transitions.append(
                    OrderTransition(order.order_id, "REJECTED", "post-only-would-take", event.event_id)
                )
                continue
            executable = state.executable_lots(order)
            if tif == "FOK" and (
                executable < order.remaining_lots or available < order.remaining_lots
            ):
                self._terminate_order(order, "EXPIRED", state)
                result.transitions.append(
                    OrderTransition(order.order_id, "EXPIRED", "FOK-liquidity-exhausted", event.event_id)
                )
                continue
            quantity = min(executable, available)
            if quantity > 0:
                state.consume_execution(order, quantity)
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
                self._terminate_order(order, "FILLED", state)
                result.transitions.append(OrderTransition(order.order_id, "FILLED", "taker", event.event_id))
            elif state.executable_lots(order) == 0:
                self._terminate_order(order, "EXPIRED", state)
                result.transitions.append(
                    OrderTransition(
                        order.order_id,
                        "EXPIRED",
                        "reduction-limit-exhausted",
                        event.event_id,
                    )
                )
            elif order.order_type in _MARKET_TYPES or tif in {"IOC", "FOK"}:
                self._terminate_order(order, "EXPIRED", state)
                result.transitions.append(
                    OrderTransition(order.order_id, "EXPIRED", "visible-liquidity-exhausted", event.event_id)
                )
            else:
                order.resting = True
                self._join_queue(order, state, initial_ahead_lots=0)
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
        processed_levels: set[str] = set()
        for order in candidates:
            if trade_remaining <= 0:
                break
            key = _queue_key(order)
            level = self._queue_level(order, state)
            queue_before = level.ahead_lots
            queue_after = queue_before
            if key not in processed_levels:
                queue_after = max(queue_before - trade_remaining, 0)
                consumed_ahead = queue_before - queue_after
                trade_remaining -= consumed_ahead
                level.ahead_lots = queue_after
                processed_levels.add(key)
                self._sync_queue_level(key, level, state)
            if trade_remaining <= 0:
                continue
            quantity = min(state.executable_lots(order), trade_remaining)
            if quantity <= 0:
                if order.remaining_lots > 0 and state.executable_lots(order) == 0:
                    self._terminate_order(order, "EXPIRED", state)
                    result.transitions.append(
                        OrderTransition(
                            order.order_id,
                            "EXPIRED",
                            "reduction-limit-exhausted",
                            event.event_id,
                        )
                    )
                continue
            state.consume_execution(order, quantity)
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
                self._terminate_order(order, "FILLED", state)
                result.transitions.append(OrderTransition(order.order_id, "FILLED", "passive-trade", event.event_id))
            elif state.executable_lots(order) == 0:
                self._terminate_order(order, "EXPIRED", state)
                result.transitions.append(
                    OrderTransition(
                        order.order_id,
                        "EXPIRED",
                        "reduction-limit-exhausted",
                        event.event_id,
                    )
                )
            else:
                result.transitions.append(
                    OrderTransition(order.order_id, "PARTIALLY_FILLED", "passive-trade", event.event_id)
                )

    def _expire_unmatched_immediate_orders(
        self,
        event: MarketEvent,
        state: MatchingState,
        result: MatchResult,
    ) -> None:
        for order in _price_time_orders(state.active_orders(event.symbol)):
            if not _conditional_ready(order):
                continue
            tif = order.time_in_force.upper()
            if order.order_type not in _MARKET_TYPES and tif not in {"IOC", "FOK"}:
                continue
            reason = (
                "reduction-limit-exhausted"
                if state.executable_lots(order) == 0
                else "immediate-order-unfilled"
            )
            self._terminate_order(order, "EXPIRED", state)
            result.transitions.append(
                OrderTransition(order.order_id, "EXPIRED", reason, event.event_id)
            )

    def _expire_capped_remainders(
        self,
        event: MarketEvent,
        state: MatchingState,
        result: MatchResult,
    ) -> None:
        for order in _price_time_orders(state.active_orders(event.symbol)):
            if not _conditional_ready(order):
                continue
            if order.remaining_lots <= 0 or state.executable_lots(order) > 0:
                continue
            self._terminate_order(order, "EXPIRED", state)
            result.transitions.append(
                OrderTransition(
                    order.order_id,
                    "EXPIRED",
                    "reduction-limit-exhausted",
                    event.event_id,
                )
            )

    def _join_queue(
        self,
        order: LiquidityOrder,
        state: MatchingState,
        *,
        initial_ahead_lots: int,
    ) -> _QueueLevel:
        key = _queue_key(order)
        existing = state.metadata.get(key)
        if isinstance(existing, _QueueLevel):
            level = existing
        elif isinstance(existing, int):
            level = _QueueLevel(max(existing, 0))
            state.metadata[key] = level
        else:
            level = _QueueLevel(max(initial_ahead_lots, 0))
            state.metadata[key] = level
        level.order_ids.add(order.order_id)
        self._sync_queue_level(key, level, state)
        return level

    def _queue_level(self, order: LiquidityOrder, state: MatchingState) -> _QueueLevel:
        initial = order.queue_ahead_lots or 0
        return self._join_queue(order, state, initial_ahead_lots=initial)

    def _sync_queue_level(
        self,
        key: str,
        level: _QueueLevel,
        state: MatchingState,
    ) -> None:
        for order_id in list(level.order_ids):
            order = state.orders.get(order_id)
            if (
                order is None
                or not order.active
                or not order.resting
                or order.terminal_status is not None
                or _queue_key(order) != key
            ):
                level.order_ids.discard(order_id)
                if order is not None:
                    order.queue_ahead_lots = None
                continue
            order.queue_ahead_lots = level.ahead_lots
        if not level.order_ids:
            state.metadata.pop(key, None)

    def _prune_queue_levels(self, symbol: str, state: MatchingState) -> None:
        prefix = f"queue:{symbol}:"
        for key, value in list(state.metadata.items()):
            if key.startswith(prefix) and isinstance(value, _QueueLevel):
                self._sync_queue_level(key, value, state)

    def _terminate_order(
        self,
        order: LiquidityOrder,
        status: str,
        state: MatchingState,
    ) -> None:
        key = _queue_key(order) if order.price_ticks is not None else None
        order.active = False
        order.resting = False
        order.terminal_status = status
        order.queue_ahead_lots = None
        if key is None:
            return
        level = state.metadata.get(key)
        if isinstance(level, _QueueLevel):
            level.order_ids.discard(order.order_id)
            self._sync_queue_level(key, level, state)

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


def snapshot_l1_metadata(value: Mapping[str, object]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, item in sorted(value.items()):
        if isinstance(item, BboUpdate):
            payload = asdict(item)
            payload.pop("event_type", None)
            result[key] = {"type": "bbo", "value": payload}
        elif isinstance(item, _BboCapacity):
            result[key] = {"type": "capacity", "value": asdict(item)}
        elif isinstance(item, _QueueLevel):
            result[key] = {
                "type": "queue",
                "value": {
                    "aheadLots": item.ahead_lots,
                    "orderIds": sorted(item.order_ids),
                },
            }
        elif type(item) is int:
            result[key] = {"type": "integer", "value": item}
        else:
            raise ValueError(
                f"unsupported L1 matching metadata type: {type(item).__name__}"
            )
    return result


def restore_l1_metadata(value: Mapping[str, Any]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, row in value.items():
        if not isinstance(row, Mapping):
            raise ValueError("L1 matching metadata row must be an object")
        kind = row.get("type")
        payload = row.get("value")
        if kind == "bbo" and isinstance(payload, Mapping):
            result[str(key)] = BboUpdate(**dict(payload))
        elif kind == "capacity" and isinstance(payload, Mapping):
            result[str(key)] = _BboCapacity(**dict(payload))
        elif kind == "queue" and isinstance(payload, Mapping):
            result[str(key)] = _QueueLevel(
                ahead_lots=int(payload.get("aheadLots", 0)),
                order_ids={str(item) for item in payload.get("orderIds") or []},
            )
        elif kind == "integer" and type(payload) is int:
            result[str(key)] = payload
        else:
            raise ValueError("invalid L1 matching metadata checkpoint")
    return result


def _queue_key(order: LiquidityOrder) -> str:
    return f"queue:{order.symbol}:{order.side}:{order.price_ticks}"


def _conditional_ready(order: LiquidityOrder) -> bool:
    return order.order_type not in _CONDITIONAL_TYPES or order.triggered


def _is_taker_candidate(
    order: LiquidityOrder,
    bbo: BboUpdate,
    event_id: str,
) -> bool:
    if not _conditional_ready(order):
        return False
    if order.order_type in _MARKET_TYPES:
        return True
    if order.order_type not in _LIMIT_TYPES or order.price_ticks is None:
        return False
    if order.resting and order.book_entry_event_id != event_id:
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
    return (
        trade_ticks <= order.price_ticks
        if order.side == "BUY"
        else trade_ticks >= order.price_ticks
    )


def _visible_queue_lots(order: LiquidityOrder, bbo: BboUpdate) -> int | None:
    if order.price_ticks is None:
        return None
    if order.side == "BUY" and order.price_ticks == bbo.bid_price_ticks:
        return bbo.bid_quantity_lots
    if order.side == "SELL" and order.price_ticks == bbo.ask_price_ticks:
        return bbo.ask_quantity_lots
    if bbo.bid_price_ticks < order.price_ticks < bbo.ask_price_ticks:
        return 0
    return None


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


__all__ = [
    "L1ObservedLiquidityMatcher",
    "restore_l1_metadata",
    "snapshot_l1_metadata",
]
