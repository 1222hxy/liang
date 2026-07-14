"""Live/demo strategy-context runtime — the venue-backed sibling of the backtest
``ctx.*`` providers. Reuses ``RuntimeContext`` + ``OrdersFacade`` + the frozen view
types; only the provider backing (a ``FuturesExchangeAdapter``) differs.
"""

from __future__ import annotations

from .event_log import LiveEventLog, LiveEventLogError
from .orders import LiveOrderGateway, intent_to_futures_payload
from .providers import (
    LiveAccountProvider,
    LiveDataProvider,
    LivePositionProvider,
    account_view_from_dict,
    position_view_from_dict,
)
from .session import LIVE_KILL_SWITCH_RESET_CONFIRMATION, LiveRuntimeSession
from .soak import run_demo_soak
from .user_stream import (
    LiveUserStreamConnection,
    LiveUserStreamStatus,
    LiveUserStreamSupervisor,
)

__all__ = [
    "LiveRuntimeSession",
    "LIVE_KILL_SWITCH_RESET_CONFIRMATION",
    "LiveEventLog",
    "LiveEventLogError",
    "run_demo_soak",
    "LiveUserStreamConnection",
    "LiveUserStreamStatus",
    "LiveUserStreamSupervisor",
    "LiveDataProvider",
    "LiveAccountProvider",
    "LivePositionProvider",
    "LiveOrderGateway",
    "intent_to_futures_payload",
    "account_view_from_dict",
    "position_view_from_dict",
]
