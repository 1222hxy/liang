"""Live/demo strategy-context runtime — the venue-backed sibling of the backtest
``ctx.*`` providers. Reuses ``RuntimeContext`` + ``OrdersFacade`` + the frozen view
types; only the provider backing (a ``FuturesExchangeAdapter``) differs.
"""

from __future__ import annotations

from ..risk import LiveRiskEngine
from .orders import LiveOrderGateway, intent_to_futures_payload
from .providers import (
    LiveAccountProvider,
    LiveDataProvider,
    LivePositionProvider,
    account_view_from_dict,
    position_view_from_dict,
)
from .session import LiveRuntimeSession

__all__ = [
    "LiveRuntimeSession",
    "LiveDataProvider",
    "LiveAccountProvider",
    "LivePositionProvider",
    "LiveOrderGateway",
    "LiveRiskEngine",
    "intent_to_futures_payload",
    "account_view_from_dict",
    "position_view_from_dict",
]
