"""Tests for the cost/assumption sensitivity sweep (validation suite phase A, §3.3).

Verifies the design doc's acceptance criteria: the fee×2 curve is computed
correctly (matches a manual doubled-fee run), zero fee/slippage degrades back
to a zero-cost baseline, and optional axes (start-date shift, slippage model)
only appear when requested.
"""

from __future__ import annotations

from copy import deepcopy

import pytest

from spot_mvp.backtest.analysis import STRATEGY_PRESETS, build_mock_price_bars, simulate_strategy
from spot_mvp.backtest.validation.stress import _scaled_strategy, run_cost_sensitivity


def _trend_follow_strategy() -> dict:
    preset = next(p for p in STRATEGY_PRESETS if p["id"] == "trend-follow")
    return deepcopy(preset)


def _bars():
    return build_mock_price_bars(
        symbol="BTCUSDT", interval="1h", start_date="2026-06-01", end_date="2026-06-10",
    )


def test_fee_curve_matches_manual_doubled_fee_run():
    bars = _bars()
    strategy = _trend_follow_strategy()

    report = run_cost_sensitivity(
        bars=bars, strategy=strategy, initial_capital=10_000,
        fee_multipliers=(1.0, 2.0), slippage_multipliers=(1.0,),
    )
    fee_curve = next(c for c in report["curves"] if c["axis"] == "fee")
    doubled_cell = fee_curve["cells"][fee_curve["x"].index(2.0)]

    manual = deepcopy(strategy)
    manual["parameters"]["makerFee"] *= 2.0
    manual["parameters"]["takerFee"] *= 2.0
    manual_result = simulate_strategy(bars=bars, strategy=manual, initial_capital=10_000)

    assert doubled_cell["finalCapital"] == manual_result["finalCapital"]
    assert doubled_cell["totalFees"] == manual_result["totalFees"]
    assert doubled_cell["sharpeRatio"] == manual_result["metrics"]["sharpeRatio"]
    assert doubled_cell["totalReturn"] == manual_result["metrics"]["totalReturn"]


def test_zero_fee_degrades_to_zero_cost_baseline():
    bars = _bars()
    strategy = _trend_follow_strategy()

    report = run_cost_sensitivity(
        bars=bars, strategy=strategy, initial_capital=10_000,
        fee_multipliers=(0.0,), slippage_multipliers=(0.0,),
    )
    fee_cell = next(c for c in report["curves"] if c["axis"] == "fee")["cells"][0]
    slippage_cell = next(c for c in report["curves"] if c["axis"] == "slippage")["cells"][0]

    zero_cost = deepcopy(strategy)
    zero_cost["parameters"]["makerFee"] = 0.0
    zero_cost["parameters"]["takerFee"] = 0.0
    baseline = simulate_strategy(bars=bars, strategy=zero_cost, initial_capital=10_000)

    assert fee_cell["totalFees"] == 0.0
    assert fee_cell["finalCapital"] == baseline["finalCapital"]

    # Note: totalSlippage isn't exactly 0 even at slippageRate=0 — tick-size
    # flooring of the fill price vs. the reference price leaves a tiny
    # rounding delta that the engine books as "slippage_cost". That's an
    # existing engine quirk (not touched here); the degeneration check is
    # that the swept cell matches a directly-run zero-slippage-rate baseline.
    zero_slippage = deepcopy(strategy)
    zero_slippage["parameters"]["slippageRate"] = 0.0
    slippage_baseline = simulate_strategy(bars=bars, strategy=zero_slippage, initial_capital=10_000)
    assert slippage_cell["totalSlippage"] == slippage_baseline["totalSlippage"]
    assert slippage_cell["finalCapital"] == slippage_baseline["finalCapital"]


def test_scaled_strategy_is_pure_and_leaves_unrelated_params_untouched():
    strategy = _trend_follow_strategy()
    original = deepcopy(strategy)

    scaled = _scaled_strategy(strategy, fee_multiplier=2.0, slippage_multiplier=3.0)

    assert strategy == original  # input untouched
    assert scaled["parameters"]["makerFee"] == pytest.approx(original["parameters"]["makerFee"] * 2.0)
    assert scaled["parameters"]["takerFee"] == pytest.approx(original["parameters"]["takerFee"] * 2.0)
    assert scaled["parameters"]["slippageRate"] == pytest.approx(
        original["parameters"]["slippageRate"] * 3.0
    )
    assert scaled["parameters"]["emaFast"] == original["parameters"]["emaFast"]
    assert scaled["parameters"]["emaSlow"] == original["parameters"]["emaSlow"]


def test_optional_axes_only_appear_when_requested():
    bars = _bars()
    strategy = _trend_follow_strategy()

    default_report = run_cost_sensitivity(bars=bars, strategy=strategy, initial_capital=10_000)
    axes = {c["axis"] for c in default_report["curves"]}
    assert axes == {"fee", "slippage"}

    extended_report = run_cost_sensitivity(
        bars=bars, strategy=strategy, initial_capital=10_000,
        start_shift_bars=(0, 5), slippage_models=("percent", "volume_based"),
    )
    extended_axes = {c["axis"] for c in extended_report["curves"]}
    assert extended_axes == {"fee", "slippage", "startShift", "slippageModel"}

    start_shift_curve = next(c for c in extended_report["curves"] if c["axis"] == "startShift")
    assert start_shift_curve["x"] == [0, 5]

    slippage_model_curve = next(c for c in extended_report["curves"] if c["axis"] == "slippageModel")
    assert slippage_model_curve["x"] == ["percent", "volume_based"]


def test_empty_bars_raises():
    strategy = _trend_follow_strategy()
    with pytest.raises(ValueError):
        run_cost_sensitivity(bars=[], strategy=strategy, initial_capital=10_000)
