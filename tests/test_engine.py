"""Tests for the professional bar backtest engine.

Focus on the properties the old toy simulator got wrong: causality (no
look-ahead), intrabar stop/take-profit triggering, exchange quantization and
min-notional rejection, fee/slippage accounting, exposure caps, and indicator
correctness.
"""

from __future__ import annotations

import math

import pytest

from liang.backtest.engine import EngineConfig, run_backtest
from liang.backtest.analysis import summarize_report
from liang.backtest.engine.broker import Broker, CostModel, ExchangeRules
from liang.backtest.engine import indicators
from liang.backtest.engine.metrics import calmar_ratio, trade_stats
from liang.backtest.engine.strategy import Decision, Strategy


def test_calmar_ratio_stays_finite_for_extreme_short_period_returns():
    positive = calmar_ratio(9.0, 1 / 24, 0.5)
    wiped_out = calmar_ratio(-2.0, 1 / 24, 0.5)

    assert math.isfinite(positive)
    assert positive > 0
    assert wiped_out == -2.0


def test_break_even_trades_do_not_count_as_wins_or_extend_win_streak():
    trades = [
        {"pnl": 0.0, "holdingMinutes": 1.0, "rMultiple": 0.0}
        for _ in range(3)
    ]

    stats = trade_stats(trades)

    assert stats["winRate"] == 0.0
    assert stats["maxConsecutiveWins"] == 0
    summary = summarize_report(
        initial_capital=1000.0,
        final_capital=1000.0,
        equity_series=[
            {"time": 0, "value": 1000.0},
            {"time": 3600, "value": 1000.0},
        ],
        trades=trades,
        total_fees=0.0,
        total_slippage=0.0,
    )
    assert summary["winRate"] == 0.0


@pytest.mark.parametrize(
    "factory",
    [
        lambda: ExchangeRules(tick_size=0.0),
        lambda: ExchangeRules(step_size=float("nan")),
        lambda: ExchangeRules(min_notional=-1.0),
        lambda: CostModel(taker_fee=float("nan")),
        lambda: CostModel(taker_fee=-1.0),
        lambda: CostModel(slippage_rate=-0.1),
        lambda: CostModel(slippage_model="unknown"),
    ],
)
def test_execution_financial_configuration_rejects_invalid_values(factory):
    with pytest.raises(ValueError):
        factory()


def _bars(closes, *, start=1_700_000_000, step=3600, spread=0.5, volume=1000.0):
    bars = []
    for i, close in enumerate(closes):
        open_price = closes[i - 1] if i > 0 else close
        high = max(open_price, close) + spread
        low = min(open_price, close) - spread
        bars.append({
            "time": start + i * step,
            "open": round(open_price, 4),
            "high": round(high, 4),
            "low": round(low, 4),
            "close": round(close, 4),
            "volume": volume,
            "interval": "1h",
        })
    return bars


class _EnterAtBar(Strategy):
    def __init__(self, params):
        super().__init__(params)
        self.enter_index = params["enterIndex"]

    def prepare(self, bars):
        pass

    def decide(self, index, bar, in_position):
        if index == self.enter_index and not in_position:
            return Decision(
                action="enter",
                target_fraction=self.params.get("fraction", 1.0),
                reason="test",
                stop_pct=self.params.get("stopPct"),
                take_pct=self.params.get("takePct"),
            )
        return Decision(action="hold")


def test_no_lookahead_fills_at_next_open():
    bars = _bars([100 + i for i in range(12)])
    cfg = EngineConfig(initial_capital=10_000, rules=ExchangeRules(0.01, 0.00001, 0),
                       cost=CostModel(0.0, 0.0, "percent", 0.0))
    result = run_backtest(bars, _EnterAtBar({"enterIndex": 5}), cfg)
    buys = [o for o in result.orders if o["side"] == "BUY" and not o["rejected"]]
    assert buys, "expected a buy order"
    # Signal is emitted on bar 5 close; fill must be bar 6 open, never bar 5.
    assert abs(buys[0]["actualFillPrice"] - bars[6]["open"]) < 1e-9


def test_intrabar_stop_triggers_on_low_not_close():
    # Flat-ish path, but bar 7 dips intrabar below the stop then closes higher.
    closes = [100.0] * 12
    bars = _bars(closes, spread=0.5)
    # Enter at bar 5 close -> fill bar 6 open (~100) with a 1% stop at 99.
    bars[7]["low"] = 98.0   # intrabar spike down through the stop
    bars[7]["close"] = 100.0  # but closes back at 100
    cfg = EngineConfig(initial_capital=10_000, rules=ExchangeRules(0.01, 0.00001, 0),
                       cost=CostModel(0.0, 0.0, "percent", 0.0))
    result = run_backtest(bars, _EnterAtBar({"enterIndex": 5, "stopPct": 0.01}), cfg)
    assert result.trades, "expected a stopped-out trade"
    assert result.trades[0]["exitReason"] == "stop-loss"
    # Exit time is bar 7 even though its close never breached the stop.
    assert result.trades[0]["exitTime"] == bars[7]["time"]


def test_take_profit_triggers_on_high():
    closes = [100.0] * 12
    bars = _bars(closes)
    bars[8]["high"] = 106.0  # intrabar spike up through the 5% take-profit
    cfg = EngineConfig(initial_capital=10_000, rules=ExchangeRules(0.01, 0.00001, 0),
                       cost=CostModel(0.0, 0.0, "percent", 0.0))
    result = run_backtest(bars, _EnterAtBar({"enterIndex": 5, "takePct": 0.05}), cfg)
    assert result.trades
    assert result.trades[0]["exitReason"] == "take-profit"


def test_min_notional_rejects_small_order():
    bars = _bars([100 + i for i in range(12)])
    # Tiny fraction => notional well below the 10 000 min-notional threshold.
    cfg = EngineConfig(initial_capital=10_000, rules=ExchangeRules(0.01, 0.00001, 10_000_000),
                       cost=CostModel(0.001, 0.001, "percent", 0.0005))
    result = run_backtest(bars, _EnterAtBar({"enterIndex": 5, "fraction": 0.0001}), cfg)
    rejected = [o for o in result.orders if o["rejected"]]
    assert rejected, "expected a rejected order below min notional"
    assert result.trades == []


def test_lot_size_quantization_records_precision_loss():
    rules = ExchangeRules(tick_size=0.01, step_size=0.001, min_notional=0.0)
    cost = CostModel(0.0, 0.0, "percent", 0.0)
    broker = Broker(rules, cost)
    fill = broker.build_fill(side="BUY", reference_price=100.0,
                             requested_quantity=1.23456, bar_volume=1000, is_maker=False)
    # 1.23456 floored to 0.001 step -> 1.234, losing 0.00056 units of value.
    assert fill.quantity == 1.234
    assert fill.precision_loss > 0
    assert abs(fill.precision_loss - 0.00056 * 100.0) < 1e-6


def test_slippage_is_adverse_and_directional():
    cost = CostModel(0.0, 0.0, "percent", 0.01)
    broker = Broker(ExchangeRules(0.0001, 0.00001, 0), cost)
    buy = broker.build_fill(side="BUY", reference_price=100.0, requested_quantity=1.0, bar_volume=1e9)
    sell = broker.build_fill(side="SELL", reference_price=100.0, requested_quantity=1.0, bar_volume=1e9)
    assert buy.fill_price > 100.0   # buys pay up
    assert sell.fill_price < 100.0  # sells receive less


def test_asymmetric_slippage_rates_are_applied_by_side():
    cost = CostModel(
        0.0, 0.0, "percent", 0.0,
        buy_slippage_rate=0.01,
        sell_slippage_rate=0.02,
    )
    broker = Broker(ExchangeRules(0.0001, 0.00001, 0), cost)
    buy = broker.build_fill(
        side="BUY", reference_price=100.0, requested_quantity=1.0,
        bar_volume=1000, is_maker=False,
    )
    sell = broker.build_fill(
        side="SELL", reference_price=100.0, requested_quantity=1.0,
        bar_volume=1000, is_maker=False,
    )
    assert buy.fill_price == 101.0
    assert sell.fill_price == 98.0


def test_legacy_spot_drawdown_stop_closes_and_prevents_reentry():
    class AlwaysEnter(Strategy):
        def prepare(self, bars):
            pass

        def decide(self, index, bar, in_position):
            return Decision(
                action="hold" if in_position else "enter",
                target_fraction=0.5,
                reason="always-enter",
            )

    result = run_backtest(
        _bars([100.0, 100.0, 75.0, 75.0, 80.0, 85.0]),
        AlwaysEnter({}),
        EngineConfig(
            initial_capital=10_000,
            rules=ExchangeRules(0.01, 0.00001, 0),
            cost=CostModel(0.0, 0.0, "percent", 0.0),
            max_drawdown_stop=0.1,
        ),
    )
    assert result.trades[0]["exitReason"] == "max-drawdown-stop"
    assert len([order for order in result.orders if order["side"] == "BUY"]) == 1


def test_volume_based_slippage_scales_with_participation():
    cost = CostModel(0.0, 0.0, "volume_based", 0.001, volume_impact=1.0)
    broker = Broker(ExchangeRules(0.0001, 0.00001, 0), cost)
    small = broker.build_fill(side="BUY", reference_price=100.0, requested_quantity=1.0, bar_volume=1000.0)
    large = broker.build_fill(side="BUY", reference_price=100.0, requested_quantity=500.0, bar_volume=1000.0)
    assert large.fill_price > small.fill_price


def test_total_exposure_cap_limits_position():
    # Strategy asks for full allocation but the cap is 25%.
    bars = _bars([100 + i * 0.1 for i in range(30)])
    cfg = EngineConfig(initial_capital=10_000, rules=ExchangeRules(0.01, 0.00001, 0),
                       cost=CostModel(0.0, 0.0, "percent", 0.0),
                       max_position_fraction=1.0, max_total_exposure=0.25)
    result = run_backtest(bars, _EnterAtBar({"enterIndex": 5, "fraction": 1.0}), cfg)
    # Peak exposure should not exceed the cap by more than a rounding hair.
    assert max(p["value"] for p in result.exposure_series) <= 0.26


def test_metrics_surface_present():
    bars = _bars([100 + math.sin(i / 5) * 5 for i in range(60)])
    cfg = EngineConfig(initial_capital=10_000, rules=ExchangeRules(0.01, 0.00001, 0),
                       cost=CostModel(0.001, 0.001, "percent", 0.0005))
    result = run_backtest(bars, _EnterAtBar({"enterIndex": 5, "stopPct": 0.02, "takePct": 0.03}), cfg)
    for key in ("sharpeRatio", "sortinoRatio", "calmarRatio", "maxDrawdown",
                "maxDrawdownDurationBars", "exposure", "turnover", "profitFactor",
                "expectancy", "payoffRatio", "avgRMultiple"):
        assert key in result.metrics


# --- indicator correctness ------------------------------------------------

def test_sma_matches_manual():
    values = [1, 2, 3, 4, 5]
    out = indicators.sma(values, 3)
    assert out[:2] == [None, None]
    assert out[2] == 2.0
    assert out[3] == 3.0
    assert out[4] == 4.0


def test_ema_seeds_with_sma():
    values = [float(i) for i in range(1, 11)]
    out = indicators.ema(values, 3)
    assert out[1] is None
    assert out[2] == sum(values[:3]) / 3  # seed is SMA of first 3
    assert out[-1] is not None and out[-1] > out[2]


def test_rsi_all_gains_is_100():
    values = [float(i) for i in range(1, 20)]  # strictly increasing
    out = indicators.rsi(values, 14)
    assert out[14] == 100.0


def test_rsi_bounds():
    values = [100 + math.sin(i / 3) * 10 for i in range(60)]
    out = indicators.rsi(values, 14)
    defined = [v for v in out if v is not None]
    assert defined
    assert all(0.0 <= v <= 100.0 for v in defined)


def test_atr_positive():
    highs = [10 + i for i in range(30)]
    lows = [9 + i for i in range(30)]
    closes = [9.5 + i for i in range(30)]
    out = indicators.atr(highs, lows, closes, 14)
    defined = [v for v in out if v is not None]
    assert defined and all(v > 0 for v in defined)


def test_adx_bounds():
    highs = [10 + math.sin(i / 4) * 3 for i in range(80)]
    lows = [9 + math.sin(i / 4) * 3 for i in range(80)]
    closes = [9.5 + math.sin(i / 4) * 3 for i in range(80)]
    out = indicators.adx(highs, lows, closes, 14)
    defined = [v for v in out if v is not None]
    assert defined and all(0.0 <= v <= 100.0 for v in defined)


def test_bollinger_ordering():
    values = [100 + math.sin(i / 5) * 5 for i in range(40)]
    mid, upper, lower = indicators.bollinger(values, 20, 2.0)
    for middle, upper_value, lower_value in zip(mid, upper, lower):
        if middle is not None:
            assert lower_value <= middle <= upper_value
