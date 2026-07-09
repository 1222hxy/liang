"""Tests for the parameter sensitivity heatmap (validation suite phase D, §3.2).

Verifies the design doc's core constraint: the heatmap must score each
parameter combination on OOS bars, never IS — otherwise it just shows
overfitting itself. Also verifies the plateauScore formula (flat grids score
high, spiky grids score low) both via direct hand-computed inputs and via a
relative flat-vs-spike comparison.
"""

from __future__ import annotations

from copy import deepcopy

import pytest

from spot_mvp.backtest.analysis import STRATEGY_PRESETS, build_mock_price_bars, simulate_strategy
from spot_mvp.backtest.validation.sensitivity import _plateau_score, run_param_sensitivity
from spot_mvp.backtest.validation.walkforward import _generate_folds, _merge_params


def _trend_follow_strategy() -> dict:
    preset = next(p for p in STRATEGY_PRESETS if p["id"] == "trend-follow")
    return deepcopy(preset)


def _bars():
    return build_mock_price_bars(
        symbol="BTCUSDT", interval="1h", start_date="2026-06-01", end_date="2026-06-30",
    )


# --- grid structure -----------------------------------------------------------------

def test_run_param_sensitivity_single_axis_grid_shape():
    bars = _bars()
    strategy = _trend_follow_strategy()
    report = run_param_sensitivity(
        bars=bars, strategy=strategy, axes={"emaFast": [8, 12, 20]}, initial_capital=10_000, folds=3,
    )
    assert report["axes"] == ["emaFast"]
    assert report["shape"] == [3]
    assert len(report["grid"]) == 3
    assert {tuple(g["coords"]) for g in report["grid"]} == {(0,), (1,), (2,)}


def test_run_param_sensitivity_two_axis_grid_shape():
    bars = _bars()
    strategy = _trend_follow_strategy()
    axes = {"emaFast": [8, 12, 20], "emaSlow": [21, 26]}
    report = run_param_sensitivity(bars=bars, strategy=strategy, axes=axes, initial_capital=10_000, folds=3)

    assert report["axes"] == ["emaFast", "emaSlow"]
    assert report["shape"] == [3, 2]
    assert len(report["grid"]) == 6
    for g in report["grid"]:
        i, j = g["coords"]
        assert g["params"] == {"emaFast": axes["emaFast"][i], "emaSlow": axes["emaSlow"][j]}


# --- OOS-only white-box verification -------------------------------------------------

def test_grid_value_matches_manual_oos_only_computation():
    """Directly replicate one grid cell's score using only oosBars and confirm
    it matches run_param_sensitivity's result exactly — proving the score
    never touched isBars."""
    bars = _bars()
    strategy = _trend_follow_strategy()
    axes = {"emaFast": [8, 12], "emaSlow": [21, 26]}
    report = run_param_sensitivity(bars=bars, strategy=strategy, axes=axes, initial_capital=10_000, folds=3)

    fold_specs = _generate_folds(bars=bars, folds=3, window="rolling")
    target_params = {"emaFast": 12, "emaSlow": 26}
    candidate = _merge_params(strategy, target_params)

    manual_scores = []
    for spec in fold_specs:
        result = simulate_strategy(bars=spec["oosBars"], strategy=candidate, initial_capital=10_000)
        manual_scores.append((result.get("metrics") or {}).get("sharpeRatio", 0.0))
    manual_value = sum(manual_scores) / len(manual_scores)

    matching = next(g for g in report["grid"] if g["params"] == target_params)
    assert matching["value"] == manual_value


# --- _plateau_score formula ------------------------------------------------------------

def test_plateau_score_flat_grid_is_one():
    values = {(0,): 1.0, (1,): 1.0, (2,): 1.0}
    assert _plateau_score(values, [3]) == 1.0


def test_plateau_score_linear_gradient_matches_formula():
    # edges (0,1) and (1,2) both have |diff|=1 -> mean gradient 1 -> 1/(1+1)=0.5
    values = {(0,): 0.0, (1,): 1.0, (2,): 2.0}
    assert _plateau_score(values, [3]) == 0.5


def test_plateau_score_single_cell_has_no_neighbors():
    assert _plateau_score({(0,): 5.0}, [1]) == 1.0


def test_plateau_score_2d_hand_computed():
    # flat except center cell = 100 (rest 1.0). 4 edges touch the center with
    # |diff|=99 each, remaining 8 edges (of 12 total) have |diff|=0.
    # mean = 4*99/12 = 33 -> plateauScore = 1/(1+33)
    values = {(i, j): 1.0 for i in range(3) for j in range(3)}
    values[(1, 1)] = 100.0
    assert _plateau_score(values, [3, 3]) == pytest.approx(1 / 34)


def test_plateau_score_flat_beats_spike_same_shape():
    flat = {(i, j): 1.0 for i in range(3) for j in range(3)}
    spike = dict(flat)
    spike[(1, 1)] = 100.0
    assert _plateau_score(flat, [3, 3]) > _plateau_score(spike, [3, 3])


# --- end to end -----------------------------------------------------------------------

def test_run_param_sensitivity_end_to_end_structure():
    bars = _bars()
    strategy = _trend_follow_strategy()
    axes = {"emaFast": [8, 12, 20], "emaSlow": [21, 26, 50]}
    report = run_param_sensitivity(bars=bars, strategy=strategy, axes=axes, initial_capital=10_000, folds=3)

    assert report["metric"] == "sharpeRatio"
    assert report["shape"] == [3, 3]
    assert len(report["grid"]) == 9
    assert 0.0 < report["plateauScore"] <= 1.0
    for g in report["grid"]:
        assert set(g) == {"params", "coords", "value"}


def test_run_param_sensitivity_is_idempotent():
    bars = _bars()
    strategy = _trend_follow_strategy()
    kwargs = dict(
        bars=bars, strategy=strategy, axes={"emaFast": [8, 12], "emaSlow": [21, 26]},
        initial_capital=10_000, folds=3,
    )
    assert run_param_sensitivity(**kwargs) == run_param_sensitivity(**kwargs)


# --- validation -------------------------------------------------------------------------

def test_run_param_sensitivity_rejects_empty_axes():
    bars = _bars()
    strategy = _trend_follow_strategy()
    with pytest.raises(ValueError):
        run_param_sensitivity(bars=bars, strategy=strategy, axes={}, initial_capital=10_000)


def test_run_param_sensitivity_rejects_too_many_axes():
    bars = _bars()
    strategy = _trend_follow_strategy()
    axes = {"emaFast": [8], "emaSlow": [21], "atrPeriod": [14]}
    with pytest.raises(ValueError):
        run_param_sensitivity(bars=bars, strategy=strategy, axes=axes, initial_capital=10_000)


def test_run_param_sensitivity_rejects_empty_axis_values():
    bars = _bars()
    strategy = _trend_follow_strategy()
    with pytest.raises(ValueError):
        run_param_sensitivity(
            bars=bars, strategy=strategy, axes={"emaFast": []}, initial_capital=10_000,
        )
