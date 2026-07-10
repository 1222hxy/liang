"""Backtest engine package.

``engine.runtime`` is the only standard strategy runtime. The historical
``run_backtest``/``EngineConfig`` exports remain for compatibility with existing
spot presets and validation baselines; they are frozen and must not receive new
strategy or execution capabilities.
"""

from __future__ import annotations

from .runner import run_backtest, EngineConfig, EngineResult
from .runtime import RuntimeEngineResult, run_runtime_backtest
from . import strategies_builtin  # noqa: F401  (registers built-in strategies on import)

STANDARD_STRATEGY_RUNTIME = "liang.backtest.engine.runtime"

__all__ = [
    "STANDARD_STRATEGY_RUNTIME",
    "RuntimeEngineResult",
    "run_runtime_backtest",
    # Frozen compatibility exports.
    "run_backtest",
    "EngineConfig",
    "EngineResult",
]
