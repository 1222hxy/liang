"""Shared futures account model plus a frozen declarative compatibility runner.

``FuturesEngineConfig`` and ``FuturesEngineResult`` are shared infrastructure.
``run_futures_backtest`` is retained only for existing declarative strategies;
new strategy execution capability belongs in ``engine.runtime``.
"""

from __future__ import annotations

from .common import FuturesEngineConfig, FuturesEngineResult
from .runner import run_futures_backtest
from . import strategies_futures  # noqa: F401  (registers futures strategies on import)

__all__ = ["run_futures_backtest", "FuturesEngineConfig", "FuturesEngineResult"]
