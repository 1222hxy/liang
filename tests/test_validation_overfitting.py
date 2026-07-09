"""Tests for overfitting quantification (validation suite phase E, §3.5).

Covers the private statistical building blocks (norm cdf/ppf inverse, moment
skew/kurtosis), the public PSR/DSR/PBO/minTRL functions, a white-box hand-computed
PBO case, the two §7-mandated control experiments (no-edge vs. real-edge synthetic
return matrices), and the end-to-end `run_overfitting_analysis` orchestration.
"""

from __future__ import annotations

import random
from copy import deepcopy

import pytest

from spot_mvp.backtest.analysis import STRATEGY_PRESETS, build_mock_price_bars
from spot_mvp.backtest.validation.overfitting import (
    _norm_cdf,
    _norm_ppf,
    _periodic_sharpe,
    _skew_kurtosis,
    deflated_sharpe_ratio,
    expected_max_sharpe,
    min_track_record_length,
    probabilistic_sharpe_ratio,
    run_overfitting_analysis,
    run_pbo_cscv,
)


def _trend_follow_strategy() -> dict:
    preset = next(p for p in STRATEGY_PRESETS if p["id"] == "trend-follow")
    return deepcopy(preset)


def _bars():
    return build_mock_price_bars(symbol="BTCUSDT", interval="1h", start_date="2026-06-01", end_date="2026-06-30")


# --- _norm_cdf / _norm_ppf -------------------------------------------------------------

def test_norm_ppf_matches_known_quantiles():
    assert _norm_ppf(0.5) == pytest.approx(0.0, abs=1e-6)
    assert _norm_ppf(0.95) == pytest.approx(1.6448536269514722, abs=1e-4)
    assert _norm_ppf(0.975) == pytest.approx(1.959963984540054, abs=1e-4)


def test_norm_cdf_norm_ppf_are_inverses():
    for p in (0.05, 0.1, 0.3, 0.5, 0.7, 0.9, 0.95):
        x = _norm_ppf(p)
        assert _norm_cdf(x) == pytest.approx(p, abs=1e-4)


# --- _skew_kurtosis ---------------------------------------------------------------------

def test_skew_kurtosis_symmetric_distribution_has_zero_skew():
    skew, kurtosis = _skew_kurtosis([-2.0, -1.0, 0.0, 1.0, 2.0])
    assert skew == pytest.approx(0.0, abs=1e-9)
    assert kurtosis == pytest.approx(1.7, abs=1e-9)


def test_skew_kurtosis_hand_computed_skewed_sample():
    # returns = [1,1,1,1,5]; mean=1.8, std=1.6 -> skew=1.5, kurtosis=3.25 (hand-derived)
    skew, kurtosis = _skew_kurtosis([1.0, 1.0, 1.0, 1.0, 5.0])
    assert skew == pytest.approx(1.5, abs=1e-9)
    assert kurtosis == pytest.approx(3.25, abs=1e-9)


def test_skew_kurtosis_degenerates_when_std_is_zero():
    assert _skew_kurtosis([3.0, 3.0, 3.0, 3.0]) == (0.0, 3.0)


# --- probabilistic_sharpe_ratio ----------------------------------------------------------

def test_psr_is_half_when_observed_equals_benchmark():
    returns = [0.01, -0.02, 0.03, 0.015, -0.005, 0.02, -0.01]
    sr_hat = _periodic_sharpe(returns)
    assert probabilistic_sharpe_ratio(returns, benchmark_sr=sr_hat) == pytest.approx(0.5, abs=1e-9)


def test_psr_decreases_as_benchmark_increases():
    returns = [0.01, -0.02, 0.03, 0.015, -0.005, 0.02, -0.01, 0.012, -0.003]
    low = probabilistic_sharpe_ratio(returns, benchmark_sr=-0.1)
    mid = probabilistic_sharpe_ratio(returns, benchmark_sr=0.0)
    high = probabilistic_sharpe_ratio(returns, benchmark_sr=0.1)
    assert low > mid > high


# --- expected_max_sharpe ------------------------------------------------------------------

def test_expected_max_sharpe_single_trial_returns_itself():
    assert expected_max_sharpe([0.7]) == 0.7
    assert expected_max_sharpe([]) == 0.0


def test_expected_max_sharpe_zero_variance_returns_zero():
    assert expected_max_sharpe([0.5, 0.5, 0.5]) == 0.0


# --- run_pbo_cscv --------------------------------------------------------------------------

def test_run_pbo_cscv_rejects_odd_blocks():
    with pytest.raises(ValueError):
        run_pbo_cscv(per_trial_returns=[[0.1] * 6, [0.2] * 6], blocks=3)


def test_run_pbo_cscv_rejects_too_few_observations_per_block():
    with pytest.raises(ValueError):
        run_pbo_cscv(per_trial_returns=[[0.1, 0.2], [0.3, 0.4]], blocks=2)


def test_run_pbo_cscv_rejects_empty_trials():
    with pytest.raises(ValueError):
        run_pbo_cscv(per_trial_returns=[], blocks=2)


def test_run_pbo_cscv_rejects_mismatched_lengths():
    with pytest.raises(ValueError):
        run_pbo_cscv(per_trial_returns=[[0.1, 0.2, 0.3, 0.4], [0.1, 0.2]], blocks=2)


def test_run_pbo_cscv_hand_computed_anti_correlated_case():
    # trial A and trial B swap which one "wins" between the two halves of the
    # series -- the IS winner always loses OOS, so PBO must be exactly 1.0.
    trial_a = [0.02, 0.01, -0.02, -0.01]
    trial_b = [-0.01, -0.02, 0.02, 0.01]
    result = run_pbo_cscv(per_trial_returns=[trial_a, trial_b], blocks=2)
    assert result == {"pbo": 1.0, "combinations": 2, "blocks": 2}


# --- §7 control experiments (direct statistical white-box, no engine) ----------------------

def _make_return_matrix(seed: int, n: int = 8, t: int = 500, edge: bool = False) -> list[list[float]]:
    rng = random.Random(seed)
    matrix: list[list[float]] = []
    for i in range(n):
        if edge and i == n - 1:
            series = [rng.gauss(0.002, 0.01) for _ in range(t)]
        else:
            series = [rng.gauss(0.0, 0.01) for _ in range(t)]
        matrix.append(series)
    return matrix


def _best_trial_dsr(matrix: list[list[float]]) -> float:
    sharpes = [_periodic_sharpe(r) for r in matrix]
    selected = max(range(len(matrix)), key=lambda i: sharpes[i])
    return deflated_sharpe_ratio(returns=matrix[selected], n_trials=len(matrix), sharpe_values_across_trials=sharpes)


def test_control_no_edge_strategy_is_flagged_untrustworthy():
    matrix = _make_return_matrix(seed=7, edge=False)
    dsr = _best_trial_dsr(matrix)
    pbo = run_pbo_cscv(per_trial_returns=matrix, blocks=8)["pbo"]
    # a no-edge best-of-N trial's DSR (a PSR probability) is calibrated to sit
    # near 0.5, not literally 0 -- SR0* is exactly the expected noise-only max.
    assert dsr < 0.75
    assert pbo > 0.4


def test_control_real_edge_strategy_is_flagged_trustworthy():
    matrix = _make_return_matrix(seed=7, edge=True)
    dsr = _best_trial_dsr(matrix)
    pbo = run_pbo_cscv(per_trial_returns=matrix, blocks=8)["pbo"]
    assert dsr > 0.85
    assert pbo < 0.3


def test_control_edge_beats_no_edge_on_both_metrics():
    no_edge = _make_return_matrix(seed=7, edge=False)
    edge = _make_return_matrix(seed=7, edge=True)
    assert _best_trial_dsr(edge) > _best_trial_dsr(no_edge)
    assert run_pbo_cscv(per_trial_returns=edge, blocks=8)["pbo"] < run_pbo_cscv(per_trial_returns=no_edge, blocks=8)["pbo"]


# --- min_track_record_length ----------------------------------------------------------------

def test_min_track_record_length_is_infinite_when_sharpe_at_or_below_benchmark():
    returns = [0.01, -0.02, 0.03, 0.015, -0.005]
    sr_hat = _periodic_sharpe(returns)
    assert min_track_record_length(returns=returns, benchmark_sr=sr_hat) == float("inf")
    assert min_track_record_length(returns=returns, benchmark_sr=sr_hat + 1.0) == float("inf")


def test_min_track_record_length_is_finite_and_positive_for_positive_edge():
    returns = [0.02, 0.018, 0.021, 0.019, 0.022, 0.017, 0.023, 0.02, 0.021, 0.019]
    result = min_track_record_length(returns=returns, benchmark_sr=0.0)
    assert result > 0
    assert result != float("inf")


# --- run_overfitting_analysis end-to-end -----------------------------------------------------

def test_run_overfitting_analysis_end_to_end_structure():
    bars = _bars()
    strategy = _trend_follow_strategy()
    param_grid = [{"emaFast": f, "emaSlow": s} for f in (8, 12, 20) for s in (21, 26)]
    report = run_overfitting_analysis(bars=bars, strategy=strategy, param_grid=param_grid, initial_capital=10_000)

    assert report["trials"] == len(param_grid)
    assert report["selectedParams"] in param_grid
    assert 0.0 <= report["deflatedSharpe"] <= 1.0
    assert 0.0 <= report["pbo"] <= 1.0
    assert report["minTRL"] > 0


def test_run_overfitting_analysis_is_idempotent():
    bars = _bars()
    strategy = _trend_follow_strategy()
    param_grid = [{"emaFast": 8, "emaSlow": 21}, {"emaFast": 12, "emaSlow": 26}]
    kwargs = dict(bars=bars, strategy=strategy, param_grid=param_grid, initial_capital=10_000)
    assert run_overfitting_analysis(**kwargs) == run_overfitting_analysis(**kwargs)


def test_run_overfitting_analysis_rejects_empty_param_grid():
    bars = _bars()
    strategy = _trend_follow_strategy()
    with pytest.raises(ValueError):
        run_overfitting_analysis(bars=bars, strategy=strategy, param_grid=[], initial_capital=10_000)
