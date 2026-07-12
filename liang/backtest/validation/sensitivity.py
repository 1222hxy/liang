"""Parameter sensitivity heatmap — validation suite phase D (design doc §3.2).

Sweeps 1-2 strategy parameters over a grid and scores each combination on
held-out (OOS) bars only — sensitivity must be measured on data the
parameter choice never touched, otherwise the heatmap just shows overfitting
itself (§3.2's explicit constraint). Reuses phase C's ``_generate_folds`` for
the IS/OOS split, but skips the IS grid search entirely: every grid cell is
scored directly on the OOS slice of each fold, then averaged across folds.

Also computes ``plateauScore``: a robust strategy's OOS metric is roughly
flat across its parameter neighborhood (a wide plateau); an overfit strategy
has an isolated spike. plateauScore is ``1 / (1 + meanAdjacentGradient)`` —
close to 1 for flat grids, shrinking as neighboring cells diverge more
sharply. The engine (``run_backtest`` / ``run_futures_backtest``) is never
touched.
"""

from __future__ import annotations

from itertools import product
from typing import Any

from .data import BarsInput
from .walkforward import _generate_folds, _merge_params

DEFAULT_METRIC = "sharpeRatio"


def run_param_sensitivity(
    *,
    bars: BarsInput,
    strategy: dict[str, Any],
    axes: dict[str, list[Any]],
    initial_capital: float,
    folds: int = 3,
    window: str = "rolling",
    embargo_bars: int = 0,
    purge_bars: int = 0,
    metric: str = DEFAULT_METRIC,
) -> dict[str, Any]:
    """Grid-sweep 1-2 parameters, scoring each combo's mean OOS ``metric``
    across ``folds`` walk-forward folds. Returns::

        {"axes": ["emaFast", "emaSlow"], "metric": "sharpeRatio", "shape": [3, 3],
         "grid": [{"params": {...}, "coords": [0, 0], "value": 0.42}, ...],
         "plateauScore": 0.71}
    """
    if not (1 <= len(axes) <= 2):
        raise ValueError("axes must have 1 or 2 parameters")
    for name, values in axes.items():
        if not values:
            raise ValueError(f"axis {name!r} has no candidate values")

    from ..analysis import simulate_strategy  # local import: avoids a cycle with analysis.py

    fold_specs = _generate_folds(
        bars=bars, folds=folds, window=window, embargo_bars=embargo_bars, purge_bars=purge_bars
    )

    axis_names = list(axes.keys())
    axis_values = [axes[name] for name in axis_names]
    shape = [len(values) for values in axis_values]

    grid: list[dict[str, Any]] = []
    values_by_coords: dict[tuple[int, ...], float] = {}
    for coords in product(*(range(n) for n in shape)):
        params = {name: axis_values[i][coords[i]] for i, name in enumerate(axis_names)}
        candidate_strategy = _merge_params(strategy, params)

        fold_scores: list[float] = []
        for spec in fold_specs:
            result = simulate_strategy(
                bars=spec["oosBars"], strategy=candidate_strategy, initial_capital=initial_capital
            )
            fold_scores.append((result.get("metrics") or {}).get(metric, 0.0))
        value = sum(fold_scores) / len(fold_scores) if fold_scores else 0.0

        values_by_coords[coords] = value
        grid.append({"params": params, "coords": list(coords), "value": value})

    plateau_score = _plateau_score(values_by_coords, shape)

    return {
        "axes": axis_names,
        "metric": metric,
        "shape": shape,
        "grid": grid,
        "plateauScore": plateau_score,
    }


def _plateau_score(values_by_coords: dict[tuple[int, ...], float], shape: list[int]) -> float:
    """1 / (1 + mean adjacent-cell |gradient|). 1.0 for a perfectly flat grid
    (or a grid with no neighbors at all); shrinks as neighboring cells
    diverge more sharply."""
    gradients: list[float] = []
    for coords, value in values_by_coords.items():
        for axis in range(len(shape)):
            if coords[axis] + 1 >= shape[axis]:
                continue
            neighbor = coords[:axis] + (coords[axis] + 1,) + coords[axis + 1 :]
            gradients.append(abs(value - values_by_coords[neighbor]))

    if not gradients:
        return 1.0
    mean_gradient = sum(gradients) / len(gradients)
    return 1.0 / (1.0 + mean_gradient)
