from liang.backtest.engine.broker import CostModel, ExchangeRules
from liang.backtest.engine.futures.common import FuturesEngineConfig
from liang.backtest.engine.runtime.runner import run_runtime_backtest
from liang.backtest.engine.runtime.types import OrderIntent


def _bars(symbol: str, opens: list[float]) -> list[dict]:
    return [
        {
            "symbol": symbol, "interval": "1h", "time": index * 3600,
            "open": price, "high": price, "low": price, "close": price,
            "volume": 1000.0,
        }
        for index, price in enumerate(opens)
    ]


class _PlaceBoth:
    params = {}

    def __init__(self) -> None:
        self.placed = False
        self.references = {}

    def prepare(self, bars):
        self.bars = bars

    def on_bar(self, ctx):
        if self.placed:
            return
        self.placed = True
        eth = OrderIntent(symbol="ETHUSDT", side="BUY", type="MARKET", quantity=1.0)
        btc = OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=1.0)
        self.references["ETHUSDT"] = ctx.orders.estimate(eth).reference_price
        self.references["BTCUSDT"] = ctx.orders.estimate(btc).reference_price
        ctx.orders.place(eth)
        ctx.orders.place(btc)

    def indicator_series(self):
        return {}


class _ObservePrimaryPosition(_PlaceBoth):
    def __init__(self) -> None:
        super().__init__()
        self.default_position_symbol = None

    def on_bar(self, ctx):
        if not self.placed:
            super().on_bar(ctx)
            return
        position = ctx.positions.get()
        if position is not None:
            self.default_position_symbol = position.symbol


def _config(**kwargs) -> FuturesEngineConfig:
    values = dict(
        initial_capital=10_000.0,
        rules=ExchangeRules(0.0001, 0.0001, 0.0),
        cost=CostModel(0.0, 0.0, "percent", 0.0),
        max_position_fraction=10.0, max_total_exposure=10.0,
    )
    values.update(kwargs)
    return FuturesEngineConfig(**values)


def _ohlc_bars(symbol: str, rows: list[tuple[float, float, float, float]]) -> list[dict]:
    return [
        {
            "symbol": symbol,
            "interval": "1h",
            "time": index * 3600,
            "open": open_price,
            "high": high,
            "low": low,
            "close": close,
            "volume": 1000.0,
        }
        for index, (open_price, high, low, close) in enumerate(rows)
    ]


class _PlaceOne:
    params = {}

    def __init__(self, symbol: str = "BTCUSDT", quantity: float = 1.0) -> None:
        self.symbol = symbol
        self.quantity = quantity
        self.placed = False

    def prepare(self, bars):
        self.bars = bars

    def on_bar(self, ctx):
        if self.placed:
            return
        self.placed = True
        ctx.orders.place(OrderIntent(
            symbol=self.symbol,
            side="BUY",
            type="MARKET",
            quantity=self.quantity,
        ))


def test_multi_symbol_runner_matches_simultaneous_orders_in_symbol_order():
    strategy = _PlaceBoth()
    result = run_runtime_backtest(
        {
            "ETHUSDT": _bars("ETHUSDT", [10.0, 11.0, 12.0]),
            "BTCUSDT": _bars("BTCUSDT", [100.0, 101.0, 102.0]),
        },
        strategy, _config(), symbol="BTCUSDT",
    )

    opening = [fill for fill in result.order_fills if fill["role"] == "open"]
    assert [fill["symbol"] for fill in opening] == ["BTCUSDT", "ETHUSDT"]
    assert [fill["price"] for fill in opening] == [101.0, 11.0]
    assert strategy.references == {"ETHUSDT": 10.0, "BTCUSDT": 100.0}


def test_multi_symbol_markers_are_routed_to_their_own_symbol():
    runtime = run_runtime_backtest(
        {
            "ETHUSDT": _bars("ETHUSDT", [10.0, 11.0, 12.0]),
            "BTCUSDT": _bars("BTCUSDT", [100.0, 101.0, 102.0]),
        },
        _PlaceBoth(), _config(), symbol="BTCUSDT",
    )

    entry_markers = [
        marker for marker in runtime.result.markers
        if marker["action"] == "entry"
    ]
    assert [marker["symbol"] for marker in entry_markers] == [
        "BTCUSDT", "ETHUSDT",
    ]


def test_positions_get_defaults_to_configured_primary_not_symbol_sort_order():
    strategy = _ObservePrimaryPosition()
    run_runtime_backtest(
        {
            "BTCUSDT": _bars("BTCUSDT", [100.0, 101.0, 102.0]),
            "ETHUSDT": _bars("ETHUSDT", [10.0, 11.0, 12.0]),
        },
        strategy, _config(), symbol="ETHUSDT",
    )

    assert strategy.default_position_symbol == "ETHUSDT"


def test_order_waits_for_its_own_next_bar_instead_of_matching_other_symbol():
    strategy = _PlaceBoth()
    result = run_runtime_backtest(
        {
            "BTCUSDT": _bars("BTCUSDT", [100.0, 101.0, 102.0]),
            "ETHUSDT": [
                _bars("ETHUSDT", [10.0])[0],
                {**_bars("ETHUSDT", [12.0])[0], "time": 7200},
            ],
        },
        strategy, _config(), symbol="BTCUSDT",
    )

    eth_open = next(
        fill for fill in result.order_fills
        if fill["symbol"] == "ETHUSDT" and fill["role"] == "open"
    )
    assert eth_open["time"] == 7200
    assert eth_open["price"] == 12.0


def test_per_symbol_exchange_filters_are_used_by_the_routed_broker():
    strategy = _PlaceBoth()
    result = run_runtime_backtest(
        {
            "BTCUSDT": _bars("BTCUSDT", [100.0, 101.0, 102.0]),
            "ETHUSDT": _bars("ETHUSDT", [10.0, 11.0, 12.0]),
        },
        strategy,
        _config(rules_by_symbol={
            "BTCUSDT": ExchangeRules(0.1, 0.1, 0.0),
            "ETHUSDT": ExchangeRules(0.1, 2.0, 0.0),
        }),
        symbol="BTCUSDT",
    )

    opening = [fill for fill in result.order_fills if fill["role"] == "open"]
    assert [fill["symbol"] for fill in opening] == ["BTCUSDT"]


def test_multi_symbol_runtime_liquidates_on_intrabar_mark_low_like_single_path():
    primary = _ohlc_bars("BTCUSDT", [
        (100.0, 100.0, 100.0, 100.0),
        (100.0, 100.0, 100.0, 100.0),
        (100.0, 100.0, 90.0, 100.0),
        (100.0, 100.0, 100.0, 100.0),
    ])
    dummy = _bars("ETHUSDT", [10.0, 10.0, 10.0, 10.0])
    brackets = [{
        "bracket": 1,
        "initialLeverage": 125,
        "notionalFloor": 0.0,
        "notionalCap": float("inf"),
        "maintMarginRatio": 0.004,
        "cum": 0.0,
    }]
    config = _config(
        initial_capital=100.0,
        leverage=20.0,
        max_position_fraction=100.0,
        max_total_exposure=100.0,
        maintenance_brackets=brackets,
        maintenance_brackets_by_symbol={"BTCUSDT": brackets},
    )

    single = run_runtime_backtest(
        primary, _PlaceOne(quantity=20.0), config, symbol="BTCUSDT"
    )
    multi = run_runtime_backtest(
        {"BTCUSDT": primary, "ETHUSDT": dummy},
        _PlaceOne(quantity=20.0),
        config,
        symbol="BTCUSDT",
    )

    assert single.result.final_capital == 0.0
    assert multi.result.final_capital == single.result.final_capital
    assert multi.result.trades[0]["exitReason"] == "liquidation"
    assert multi.result.trades[0]["exitPrice"] == single.result.trades[0]["exitPrice"]


def test_multi_symbol_time_exit_uses_current_bar_close():
    primary = _ohlc_bars("BTCUSDT", [
        (100.0, 100.0, 100.0, 100.0),
        (101.0, 101.0, 101.0, 101.0),
        (102.0, 110.0, 101.0, 109.0),
        (109.0, 109.0, 109.0, 109.0),
    ])

    runtime = run_runtime_backtest(
        {"BTCUSDT": primary, "ETHUSDT": _bars("ETHUSDT", [10.0] * 4)},
        _PlaceOne(),
        _config(max_hold_bars=1),
        symbol="BTCUSDT",
    )

    trade = runtime.result.trades[0]
    assert trade["exitReason"] == "time-exit"
    assert trade["exitTime"] == 7200
    assert trade["exitPrice"] == 109.0


def test_sparse_symbol_time_exit_waits_for_its_own_next_bar():
    btc = _bars("BTCUSDT", [100.0, 101.0, 102.0, 103.0, 104.0])
    eth = [
        {**_ohlc_bars("ETHUSDT", [(10.0, 10.0, 10.0, 10.0)])[0], "time": 0},
        {**_ohlc_bars("ETHUSDT", [(11.0, 11.0, 11.0, 11.0)])[0], "time": 3600},
        {**_ohlc_bars("ETHUSDT", [(14.0, 16.0, 13.0, 15.0)])[0], "time": 14400},
    ]

    runtime = run_runtime_backtest(
        {"BTCUSDT": btc, "ETHUSDT": eth},
        _PlaceOne("ETHUSDT"),
        _config(max_hold_bars=1),
        symbol="BTCUSDT",
    )

    trade = runtime.result.trades[0]
    assert trade["exitReason"] == "time-exit"
    assert trade["exitTime"] == 14400
    assert trade["exitPrice"] == 15.0
    assert trade["barsHeld"] == 1


def test_sparse_late_listed_symbol_regular_close_uses_source_bar_indices():
    class OpenThenCloseEth:
        params = {}

        def __init__(self) -> None:
            self.phase = 0

        def prepare(self, bars):
            pass

        def on_bar(self, ctx):
            if ctx.now == 5 * 3600 and self.phase == 0:
                ctx.orders.place(OrderIntent(
                    symbol="ETHUSDT", side="BUY", quantity=1.0,
                ))
                self.phase = 1
            elif ctx.now == 6 * 3600 and self.phase == 1:
                ctx.orders.place(OrderIntent(
                    symbol="ETHUSDT", side="SELL", quantity=1.0,
                ))
                self.phase = 2

    eth = [
        {**bar, "time": (5 + index) * 3600}
        for index, bar in enumerate(_bars("ETHUSDT", [10.0, 11.0, 12.0, 13.0]))
    ]
    runtime = run_runtime_backtest(
        {
            "BTCUSDT": _bars("BTCUSDT", [100.0] * 10),
            "ETHUSDT": eth,
        },
        OpenThenCloseEth(),
        _config(),
        symbol="BTCUSDT",
    )

    trade = runtime.result.trades[0]
    assert trade["exitReason"] == "signal"
    assert trade["entryIndex"] == 1
    assert trade["exitIndex"] == 2
    assert trade["barsHeld"] == 1


def test_sparse_late_listed_symbol_liquidation_uses_source_bar_indices():
    class OpenEthWhenListed:
        params = {}

        def __init__(self) -> None:
            self.placed = False

        def prepare(self, bars):
            pass

        def on_bar(self, ctx):
            if self.placed or ctx.data.of("ETHUSDT").mark_price() <= 0:
                return
            self.placed = True
            ctx.orders.place(OrderIntent(
                symbol="ETHUSDT", side="BUY", quantity=20.0,
            ))

    eth = [
        {**bar, "time": (5 + index) * 3600}
        for index, bar in enumerate(_ohlc_bars("ETHUSDT", [
            (100.0, 100.0, 100.0, 100.0),
            (100.0, 100.0, 100.0, 100.0),
            (100.0, 100.0, 90.0, 100.0),
            (100.0, 100.0, 100.0, 100.0),
        ]))
    ]
    brackets = [{
        "bracket": 1,
        "initialLeverage": 125,
        "notionalFloor": 0.0,
        "notionalCap": float("inf"),
        "maintMarginRatio": 0.004,
        "cum": 0.0,
    }]
    runtime = run_runtime_backtest(
        {
            "BTCUSDT": _bars("BTCUSDT", [100.0] * 10),
            "ETHUSDT": eth,
        },
        OpenEthWhenListed(),
        _config(
            initial_capital=100.0,
            leverage=20.0,
            max_position_fraction=100.0,
            max_total_exposure=100.0,
            maintenance_brackets=[],
            maintenance_brackets_by_symbol={"ETHUSDT": brackets},
        ),
        symbol="BTCUSDT",
    )

    trade = runtime.result.trades[0]
    assert trade["exitReason"] == "liquidation"
    assert trade["entryIndex"] == 1
    assert trade["exitIndex"] == 2
    assert trade["barsHeld"] == 1


def test_stale_symbol_end_of_range_close_uses_account_clock_time():
    btc = _bars("BTCUSDT", [100.0, 101.0, 102.0, 103.0, 104.0])
    eth = _bars("ETHUSDT", [10.0, 11.0])

    runtime = run_runtime_backtest(
        {"BTCUSDT": btc, "ETHUSDT": eth},
        _PlaceOne("ETHUSDT"),
        _config(),
        symbol="BTCUSDT",
    )

    trade = runtime.result.trades[0]
    assert trade["exitReason"] == "end-of-range"
    assert trade["exitTime"] == 14400


def test_orders_placed_by_final_fill_callback_are_expired():
    class PlaceAfterFinalClose(_PlaceOne):
        def __init__(self) -> None:
            super().__init__()
            self.final_client_order_id = ""

        def initialize(self, ctx):
            ctx.on("fill", self.on_fill)

        def on_fill(self, ctx, fill):
            if fill.role != "close":
                return
            ticket = ctx.orders.place(OrderIntent(
                symbol=ctx.symbol,
                side="BUY",
                type="LIMIT",
                quantity=1.0,
                price=1.0,
            ))
            self.final_client_order_id = ticket.client_order_id

    strategy = PlaceAfterFinalClose()
    runtime = run_runtime_backtest(
        {
            "BTCUSDT": _bars("BTCUSDT", [100.0, 100.0, 100.0]),
            "ETHUSDT": _bars("ETHUSDT", [10.0, 10.0, 10.0]),
        },
        strategy,
        _config(),
        symbol="BTCUSDT",
    )

    final_events = [
        event for event in runtime.order_events
        if event["clientOrderId"] == strategy.final_client_order_id
    ]
    assert final_events[-1]["eventType"] == "EXPIRED"
    assert final_events[-1]["reason"] == "end-of-range"


def test_prelisting_mark_is_zero_and_market_order_is_rejected():
    class ProbePrelisting:
        params = {}

        def __init__(self) -> None:
            self.observed_mark = None
            self.ticket = None

        def prepare(self, bars):
            pass

        def on_bar(self, ctx):
            if self.ticket is not None:
                return
            self.observed_mark = ctx.data.of("ETHUSDT").mark_price()
            self.ticket = ctx.orders.place(OrderIntent(
                symbol="ETHUSDT", side="BUY", type="MARKET", quantity=10_000.0,
            ))

    strategy = ProbePrelisting()
    runtime = run_runtime_backtest(
        {
            "BTCUSDT": _bars("BTCUSDT", [100.0, 101.0, 102.0, 103.0]),
            "ETHUSDT": [
                {**_bars("ETHUSDT", [12.0])[0], "time": 7200},
                {**_bars("ETHUSDT", [13.0])[0], "time": 10800},
            ],
        },
        strategy,
        _config(risk_max_order_notional=1_000.0),
        symbol="BTCUSDT",
    )

    assert strategy.observed_mark == 0.0
    assert strategy.ticket.accepted is False
    assert strategy.ticket.reject_reason == "reference-price-unavailable"
    assert runtime.order_fills == []


def test_runtime_max_total_exposure_rejects_second_cross_symbol_order():
    class PlaceEightyPercentTwice:
        params = {}

        def __init__(self) -> None:
            self.tickets = []

        def prepare(self, bars):
            pass

        def on_bar(self, ctx):
            if self.tickets:
                return
            self.tickets = [
                ctx.orders.place(OrderIntent(
                    symbol="BTCUSDT", side="BUY", quantity=8.0,
                )),
                ctx.orders.place(OrderIntent(
                    symbol="ETHUSDT", side="BUY", quantity=80.0,
                )),
            ]

    strategy = PlaceEightyPercentTwice()
    runtime = run_runtime_backtest(
        {
            "BTCUSDT": _bars("BTCUSDT", [100.0] * 4),
            "ETHUSDT": _bars("ETHUSDT", [10.0] * 4),
        },
        strategy,
        _config(
            initial_capital=1_000.0,
            leverage=1.0,
            max_position_fraction=1.0,
            max_total_exposure=1.0,
        ),
        symbol="BTCUSDT",
    )

    assert [ticket.accepted for ticket in strategy.tickets] == [True, False]
    assert strategy.tickets[1].reject_reason == "max-total-notional-exceeded"
    assert max(point["value"] for point in runtime.result.exposure_series) <= 1.0


def test_multi_symbol_report_metadata_uses_per_symbol_risk_inputs():
    brackets = [{
        "bracket": 1,
        "initialLeverage": 125,
        "notionalFloor": 0.0,
        "notionalCap": float("inf"),
        "maintMarginRatio": 0.004,
        "cum": 0.0,
    }]
    btc = _bars("BTCUSDT", [100.0, 101.0, 102.0])
    eth = _bars("ETHUSDT", [10.0, 11.0, 12.0])
    runtime = run_runtime_backtest(
        {"BTCUSDT": btc, "ETHUSDT": eth},
        _PlaceBoth(),
        _config(
            maintenance_brackets=[],
            maintenance_brackets_by_symbol={
                "BTCUSDT": brackets,
                "ETHUSDT": brackets,
            },
            mark_price_bars=[],
            mark_price_bars_by_symbol={
                "BTCUSDT": btc,
                "ETHUSDT": eth,
            },
        ),
        symbol="BTCUSDT",
    )

    summary = runtime.result.futures
    assert summary["liquidationModelled"] is True
    assert summary["bracketSource"] == "per-symbol"
    assert summary["markPriceSource"] == "per-symbol"
    assert summary["markPriceFallback"] is False


def test_partial_bracket_config_rejects_unmodelled_symbol_and_reports_false():
    brackets = [{
        "bracket": 1,
        "initialLeverage": 125,
        "notionalFloor": 0.0,
        "notionalCap": float("inf"),
        "maintMarginRatio": 0.004,
        "cum": 0.0,
    }]

    class PlaceUnmodelledSymbol:
        params = {}

        def __init__(self) -> None:
            self.ticket = None

        def prepare(self, bars):
            pass

        def on_bar(self, ctx):
            if self.ticket is None:
                self.ticket = ctx.orders.place(OrderIntent(
                    symbol="ETHUSDT", side="BUY", quantity=1.0,
                ))

    strategy = PlaceUnmodelledSymbol()
    runtime = run_runtime_backtest(
        {
            "BTCUSDT": _bars("BTCUSDT", [100.0, 100.0, 100.0]),
            "ETHUSDT": _bars("ETHUSDT", [10.0, 10.0, 10.0]),
        },
        strategy,
        _config(
            maintenance_brackets=[],
            maintenance_brackets_by_symbol={"BTCUSDT": brackets},
        ),
        symbol="BTCUSDT",
    )

    assert strategy.ticket.accepted is False
    assert strategy.ticket.reject_reason == "maintenance-brackets-unavailable"
    assert runtime.order_fills == []
    assert runtime.result.futures["liquidationModelled"] is False
