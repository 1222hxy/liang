"""Archived HftBacktest depth/trade replay backend.

The implementation is retained for reference and possible future evaluation,
but product entry points must not execute it while it is frozen. Code under
``backtest.engine.runtime`` must never depend on it.
"""

HFTBACKTEST_ARCHIVED_FROZEN = True
