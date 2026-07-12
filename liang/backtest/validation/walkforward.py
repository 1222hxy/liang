"""Walk-forward / out-of-sample validation — validation suite phase C (design doc §3.1).

Splits a bar series into rolling or anchored (IS, OOS) fold pairs, picks the
best strategy parameters on each fold's IS slice by grid search, then scores
those parameters on the fold's untouched OOS slice. The engine
(``run_backtest`` / ``run_futures_backtest``) is never touched — every fold is
just another ``simulate_strategy`` call over a plain bar-list slice.

No CPCV here (see design doc §3.1) — only single-boundary rolling/anchored
folds with an explicit purge (trims the end of IS) and embargo (trims the end
of OOS) gap. Because ``simulate_strategy`` is a pure function with no
cross-call state, passing disjoint IS/OOS bar slices already makes future
leakage structurally impossible; purge/embargo exist to guarantee those
slices never touch (or even get an extra gap) at the boundary.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Literal

from .data import (
    BarsInput,
    clock_timeline,
    normalize_bars_input,
    slice_on_clock,
)

DEFAULT_FOLDS = 5
DEFAULT_IS_METRIC = "sharpeRatio"


def _generate_folds(
    *,
    bars: BarsInput,
    folds: int,
    window: Literal["rolling", "anchored"] = "rolling",
    embargo_bars: int = 0,
    purge_bars: int = 0,
) -> list[dict[str, Any]]:
    """Split ``bars`` into ``folds`` (IS, OOS) slice pairs.

    Fold i's OOS block is ``bars[block*(i+1):block*(i+2)]`` (the last fold
    absorbs the remainder); IS is either everything before that (anchored) or
    the one preceding block (rolling). ``purge_bars`` trims IS's tail and
    ``embargo_bars`` trims OOS's tail, so the two slices never overlap.
    """
    if window not in ("rolling", "anchored"):
        raise ValueError(f"Unknown window mode: {window}")
    if folds < 1:
        raise ValueError("folds must be >= 1")

    bars = normalize_bars_input(bars)
    timeline = clock_timeline(bars)
    n = len(timeline)
    block = n // (folds + 1)
    if block < 2:
        raise ValueError("not enough bars to form the requested number of folds")

    result: list[dict[str, Any]] = []
    for i in range(folds):
        oos_start = block * (i + 1)
        oos_end = n if i == folds - 1 else block * (i + 2)

        is_start = 0 if window == "anchored" else max(0, oos_start - block)
        is_end = oos_start - purge_bars
        if is_end <= is_start:
            raise ValueError("purge_bars leaves an empty (or inverted) IS window")

        oos_end_used = max(oos_start, oos_end - embargo_bars)
        if oos_end_used <= oos_start:
            raise ValueError("embargo_bars leaves an empty OOS window")

        is_bars = slice_on_clock(
            bars, is_start, is_end, timeline=timeline
        )
        oos_bars = slice_on_clock(
            bars, oos_start, oos_end_used, timeline=timeline
        )
        result.append(
            {
                "foldIndex": i,
                "isBars": is_bars,
                "oosBars": oos_bars,
                "isRange": (timeline[is_start], timeline[is_end - 1]),
                "oosRange": (timeline[oos_start], timeline[oos_end_used - 1]),
            }
        )

    return result


def _merge_params(strategy: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    merged = deepcopy(strategy)
    merged["parameters"] = {**merged["parameters"], **overrides}
    return merged


def _select_best_on_is(
    *,
    is_bars: BarsInput,
    strategy: dict[str, Any],
    param_grid: list[dict[str, Any]],
    initial_capital: float,
    is_metric: str,
) -> dict[str, Any]:
    """Grid search over ``param_grid`` on ``is_bars`` only; returns the argmax."""
    from ..analysis import simulate_strategy  # local import: avoids a cycle with analysis.py

    best: dict[str, Any] | None = None
    for params in param_grid:
        candidate_strategy = _merge_params(strategy, params)
        is_result = simulate_strategy(bars=is_bars, strategy=candidate_strategy, initial_capital=initial_capital)
        score = (is_result.get("metrics") or {}).get(is_metric, 0.0)
        if best is None or score > best["score"]:
            best = {"params": params, "score": score, "metrics": is_result.get("metrics") or {}}

    assert best is not None  # param_grid emptiness is validated by the caller
    return best


def run_walk_forward(
    *,
    bars: BarsInput,
    strategy: dict[str, Any],
    param_grid: list[dict[str, Any]],
    initial_capital: float,
    folds: int = DEFAULT_FOLDS,
    window: Literal["rolling", "anchored"] = "rolling",
    embargo_bars: int = 0,
    purge_bars: int = 0,
    is_metric: str = DEFAULT_IS_METRIC,
) -> dict[str, Any]:
    """Rolling/anchored walk-forward: pick best params on each fold's IS slice
    (grid search), score them on that fold's untouched OOS slice.

    Returns::

        {"isMetric": "sharpeRatio", "window": "rolling",
         "folds": [{"foldIndex", "isRange", "oosRange", "params", "is", "oos"}, ...],
         "oosConsistency": 0.6, "oosDecay": 0.35}
    """
    if not param_grid:
        raise ValueError("param_grid must not be empty")

    from ..analysis import simulate_strategy  # local import: avoids a cycle with analysis.py

    fold_specs = _generate_folds(
        bars=bars, folds=folds, window=window, embargo_bars=embargo_bars, purge_bars=purge_bars
    )

    fold_reports: list[dict[str, Any]] = []
    for spec in fold_specs:
        best = _select_best_on_is(
            is_bars=spec["isBars"],
            strategy=strategy,
            param_grid=param_grid,
            initial_capital=initial_capital,
            is_metric=is_metric,
        )
        oos_strategy = _merge_params(strategy, best["params"])
        oos_result = simulate_strategy(bars=spec["oosBars"], strategy=oos_strategy, initial_capital=initial_capital)
        fold_reports.append(
            {
                "foldIndex": spec["foldIndex"],
                "isRange": spec["isRange"],
                "oosRange": spec["oosRange"],
                "params": best["params"],
                "is": best["metrics"],
                "oos": oos_result.get("metrics") or {},
            }
        )

    consistent = 0
    decay_terms: list[float] = []
    for fold in fold_reports:
        is_value = fold["is"].get(is_metric, 0.0)
        oos_value = fold["oos"].get(is_metric, 0.0)
        if (is_value > 0) == (oos_value > 0):
            consistent += 1
        if is_value != 0:
            decay_terms.append((is_value - oos_value) / abs(is_value))

    oos_consistency = consistent / len(fold_reports) if fold_reports else 0.0
    oos_decay = sum(decay_terms) / len(decay_terms) if decay_terms else 0.0

    return {
        "isMetric": is_metric,
        "window": window,
        "folds": fold_reports,
        "oosConsistency": oos_consistency,
        "oosDecay": oos_decay,
    }
