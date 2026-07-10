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


def _config(**kwargs) -> FuturesEngineConfig:
    return FuturesEngineConfig(
        initial_capital=10_000.0,
        rules=ExchangeRules(0.0001, 0.0001, 0.0),
        cost=CostModel(0.0, 0.0, "percent", 0.0),
        max_position_fraction=10.0, max_total_exposure=10.0,
        **kwargs,
    )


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
