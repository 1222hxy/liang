from __future__ import annotations

from copy import deepcopy

from liang.backtest.engine.broker import CostModel, ExchangeRules
from liang.backtest.engine.futures import FuturesEngineConfig
from liang.backtest.engine.runtime import run_runtime_backtest
from liang.backtest.engine.runtime.context import OrdersFacade, RuntimeContext
from liang.backtest.engine.runtime.dispatcher import RuntimeEventDispatcher
from liang.backtest.engine.runtime.liquidity.events import BarClose, BboUpdate
from liang.backtest.engine.runtime.liquidity.runtime import (
    L1EngineConfig,
    run_l1_backtest,
)
from liang.backtest.engine.runtime.orders import BacktestOrderGateway
from liang.backtest.engine.runtime.providers import AccountProvider, DataProvider, PositionProvider
from liang.backtest.engine.runtime.types import OrderIntent, OrderStatus
from liang.backtest.engine.futures.position import FuturesAccount


def _bars(count: int = 6) -> list[dict]:
    return [
        {
            "time": 1_700_000_000 + index * 3600,
            "open": 100.0,
            "high": 100.5,
            "low": 99.5,
            "close": 100.0,
            "volume": 1_000_000.0,
            "interval": "1h",
        }
        for index in range(count)
    ]


def _config() -> FuturesEngineConfig:
    return FuturesEngineConfig(
        initial_capital=10_000.0,
        rules=ExchangeRules(0.0001, 0.00001, 0.0),
        cost=CostModel(0.0, 0.0, "percent", 0.0),
        leverage=1.0,
        max_position_fraction=1.0,
        max_total_exposure=1.0,
    )


class _ProtectAfterFill:
    params = {}

    def __init__(self) -> None:
        self.placed = False
        self.observed: list[tuple[str, str]] = []

    def prepare(self, bars) -> None:
        self.bars = bars

    def initialize(self, ctx) -> None:
        ctx.on("fill", self.on_fill)
        ctx.on("order_update", self.on_order)

    def on_fill(self, ctx, fill) -> None:
        self.observed.append(("fill", fill.fill_id))
        if fill.role != "open":
            return
        ctx.orders.place(OrderIntent(
            symbol=ctx.symbol,
            side="SELL",
            type="LIMIT",
            quantity=fill.quantity,
            price=110.0,
            reduce_only=True,
            tags=["protective"],
        ))

    def on_order(self, ctx, order) -> None:
        del ctx
        self.observed.append(("order", order.status.value))

    def on_bar(self, ctx) -> None:
        if not self.placed:
            self.placed = True
            ctx.orders.place(OrderIntent(
                symbol=ctx.symbol,
                side="BUY",
                type="MARKET",
                quantity=1.0,
            ))


def test_fill_callback_places_protective_order_without_recursive_dispatch():
    strategy = _ProtectAfterFill()
    runtime = run_runtime_backtest(_bars(), strategy, _config(), symbol="BTCUSDT")

    fills = [item for item in strategy.observed if item[0] == "fill"]
    submitted = [
        event for event in runtime.order_events
        if event["eventType"] == "SUBMITTED"
    ]
    assert len(fills) == 2
    assert len(submitted) == 2
    assert submitted[1]["time"] > submitted[0]["time"]
    assert any(
        event["orderType"] == "LIMIT" and event["eventType"] == "WORKING"
        for event in runtime.order_events
    )


def test_order_callback_can_cancel_and_new_cancel_event_waits_for_next_round():
    class CancelWorking:
        params = {}

        def __init__(self) -> None:
            self.statuses: list[str] = []
            self.placed = False

        def prepare(self, bars) -> None:
            pass

        def initialize(self, ctx) -> None:
            ctx.on("order_update", self.on_order)

        def on_order(self, ctx, order) -> None:
            self.statuses.append(order.status.value)
            if order.status is OrderStatus.WORKING:
                ctx.orders.cancel(order.client_order_id)

        def on_bar(self, ctx) -> None:
            if not self.placed:
                self.placed = True
                ctx.orders.place(OrderIntent(
                    symbol=ctx.symbol,
                    side="BUY",
                    type="LIMIT",
                    quantity=1.0,
                    price=90.0,
                ))

    strategy = CancelWorking()
    runtime = run_runtime_backtest(_bars(), strategy, _config(), symbol="BTCUSDT")

    assert OrderStatus.WORKING.value in strategy.statuses
    assert OrderStatus.CANCELED.value in strategy.statuses
    assert any(event["eventType"] == "CANCELED" for event in runtime.order_events)


def test_callback_error_is_reported_without_rolling_back_fill_or_stopping_run():
    class BrokenCallback:
        params = {}

        def __init__(self) -> None:
            self.placed = False

        def prepare(self, bars) -> None:
            pass

        def initialize(self, ctx) -> None:
            ctx.on("fill", self.fail)

        def fail(self, ctx, fill) -> None:
            del ctx, fill
            raise RuntimeError("callback exploded")

        def on_bar(self, ctx) -> None:
            if not self.placed:
                self.placed = True
                ctx.orders.place(OrderIntent(
                    symbol=ctx.symbol,
                    side="BUY",
                    type="MARKET",
                    quantity=1.0,
                ))

    runtime = run_runtime_backtest(
        _bars(), BrokenCallback(), _config(), symbol="BTCUSDT"
    )

    assert runtime.order_fills
    errors = [
        event for event in runtime.result.events
        if event["eventType"] == "CALLBACK_ERROR"
    ]
    assert len(errors) == len(runtime.order_fills) == 2
    assert errors[0]["errorType"] == "RuntimeError"
    assert errors[0]["error"] == "callback exploded"
    assert "in fail" in errors[0]["traceback"]
    assert len(runtime.result.equity_series) == len(_bars())


def test_each_callback_receives_an_isolated_fill_payload():
    class MutatingCallback:
        params = {}

        def __init__(self) -> None:
            self.placed = False
            self.observed: list[float] = []

        def prepare(self, bars) -> None:
            pass

        def initialize(self, ctx) -> None:
            ctx.on("fill", lambda _ctx, fill: setattr(fill, "quantity", 999.0))
            ctx.on("fill", lambda _ctx, fill: self.observed.append(fill.quantity))

        def on_bar(self, ctx) -> None:
            if not self.placed:
                self.placed = True
                ctx.orders.place(OrderIntent(
                    symbol=ctx.symbol, side="BUY", type="MARKET", quantity=1.0,
                ))

    strategy = MutatingCallback()
    runtime = run_runtime_backtest(_bars(3), strategy, _config(), symbol="BTCUSDT")

    assert strategy.observed == [1.0, 1.0]
    assert [fill["quantity"] for fill in runtime.order_fills] == [1.0, 1.0]


def test_callback_replay_is_deterministic():
    first_strategy = _ProtectAfterFill()
    second_strategy = _ProtectAfterFill()
    first = run_runtime_backtest(
        deepcopy(_bars()), first_strategy, _config(), symbol="BTCUSDT"
    )
    second = run_runtime_backtest(
        deepcopy(_bars()), second_strategy, _config(), symbol="BTCUSDT"
    )

    assert first.order_events == second.order_events
    assert first.order_fills == second.order_fills
    assert first.result.events == second.result.events
    assert first_strategy.observed == second_strategy.observed


def test_last_bar_forced_close_fill_is_dispatched_before_runtime_returns():
    class HoldThroughEnd:
        params = {}

        def __init__(self) -> None:
            self.fill_roles: list[str] = []
            self.placed = False

        def prepare(self, bars) -> None:
            pass

        def initialize(self, ctx) -> None:
            ctx.on("fill", lambda _ctx, fill: self.fill_roles.append(fill.role))

        def on_bar(self, ctx) -> None:
            if not self.placed:
                self.placed = True
                ctx.orders.place(OrderIntent(
                    symbol=ctx.symbol,
                    side="BUY",
                    type="MARKET",
                    quantity=1.0,
                ))

    strategy = HoldThroughEnd()
    runtime = run_runtime_backtest(_bars(3), strategy, _config(), symbol="BTCUSDT")

    assert len(runtime.order_fills) == 2
    assert strategy.fill_roles == ["open", "close"]


def test_dispatcher_skips_old_events_registered_after_no_callback_fast_path():
    bars = _bars(2)
    account = FuturesAccount(
        initial_capital=10_000.0,
        leverage=1.0,
        max_position_fraction=1.0,
        max_total_exposure=1.0,
    )
    gateway = BacktestOrderGateway("BTCUSDT", account, leverage=1.0)
    data = DataProvider(bars, "BTCUSDT", "usdm_futures")
    data._advance(0, 100.0, 0.0)
    account_provider = AccountProvider(account, CostModel())
    account_provider._advance(100.0)
    positions = PositionProvider(account, "BTCUSDT")
    positions._advance(100.0, bars[0]["time"])
    orders = OrdersFacade(gateway)
    orders._advance(bars[0]["time"], 100.0)
    ctx = RuntimeContext(
        data=data,
        account=account_provider,
        positions=positions,
        orders=orders,
        symbol="BTCUSDT",
        instrument_type="usdm_futures",
        params={},
    )
    dispatcher = RuntimeEventDispatcher(gateway, ctx)

    ctx.orders.place(OrderIntent(
        symbol=ctx.symbol, side="BUY", type="LIMIT", quantity=1.0, price=90.0
    ))
    dispatcher.dispatch_once()

    observed: list[str] = []
    ctx.on("order_update", lambda _ctx, order: observed.append(order.client_order_id))
    second = ctx.orders.place(OrderIntent(
        symbol=ctx.symbol, side="BUY", type="LIMIT", quantity=1.0, price=80.0
    ))
    dispatcher.dispatch_once()

    assert observed
    assert set(observed) == {second.client_order_id}


def test_l1_runner_dispatches_accumulated_fill_once_before_bar_callback():
    class Strategy:
        params = {}

        def __init__(self) -> None:
            self.placed = False
            self.steps: list[str] = []

        def prepare(self, bars) -> None:
            pass

        def initialize(self, ctx) -> None:
            ctx.on("fill", lambda _ctx, _fill: self.steps.append("fill"))

        def on_market_event(self, ctx, event) -> None:
            if not self.placed:
                self.placed = True
                ctx.orders.place(OrderIntent(
                    symbol=ctx.symbol,
                    side="BUY",
                    type="MARKET",
                    quantity=1.0,
                ))

        def on_bar(self, ctx) -> None:
            del ctx
            self.steps.append("bar")

    events = [
        BboUpdate(
            event_id=f"bbo-{seq}",
            symbol="BTCUSDT",
            exchange_ts_ns=seq * 1_000_000_000,
            local_receive_ts_ns=seq * 1_000_000_000,
            receive_seq=seq,
            bid_price_ticks=99,
            bid_quantity_lots=10,
            ask_price_ticks=100,
            ask_quantity_lots=10,
            update_id=seq,
        )
        for seq in (1, 2)
    ]
    events.append(BarClose(
        event_id="bar-3",
        symbol="BTCUSDT",
        exchange_ts_ns=3_000_000_000,
        local_receive_ts_ns=3_000_000_000,
        receive_seq=3,
        interval="1m",
        open_ticks=100,
        high_ticks=101,
        low_ticks=99,
        close_ticks=100,
        volume_lots=10,
    ))
    strategy = Strategy()

    result = run_l1_backtest(
        events,
        strategy,
        L1EngineConfig(
            rules=ExchangeRules(1.0, 1.0, 0.0),
            cost=CostModel(0.0, 0.0, "percent", 0.0),
        ),
        symbol="BTCUSDT",
    )

    assert result.fills
    assert strategy.steps == ["fill", "bar"]
