"""Tests for the walk-forward / OOS validation sweep (validation suite phase C, §3.1).

Verifies the design doc's acceptance criterion: the OOS slice never
participates in parameter selection, and a constructed leakage scenario
(purge_bars=0, i.e. no protective gap) is caught by widening purge_bars to a
verifiably exact gap. Also covers fold-generation structure (disjoint
IS/OOS, rolling vs anchored growth) since that's the load-bearing primitive
everything else depends on.
"""

from __future__ import annotations

from copy import deepcopy

import pytest

from liang.backtest.analysis import STRATEGY_PRESETS, build_mock_price_bars
from liang.backtest.validation.walkforward import (
    _generate_folds,
    _merge_params,
    _select_best_on_is,
    run_walk_forward,
)


def _trend_follow_strategy() -> dict:
    preset = next(p for p in STRATEGY_PRESETS if p["id"] == "trend-follow")
    return deepcopy(preset)


def _bars():
    return build_mock_price_bars(
        symbol="BTCUSDT", interval="1h", start_date="2026-06-01", end_date="2026-06-30",
    )


_GRID = [{"emaFast": 8, "emaSlow": 21}, {"emaFast": 12, "emaSlow": 26}, {"emaFast": 20, "emaSlow": 50}]


def _bar_step(bars) -> int:
    return bars[1]["time"] - bars[0]["time"]


# --- fold generation structure -----------------------------------------------------

@pytest.mark.parametrize("window", ["rolling", "anchored"])
def test_generate_folds_is_and_oos_never_overlap(window):
    bars = _bars()
    folds = _generate_folds(bars=bars, folds=4, window=window, purge_bars=2, embargo_bars=2)
    for fold in folds:
        is_times = {b["time"] for b in fold["isBars"]}
        oos_times = {b["time"] for b in fold["oosBars"]}
        assert is_times.isdisjoint(oos_times)


def test_generate_folds_anchored_is_grows_each_fold():
    bars = _bars()
    folds = _generate_folds(bars=bars, folds=3, window="anchored")
    lengths = [len(f["isBars"]) for f in folds]
    assert lengths == sorted(lengths)
    assert lengths[0] < lengths[1] < lengths[2]


def test_generate_folds_rolling_is_length_is_constant():
    bars = _bars()
    folds = _generate_folds(bars=bars, folds=3, window="rolling")
    lengths = [len(f["isBars"]) for f in folds]
    assert lengths[0] == lengths[1] == lengths[2]


def test_generate_folds_not_enough_bars_raises():
    with pytest.raises(ValueError):
        _generate_folds(bars=_bars()[:5], folds=5)


def test_generate_folds_unknown_window_raises():
    with pytest.raises(ValueError):
        _generate_folds(bars=_bars(), folds=3, window="bogus")


def test_generate_folds_slices_sparse_symbols_on_one_union_clock():
    def rows(symbol: str, times: list[int]) -> list[dict]:
        return [
            {
                "symbol": symbol,
                "interval": "1h",
                "time": time,
                "open": 100.0,
                "high": 101.0,
                "low": 99.0,
                "close": 100.0,
                "volume": 1_000.0,
            }
            for time in times
        ]

    btc_times = [index * 2 * 3600 for index in range(8)]
    eth_times = [(index * 2 + 1) * 3600 for index in range(8)]
    timeline = sorted([*btc_times, *eth_times])
    fold = _generate_folds(
        bars={
            "BTCUSDT": rows("BTCUSDT", btc_times),
            "ETHUSDT": rows("ETHUSDT", eth_times),
        },
        folds=1,
    )[0]

    assert fold["isRange"] == (timeline[0], timeline[7])
    assert fold["oosRange"] == (timeline[8], timeline[-1])
    assert sorted(
        row["time"]
        for symbol_rows in fold["isBars"].values()
        for row in symbol_rows
    ) == timeline[:8]
    assert sorted(
        row["time"]
        for symbol_rows in fold["oosBars"].values()
        for row in symbol_rows
    ) == timeline[8:]


# --- purge / embargo gap proof (leakage-catch acceptance criterion) --------------------

def test_purge_bars_widens_the_is_oos_gap_by_exactly_purge_bars():
    bars = _bars()
    step = _bar_step(bars)

    baseline = _generate_folds(bars=bars, folds=3, window="rolling", purge_bars=0)[0]
    gap0 = (baseline["oosBars"][0]["time"] - baseline["isBars"][-1]["time"]) // step - 1
    assert gap0 == 0  # no protective gap: the "leakage-vulnerable" baseline

    for purge in (1, 5):
        fold = _generate_folds(bars=bars, folds=3, window="rolling", purge_bars=purge)[0]
        gap = (fold["oosBars"][0]["time"] - fold["isBars"][-1]["time"]) // step - 1
        assert gap == purge


def test_embargo_bars_shrinks_oos_tail_by_exactly_embargo_bars():
    bars = _bars()
    baseline_len = len(_generate_folds(bars=bars, folds=3, window="rolling", embargo_bars=0)[0]["oosBars"])
    for embargo in (1, 5):
        fold = _generate_folds(bars=bars, folds=3, window="rolling", embargo_bars=embargo)[0]
        assert len(fold["oosBars"]) == baseline_len - embargo


def test_purge_bars_too_large_raises():
    bars = _bars()
    folds = _generate_folds(bars=bars, folds=3, window="rolling")
    is_len = len(folds[0]["isBars"])
    with pytest.raises(ValueError):
        _generate_folds(bars=bars, folds=3, window="rolling", purge_bars=is_len)


# --- run_walk_forward end to end -----------------------------------------------------------

def test_run_walk_forward_end_to_end_structure():
    bars = _bars()
    strategy = _trend_follow_strategy()
    report = run_walk_forward(bars=bars, strategy=strategy, param_grid=_GRID, initial_capital=10_000, folds=3)

    assert report["isMetric"] == "sharpeRatio"
    assert report["window"] == "rolling"
    assert len(report["folds"]) == 3
    for fold in report["folds"]:
        assert set(fold) == {"foldIndex", "isRange", "oosRange", "params", "is", "oos"}
        assert fold["params"] in _GRID
    assert 0.0 <= report["oosConsistency"] <= 1.0


def test_run_walk_forward_empty_param_grid_raises():
    bars = _bars()
    strategy = _trend_follow_strategy()
    with pytest.raises(ValueError):
        run_walk_forward(bars=bars, strategy=strategy, param_grid=[], initial_capital=10_000)


def test_run_walk_forward_is_idempotent():
    bars = _bars()
    strategy = _trend_follow_strategy()
    kwargs = dict(bars=bars, strategy=strategy, param_grid=_GRID, initial_capital=10_000, folds=3)
    assert run_walk_forward(**kwargs) == run_walk_forward(**kwargs)


# --- no-leakage white-box proof -----------------------------------------------------------

def test_selected_params_only_depend_on_is_bars():
    """Directly replicate the internal IS grid-search for one fold and confirm
    it matches run_walk_forward's result exactly — proving the selection never
    touched that fold's OOS bars (which _select_best_on_is is never even
    given)."""
    bars = _bars()
    strategy = _trend_follow_strategy()
    report = run_walk_forward(bars=bars, strategy=strategy, param_grid=_GRID, initial_capital=10_000, folds=3)

    fold_specs = _generate_folds(bars=bars, folds=3, window="rolling")
    for spec, fold_report in zip(fold_specs, report["folds"]):
        manual_best = _select_best_on_is(
            is_bars=spec["isBars"], strategy=strategy, param_grid=_GRID,
            initial_capital=10_000, is_metric="sharpeRatio",
        )
        assert manual_best["params"] == fold_report["params"]
        assert manual_best["metrics"] == fold_report["is"]


def test_merge_params_does_not_mutate_input():
    strategy = _trend_follow_strategy()
    original = deepcopy(strategy)
    _merge_params(strategy, {"emaFast": 999})
    assert strategy == original
