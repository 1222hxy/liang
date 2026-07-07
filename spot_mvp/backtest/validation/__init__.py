"""Validation suite: outer-loop experiments over the existing backtest engines.

Never touches ``engine/`` internals — every function here re-runs
``spot_mvp.backtest.analysis.simulate_strategy`` with varied inputs and
aggregates the results.
"""

from __future__ import annotations

from .montecarlo import run_monte_carlo
from .stress import run_cost_sensitivity

__all__ = ["run_cost_sensitivity", "run_monte_carlo"]
