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
from typing import Any, Callable, Sequence

from ..engine.metrics import max_drawdown
from ..engine.runtime.alignment import align_bars
from .data import BarsBySymbol, BarsInput, normalize_bars_input

DEFAULT_ITERATIONS = 200
DEFAULT_BLOCK_SIZE = 5
DEFAULT_METHODS: tuple[str, ...] = ("tradeOrderShuffle", "blockBootstrap", "tradeResample")
ProgressCallback = Callable[[int, int], None]


def _emit_iteration_progress(
    callback: ProgressCallback | None,
    completed: int,
    total: int,
) -> None:
    if callback is None:
        return
    step = max(1, total // 100)
    if completed % step == 0 or completed == total:
        callback(completed, total)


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
    on_progress: ProgressCallback | None = None,
) -> dict[str, Any]:
    """Keep each trade's realized pnl, shuffle the order, recompute maxDrawdown.

    Drawdown is highly order-dependent even when the total pnl is fixed — this
    exposes how much of "the curve looked smooth" was luck of sequencing.
    """
    if not trades:
        raise ValueError("trades must not be empty")

    pnls = [trade["pnl"] for trade in trades]
    drawdowns: list[float] = []
    for iteration in range(1, iterations + 1):
        shuffled = pnls[:]
        rng.shuffle(shuffled)
        equity = [{"time": 0, "value": initial_capital}]
        running = initial_capital
        for i, pnl in enumerate(shuffled, start=1):
            running += pnl
            equity.append({"time": i, "value": running})
        max_dd, _amount, _duration = max_drawdown(equity)
        drawdowns.append(max_dd)
        _emit_iteration_progress(on_progress, iteration, iterations)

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
    indices = _block_bootstrap_indices(
        len(returns),
        block_size=block_size,
        target_length=target_length,
        rng=rng,
    )
    return [returns[index] for index in indices]


def _block_bootstrap_indices(
    source_length: int,
    *,
    block_size: int,
    target_length: int,
    rng: random.Random,
) -> list[int]:
    """Draw one circular block-index sequence.

    Multi-symbol bootstrap calls this exactly once per iteration and applies
    the returned indices to every symbol's aligned return vector.  This is the
    load-bearing guarantee that cross-symbol dependence is not destroyed by
    independently resampling each market.
    """
    if source_length < 0 or target_length < 0:
        raise ValueError("bootstrap lengths must be non-negative")
    if block_size < 1:
        raise ValueError("block_size must be >= 1")
    if target_length == 0:
        return []
    if source_length == 0:
        raise ValueError("cannot bootstrap a non-empty sample from no returns")

    out: list[int] = []
    while len(out) < target_length:
        start = rng.randrange(source_length)
        out.extend((start + offset) % source_length for offset in range(block_size))
    return out[:target_length]


def _aligned_bar_returns(
    bars: BarsBySymbol,
) -> tuple[tuple[int, ...], dict[str, list[float]]]:
    """Build per-symbol return vectors on the runtime's common clock.

    A fresh bar contributes its return from that symbol's previous close.  A
    stale clock point (or a symbol's first observation) contributes ``0.0``.
    The resulting vectors all have ``len(timeline) - 1`` entries and therefore
    accept one shared bootstrap-index sequence even when listings or gaps
    differ between symbols.
    """
    alignment = align_bars(bars)
    if len(alignment.timeline) < 2:
        raise ValueError("bars must have at least 2 aligned clock points")

    returns_by_symbol: dict[str, list[float]] = {}
    for symbol in sorted(bars):
        rows = bars[symbol]
        if not rows:
            raise ValueError(f"bars for {symbol} must not be empty")
        previous_close: float | None = None
        returns: list[float] = []
        for clock_index in range(len(alignment.timeline)):
            is_fresh = not alignment.stale[symbol][clock_index]
            current_close: float | None = None
            if is_fresh:
                source_index = alignment.visible_indices[symbol][clock_index]
                current_close = float(rows[source_index]["close"])
            if clock_index > 0:
                if current_close is None or previous_close is None:
                    returns.append(0.0)
                else:
                    returns.append(
                        current_close / previous_close - 1
                        if previous_close
                        else 0.0
                    )
            if current_close is not None:
                previous_close = current_close
        returns_by_symbol[symbol] = returns

    return alignment.timeline, returns_by_symbol


def _bars_from_aligned_bootstrap(
    bars: BarsBySymbol,
    *,
    timeline: tuple[int, ...],
    returns_by_symbol: dict[str, list[float]],
    indices: list[int],
) -> BarsBySymbol:
    """Rebuild every symbol using the same sampled aligned-return indices.

    Original timestamps and gaps are retained.  Prices may evolve through a
    target-side gap, but the runtime still receives a bar only at the symbol's
    original fresh clock points, so bootstrap does not fabricate liquidity or
    strategy callbacks.
    """
    if len(indices) != len(timeline) - 1:
        raise ValueError("bootstrap index count must equal timeline length - 1")
    timeline_index = {time: index for index, time in enumerate(timeline)}
    rebuilt: BarsBySymbol = {}

    for symbol in sorted(bars):
        original = bars[symbol]
        synthetic = deepcopy(original)
        sampled = [returns_by_symbol[symbol][index] for index in indices]
        first_clock = timeline_index[int(original[0]["time"])]
        running_close = float(original[0]["close"])

        by_clock = {
            timeline_index[int(row["time"])]: source_index
            for source_index, row in enumerate(original)
        }
        for clock_index in range(first_clock + 1, len(timeline)):
            running_close *= 1 + sampled[clock_index - 1]
            source_index = by_clock.get(clock_index)
            if source_index is None:
                continue
            source = original[source_index]
            target = synthetic[source_index]
            original_close = float(source["close"])
            scale = running_close / original_close if original_close else 1.0
            target["close"] = running_close
            target["open"] = float(source["open"]) * scale
            target["high"] = float(source["high"]) * scale
            target["low"] = float(source["low"]) * scale
        rebuilt[symbol] = synthetic

    return rebuilt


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
    bars: BarsInput,
    strategy: dict[str, Any],
    initial_capital: float,
    rng: random.Random,
    iterations: int = DEFAULT_ITERATIONS,
    block_size: int = DEFAULT_BLOCK_SIZE,
    on_progress: ProgressCallback | None = None,
) -> dict[str, Any]:
    """Block-bootstrap the bar return series, rerun the engine, collect the
    performance distribution. The only method that re-executes the engine."""
    from ..analysis import simulate_strategy  # local import: avoids a cycle with analysis.py

    bars = normalize_bars_input(bars)
    if isinstance(bars, dict):
        timeline, returns_by_symbol = _aligned_bar_returns(bars)
        return_count = len(timeline) - 1
    else:
        returns = _bar_returns(bars)
        return_count = len(returns)
    samples: dict[str, list[float]] = {"sharpeRatio": [], "totalReturn": [], "maxDrawdown": []}
    for iteration in range(1, iterations + 1):
        indices = _block_bootstrap_indices(
            return_count,
            block_size=block_size,
            target_length=return_count,
            rng=rng,
        )
        if isinstance(bars, dict):
            synthetic_bars: BarsInput = _bars_from_aligned_bootstrap(
                bars,
                timeline=timeline,
                returns_by_symbol=returns_by_symbol,
                indices=indices,
            )
        else:
            bootstrapped = [returns[index] for index in indices]
            synthetic_bars = _bars_from_bootstrapped_returns(bars, bootstrapped)
        result = simulate_strategy(bars=synthetic_bars, strategy=strategy, initial_capital=initial_capital)
        metrics = result.get("metrics") or {}
        samples["sharpeRatio"].append(metrics.get("sharpeRatio", 0.0))
        samples["totalReturn"].append(metrics.get("totalReturn", 0.0))
        samples["maxDrawdown"].append(metrics.get("maxDrawdown", 0.0))
        _emit_iteration_progress(on_progress, iteration, iterations)

    return _summarize(samples)


def run_trade_resample(
    *,
    trades: list[dict[str, Any]],
    initial_capital: float,
    rng: random.Random,
    iterations: int = 1000,
    on_progress: ProgressCallback | None = None,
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
    for iteration in range(1, iterations + 1):
        sample = [pnls[rng.randrange(n)] for _ in range(n)]
        expected_returns.append((sum(sample) / initial_capital) if initial_capital else 0.0)
        mean = sum(sample) / n
        variance = sum((p - mean) ** 2 for p in sample) / (n - 1) if n > 1 else 0.0
        std = math.sqrt(variance)
        sharpe_like.append((mean / std) if std > 0 else 0.0)
        _emit_iteration_progress(on_progress, iteration, iterations)

    return _summarize({"expectedReturn": expected_returns, "sharpeRatio": sharpe_like})


def run_monte_carlo(
    *,
    bars: BarsInput,
    strategy: dict[str, Any],
    initial_capital: float,
    trades: list[dict[str, Any]] | None = None,
    seed: int = 0,
    iterations: int = DEFAULT_ITERATIONS,
    block_size: int = DEFAULT_BLOCK_SIZE,
    methods: Sequence[str] = DEFAULT_METHODS,
    on_progress: ProgressCallback | None = None,
) -> dict[str, Any]:
    """Run the requested Monte Carlo methods and return the `monteCarlo`
    validation block, organized per method (see module docstring for why a
    flat metric namespace would conflate differently-computed statistics)::

        {"seed": 0, "iterations": 200,
         "methods": {"tradeOrderShuffle": {...}, "blockBootstrap": {...},
                     "tradeResample": {...}}}

    Only the methods named in ``methods`` are run and included.
    """
    bars = normalize_bars_input(bars)
    needs_trades = "tradeOrderShuffle" in methods or "tradeResample" in methods
    if needs_trades and trades is None:
        from ..analysis import simulate_strategy  # local import: avoids a cycle with analysis.py

        baseline = simulate_strategy(bars=bars, strategy=strategy, initial_capital=initial_capital)
        trades = baseline["trades"]

    rng = random.Random(seed)
    results: dict[str, Any] = {}
    total = iterations * len(methods)
    for method_index, method in enumerate(methods):
        def report_method_progress(done: int, _method_total: int, *, offset: int = method_index * iterations) -> None:
            if on_progress is not None:
                on_progress(offset + done, total)

        if method == "tradeOrderShuffle":
            results[method] = run_trade_order_shuffle(
                trades=trades, initial_capital=initial_capital, rng=rng,
                iterations=iterations, on_progress=report_method_progress,
            )
        elif method == "blockBootstrap":
            results[method] = run_block_bootstrap(
                bars=bars, strategy=strategy, initial_capital=initial_capital, rng=rng,
                iterations=iterations, block_size=block_size,
                on_progress=report_method_progress,
            )
        elif method == "tradeResample":
            results[method] = run_trade_resample(
                trades=trades, initial_capital=initial_capital, rng=rng,
                iterations=iterations, on_progress=report_method_progress,
            )
        else:
            raise ValueError(f"Unknown monte carlo method: {method}")

    return {"seed": seed, "iterations": iterations, "methods": results}
