"""Registry for resolving swappable exchange adapters."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from .modes import MarketType, TradingMode
from .safety import LiveTradingSafety, reject_backtest_network_mode


AdapterFactory = Callable[[TradingMode, LiveTradingSafety], Any]


@dataclass(frozen=True)
class AdapterKey:
    venue: str
    market: MarketType


class ExchangeAdapterRegistry:
    def __init__(self) -> None:
        self._factories: dict[AdapterKey, AdapterFactory] = {}

    def register(
        self,
        venue: str,
        market: MarketType | str,
        factory: AdapterFactory,
        *,
        replace: bool = False,
    ) -> None:
        key = AdapterKey(_normalize_venue(venue), MarketType.parse(market))
        if key in self._factories and not replace:
            raise ValueError(f"Exchange adapter already registered for {key}.")
        self._factories[key] = factory

    def resolve(
        self,
        venue: str,
        market: MarketType | str,
        mode: TradingMode | str | None = None,
        *,
        safety: LiveTradingSafety | None = None,
    ) -> Any:
        resolved_mode = TradingMode.parse(mode)
        reject_backtest_network_mode(resolved_mode)
        resolved_safety = safety if safety is not None else LiveTradingSafety.from_env()
        resolved_safety.validate_mode(resolved_mode)
        key = AdapterKey(_normalize_venue(venue), MarketType.parse(market))
        factory = self._factories.get(key)
        if factory is None:
            raise LookupError(
                f"No exchange adapter registered for venue={key.venue!r}, "
                f"market={key.market.value!r}."
            )
        return factory(resolved_mode, resolved_safety)

    def registered(self) -> tuple[AdapterKey, ...]:
        return tuple(sorted(self._factories, key=lambda item: (item.venue, item.market.value)))


def _normalize_venue(venue: str) -> str:
    normalized = str(venue).strip().lower()
    if not normalized:
        raise ValueError("Exchange venue cannot be empty.")
    return normalized


__all__ = ["AdapterKey", "ExchangeAdapterRegistry"]
