"""Cost / assumption sensitivity sweeps — validation suite phase A (design doc §3.3).

Runs the same strategy through ``analysis.simulate_strategy`` multiple times,
scaling one assumption per run (fee, slippage, start-date window, slippage
model) and collecting the resulting metrics into curves. The engine
(``run_backtest`` / ``run_futures_backtest``) is never touched — only the
``strategy["parameters"]`` dict fed into it changes between runs.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Sequence

from .data import (
    BarsInput,
    clock_length,
    normalize_bars_input,
    slice_on_clock,
)

DEFAULT_FEE_MULTIPLIERS: tuple[float, ...] = (1.0, 1.5, 2.0)
DEFAULT_SLIPPAGE_MULTIPLIERS: tuple[float, ...] = (1.0, 2.0)

_FEE_PARAM_KEYS = ("makerFee", "takerFee", "feeRate")
_CURVE_METRIC_KEYS = ("sharpeRatio", "totalReturn", "maxDrawdown")


def _scaled_strategy(
    strategy: dict[str, Any],
    *,
    fee_multiplier: float = 1.0,
    slippage_multiplier: float = 1.0,
    slippage_model: str | None = None,
) -> dict[str, Any]:
    """Deepcopy ``strategy`` and scale its fee/slippage parameters.

    Pure — never mutates the input, never calls the engine.
    """
    scaled = deepcopy(strategy)
    params = scaled.get("parameters")
    if params is None:
        raise ValueError("strategy must have a 'parameters' dict")
    for key in _FEE_PARAM_KEYS:
        if key in params:
            params[key] = params[key] * fee_multiplier
    if "slippageRate" in params:
        params["slippageRate"] = params["slippageRate"] * slippage_multiplier
    if slippage_model is not None:
        params["slippageModel"] = slippage_model
    return scaled


def _shift_bars(bars: BarsInput, shift: int) -> BarsInput:
    """Drop ``shift`` bars from the front (positive) or back (negative)."""
    bars = normalize_bars_input(bars)
    if shift == 0:
        return bars
    length = clock_length(bars)
    start = shift if shift > 0 else 0
    end = length if shift > 0 else length + shift
    remaining = max(0, end - start)
    if remaining < 2:
        raise ValueError(
            f"start_shift_bars={shift} leaves too few bars ({remaining})"
        )
    return slice_on_clock(bars, start, end)


def _run_cell(*, bars: BarsInput, strategy: dict[str, Any],
              initial_capital: float) -> dict[str, Any]:
    from ..analysis import simulate_strategy  # local import: avoids a cycle with analysis.py

    simulation = simulate_strategy(bars=bars, strategy=strategy, initial_capital=initial_capital)
    metrics = simulation.get("metrics") or {}
    return {
        "finalCapital": simulation["finalCapital"],
        "totalFees": simulation["totalFees"],
        "totalSlippage": simulation["totalSlippage"],
        **{key: metrics.get(key) for key in _CURVE_METRIC_KEYS},
    }


def _to_curve(axis: str, x_values: Sequence[Any], cells: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "axis": axis,
        "x": list(x_values),
        "sharpe": [cell["sharpeRatio"] for cell in cells],
        "totalReturn": [cell["totalReturn"] for cell in cells],
        "maxDrawdown": [cell["maxDrawdown"] for cell in cells],
        "cells": cells,
    }


def _fee_curve(bars, strategy, initial_capital, multipliers: Sequence[float]) -> dict[str, Any]:
    cells = [
        _run_cell(bars=bars, strategy=_scaled_strategy(strategy, fee_multiplier=m),
                  initial_capital=initial_capital)
        for m in multipliers
    ]
    return _to_curve("fee", multipliers, cells)


def _slippage_curve(bars, strategy, initial_capital, multipliers: Sequence[float]) -> dict[str, Any]:
    cells = [
        _run_cell(bars=bars, strategy=_scaled_strategy(strategy, slippage_multiplier=m),
                  initial_capital=initial_capital)
        for m in multipliers
    ]
    return _to_curve("slippage", multipliers, cells)


def _start_shift_curve(bars, strategy, initial_capital, shifts: Sequence[int]) -> dict[str, Any]:
    cells = [
        _run_cell(bars=_shift_bars(bars, shift), strategy=strategy, initial_capital=initial_capital)
        for shift in shifts
    ]
    return _to_curve("startShift", shifts, cells)


def _slippage_model_curve(bars, strategy, initial_capital, models: Sequence[str]) -> dict[str, Any]:
    cells = [
        _run_cell(bars=bars, strategy=_scaled_strategy(strategy, slippage_model=model),
                  initial_capital=initial_capital)
        for model in models
    ]
    return _to_curve("slippageModel", models, cells)


def run_cost_sensitivity(
    *,
    bars: BarsInput,
    strategy: dict[str, Any],
    initial_capital: float,
    fee_multipliers: Sequence[float] = DEFAULT_FEE_MULTIPLIERS,
    slippage_multipliers: Sequence[float] = DEFAULT_SLIPPAGE_MULTIPLIERS,
    start_shift_bars: Sequence[int] = (),
    slippage_models: Sequence[str] = (),
) -> dict[str, Any]:
    """Sweep fee/slippage multipliers (and optionally start-date shift /
    slippage model) for one strategy, holding all other axes at baseline.

    Returns the ``costSensitivity`` block shape from design doc §4::

        {"curves": [{"axis": "fee", "x": [1, 1.5, 2],
                      "sharpe": [...], "totalReturn": [...], "maxDrawdown": [...]},
                     {"axis": "slippage", ...}]}

    ``fee`` and ``slippage`` curves are always produced; ``startShift`` /
    ``slippageModel`` curves are only added when the caller passes a
    non-empty sequence for the corresponding axis.
    """
    bars = normalize_bars_input(bars)
    if clock_length(bars) == 0:
        raise ValueError("bars must not be empty")

    curves = [
        _fee_curve(bars, strategy, initial_capital, fee_multipliers),
        _slippage_curve(bars, strategy, initial_capital, slippage_multipliers),
    ]
    if start_shift_bars:
        curves.append(_start_shift_curve(bars, strategy, initial_capital, start_shift_bars))
    if slippage_models:
        curves.append(_slippage_model_curve(bars, strategy, initial_capital, slippage_models))

    return {"curves": curves}
