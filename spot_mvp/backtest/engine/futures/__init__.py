"""Bar-level futures backtest engine (signed positions, leverage, isolated margin).

Parallel to the spot ``engine`` package: reuses ``broker``/``metrics``/
``indicators`` and the same causal next-open-fill loop, but models a single
**signed** position with leverage and mark-price valuation. Funding and
liquidation are reserved for later increments (see design doc §3, §7).
"""

from __future__ import annotations

from .runner import FuturesEngineConfig, FuturesEngineResult, run_futures_backtest
from . import strategies_futures  # noqa: F401  (registers futures strategies on import)

__all__ = ["run_futures_backtest", "FuturesEngineConfig", "FuturesEngineResult"]
