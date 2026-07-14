"""Validation suite orchestration.

This module is the single additive entry point for attaching a validation
block to an analysis report. It stays outside the bar engines: every section
below calls the existing validation helpers, which in turn call
``simulate_strategy`` as a pure outer-loop operation.
"""

from __future__ import annotations

from itertools import product
from typing import Any, Callable

from .data import BarsInput, clock_length, normalize_bars_input
from .montecarlo import run_monte_carlo
from .overfitting import run_overfitting_analysis
from .sensitivity import run_param_sensitivity
from .stress import run_cost_sensitivity
from .walkforward import run_walk_forward

DEFAULT_VALIDATION_CONFIG: dict[str, Any] = {
    "folds": 3,
    "window": "rolling",
    "purgeBars": 1,
    "embargoBars": 0,
    "monteCarloIterations": 40,
    "monteCarloSeed": 17,
    "monteCarloBlockSize": 5,
    "pboBlocks": 4,
}


def run_validation(
    *,
    bars: BarsInput,
    strategy: dict[str, Any],
    initial_capital: float,
    trades: list[dict[str, Any]] | None = None,
    config: dict[str, Any] | None = None,
    on_phase: Callable[[str, int], None] | None = None,
) -> dict[str, Any]:
    """Build the report.validation block described in design doc 08."""
    bars = normalize_bars_input(bars)
    if clock_length(bars) < 24:
        raise ValueError("Need at least 24 price bars to run validation.")

    cfg = {**DEFAULT_VALIDATION_CONFIG, **(config or {})}
    axes = cfg.get("paramAxes") or infer_param_axes(strategy)
    param_grid = cfg.get("paramGrid") or axes_to_param_grid(axes)
    if not param_grid:
        raise ValueError("Validation requires a non-empty param grid.")

    folds = int(cfg["folds"])
    window = str(cfg["window"])
    purge_bars = int(cfg["purgeBars"])
    embargo_bars = int(cfg["embargoBars"])

    emit = on_phase or (lambda _phase, _progress: None)

    emit("costSensitivity", 18)
    cost = run_cost_sensitivity(
        bars=bars,
        strategy=strategy,
        initial_capital=initial_capital,
        fee_multipliers=tuple(cfg.get("feeMultipliers") or (1.0, 1.5, 2.0)),
        slippage_multipliers=tuple(cfg.get("slippageMultipliers") or (1.0, 2.0)),
    )

    emit("walkForward", 34)
    walk_forward = run_walk_forward(
        bars=bars,
        strategy=strategy,
        param_grid=param_grid,
        initial_capital=initial_capital,
        folds=folds,
        window=window,
        purge_bars=purge_bars,
        embargo_bars=embargo_bars,
    )

    emit("paramSensitivity", 50)
    sensitivity = run_param_sensitivity(
        bars=bars,
        strategy=strategy,
        axes=axes,
        initial_capital=initial_capital,
        folds=folds,
        window=window,
        purge_bars=purge_bars,
        embargo_bars=embargo_bars,
    )

    emit("monteCarlo", 68)
    mc_methods = list(cfg.get("monteCarloMethods") or ("tradeOrderShuffle", "blockBootstrap", "tradeResample"))
    if trades is not None and not trades:
        mc_methods = [method for method in mc_methods if method == "blockBootstrap"]

    def emit_monte_carlo_progress(done: int, total: int) -> None:
        emit("monteCarlo", 68 + int(16 * done / max(total, 1)))

    monte_carlo = run_monte_carlo(
        bars=bars,
        strategy=strategy,
        initial_capital=initial_capital,
        trades=trades,
        seed=int(cfg["monteCarloSeed"]),
        iterations=int(cfg["monteCarloIterations"]),
        block_size=int(cfg["monteCarloBlockSize"]),
        methods=mc_methods,
        on_progress=emit_monte_carlo_progress,
    )

    emit("overfitting", 84)
    overfitting = run_overfitting_analysis(
        bars=bars,
        strategy=strategy,
        param_grid=param_grid,
        initial_capital=initial_capital,
        blocks=int(cfg["pboBlocks"]),
    )

    emit("complete", 95)
    return {
        "method": "walk-forward+oos-heatmap+cost+montecarlo+pbo-dsr",
        "trials": len(param_grid),
        "config": {
            "folds": folds,
            "window": window,
            "purgeBars": purge_bars,
            "embargoBars": embargo_bars,
            "monteCarloSeed": int(cfg["monteCarloSeed"]),
            "monteCarloIterations": int(cfg["monteCarloIterations"]),
            "pboBlocks": int(cfg["pboBlocks"]),
            "paramAxes": axes,
        },
        "walkForward": walk_forward,
        "paramSensitivity": sensitivity,
        "costSensitivity": cost,
        "monteCarlo": monte_carlo,
        "overfitting": overfitting,
    }


def axes_to_param_grid(axes: dict[str, list[Any]]) -> list[dict[str, Any]]:
    if not axes:
        return []
    names = list(axes.keys())
    return [
        {name: axes[name][coords[i]] for i, name in enumerate(names)}
        for coords in product(*(range(len(axes[name])) for name in names))
    ]


def infer_param_axes(strategy: dict[str, Any]) -> dict[str, list[Any]]:
    """Pick a small, known-safe 1-2D sweep for the built-in strategy family."""
    params = strategy.get("parameters") or {}
    strategy_id = str(strategy.get("id") or "")

    if "emaFast" in params and "emaSlow" in params:
        fast = int(params["emaFast"])
        slow = int(params["emaSlow"])
        return {
            "emaFast": sorted({max(2, fast - 4), fast, fast + 4}),
            "emaSlow": sorted({max(fast + 1, slow - 5), slow, slow + 8}),
        }
    if strategy_id == "mean-reversion" or {"rsiOversold", "rsiExit"}.issubset(params):
        oversold = float(params.get("rsiOversold", 30.0))
        exit_level = float(params.get("rsiExit", 55.0))
        return {
            "rsiOversold": [oversold - 5, oversold, oversold + 5],
            "rsiExit": [exit_level - 5, exit_level, exit_level + 5],
        }
    if "donchianLen" in params:
        length = int(params["donchianLen"])
        stop = float(params.get("atrStopMult", 2.5))
        return {
            "donchianLen": sorted({max(2, length - 6), length, length + 8}),
            "atrStopMult": [round(max(0.1, stop - 0.4), 4), stop, round(stop + 0.6, 4)],
        }
    if {"macdFast", "macdSlow"}.issubset(params):
        fast = int(params["macdFast"])
        slow = int(params["macdSlow"])
        return {
            "macdFast": sorted({max(2, fast - 4), fast, fast + 4}),
            "macdSlow": sorted({max(fast + 1, slow - 5), slow, slow + 8}),
        }

    numeric = [
        (name, value)
        for name, value in params.items()
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0
    ]
    if not numeric:
        raise ValueError("Could not infer validation parameter axes for this strategy.")
    name, value = numeric[0]
    if isinstance(value, int):
        values = sorted({max(1, value - 1), value, value + 1})
    else:
        values = [round(value * 0.8, 8), value, round(value * 1.2, 8)]
    return {name: values}
