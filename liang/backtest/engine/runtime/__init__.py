"""The standard Liang strategy runtime and imperative ``ctx.*`` SDK.

A strategy sees only ``ctx.data`` / ``ctx.account`` / ``ctx.positions`` /
``ctx.orders`` / ``ctx.universe`` and drives trading by calling
``ctx.orders.place(OrderIntent)``.
Orders run through a full lifecycle state machine, the shared account kernel,
and a replay or venue execution driver. All strategy lifecycle, order,
matching, risk, and execution work belongs in this package. The declarative
futures/spot runners are frozen compatibility baselines.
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
from .config import RunConfig
from .account_kernel import (
    AccountKernel,
    CashPolicy,
    CrossMarginPolicy,
    IsolatedMarginPolicy,
    PositionLedger,
)
from .drivers import ExecutionDriver, OrderCommand, ReplayDriver, VenueDriver
from .dispatcher import RuntimeEventDispatcher
from .lifecycle import StrategyLifecycle
from .multi_strategy import MultiStrategyRuntime, run_multi_strategy_backtest
from .scheduler import RuntimeScheduler
from .universe import RuntimeUniverse
from .runner import RuntimeEngineResult, run_runtime_backtest
from .types import (
    AccountType,
    AccountSnapshot,
    AccountView,
    FillEvent,
    FillView,
    OrderEstimate,
    OrderEvent,
    OrderIntent,
    OrderRequest,
    OrderStatus,
    OrderTicket,
    OrderView,
    PositionView,
    PositionSnapshot,
    PositionConfigView,
)
from . import strategies_runtime  # noqa: F401  (registers runtime strategies on import)

__all__ = [
    "RuntimeContext",
    "RunConfig",
    "AccountKernel",
    "PositionLedger",
    "CashPolicy",
    "CrossMarginPolicy",
    "IsolatedMarginPolicy",
    "ExecutionDriver",
    "OrderCommand",
    "ReplayDriver",
    "VenueDriver",
    "StrategyState",
    "RuntimeScheduler",
    "RuntimeUniverse",
    "RuntimeEventDispatcher",
    "StrategyLifecycle",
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
    "FillEvent",
    "OrderEstimate",
    "OrderEvent",
    "OrderStatus",
    "AccountType",
    "AccountView",
    "AccountSnapshot",
    "PositionView",
    "PositionSnapshot",
    "PositionConfigView",
]
