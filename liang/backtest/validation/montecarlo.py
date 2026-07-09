"""Monte Carlo robustness — validation suite phase B (design doc §3.4).

Turns a single backtest run into a distribution via three resamplings:
trade-order shuffle (maxDrawdown), bar-return block bootstrap (rerun the
engine on a resampled price path), and trade resampling with replacement
(expected return / trade-level Sharpe). The engine
(``run_backtest`` / ``run_futures_backtest``) is never touched.

Determinism: every method takes a ``random.Random`` instance explicitly —
never the global ``random`` module — so a given seed reproduces byte-identical
output. ``run_monte_carlo`` owns the single ``random.Random(seed)`` and
threads it through the requested methods in order.
"""

from __future__ import annotations

import math
import random
from copy import deepcopy
from typing import Any, Sequence

from ..engine.metrics import max_drawdown

DEFAULT_ITERATIONS = 200
DEFAULT_BLOCK_SIZE = 5
DEFAULT_METHODS: tuple[str, ...] = ("tradeOrderShuffle", "blockBootstrap", "tradeResample")


def _percentile(sorted_values: list[float], q: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    idx = q * (len(sorted_values) - 1)
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return sorted_values[int(idx)]
    frac = idx - lo
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * frac


def _percentiles(values: list[float]) -> dict[str, float]:
    ordered = sorted(values)
    return {
        "p05": round(_percentile(ordered, 0.05), 6),
        "p50": round(_percentile(ordered, 0.50), 6),
        "p95": round(_percentile(ordered, 0.95), 6),
    }


def _histogram(values: list[float], *, bins: int = 10) -> dict[str, list[float]]:
    if not values:
        return {"bins": [], "counts": []}
    lo, hi = min(values), max(values)
    if lo == hi:
        return {"bins": [lo, hi], "counts": [len(values)]}
    width = (hi - lo) / bins
    edges = [lo + i * width for i in range(bins + 1)]
    counts = [0] * bins
    for value in values:
        idx = min(int((value - lo) / width), bins - 1)
        counts[idx] += 1
    return {"bins": edges, "counts": counts}


def _summarize(samples: dict[str, list[float]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    histograms: dict[str, Any] = {}
    for key, values in samples.items():
        out[key] = _percentiles(values)
        histograms[key] = _histogram(values)
    out["histograms"] = histograms
    return out


def run_trade_order_shuffle(
    *,
    trades: list[dict[str, Any]],
    initial_capital: float,
    rng: random.Random,
    iterations: int = 1000,
) -> dict[str, Any]:
    """Keep each trade's realized pnl, shuffle the order, recompute maxDrawdown.

    Drawdown is highly order-dependent even when the total pnl is fixed — this
    exposes how much of "the curve looked smooth" was luck of sequencing.
    """
    if not trades:
        raise ValueError("trades must not be empty")

    pnls = [trade["pnl"] for trade in trades]
    drawdowns: list[float] = []
    for _ in range(iterations):
        shuffled = pnls[:]
        rng.shuffle(shuffled)
        equity = [{"time": 0, "value": initial_capital}]
        running = initial_capital
        for i, pnl in enumerate(shuffled, start=1):
            running += pnl
            equity.append({"time": i, "value": running})
        max_dd, _amount, _duration = max_drawdown(equity)
        drawdowns.append(max_dd)

    return _summarize({"maxDrawdown": drawdowns})


def _bar_returns(bars: list[dict[str, Any]]) -> list[float]:
    if len(bars) < 2:
        raise ValueError("bars must have at least 2 entries to compute returns")
    returns = []
    for i in range(1, len(bars)):
        prev = bars[i - 1]["close"]
        curr = bars[i]["close"]
        returns.append((curr / prev - 1) if prev else 0.0)
    return returns


def _block_bootstrap_returns(
    returns: list[float],
    *,
    block_size: int,
    target_length: int,
    rng: random.Random,
) -> list[float]:
    """Circular block bootstrap: sample contiguous blocks (wrapping around
    the source) to preserve local autocorrelation, then trim to length."""
    if not returns:
        return []
    n = len(returns)
    out: list[float] = []
    while len(out) < target_length:
        start = rng.randrange(n)
        out.extend(returns[(start + k) % n] for k in range(block_size))
    return out[:target_length]


def _bars_from_bootstrapped_returns(
    bars: list[dict[str, Any]], bootstrap_returns: list[float]
) -> list[dict[str, Any]]:
    """Rebuild a synthetic price path: new close via cumulative returns, then
    scale each bar's open/high/low by that bar's own new/old close ratio so
    intrabar ordering (low<=open,close<=high) is preserved exactly."""
    new_bars = deepcopy(bars)
    new_close = [bars[0]["close"]]
    for r in bootstrap_returns:
        new_close.append(new_close[-1] * (1 + r))

    for i, bar in enumerate(new_bars):
        original_close = bars[i]["close"]
        scale = (new_close[i] / original_close) if original_close else 1.0
        bar["close"] = new_close[i]
        bar["open"] = bars[i]["open"] * scale
        bar["high"] = bars[i]["high"] * scale
        bar["low"] = bars[i]["low"] * scale
    return new_bars


def run_block_bootstrap(
    *,
    bars: list[dict[str, Any]],
    strategy: dict[str, Any],
    initial_capital: float,
    rng: random.Random,
    iterations: int = DEFAULT_ITERATIONS,
    block_size: int = DEFAULT_BLOCK_SIZE,
) -> dict[str, Any]:
    """Block-bootstrap the bar return series, rerun the engine, collect the
    performance distribution. The only method that re-executes the engine."""
    from ..analysis import simulate_strategy  # local import: avoids a cycle with analysis.py

    returns = _bar_returns(bars)
    samples: dict[str, list[float]] = {"sharpeRatio": [], "totalReturn": [], "maxDrawdown": []}
    for _ in range(iterations):
        bootstrapped = _block_bootstrap_returns(
            returns, block_size=block_size, target_length=len(returns), rng=rng
        )
        synthetic_bars = _bars_from_bootstrapped_returns(bars, bootstrapped)
        result = simulate_strategy(bars=synthetic_bars, strategy=strategy, initial_capital=initial_capital)
        metrics = result.get("metrics") or {}
        samples["sharpeRatio"].append(metrics.get("sharpeRatio", 0.0))
        samples["totalReturn"].append(metrics.get("totalReturn", 0.0))
        samples["maxDrawdown"].append(metrics.get("maxDrawdown", 0.0))

    return _summarize(samples)


def run_trade_resample(
    *,
    trades: list[dict[str, Any]],
    initial_capital: float,
    rng: random.Random,
    iterations: int = 1000,
) -> dict[str, Any]:
    """Bootstrap trades with replacement -> expected-return / trade-level
    Sharpe-like statistic distribution. Not annualized: trades have no fixed
    period, unlike bar returns."""
    if not trades:
        raise ValueError("trades must not be empty")

    pnls = [trade["pnl"] for trade in trades]
    n = len(pnls)
    expected_returns: list[float] = []
    sharpe_like: list[float] = []
    for _ in range(iterations):
        sample = [pnls[rng.randrange(n)] for _ in range(n)]
        expected_returns.append((sum(sample) / initial_capital) if initial_capital else 0.0)
        mean = sum(sample) / n
        variance = sum((p - mean) ** 2 for p in sample) / (n - 1) if n > 1 else 0.0
        std = math.sqrt(variance)
        sharpe_like.append((mean / std) if std > 0 else 0.0)

    return _summarize({"expectedReturn": expected_returns, "sharpeRatio": sharpe_like})


def run_monte_carlo(
    *,
    bars: list[dict[str, Any]],
    strategy: dict[str, Any],
    initial_capital: float,
    trades: list[dict[str, Any]] | None = None,
    seed: int = 0,
    iterations: int = DEFAULT_ITERATIONS,
    block_size: int = DEFAULT_BLOCK_SIZE,
    methods: Sequence[str] = DEFAULT_METHODS,
) -> dict[str, Any]:
    """Run the requested Monte Carlo methods and return the `monteCarlo`
    validation block, organized per method (see module docstring for why a
    flat metric namespace would conflate differently-computed statistics)::

        {"seed": 0, "iterations": 200,
         "methods": {"tradeOrderShuffle": {...}, "blockBootstrap": {...},
                     "tradeResample": {...}}}

    Only the methods named in ``methods`` are run and included.
    """
    needs_trades = "tradeOrderShuffle" in methods or "tradeResample" in methods
    if needs_trades and trades is None:
        from ..analysis import simulate_strategy  # local import: avoids a cycle with analysis.py

        baseline = simulate_strategy(bars=bars, strategy=strategy, initial_capital=initial_capital)
        trades = baseline["trades"]

    rng = random.Random(seed)
    results: dict[str, Any] = {}
    for method in methods:
        if method == "tradeOrderShuffle":
            results[method] = run_trade_order_shuffle(
                trades=trades, initial_capital=initial_capital, rng=rng, iterations=iterations
            )
        elif method == "blockBootstrap":
            results[method] = run_block_bootstrap(
                bars=bars, strategy=strategy, initial_capital=initial_capital, rng=rng,
                iterations=iterations, block_size=block_size,
            )
        elif method == "tradeResample":
            results[method] = run_trade_resample(
                trades=trades, initial_capital=initial_capital, rng=rng, iterations=iterations
            )
        else:
            raise ValueError(f"Unknown monte carlo method: {method}")

    return {"seed": seed, "iterations": iterations, "methods": results}
