"""Tests for the Monte Carlo robustness sweep (validation suite phase B, §3.4).

Verifies the design doc's acceptance criteria: distribution p05/p50/p95
matches a manual/brute-force calculation, and identical seeds reproduce
identical output. Also covers the block-bootstrap's autocorrelation-preserving
property and OHLC-ordering invariant, since those aren't exercised elsewhere.
"""

from __future__ import annotations

import random
from copy import deepcopy

import pytest

from liang.backtest.analysis import STRATEGY_PRESETS, build_mock_price_bars
from liang.backtest.engine.metrics import max_drawdown
from liang.backtest.validation.montecarlo import (
    _aligned_bar_returns,
    _bar_returns,
    _bars_from_aligned_bootstrap,
    _bars_from_bootstrapped_returns,
    _block_bootstrap_returns,
    _histogram,
    _percentiles,
    run_monte_carlo,
    run_trade_order_shuffle,
    run_trade_resample,
)


def _trend_follow_strategy() -> dict:
    preset = next(p for p in STRATEGY_PRESETS if p["id"] == "trend-follow")
    return deepcopy(preset)


def _bars():
    return build_mock_price_bars(
        symbol="BTCUSDT", interval="1h", start_date="2026-06-01", end_date="2026-06-10",
    )


# --- percentile / histogram tools -------------------------------------------------

def test_percentiles_known_values():
    result = _percentiles([1.0, 2.0, 3.0, 4.0, 5.0])
    assert result["p50"] == 3.0
    assert result["p05"] == pytest.approx(1.2)
    assert result["p95"] == pytest.approx(4.8)


def test_histogram_basic():
    values = [float(i) for i in range(10)]
    hist = _histogram(values, bins=5)
    assert len(hist["bins"]) == 6
    assert sum(hist["counts"]) == len(values)
    assert hist["counts"] == [2, 2, 2, 2, 2]


def test_histogram_empty():
    assert _histogram([]) == {"bins": [], "counts": []}


# --- trade order shuffle -----------------------------------------------------------

def test_trade_order_shuffle_matches_manual_calculation():
    pnls = [100.0, -50.0, 30.0, -80.0]
    trades = [{"pnl": p} for p in pnls]
    initial_capital = 1000.0
    seed = 7
    iterations = 50

    result = run_trade_order_shuffle(
        trades=trades, initial_capital=initial_capital,
        rng=random.Random(seed), iterations=iterations,
    )

    manual_rng = random.Random(seed)
    manual_drawdowns = []
    for _ in range(iterations):
        shuffled = pnls[:]
        manual_rng.shuffle(shuffled)
        equity = [{"time": 0, "value": initial_capital}]
        running = initial_capital
        for i, pnl in enumerate(shuffled, start=1):
            running += pnl
            equity.append({"time": i, "value": running})
        dd, _amount, _duration = max_drawdown(equity)
        manual_drawdowns.append(dd)

    assert result["maxDrawdown"] == _percentiles(manual_drawdowns)


def test_trade_order_shuffle_requires_trades():
    with pytest.raises(ValueError):
        run_trade_order_shuffle(trades=[], initial_capital=1000.0, rng=random.Random(0))


def test_trade_resample_requires_trades():
    with pytest.raises(ValueError):
        run_trade_resample(trades=[], initial_capital=1000.0, rng=random.Random(0))


# --- block bootstrap -----------------------------------------------------------

def test_bar_returns_requires_at_least_two_bars():
    with pytest.raises(ValueError):
        _bar_returns([{"close": 100.0}])


def test_block_bootstrap_returns_preserves_contiguous_blocks():
    returns = [0.01, 0.02, 0.03, 0.04, 0.05]
    n = len(returns)
    block_size = 3
    result = _block_bootstrap_returns(returns, block_size=block_size, target_length=9, rng=random.Random(3))

    assert len(result) == 9
    for offset in range(0, len(result), block_size):
        chunk = result[offset:offset + block_size]
        matched = any(
            chunk == [returns[(start + k) % n] for k in range(len(chunk))]
            for start in range(n)
        )
        assert matched, f"chunk {chunk} at offset {offset} is not a contiguous (wrap-around) slice"


def test_bars_from_bootstrapped_returns_preserves_ohlc_ordering():
    bars = _bars()
    returns = _bar_returns(bars)
    bootstrapped = _block_bootstrap_returns(returns, block_size=4, target_length=len(returns), rng=random.Random(5))
    synthetic = _bars_from_bootstrapped_returns(bars, bootstrapped)

    assert len(synthetic) == len(bars)
    for bar in synthetic:
        assert bar["low"] <= min(bar["open"], bar["close"]) + 1e-6
        assert bar["high"] >= max(bar["open"], bar["close"]) - 1e-6
        # time/volume/interval must be untouched by the price-path rebuild
    for original, rebuilt in zip(bars, synthetic):
        assert rebuilt["time"] == original["time"]
        assert rebuilt["volume"] == original["volume"]


def test_multi_symbol_bootstrap_applies_one_index_sequence_to_every_symbol():
    def rows(symbol: str, closes: list[float]) -> list[dict]:
        return [
            {
                "symbol": symbol,
                "interval": "1h",
                "time": index * 3600,
                "open": close,
                "high": close,
                "low": close,
                "close": close,
                "volume": 1_000.0,
            }
            for index, close in enumerate(closes)
        ]

    bars = {
        "BTCUSDT": rows("BTCUSDT", [100.0, 110.0, 99.0, 118.8, 112.86]),
        "ETHUSDT": rows("ETHUSDT", [50.0, 45.0, 54.0, 56.7, 51.03]),
    }
    timeline, returns_by_symbol = _aligned_bar_returns(bars)
    shared_indices = [2, 0, 3, 1]

    synthetic = _bars_from_aligned_bootstrap(
        bars,
        timeline=timeline,
        returns_by_symbol=returns_by_symbol,
        indices=shared_indices,
    )

    for symbol in bars:
        expected = [returns_by_symbol[symbol][index] for index in shared_indices]
        assert _bar_returns(synthetic[symbol]) == pytest.approx(expected)


# --- run_monte_carlo orchestrator -----------------------------------------------------------

def test_run_monte_carlo_reproducible_with_same_seed():
    bars = _bars()
    strategy = _trend_follow_strategy()
    kwargs = dict(bars=bars, strategy=strategy, initial_capital=10_000, seed=99, iterations=15, block_size=4)

    result1 = run_monte_carlo(**kwargs)
    result2 = run_monte_carlo(**kwargs)
    assert result1 == result2

    result3 = run_monte_carlo(**{**kwargs, "seed": 100})
    assert result3 != result1


def test_run_monte_carlo_end_to_end_percentile_monotonicity():
    bars = _bars()
    strategy = _trend_follow_strategy()
    report = run_monte_carlo(
        bars=bars, strategy=strategy, initial_capital=10_000,
        seed=42, iterations=15, block_size=4,
    )

    assert report["seed"] == 42
    assert set(report["methods"]) == {"tradeOrderShuffle", "blockBootstrap", "tradeResample"}
    for method_result in report["methods"].values():
        for key, stats in method_result.items():
            if key == "histograms":
                continue
            assert stats["p05"] <= stats["p50"] <= stats["p95"]


def test_run_monte_carlo_only_runs_requested_methods():
    bars = _bars()
    strategy = _trend_follow_strategy()
    report = run_monte_carlo(
        bars=bars, strategy=strategy, initial_capital=10_000,
        seed=1, iterations=10, methods=("tradeOrderShuffle",),
    )
    assert set(report["methods"]) == {"tradeOrderShuffle"}


def test_run_monte_carlo_reports_monotonic_iteration_progress():
    progress = []
    run_monte_carlo(
        bars=_bars(), strategy=_trend_follow_strategy(), initial_capital=10_000,
        seed=1, iterations=5, methods=("tradeOrderShuffle", "blockBootstrap"),
        on_progress=lambda done, total: progress.append((done, total)),
    )

    assert progress[0] == (1, 10)
    assert progress[-1] == (10, 10)
    assert progress == sorted(set(progress))


def test_run_monte_carlo_rejects_unknown_method():
    bars = _bars()
    strategy = _trend_follow_strategy()
    with pytest.raises(ValueError):
        run_monte_carlo(
            bars=bars, strategy=strategy, initial_capital=10_000,
            methods=("not-a-real-method",),
        )
