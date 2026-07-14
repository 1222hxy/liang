"""Tests for the bar-level futures engine (signed positions, leverage, margin).

Covers the finance-correctness items from design doc §9 that this increment
implements: short PnL sign, leverage/initial-margin, mark-price valuation, and
the additive futures report fields. Funding/liquidation are out of scope here.
"""

from __future__ import annotations

from copy import deepcopy
import json
import math

import pytest

from liang.backtest.engine.broker import CostModel, ExchangeRules, Fill
from liang.backtest.engine.futures import FuturesEngineConfig, run_futures_backtest
from liang.backtest.engine.futures.position import FuturesAccount
from liang.backtest.engine.strategy import Strategy, StrategyContext, TargetPosition


@pytest.mark.parametrize("initial_capital", [0.0, -1.0, float("nan"), float("inf")])
def test_futures_account_rejects_invalid_initial_capital(initial_capital):
    with pytest.raises(ValueError, match="initial_capital"):
        FuturesAccount(initial_capital=initial_capital)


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


class _ConstantTarget(Strategy):
    """Holds a fixed signed target every bar (single-lot, no resize)."""

    id = "test-constant"
    market = "futures"

    def prepare(self, bars):
        pass

    def decide(self, ctx: StrategyContext) -> TargetPosition:
        return TargetPosition(
            target_fraction=self.params["fraction"],
            leverage=self.params.get("leverage", 1.0),
            stop_pct=self.params.get("stopPct"),
            take_pct=self.params.get("takePct"),
            trail_pct=self.params.get("trailPct"),
        )


class _TargetsByIndex(Strategy):
    id = "test-targets-by-index"
    market = "futures"

    def prepare(self, bars):
        pass

    def decide(self, ctx: StrategyContext) -> TargetPosition:
        target = self.params.get("targets", {}).get(ctx.index, self.params.get("default", 0.0))
        return TargetPosition(target_fraction=target, reason=f"target-{ctx.index}")


def _fill(side, price, qty):
    return Fill(side=side, signal_price=price, fill_price=price, requested_quantity=qty,
                quantity=qty, notional=price * qty, fee=0.0, slippage_cost=0.0,
                precision_loss=0.0, is_maker=False)


# --- account / position unit tests -------------------------------------------

def test_short_unrealized_pnl_sign_and_margin():
    acc = FuturesAccount(initial_capital=10_000, leverage=5, max_position_fraction=1,
                         max_total_exposure=5)
    acc.open(_fill("SELL", 100.0, 50.0), side_sign=-1, time=0, index=0, reason="t",
             leverage=5, mark_price=100.0, stop=None, take=None, trail=None)
    pos = acc.position
    assert pos is not None and pos.side == "SHORT"
    # initial_margin = notional / leverage = 5000 / 5
    assert abs(pos.initial_margin - 1000.0) < 1e-9
    # Price falls -> short is profitable.
    assert abs(pos.unrealized_pnl(90.0) - 500.0) < 1e-9
    assert abs(acc.equity(90.0) - 10_500.0) < 1e-9
    # Price rises -> short loses.
    assert abs(pos.unrealized_pnl(110.0) + 500.0) < 1e-9
    assert abs(acc.equity(110.0) - 9_500.0) < 1e-9


def test_long_unrealized_pnl_sign():
    acc = FuturesAccount(initial_capital=10_000, leverage=3, max_position_fraction=1,
                         max_total_exposure=3)
    acc.open(_fill("BUY", 100.0, 30.0), side_sign=1, time=0, index=0, reason="t",
             leverage=3, mark_price=100.0, stop=None, take=None, trail=None)
    pos = acc.position
    assert pos.side == "LONG"
    assert abs(pos.initial_margin - 1000.0) < 1e-9  # 3000 / 3
    assert abs(pos.unrealized_pnl(110.0) - 300.0) < 1e-9
    assert abs(pos.unrealized_pnl(90.0) + 300.0) < 1e-9


def test_nonpositive_equity_with_open_position_reports_infinite_exposure():
    acc = FuturesAccount(initial_capital=100.0, leverage=1, max_position_fraction=1,
                         max_total_exposure=1)
    acc.open(_fill("BUY", 100.0, 2.0), side_sign=1, time=0, index=0, reason="t",
             leverage=1, mark_price=100.0, stop=None, take=None, trail=None)
    assert acc.equity(50.0) == 0.0
    assert math.isinf(acc.exposure(50.0))


# --- engine end-to-end tests -------------------------------------------------

def test_short_profits_on_falling_prices_no_costs():
    # Monotonic decline: 100 -> 90. Short entered at bar 1 open (=100), closed at
    # final close (=90). No fees/slippage -> exact PnL.
    bars = _bars([100, 99, 98, 97, 96, 95, 94, 93, 92, 91, 90])
    cfg = FuturesEngineConfig(
        initial_capital=10_000, rules=ExchangeRules(0.0001, 0.00001, 0.0),
        cost=CostModel(0.0, 0.0, "percent", 0.0), leverage=5,
        max_position_fraction=1.0, max_total_exposure=5,
    )
    strat = _ConstantTarget({"fraction": -0.5, "leverage": 5})
    result = run_futures_backtest(bars, strat, cfg)
    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade["direction"] == "SHORT"
    # entry 100, exit 90, qty = 0.5*10000/100 = 50 -> gross = (100-90)*50 = 500
    assert abs(trade["entryPrice"] - 100.0) < 1e-6
    assert abs(trade["exitPrice"] - 90.0) < 1e-6
    assert abs(trade["quantity"] - 50.0) < 1e-6
    assert abs(trade["pnl"] - 500.0) < 1e-6
    assert abs(result.final_capital - 10_500.0) < 1e-6
    assert result.futures["shortTrades"] == 1
    assert result.futures["longTrades"] == 0


def test_long_profits_on_rising_prices_no_costs():
    bars = _bars([100, 101, 102, 103, 104, 105, 106, 107, 108, 109, 110])
    cfg = FuturesEngineConfig(
        initial_capital=10_000, rules=ExchangeRules(0.0001, 0.00001, 0.0),
        cost=CostModel(0.0, 0.0, "percent", 0.0), leverage=2,
        max_position_fraction=1.0, max_total_exposure=2,
    )
    strat = _ConstantTarget({"fraction": 0.5, "leverage": 2})
    result = run_futures_backtest(bars, strat, cfg)
    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade["direction"] == "LONG"
    # entry 100, exit 110, qty = 50 -> gross = 500
    assert abs(trade["pnl"] - 500.0) < 1e-6
    assert abs(result.final_capital - 10_500.0) < 1e-6
    assert result.futures["longTrades"] == 1


def test_futures_max_leverage_samples_every_mark_to_market_bar():
    result = run_futures_backtest(
        _bars([100.0, 100.0, 80.0, 80.0]),
        _ConstantTarget({"fraction": 2.0, "leverage": 5.0}),
        FuturesEngineConfig(
            initial_capital=10_000.0,
            rules=ExchangeRules(0.01, 0.01, 0.0),
            cost=CostModel(0.0, 0.0, "percent", 0.0),
            leverage=5.0,
            max_position_fraction=5.0,
            max_total_exposure=5.0,
        ),
    )

    assert result.futures["maxLeverageUsed"] == max(
        point["value"] for point in result.leverage_series
    )


def test_fees_reduce_pnl():
    bars = _bars([100, 99, 98, 97, 96, 95, 94, 93, 92, 91, 90])
    cfg = FuturesEngineConfig(
        initial_capital=10_000, rules=ExchangeRules(0.0001, 0.00001, 0.0),
        cost=CostModel(0.0, 0.001, "percent", 0.0), leverage=5,
        max_position_fraction=1.0, max_total_exposure=5,
    )
    strat = _ConstantTarget({"fraction": -0.5, "leverage": 5})
    result = run_futures_backtest(bars, strat, cfg)
    trade = result.trades[0]
    # gross 500 minus taker fee on both legs (entry 5000*0.001 + exit 4500*0.001).
    assert trade["fees"] > 0
    assert trade["pnl"] < 500.0
    assert result.total_fees > 0


def test_end_of_range_close_bypasses_min_notional_for_existing_position():
    bars = _bars([100.0, 100.0, 90.0])
    cfg = FuturesEngineConfig(
        initial_capital=10_000,
        rules=ExchangeRules(tick_size=0.01, step_size=0.01, min_notional=1_000.0),
        cost=CostModel(0.0, 0.0, "percent", 0.0),
        leverage=1,
        max_position_fraction=1.0,
        max_total_exposure=1.0,
    )
    result = run_futures_backtest(
        bars, _ConstantTarget({"fraction": 0.1, "leverage": 1}), cfg
    )
    assert len(result.trades) == 1
    assert result.trades[0]["exitReason"] == "end-of-range"
    assert result.trades[0]["exitPrice"] == 90.0
    assert result.final_capital == 9_900.0


def test_reverse_closes_old_position_before_opening_new_side():
    bars = _bars([100.0, 100.0, 90.0, 90.0])
    bars[2].update(open=90.0, high=91.0, low=89.0, close=90.0)
    cfg = FuturesEngineConfig(
        initial_capital=10_000,
        rules=ExchangeRules(tick_size=0.01, step_size=0.01, min_notional=1_000.0),
        cost=CostModel(0.0, 0.0, "percent", 0.0),
        leverage=1,
        max_position_fraction=1.0,
        max_total_exposure=1.0,
    )
    strategy = _TargetsByIndex({
        "targets": {0: 0.1, 1: -0.2},
        "default": -0.2,
    })
    result = run_futures_backtest(bars, strategy, cfg)
    assert len(result.trades) == 2
    assert result.trades[0]["direction"] == "LONG"
    assert result.trades[0]["exitReason"] == "reverse"
    assert result.trades[0]["pnl"] == -100.0
    assert result.trades[1]["direction"] == "SHORT"
    assert result.final_capital == 9_900.0


def test_long_stop_gap_down_executes_at_open_not_bar_extreme():
    bars = _bars([100.0, 100.0, 91.0])
    bars[2].update(open=90.0, high=92.0, low=88.0, close=91.0)
    cfg = FuturesEngineConfig(
        initial_capital=10_000,
        rules=ExchangeRules(0.01, 0.01, 0.0),
        cost=CostModel(0.0, 0.0, "percent", 0.0),
    )
    result = run_futures_backtest(
        bars, _ConstantTarget({"fraction": 0.5, "stopPct": 0.01}), cfg
    )
    assert result.trades[0]["exitReason"] == "stop-loss"
    assert result.trades[0]["exitPrice"] == 90.0


def test_short_stop_gap_up_executes_at_open_not_bar_extreme():
    bars = _bars([100.0, 100.0, 109.0])
    bars[2].update(open=110.0, high=112.0, low=108.0, close=109.0)
    cfg = FuturesEngineConfig(
        initial_capital=10_000,
        rules=ExchangeRules(0.01, 0.01, 0.0),
        cost=CostModel(0.0, 0.0, "percent", 0.0),
    )
    result = run_futures_backtest(
        bars, _ConstantTarget({"fraction": -0.5, "stopPct": 0.01}), cfg
    )
    assert result.trades[0]["exitReason"] == "stop-loss"
    assert result.trades[0]["exitPrice"] == 110.0


def test_trailing_stop_cannot_use_same_bar_new_high_before_same_bar_low():
    bars = _bars([100.0, 100.0, 108.0])
    bars[1].update(open=100.0, high=120.0, low=100.0, close=112.0)
    bars[2].update(open=112.0, high=113.0, low=107.0, close=108.0)
    cfg = FuturesEngineConfig(
        initial_capital=10_000,
        rules=ExchangeRules(0.01, 0.01, 0.0),
        cost=CostModel(0.0, 0.0, "percent", 0.0),
    )
    result = run_futures_backtest(
        bars, _ConstantTarget({"fraction": 0.5, "trailPct": 0.1}), cfg
    )
    assert len(result.trades) == 1
    assert result.trades[0]["exitTime"] == bars[2]["time"]
    assert result.trades[0]["exitReason"] == "trailing-stop"
    assert result.trades[0]["exitPrice"] == 108.0


def test_futures_report_has_additive_fields():
    from liang.backtest.analysis import STRATEGY_PRESETS, build_analysis_report, build_mock_price_bars

    bars = build_mock_price_bars(symbol="BTCUSDT", interval="1h",
                                 start_date="2025-01-01", end_date="2025-01-15")
    preset = next(p for p in STRATEGY_PRESETS if p["id"] == "futures-ma-cross")
    report = build_analysis_report(bars=bars, strategy=deepcopy(preset), symbol="BTCUSDT",
                                   interval="1h", initial_capital=10_000.0, data_files=[],
                                   source_mode="mock")
    assert report["strategy"]["market"] == "futures"
    assert report["strategy"]["leverage"] == 3.0
    assert report["strategy"]["marginMode"] == "cross"
    assert "longTrades" in report["summary"] and "shortTrades" in report["summary"]
    assert "leverage" in report["series"]
    assert report["configSnapshot"]["dataset"]["marketType"] == "futures"
    assert report["meta"]["engine"] == "futures-bar-engine"
    directions = {t["direction"] for t in report["trades"]}
    assert directions <= {"LONG", "SHORT"}
    json.dumps(report, allow_nan=False)


def test_spot_report_untouched_by_futures_fields():
    """Spot reports must not leak any futures-only keys (zero-regression guard)."""
    from liang.backtest.analysis import STRATEGY_PRESETS, build_analysis_report, build_mock_price_bars

    bars = build_mock_price_bars(symbol="BTCUSDT", interval="1h",
                                 start_date="2025-01-01", end_date="2025-01-15")
    preset = next(p for p in STRATEGY_PRESETS if p["id"] == "trend-follow")
    report = build_analysis_report(bars=bars, strategy=deepcopy(preset), symbol="BTCUSDT",
                                   interval="1h", initial_capital=10_000.0, data_files=[],
                                   source_mode="mock")
    assert "market" not in report["strategy"]
    assert "leverage" not in report["strategy"]
    assert "leverage" not in report["series"]
    assert "longTrades" not in report["summary"]
    assert report["meta"]["engine"] == "liang-bar-engine-v2"
    assert report["configSnapshot"]["dataset"]["marketType"] == "spot"
    assert all(t["direction"] == "LONG" for t in report["trades"])
    assert set(report) == {
        "reportId", "reportVersion", "generatedAt", "source", "strategy",
        "summary", "series", "trades", "orders", "engineOrders",
        "positions", "costAudit", "configSnapshot", "logs", "meta",
    }
