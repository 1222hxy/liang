"""Strategy runtime: the imperative ``ctx.*`` SDK over the futures bar engine.

A strategy sees only ``ctx.data`` / ``ctx.account`` / ``ctx.positions`` /
``ctx.orders`` and drives trading by calling ``ctx.orders.place(OrderIntent)``.
Orders run through a full lifecycle state machine and are matched on the bar
series, backed by the existing ``FuturesAccount`` / ``Broker``. This is the
controlled-runtime foundation from ``docs/strategy-engine-implementation-plan.md``
(phases 0–2) and the deep-research report's ``ctx.*`` contract.

The declarative futures/spot engines are untouched; this package is additive.
"""

from __future__ import annotations

from .context import RuntimeContext
from .runner import RuntimeEngineResult, run_runtime_backtest
from .types import (
    AccountView,
    FillView,
    OrderEstimate,
    OrderEvent,
    OrderIntent,
    OrderRequest,
    OrderStatus,
    OrderTicket,
    OrderView,
    PositionView,
)
from . import strategies_runtime  # noqa: F401  (registers runtime strategies on import)

__all__ = [
    "RuntimeContext",
    "RuntimeEngineResult",
    "run_runtime_backtest",
    "OrderIntent",
    "OrderRequest",
    "OrderView",
    "OrderTicket",
    "FillView",
    "OrderEstimate",
    "OrderEvent",
    "OrderStatus",
    "AccountView",
    "PositionView",
]
