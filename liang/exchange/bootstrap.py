"""Default adapter registration and environment-driven resolution."""

from __future__ import annotations

from functools import lru_cache
import os
from typing import Any

from .modes import MarketType, TradingMode
from .registry import ExchangeAdapterRegistry
from .safety import LiveTradingSafety


@lru_cache(maxsize=1)
def default_registry() -> ExchangeAdapterRegistry:
    from ..futures_adapter import FuturesExchangeAdapter
    from ..spot_adapter import SpotExchangeAdapter

    registry = ExchangeAdapterRegistry()
    registry.register(
        "binance",
        MarketType.SPOT,
        lambda mode, safety: SpotExchangeAdapter(mode=mode, safety=safety),
    )
    registry.register(
        "binance",
        MarketType.USDM_FUTURES,
        lambda mode, safety: FuturesExchangeAdapter(environment=mode, safety=safety),
    )
    return registry


def configured_exchange_adapter(
    market: MarketType | str,
    *,
    venue: str | None = None,
    mode: TradingMode | str | None = None,
    safety: LiveTradingSafety | None = None,
) -> Any:
    return default_registry().resolve(
        venue or os.getenv("LIANG_EXCHANGE", "binance"),
        market,
        mode,
        safety=safety,
    )


__all__ = ["configured_exchange_adapter", "default_registry"]
