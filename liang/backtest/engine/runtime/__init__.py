"""The standard Liang strategy runtime and imperative ``ctx.*`` SDK.

A strategy sees only ``ctx.data`` / ``ctx.account`` / ``ctx.positions`` /
``ctx.orders`` / ``ctx.universe`` and drives trading by calling
``ctx.orders.place(OrderIntent)``.
Orders run through a full lifecycle state machine and are matched on the bar
series, backed by the existing ``FuturesAccount`` / ``Broker``. This is the
controlled-runtime foundation from ``docs/strategy-engine-implementation-plan.md``
(phases 0-2) and the deep-research report's ``ctx.*`` contract. All new strategy
lifecycle, order, matching, risk, and execution work belongs in this package.
The declarative futures/spot runners are frozen compatibility baselines.
"""

from __future__ import annotations

from .contracts import (
    AccountRead,
    DataRead,
    OrderGatewayLike,
    PositionRead,
    UniverseControl,
)
from .context import RuntimeContext, StrategyState
from .dispatcher import RuntimeEventDispatcher
from .multi_strategy import MultiStrategyRuntime, run_multi_strategy_backtest
from .scheduler import RuntimeScheduler
from .universe import RuntimeUniverse
from .runner import RuntimeEngineResult, run_runtime_backtest
from .types import (
    AccountType,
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
    PositionConfigView,
)
from . import strategies_runtime  # noqa: F401  (registers runtime strategies on import)

__all__ = [
    "RuntimeContext",
    "StrategyState",
    "RuntimeScheduler",
    "RuntimeUniverse",
    "RuntimeEventDispatcher",
    "MultiStrategyRuntime",
    "run_multi_strategy_backtest",
    "AccountRead",
    "DataRead",
    "PositionRead",
    "OrderGatewayLike",
    "UniverseControl",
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
    "AccountType",
    "AccountView",
    "PositionView",
    "PositionConfigView",
]
