"""Validation suite: outer-loop experiments over the existing backtest engines.

Never touches ``engine/`` internals — every function here re-runs
``spot_mvp.backtest.analysis.simulate_strategy`` with varied inputs and
aggregates the results.
"""

from __future__ import annotations

from .montecarlo import run_monte_carlo
from .overfitting import run_overfitting_analysis
from .runner import run_validation
from .sensitivity import run_param_sensitivity
from .stress import run_cost_sensitivity
from .walkforward import run_walk_forward

__all__ = [
    "run_cost_sensitivity",
    "run_monte_carlo",
    "run_overfitting_analysis",
    "run_param_sensitivity",
    "run_validation",
    "run_walk_forward",
]
