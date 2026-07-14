from __future__ import annotations

import json

import pytest

from liang.backtest.engine.runtime.liquidity import (
    BarClose,
    BarLiquidityPulse,
    BarTouchLiquidityMatcher,
    BboUpdate,
    EffectiveCommandType,
    EffectiveOrderCommand,
    EventOrderGateway,
    EventLatencyModel,
    InstrumentPrecision,
    L1ObservedLiquidityMatcher,
    LiquidityOrder,
    MarkPriceUpdate,
    MatchingState,
    TradeTick,
    L1EngineConfig,
    run_l1_backtest,
)
from liang.backtest.engine.broker import CostModel, ExchangeRules
from liang.backtest.engine.runtime.liquidity.account import ObservedFuturesAccount
from liang.backtest.engine.runtime.types import OrderIntent, OrderStatus


def _command(order: LiquidityOrder, sequence: int = 1) -> EffectiveOrderCommand:
    return EffectiveOrderCommand(
        command_id=f"cmd-{sequence}",
        order_id=order.order_id,
        command_type=EffectiveCommandType.ACTIVATE,
        submitted_at_ns=0,
        effective_at_ns=0,
        sequence_id=sequence,
    )


def _bbo(
    *,
    seq: int = 1,
    bid: int = 100,
    ask: int = 101,
    bid_qty: int = 100,
    ask_qty: int = 100,
) -> BboUpdate:
    return BboUpdate(
        event_id=f"bbo-{seq}",
        symbol="BTCUSDT",
        exchange_ts_ns=seq,
        local_receive_ts_ns=seq,
        receive_seq=seq,
        bid_price_ticks=bid,
        bid_quantity_lots=bid_qty,
        ask_price_ticks=ask,
        ask_quantity_lots=ask_qty,
        update_id=seq,
    )


def _trade(*, seq: int, side: str, price: int, qty: int) -> TradeTick:
    return TradeTick(
        event_id=f"trade-{seq}",
        symbol="BTCUSDT",
        exchange_ts_ns=seq,
        local_receive_ts_ns=seq,
        receive_seq=seq,
        price_ticks=price,
        quantity_lots=qty,
        aggressor_side=side,
        trade_id=seq,
    )


def test_fixed_point_requires_tick_alignment_and_floors_lots():
    precision = InstrumentPrecision.from_values("0.10", "0.001")
    assert precision.price_to_ticks("100.20") == 1002
    assert precision.quantity_to_lots("1.2349") == 1234
    assert str(precision.ticks_to_decimal(1002)) == "100.20"
    with pytest.raises(ValueError):
        precision.price_to_ticks("100.25")


def test_event_latency_uses_nanosecond_effective_times():
    command = EventLatencyModel(submit_latency_ms=12.5).effective_command(
        command_id="c1",
        order_id="o1",
        command_type=EffectiveCommandType.ACTIVATE,
        submitted_at_ns=1_000,
        sequence_id=1,
    )
    assert command.effective_at_ns == 12_501_000


def test_l1_taker_orders_share_visible_bbo_quantity():
    first = LiquidityOrder("o1", "BTCUSDT", "BUY", "MARKET", 80, 1, 1)
    second = LiquidityOrder("o2", "BTCUSDT", "BUY", "MARKET", 80, 2, 2)
    state = MatchingState(orders={first.order_id: first, second.order_id: second})

    result = L1ObservedLiquidityMatcher().on_event(
        _bbo(ask_qty=100),
        [_command(first, 1), _command(second, 2)],
        state,
    )

    assert [(item.order_id, item.quantity_lots) for item in result.slices] == [
        ("o1", 80),
        ("o2", 20),
    ]
    assert first.active is False
    assert second.active is False
    assert any(item.order_id == "o2" and item.status == "EXPIRED" for item in result.transitions)


def test_l1_bbo_without_trade_does_not_fill_passive_order():
    order = LiquidityOrder("o1", "BTCUSDT", "BUY", "LIMIT", 20, 1, 1, price_ticks=100)
    state = MatchingState(orders={order.order_id: order})

    result = L1ObservedLiquidityMatcher().on_event(_bbo(bid_qty=50), [_command(order)], state)

    assert result.slices == []
    assert order.active is True
    assert order.queue_ahead_lots == 50


def test_l1_trade_consumes_shared_queue_then_local_fifo():
    first = LiquidityOrder("o1", "BTCUSDT", "BUY", "LIMIT", 60, 1, 1, price_ticks=100)
    second = LiquidityOrder("o2", "BTCUSDT", "BUY", "LIMIT", 60, 2, 2, price_ticks=100)
    state = MatchingState(orders={first.order_id: first, second.order_id: second})
    matcher = L1ObservedLiquidityMatcher()
    matcher.on_event(_bbo(bid_qty=50), [_command(first, 1), _command(second, 2)], state)

    result = matcher.on_event(_trade(seq=2, side="SELL", price=100, qty=150), [], state)

    assert [(item.order_id, item.quantity_lots) for item in result.slices] == [
        ("o1", 60),
        ("o2", 40),
    ]
    assert first.active is False
    assert second.remaining_lots == 20


def test_bbo_quantity_drop_does_not_reduce_queue_ahead_without_trade():
    order = LiquidityOrder("o1", "BTCUSDT", "BUY", "LIMIT", 20, 1, 1, price_ticks=100)
    state = MatchingState(orders={order.order_id: order})
    matcher = L1ObservedLiquidityMatcher()
    matcher.on_event(_bbo(seq=1, bid_qty=50), [_command(order)], state)

    matcher.on_event(_bbo(seq=2, bid_qty=10), [], state)
    result = matcher.on_event(_trade(seq=3, side="SELL", price=100, qty=20), [], state)

    assert result.slices == []
    assert order.queue_ahead_lots == 30


def test_limit_activated_on_trade_event_still_gets_visible_queue_ahead():
    order = LiquidityOrder("o1", "BTCUSDT", "BUY", "LIMIT", 20, 1, 1, price_ticks=100)
    state = MatchingState(orders={order.order_id: order})
    matcher = L1ObservedLiquidityMatcher()
    matcher.on_event(_bbo(seq=1, bid_qty=50), [], state)

    result = matcher.on_event(
        _trade(seq=2, side="SELL", price=100, qty=20),
        [_command(order)],
        state,
    )

    assert result.slices == []
    assert order.queue_ahead_lots == 30


def test_trade_consumes_stale_bbo_capacity_before_next_event():
    order = LiquidityOrder("o1", "BTCUSDT", "BUY", "MARKET", 80, 1, 1)
    state = MatchingState(orders={order.order_id: order})
    matcher = L1ObservedLiquidityMatcher()
    matcher.on_event(_bbo(seq=1, ask_qty=100), [], state)
    matcher.on_event(_trade(seq=2, side="BUY", price=101, qty=60), [], state)
    mark = MarkPriceUpdate(
        event_id="mark-3", symbol="BTCUSDT", exchange_ts_ns=3,
        local_receive_ts_ns=3, receive_seq=3, price_ticks=101,
    )

    result = matcher.on_event(mark, [_command(order)], state)

    assert [(item.quantity_lots, item.capacity_after_lots) for item in result.slices] == [(40, 0)]
    assert any(item.status == "EXPIRED" for item in result.transitions)


def test_passive_trade_through_fills_at_resting_limit_as_maker():
    order = LiquidityOrder("o1", "BTCUSDT", "BUY", "LIMIT", 20, 1, 1, price_ticks=100)
    state = MatchingState(orders={order.order_id: order})
    matcher = L1ObservedLiquidityMatcher(visible_queue_multiplier=0)
    matcher.on_event(_bbo(seq=1), [_command(order)], state)

    result = matcher.on_event(_trade(seq=2, side="SELL", price=99, qty=20), [], state)

    assert [
        (
            item.quantity_lots,
            item.reference_price_ticks,
            item.execution_price_ticks,
            item.liquidity,
        )
        for item in result.slices
    ] == [(20, 99, 100, "maker")]
    assert order.terminal_status == "FILLED"


def test_passive_trade_must_reach_limit_in_the_adverse_direction():
    order = LiquidityOrder("o1", "BTCUSDT", "BUY", "LIMIT", 20, 1, 1, price_ticks=100)
    state = MatchingState(orders={order.order_id: order})
    matcher = L1ObservedLiquidityMatcher(visible_queue_multiplier=0)
    matcher.on_event(_bbo(seq=1), [_command(order)], state)

    result = matcher.on_event(_trade(seq=2, side="SELL", price=101, qty=20), [], state)

    assert result.slices == []
    assert order.active is True


def test_resting_post_only_order_survives_bbo_cross_and_fills_as_maker():
    order = LiquidityOrder(
        "o1",
        "BTCUSDT",
        "BUY",
        "LIMIT",
        20,
        1,
        1,
        price_ticks=100,
        post_only=True,
    )
    state = MatchingState(orders={order.order_id: order})
    matcher = L1ObservedLiquidityMatcher(visible_queue_multiplier=0)
    matcher.on_event(_bbo(seq=1), [_command(order)], state)

    crossed = matcher.on_event(_bbo(seq=2, bid=98, ask=99), [], state)

    assert crossed.slices == []
    assert not any(item.status == "REJECTED" for item in crossed.transitions)
    assert order.active is True
    assert order.resting is True

    filled = matcher.on_event(_trade(seq=3, side="SELL", price=99, qty=20), [], state)

    assert [(item.execution_price_ticks, item.liquidity) for item in filled.slices] == [
        (100, "maker"),
    ]


def test_new_marketable_post_only_order_is_rejected():
    order = LiquidityOrder(
        "o1",
        "BTCUSDT",
        "BUY",
        "LIMIT",
        20,
        1,
        1,
        price_ticks=101,
        post_only=True,
    )
    state = MatchingState(orders={order.order_id: order})

    result = L1ObservedLiquidityMatcher().on_event(_bbo(seq=1), [_command(order)], state)

    assert result.slices == []
    assert any(item.status == "REJECTED" for item in result.transitions)
    assert order.terminal_status == "REJECTED"


def test_non_marketable_ioc_expires_without_resting():
    order = LiquidityOrder(
        "o1",
        "BTCUSDT",
        "BUY",
        "LIMIT",
        20,
        1,
        1,
        price_ticks=99,
        time_in_force="IOC",
    )
    state = MatchingState(orders={order.order_id: order})

    result = L1ObservedLiquidityMatcher().on_event(_bbo(seq=1), [_command(order)], state)

    assert result.slices == []
    assert any(item.status == "EXPIRED" for item in result.transitions)
    assert order.resting is False
    assert order.terminal_status == "EXPIRED"


def test_ioc_fills_visible_part_and_expires_remainder():
    order = LiquidityOrder(
        "o1",
        "BTCUSDT",
        "BUY",
        "LIMIT",
        10,
        1,
        1,
        price_ticks=101,
        time_in_force="IOC",
    )
    state = MatchingState(orders={order.order_id: order})

    result = L1ObservedLiquidityMatcher().on_event(
        _bbo(seq=1, ask_qty=4),
        [_command(order)],
        state,
    )

    assert [(item.quantity_lots, item.liquidity) for item in result.slices] == [(4, "taker")]
    assert order.executed_lots == 4
    assert order.remaining_lots == 6
    assert order.terminal_status == "EXPIRED"


def test_fok_with_insufficient_visible_capacity_has_zero_fill():
    order = LiquidityOrder(
        "o1",
        "BTCUSDT",
        "BUY",
        "LIMIT",
        10,
        1,
        1,
        price_ticks=101,
        time_in_force="FOK",
    )
    state = MatchingState(orders={order.order_id: order})

    result = L1ObservedLiquidityMatcher().on_event(
        _bbo(seq=1, ask_qty=4),
        [_command(order)],
        state,
    )

    assert result.slices == []
    assert order.executed_lots == 0
    assert order.terminal_status == "EXPIRED"


def test_market_order_without_observed_bbo_expires_on_activation_event():
    order = LiquidityOrder("o1", "BTCUSDT", "BUY", "MARKET", 10, 1, 1)
    state = MatchingState(orders={order.order_id: order})
    event = MarkPriceUpdate(
        event_id="mark-1",
        symbol="BTCUSDT",
        exchange_ts_ns=1,
        local_receive_ts_ns=1,
        receive_seq=1,
        price_ticks=100,
    )

    result = L1ObservedLiquidityMatcher().on_event(event, [_command(order)], state)

    assert result.slices == []
    assert order.terminal_status == "EXPIRED"


def test_queue_level_resets_after_all_local_orders_leave():
    first = LiquidityOrder("o1", "BTCUSDT", "BUY", "LIMIT", 10, 1, 1, price_ticks=100)
    state = MatchingState(orders={first.order_id: first})
    matcher = L1ObservedLiquidityMatcher()
    matcher.on_event(_bbo(seq=1, bid_qty=50), [_command(first)], state)
    matcher.on_event(_trade(seq=2, side="SELL", price=100, qty=60), [], state)
    assert first.terminal_status == "FILLED"

    second = LiquidityOrder("o2", "BTCUSDT", "BUY", "LIMIT", 10, 3, 2, price_ticks=100)
    state.orders[second.order_id] = second
    matcher.on_event(_bbo(seq=3, bid_qty=30), [_command(second, 2)], state)

    assert second.queue_ahead_lots == 30


def test_activation_priority_uses_effective_time():
    order = LiquidityOrder("o1", "BTCUSDT", "BUY", "MARKET", 1, 1, 1)
    state = MatchingState(orders={order.order_id: order})
    command = EffectiveOrderCommand(
        command_id="late", order_id=order.order_id,
        command_type=EffectiveCommandType.ACTIVATE,
        submitted_at_ns=1, effective_at_ns=100, sequence_id=1,
    )

    L1ObservedLiquidityMatcher().on_event(_bbo(seq=200), [command], state)

    assert order.accepted_at_ns == 100


def test_mark_price_triggers_conditional_market_then_uses_latest_bbo():
    order = LiquidityOrder(
        "o1", "BTCUSDT", "BUY", "STOP_MARKET", 10, 1, 1,
        trigger_ticks=105, working_type="MARK_PRICE",
    )
    state = MatchingState(orders={order.order_id: order})
    matcher = L1ObservedLiquidityMatcher()
    matcher.on_event(_bbo(ask_qty=20), [_command(order)], state)
    mark = MarkPriceUpdate(
        event_id="mark-2", symbol="BTCUSDT", exchange_ts_ns=2,
        local_receive_ts_ns=2, receive_seq=2, price_ticks=105,
    )

    result = matcher.on_event(mark, [], state)

    assert order.triggered is True
    assert [(item.execution_price_ticks, item.quantity_lots) for item in result.slices] == [(101, 10)]


def test_bar_touch_event_budget_is_shared():
    first = LiquidityOrder("o1", "BTCUSDT", "BUY", "LIMIT", 80, 1, 1, price_ticks=95)
    second = LiquidityOrder("o2", "BTCUSDT", "BUY", "LIMIT", 80, 2, 2, price_ticks=95)
    state = MatchingState(orders={first.order_id: first, second.order_id: second})
    event = BarLiquidityPulse(
        event_id="bar-1", symbol="BTCUSDT", exchange_ts_ns=1,
        local_receive_ts_ns=1, receive_seq=1, bar_index=1,
        open_ticks=100, high_ticks=101, low_ticks=94, close_ticks=95,
        volume_lots=100,
    )

    result = BarTouchLiquidityMatcher(max_participation=1.0).on_event(
        event,
        [_command(first, 1), _command(second, 2)],
        state,
    )

    assert sum(item.quantity_lots for item in result.slices) == 100
    assert [(item.order_id, item.quantity_lots) for item in result.slices] == [
        ("o1", 80),
        ("o2", 20),
    ]


def test_cancel_effective_before_submit_prevents_late_activation():
    config = L1EngineConfig(
        initial_capital=2_000.0,
        rules=ExchangeRules(1.0, 1.0, 0.0),
        submit_latency_ms=10.0,
        cancel_latency_ms=0.0,
    )
    gateway = EventOrderGateway(
        "BTCUSDT",
        InstrumentPrecision.from_values(1.0, 1.0),
        ObservedFuturesAccount(2_000.0),
        config,
    )
    gateway.advance_time(0)
    ticket = gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="BUY",
            type="MARKET",
            quantity=10,
        ),
        now=0,
        reference_price=101.0,
    )
    assert gateway.cancel(ticket.client_order_id, now=0) is True

    gateway.on_event(_bbo(seq=1))
    assert gateway.get(ticket.client_order_id).status is OrderStatus.CANCELED

    gateway.on_event(_bbo(seq=20_000_000))

    assert gateway.get(ticket.client_order_id).status is OrderStatus.CANCELED
    assert gateway.fills(ticket.client_order_id) == []


def test_l1_gateway_does_not_claim_bar_only_trailing_stop_capability():
    gateway = EventOrderGateway(
        "BTCUSDT",
        InstrumentPrecision.from_values(1.0, 1.0),
        ObservedFuturesAccount(1_000.0),
        L1EngineConfig(rules=ExchangeRules(1.0, 1.0, 0.0)),
    )
    gateway.advance_time(0)

    ticket = gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="SELL",
            type="TRAILING_STOP_MARKET",
            quantity=1.0,
            callback_rate=1.0,
        ),
        now=0,
        reference_price=100.0,
    )

    assert ticket.accepted is False
    assert ticket.status is OrderStatus.REJECTED
    assert ticket.reject_reason == "unsupported-type"


def test_duplicate_client_order_id_does_not_replace_canonical_order():
    gateway = EventOrderGateway(
        "BTCUSDT",
        InstrumentPrecision.from_values(1.0, 1.0),
        ObservedFuturesAccount(2_000.0),
        L1EngineConfig(
            initial_capital=2_000.0,
            rules=ExchangeRules(1.0, 1.0, 0.0),
        ),
    )
    gateway.advance_time(0)
    first = gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="BUY",
            type="MARKET",
            quantity=10,
            client_order_id="same-id",
        ),
        now=0,
        reference_price=101.0,
    )
    duplicate = gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="SELL",
            type="MARKET",
            quantity=10,
            client_order_id="same-id",
        ),
        now=0,
        reference_price=100.0,
    )

    assert first.accepted is True
    assert duplicate.accepted is False
    assert duplicate.reject_reason == "duplicate-client-order-id"
    assert duplicate.engine_order_id != first.engine_order_id
    assert gateway.get("same-id").engine_order_id == first.engine_order_id

    gateway.on_event(_bbo(seq=1, ask_qty=20))

    canonical = gateway.get("same-id")
    assert canonical.engine_order_id == first.engine_order_id
    assert canonical.status is OrderStatus.FILLED
    assert canonical.side == "BUY"
    assert len(gateway.fills("same-id")) == 1


def test_l1_gateway_canonicalizes_orig_qty_to_executable_lots():
    gateway = EventOrderGateway(
        "BTCUSDT",
        InstrumentPrecision.from_values(1.0, 1.0),
        ObservedFuturesAccount(1_000.0),
        L1EngineConfig(rules=ExchangeRules(1.0, 1.0, 0.0)),
    )
    gateway.advance_time(0)
    ticket = gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="BUY",
            type="MARKET",
            quantity=1.9,
        ),
        now=0,
        reference_price=101.0,
    )

    gateway.on_event(_bbo(seq=1, ask_qty=2))

    view = gateway.get(ticket.client_order_id)
    assert view.orig_qty == 1.0
    assert view.executed_qty == 1.0
    assert view.status is OrderStatus.FILLED


def test_l1_reducing_small_position_bypasses_min_notional():
    account = ObservedFuturesAccount(1_000.0)
    account.apply_fill(
        symbol="BTCUSDT",
        side="BUY",
        position_side="BOTH",
        price=100.0,
        quantity=0.5,
        fee=0.0,
        is_maker=False,
        execution_slippage=0.0,
        time=0,
        sequence=0,
        reason="seed",
    )
    gateway = EventOrderGateway(
        "BTCUSDT",
        InstrumentPrecision.from_values(1.0, 0.1),
        account,
        L1EngineConfig(rules=ExchangeRules(1.0, 0.1, 100.0)),
    )
    gateway.advance_time(0)

    opening = gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="BUY",
            type="MARKET",
            quantity=0.5,
        ),
        now=0,
        reference_price=100.0,
    )
    closing = gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="SELL",
            type="MARKET",
            quantity=0.5,
            reduce_only=True,
        ),
        now=0,
        reference_price=100.0,
    )

    assert opening.accepted is False
    assert opening.reject_reason == "below-min-notional"
    assert closing.accepted is True


def test_observed_account_rejects_hedge_overclose_before_mutating_wallet():
    account = ObservedFuturesAccount(1_000.0, position_mode="hedge")
    account.apply_fill(
        symbol="BTCUSDT", side="BUY", position_side="LONG",
        price=100.0, quantity=1.0, fee=0.1, is_maker=False,
        execution_slippage=0.0, time=1, sequence=1, reason="open",
    )
    wallet_before = account.wallet_balance

    with pytest.raises(ValueError, match="exceeds position"):
        account.apply_fill(
            symbol="BTCUSDT", side="SELL", position_side="LONG",
            price=110.0, quantity=2.0, fee=0.22, is_maker=False,
            execution_slippage=0.0, time=2, sequence=2, reason="overclose",
        )

    assert account.wallet_balance == wallet_before
    assert account.position("LONG").quantity == 1.0


def test_l1_runtime_runs_tick_strategy_and_fills_on_next_event():
    class Strategy:
        params = {}

        def prepare(self, bars):
            self.bars = bars

        def on_market_event(self, ctx, event):
            if not getattr(self, "placed", False):
                self.placed = True
                ctx.orders.place(OrderIntent(
                    symbol="BTCUSDT", side="BUY", type="MARKET", quantity=10,
                ))

    result = run_l1_backtest(
        [_bbo(seq=1, ask_qty=20), _bbo(seq=2, ask_qty=20)],
        Strategy(),
        L1EngineConfig(
            rules=ExchangeRules(1.0, 1.0, 0.0),
            cost=CostModel(0.0, 0.001, "percent", 0.0),
        ),
        symbol="BTCUSDT",
    )

    assert len(result.fills) == 1
    assert result.fills[0]["price"] == 101.0
    assert result.fills[0]["quantity"] == 10.0
    assert result.positions[0]["quantity"] == 10.0
    assert result.order_events[0]["eventType"] == "SUBMITTED"


def test_l1_checkpoint_resumes_byte_identically_from_every_event_boundary():
    class Strategy:
        params = {}

        def initialize(self, ctx):
            ctx.state.setdefault("fills", 0)
            ctx.on(
                "fill",
                lambda callback_ctx, _fill: callback_ctx.state.__setitem__(
                    "fills", callback_ctx.state["fills"] + 1
                ),
            )

        def on_market_event(self, ctx, event):
            if event.receive_seq == 1:
                ctx.orders.place(OrderIntent(
                    symbol="BTCUSDT",
                    side="BUY",
                    type="LIMIT",
                    quantity=5,
                    price=100,
                ))
            elif event.receive_seq == 4:
                ctx.orders.place(OrderIntent(
                    symbol="BTCUSDT",
                    side="SELL",
                    type="MARKET",
                    quantity=5,
                    close_position=True,
                ))

    events = [
        _bbo(seq=1, bid=100, ask=101, bid_qty=2, ask_qty=10),
        _bbo(seq=2, bid=100, ask=101, bid_qty=2, ask_qty=10),
        _trade(seq=3, side="SELL", price=100, qty=4),
        _trade(seq=4, side="SELL", price=100, qty=3),
        _bbo(seq=5, bid=100, ask=101, bid_qty=10, ask_qty=10),
    ]
    config = L1EngineConfig(
        rules=ExchangeRules(1.0, 1.0, 0.0),
        cost=CostModel(0.0, 0.0, "percent", 0.0),
    )
    uninterrupted = run_l1_backtest(
        events, Strategy(), config, symbol="BTCUSDT"
    )

    for cursor in range(len(events)):
        partial = run_l1_backtest(
            events,
            Strategy(),
            config,
            symbol="BTCUSDT",
            checkpoint_at=cursor,
        )
        checkpoint = json.loads(json.dumps(partial.checkpoint, allow_nan=False))
        assert set(checkpoint) == {
            "engine", "version", "identity", "sharedKernel", "driverState"
        }
        resumed = run_l1_backtest(
            events,
            Strategy(),
            config,
            symbol="BTCUSDT",
            resume_from=checkpoint,
        )
        assert resumed == uninterrupted, f"L1 checkpoint cursor {cursor} diverged"


def test_l1_runtime_deduplicates_identical_event_before_matching():
    class Strategy:
        params = {}

        def on_market_event(self, ctx, event):
            if not hasattr(self, "ticket"):
                self.ticket = ctx.orders.place(OrderIntent(
                    symbol="BTCUSDT", side="BUY", type="MARKET", quantity=10,
                ))

    event = _bbo(seq=1, ask_qty=20)
    result = run_l1_backtest(
        [event, event],
        Strategy(),
        L1EngineConfig(rules=ExchangeRules(1.0, 1.0, 0.0)),
        symbol="BTCUSDT",
    )

    assert result.fills == []
    assert result.positions == []


def test_l1_runtime_rejects_conflicting_event_identity_and_receive_sequence():
    first = _bbo(seq=1, ask_qty=20)
    conflicting_id = BboUpdate(
        event_id=first.event_id,
        symbol=first.symbol,
        exchange_ts_ns=first.exchange_ts_ns,
        local_receive_ts_ns=first.local_receive_ts_ns + 1,
        receive_seq=2,
        bid_price_ticks=first.bid_price_ticks,
        bid_quantity_lots=first.bid_quantity_lots,
        ask_price_ticks=first.ask_price_ticks,
        ask_quantity_lots=21,
        update_id=2,
    )
    with pytest.raises(ValueError, match="conflicting event_id"):
        run_l1_backtest(
            [first, conflicting_id],
            object(),
            L1EngineConfig(rules=ExchangeRules(1.0, 1.0, 0.0)),
            symbol="BTCUSDT",
        )

    conflicting_sequence = _bbo(seq=2, ask_qty=20)
    conflicting_sequence = BboUpdate(
        event_id=conflicting_sequence.event_id,
        symbol=conflicting_sequence.symbol,
        exchange_ts_ns=conflicting_sequence.exchange_ts_ns,
        local_receive_ts_ns=conflicting_sequence.local_receive_ts_ns,
        receive_seq=first.receive_seq,
        bid_price_ticks=conflicting_sequence.bid_price_ticks,
        bid_quantity_lots=conflicting_sequence.bid_quantity_lots,
        ask_price_ticks=conflicting_sequence.ask_price_ticks,
        ask_quantity_lots=conflicting_sequence.ask_quantity_lots,
        update_id=conflicting_sequence.update_id,
    )
    with pytest.raises(ValueError, match="conflicting receive_seq"):
        run_l1_backtest(
            [first, conflicting_sequence],
            object(),
            L1EngineConfig(rules=ExchangeRules(1.0, 1.0, 0.0)),
            symbol="BTCUSDT",
        )


def test_l1_runtime_revalues_open_position_from_each_bbo_without_mark_feed():
    class Strategy:
        params = {}

        def on_market_event(self, ctx, event):
            if not hasattr(self, "ticket"):
                self.ticket = ctx.orders.place(OrderIntent(
                    symbol="BTCUSDT", side="BUY", type="MARKET", quantity=10,
                ))

    events = [
        _bbo(seq=1, bid=99, ask=101, ask_qty=20),
        _bbo(seq=2, bid=100, ask=102, ask_qty=20),
        _bbo(seq=3, bid=199, ask=201, ask_qty=20),
    ]
    result = run_l1_backtest(
        events,
        Strategy(),
        L1EngineConfig(
            initial_capital=10_000.0,
            rules=ExchangeRules(1.0, 1.0, 0.0),
            cost=CostModel(0.0, 0.0, "percent", 0.0),
        ),
        symbol="BTCUSDT",
    )

    assert result.fills[0]["price"] == 102.0
    assert result.final_capital == 10_980.0
    assert result.equity_series[-1]["value"] == 10_980.0


def test_l1_runtime_keeps_bar_and_tick_callbacks_separate():
    class Strategy:
        params = {}

        def __init__(self):
            self.tick_count = 0
            self.bar_count = 0

        def prepare(self, bars):
            assert len(bars) == 1

        def on_market_event(self, ctx, event):
            self.tick_count += 1

        def on_bar(self, ctx):
            self.bar_count += 1

    strategy = Strategy()
    bar = BarClose(
        event_id="bar-2", symbol="BTCUSDT", exchange_ts_ns=2_000_000_000,
        local_receive_ts_ns=2_000_000_000, receive_seq=2, interval="1m",
        open_ticks=100, high_ticks=102, low_ticks=99, close_ticks=101,
        volume_lots=50,
    )
    run_l1_backtest(
        [_bbo(seq=1), bar],
        strategy,
        L1EngineConfig(rules=ExchangeRules(1.0, 1.0, 0.0)),
        symbol="BTCUSDT",
    )

    assert strategy.tick_count == 1
    assert strategy.bar_count == 1


def test_l1_runtime_hedge_mode_tracks_and_closes_both_legs():
    class HedgeStrategy:
        params = {}

        def prepare(self, bars):
            pass

        def on_market_event(self, ctx, event):
            step = getattr(self, "step", 0)
            if step == 0:
                ctx.orders.place(OrderIntent(
                    symbol="BTCUSDT", side="BUY", type="MARKET",
                    quantity=5, position_side="LONG",
                ))
                ctx.orders.place(OrderIntent(
                    symbol="BTCUSDT", side="SELL", type="MARKET",
                    quantity=4, position_side="SHORT",
                ))
            elif step == 1:
                ctx.orders.place(OrderIntent(
                    symbol="BTCUSDT", side="SELL", type="MARKET",
                    quantity=5, position_side="LONG",
                ))
                ctx.orders.place(OrderIntent(
                    symbol="BTCUSDT", side="BUY", type="MARKET",
                    quantity=4, position_side="SHORT",
                ))
            self.step = step + 1

    result = run_l1_backtest(
        [_bbo(seq=1), _bbo(seq=2), _bbo(seq=3)],
        HedgeStrategy(),
        L1EngineConfig(
            rules=ExchangeRules(1.0, 1.0, 0.0),
            cost=CostModel(0.0, 0.0, "percent", 0.0),
            position_mode="hedge",
        ),
        symbol="BTCUSDT",
    )

    assert result.positions == []
    assert {trade["positionSide"] for trade in result.trades} == {"LONG", "SHORT"}
    assert len(result.trades) == 2


def test_l1_runtime_rejects_competing_reduce_only_quantity():
    class Strategy:
        params = {}

        def on_market_event(self, ctx, event):
            step = getattr(self, "step", 0)
            if step == 0:
                ctx.orders.place(OrderIntent(
                    symbol="BTCUSDT", side="BUY", type="MARKET", quantity=5,
                ))
            elif step == 1:
                self.first = ctx.orders.place(OrderIntent(
                    symbol="BTCUSDT", side="SELL", type="MARKET",
                    quantity=4, reduce_only=True,
                ))
                self.second = ctx.orders.place(OrderIntent(
                    symbol="BTCUSDT", side="SELL", type="MARKET",
                    quantity=4, reduce_only=True,
                ))
            self.step = step + 1

    strategy = Strategy()
    result = run_l1_backtest(
        [_bbo(seq=1), _bbo(seq=2), _bbo(seq=3)],
        strategy,
        L1EngineConfig(
            rules=ExchangeRules(1.0, 1.0, 0.0),
            cost=CostModel(0.0, 0.0, "percent", 0.0),
        ),
        symbol="BTCUSDT",
    )

    rejected = [event for event in result.order_events if event["eventType"] == "REJECTED"]
    assert strategy.first.accepted is True
    assert strategy.second.accepted is False
    assert rejected[0]["reason"] == "close-quantity-exceeds-position"
    assert result.positions[0]["quantity"] == 1.0


def test_l1_close_position_is_clamped_against_fill_time_position():
    class Strategy:
        params = {}

        def on_market_event(self, ctx, event):
            del event
            step = getattr(self, "step", 0)
            if step == 0:
                ctx.orders.place(OrderIntent(
                    symbol="BTCUSDT",
                    side="BUY",
                    type="MARKET",
                    quantity=5,
                ))
            elif step == 1:
                self.plain = ctx.orders.place(OrderIntent(
                    symbol="BTCUSDT",
                    side="SELL",
                    type="MARKET",
                    quantity=4,
                ))
                self.close = ctx.orders.place(OrderIntent(
                    symbol="BTCUSDT",
                    side="SELL",
                    type="MARKET",
                    quantity=5,
                    close_position=True,
                ))
            elif step == 2:
                self.close_view = ctx.orders.get(self.close.client_order_id)
            self.step = step + 1

    strategy = Strategy()
    result = run_l1_backtest(
        [_bbo(seq=1), _bbo(seq=2), _bbo(seq=3)],
        strategy,
        L1EngineConfig(
            rules=ExchangeRules(1.0, 1.0, 0.0),
            cost=CostModel(0.0, 0.0, "percent", 0.0),
        ),
        symbol="BTCUSDT",
    )

    close_fills = [
        fill
        for fill in result.fills
        if fill["engineOrderId"] == strategy.close.engine_order_id
    ]
    assert close_fills[0]["quantity"] == 1.0
    assert strategy.close_view.orig_qty == 5.0
    assert strategy.close_view.executed_qty == 1.0
    assert strategy.close_view.status is OrderStatus.EXPIRED
    assert result.positions == []


def test_l1_passive_reduction_budget_follows_actual_price_time_order():
    account = ObservedFuturesAccount(1_000.0)
    account.apply_fill(
        symbol="BTCUSDT",
        side="BUY",
        position_side="BOTH",
        price=100.0,
        quantity=5.0,
        fee=0.0,
        is_maker=False,
        execution_slippage=0.0,
        time=0,
        sequence=0,
        reason="seed",
    )
    gateway = EventOrderGateway(
        "BTCUSDT",
        InstrumentPrecision.from_values(1.0, 1.0),
        account,
        L1EngineConfig(
            rules=ExchangeRules(1.0, 1.0, 0.0),
            cost=CostModel(0.0, 0.0, "percent", 0.0),
            visible_queue_multiplier=0,
        ),
    )
    gateway.advance_time(0)
    close = gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="SELL",
            type="LIMIT",
            quantity=5,
            price=105,
            reduce_only=True,
        ),
        now=0,
        reference_price=100,
    )
    plain = gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="SELL",
            type="LIMIT",
            quantity=4,
            price=100,
        ),
        now=0,
        reference_price=100,
    )
    gateway.on_event(_bbo(seq=1, bid=99, ask=101))

    result = gateway.on_event(
        _trade(seq=2, side="BUY", price=105, qty=9),
    )

    assert [(item.order_id, item.quantity_lots) for item in result.slices] == [
        (plain.engine_order_id, 4),
        (close.engine_order_id, 1),
    ]
    close_view = gateway.get(close.client_order_id)
    assert close_view.executed_qty == 1
    assert close_view.status is OrderStatus.EXPIRED
    assert account.position("BOTH") is None


def test_l1_plain_order_can_reverse_after_higher_priority_reduce_only_fill():
    account = ObservedFuturesAccount(1_000.0)
    account.apply_fill(
        symbol="BTCUSDT",
        side="BUY",
        position_side="BOTH",
        price=100.0,
        quantity=5.0,
        fee=0.0,
        is_maker=False,
        execution_slippage=0.0,
        time=0,
        sequence=0,
        reason="seed",
    )
    gateway = EventOrderGateway(
        "BTCUSDT",
        InstrumentPrecision.from_values(1.0, 1.0),
        account,
        L1EngineConfig(
            rules=ExchangeRules(1.0, 1.0, 0.0),
            cost=CostModel(0.0, 0.0, "percent", 0.0),
            visible_queue_multiplier=0,
        ),
    )
    gateway.advance_time(0)
    close = gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="SELL",
            type="LIMIT",
            quantity=5,
            price=100,
            reduce_only=True,
        ),
        now=0,
        reference_price=100,
    )
    plain = gateway.place(
        OrderIntent(
            symbol="BTCUSDT",
            side="SELL",
            type="LIMIT",
            quantity=4,
            price=105,
        ),
        now=0,
        reference_price=100,
    )
    gateway.on_event(_bbo(seq=1, bid=99, ask=106))

    result = gateway.on_event(
        _trade(seq=2, side="BUY", price=105, qty=9),
    )

    assert [(item.order_id, item.quantity_lots) for item in result.slices] == [
        (close.engine_order_id, 5),
        (plain.engine_order_id, 4),
    ]
    position = account.position("BOTH")
    assert position is not None
    assert position.quantity == -4


def test_l1_runtime_rejects_quantity_below_lot_step_as_order_event():
    class Strategy:
        params = {}

        def on_market_event(self, ctx, event):
            if not hasattr(self, "ticket"):
                self.ticket = ctx.orders.place(OrderIntent(
                    symbol="BTCUSDT", side="BUY", type="MARKET", quantity=0.5,
                ))

    strategy = Strategy()
    result = run_l1_backtest(
        [_bbo(seq=1)],
        strategy,
        L1EngineConfig(rules=ExchangeRules(1.0, 1.0, 0.0)),
        symbol="BTCUSDT",
    )

    assert strategy.ticket.accepted is False
    assert result.order_events[0]["reason"] == "quantity-below-lot-step"


def test_l1_runtime_account_contract_exposes_fee_rates_and_canonical_type():
    class Strategy:
        params = {}

        def __init__(self):
            self.accounts = []

        def on_market_event(self, ctx, event):
            del event
            snapshot = ctx.account.snapshot()
            self.accounts.append((
                ctx.account.account_type,
                ctx.account.fee_maker,
                ctx.account.fee_taker,
                snapshot.account_type,
                snapshot.fee_maker,
                snapshot.fee_taker,
            ))
            if len(self.accounts) == 1:
                self.ticket = ctx.orders.place(OrderIntent(
                    symbol="btcusdt", side="buy", type="market", quantity=10,
                ))
            else:
                view = ctx.orders.get(self.ticket.client_order_id)
                self.canonical_order = (view.symbol, view.side, view.type)
                self.order_fills = ctx.orders.fills(self.ticket.client_order_id)

    strategy = Strategy()
    result = run_l1_backtest(
        [_bbo(seq=1, ask_qty=20), _bbo(seq=2, ask_qty=20)],
        strategy,
        L1EngineConfig(
            rules=ExchangeRules(1.0, 1.0, 0.0),
            cost=CostModel(0.0002, 0.001, "percent", 0.0),
        ),
        symbol="BTCUSDT",
    )

    expected = ("USDM_FUTURES", 0.0002, 0.001, "USDM_FUTURES", 0.0002, 0.001)
    assert strategy.accounts == [expected, expected]
    assert strategy.canonical_order == ("BTCUSDT", "BUY", "MARKET")
    assert len(strategy.order_fills) == 1
    assert result.fills[0]["fee"] == pytest.approx(101.0 * 10.0 * 0.001)
