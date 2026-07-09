"""Bar-level backtest engine.

A causal, event-driven spot backtester that fixes the toy simulator's flaws:
signals are computed on bar close and executed on the NEXT bar's open (no
look-ahead), intrabar high/low trigger stops, real maker/taker fees, three
slippage models, and exchange tick/lot/min-notional quantization.
"""

from __future__ import annotations

from .runner import run_backtest, EngineConfig, EngineResult
from . import strategies_builtin  # noqa: F401  (registers built-in strategies on import)

__all__ = ["run_backtest", "EngineConfig", "EngineResult"]
