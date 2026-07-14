"""Immutable assembly configuration for every standard runtime backend."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import math
import re
from types import MappingProxyType
from typing import Any


_TIMEFRAME_RE = re.compile(r"^[1-9][0-9]*(?:s|m|h|d|w)$")
RUN_MARKETS = frozenset({"spot", "futures"})
RUN_MARGIN_MODES = frozenset({"cash", "cross", "isolated"})
RUN_POSITION_MODES = frozenset({"one_way", "hedge"})
RUN_EXECUTION_MODES = frozenset({"bar", "l1", "demo", "live"})


@dataclass(frozen=True, slots=True)
class RunConfig:
    """Backend-neutral run facts frozen before runtime assembly.

    ``execution_mode`` is intentionally consumed only by platform assembly.  A
    ``RunConfig`` is never attached to ``RuntimeContext`` or exposed through
    ``liang.strategy``.
    """

    market: str
    symbols: tuple[str, ...]
    primary_symbol: str
    timeframe: str
    margin_mode: str
    position_mode: str
    leverage_by_symbol: Mapping[str, float]
    execution_mode: str

    def __post_init__(self) -> None:
        market = str(self.market).strip().lower()
        margin_mode = str(self.margin_mode).strip().lower()
        position_mode = str(self.position_mode).strip().lower()
        execution_mode = str(self.execution_mode).strip().lower()
        timeframe = str(self.timeframe).strip().lower()
        symbols = tuple(str(item).strip().upper() for item in self.symbols)
        primary = str(self.primary_symbol).strip().upper()

        if market not in RUN_MARKETS:
            raise ValueError("run market must be spot or futures")
        if not symbols or any(not item for item in symbols):
            raise ValueError("run symbols must contain at least one non-empty symbol")
        if len(set(symbols)) != len(symbols):
            raise ValueError("run symbols must be ordered and unique")
        if primary not in symbols:
            raise ValueError("primary_symbol must be a member of symbols")
        if not _TIMEFRAME_RE.fullmatch(timeframe):
            raise ValueError("run timeframe must be canonical")
        if margin_mode not in RUN_MARGIN_MODES:
            raise ValueError("run margin_mode must be cash, cross, or isolated")
        if position_mode not in RUN_POSITION_MODES:
            raise ValueError("run position_mode must be one_way or hedge")
        if execution_mode not in RUN_EXECUTION_MODES:
            raise ValueError("run execution_mode must be bar, l1, demo, or live")
        if market == "spot" and margin_mode != "cash":
            raise ValueError("spot runs require cash margin mode")
        if market == "spot" and position_mode != "one_way":
            raise ValueError("spot runs require one_way position mode")
        if market == "futures" and margin_mode == "cash":
            raise ValueError("futures runs require cross or isolated margin mode")

        raw_leverage = dict(self.leverage_by_symbol)
        unknown = sorted(set(str(key).upper() for key in raw_leverage) - set(symbols))
        if unknown:
            raise ValueError(
                "leverage_by_symbol contains symbols outside the run universe: "
                + ", ".join(unknown)
            )
        leverage: dict[str, float] = {}
        for symbol in symbols:
            value = 1.0 if market == "spot" else float(
                raw_leverage.get(symbol, raw_leverage.get(symbol.lower(), 1.0))
            )
            if not math.isfinite(value) or not 1.0 <= value <= 125.0:
                raise ValueError(
                    f"leverage for {symbol} must be finite and between 1 and 125"
                )
            if market == "spot" and value != 1.0:
                raise ValueError("spot runs only support 1x leverage")
            leverage[symbol] = value

        object.__setattr__(self, "market", market)
        object.__setattr__(self, "symbols", symbols)
        object.__setattr__(self, "primary_symbol", primary)
        object.__setattr__(self, "timeframe", timeframe)
        object.__setattr__(self, "margin_mode", margin_mode)
        object.__setattr__(self, "position_mode", position_mode)
        object.__setattr__(self, "execution_mode", execution_mode)
        object.__setattr__(
            self,
            "leverage_by_symbol",
            MappingProxyType(leverage),
        )

    @classmethod
    def from_manifest(
        cls,
        manifest: Any,
        *,
        market: str | None = None,
        symbols: Sequence[str] | None = None,
        primary_symbol: str | None = None,
        timeframe: str | None = None,
        margin_mode: str | None = None,
        position_mode: str = "one_way",
        leverage_by_symbol: Mapping[str, float] | None = None,
        execution_mode: str,
    ) -> "RunConfig":
        """Resolve task configuration against a frozen Strategy manifest."""
        selected_market = str(market or manifest.market.default).lower()
        if selected_market not in manifest.market.supported:
            raise ValueError("run market is not supported by the Strategy Bundle")
        selected_timeframe = str(timeframe or manifest.timeframes.default).lower()
        if selected_timeframe not in manifest.timeframes.supported:
            raise ValueError("run timeframe is not supported by the Strategy Bundle")
        selected_symbols = tuple(symbols or manifest.universe.default)
        if not manifest.universe.configurable and selected_symbols != tuple(
            manifest.universe.default
        ):
            raise ValueError("Strategy Bundle universe is not configurable")
        if not manifest.universe.min_size <= len(selected_symbols) <= manifest.universe.max_size:
            raise ValueError("run universe size is outside the Strategy Bundle contract")
        selected_primary = primary_symbol or selected_symbols[0]
        selected_margin = margin_mode or (
            "cash" if selected_market == "spot" else "cross"
        )
        return cls(
            market=selected_market,
            symbols=selected_symbols,
            primary_symbol=selected_primary,
            timeframe=selected_timeframe,
            margin_mode=selected_margin,
            position_mode=position_mode,
            leverage_by_symbol=leverage_by_symbol or {},
            execution_mode=execution_mode,
        )

    def leverage_for(self, symbol: str) -> float:
        try:
            return self.leverage_by_symbol[str(symbol).strip().upper()]
        except KeyError as exc:
            raise KeyError(f"symbol is outside the run universe: {symbol}") from exc

    def to_dict(self) -> dict[str, Any]:
        return {
            "market": self.market,
            "symbols": list(self.symbols),
            "primarySymbol": self.primary_symbol,
            "timeframe": self.timeframe,
            "marginMode": self.margin_mode,
            "positionMode": self.position_mode,
            "leverageBySymbol": dict(self.leverage_by_symbol),
            "executionMode": self.execution_mode,
        }


__all__ = [
    "RUN_EXECUTION_MODES",
    "RUN_MARGIN_MODES",
    "RUN_MARKETS",
    "RUN_POSITION_MODES",
    "RunConfig",
]
