"""Venue-neutral trading mode and market identifiers."""

from __future__ import annotations

from enum import Enum
import os


class TradingMode(str, Enum):
    BACKTEST = "backtest"
    DEMO = "demo"
    LIVE = "live"

    @classmethod
    def parse(cls, value: "TradingMode | str | None") -> "TradingMode":
        if isinstance(value, cls):
            return value
        raw = value if value is not None else os.getenv("LIANG_TRADING_MODE", cls.DEMO.value)
        try:
            return cls(str(raw).strip().lower())
        except ValueError as exc:
            expected = ", ".join(item.value for item in cls)
            raise ValueError(f"Unknown trading mode {raw!r}; expected one of: {expected}.") from exc


class MarketType(str, Enum):
    SPOT = "spot"
    USDM_FUTURES = "usdm_futures"

    @classmethod
    def parse(cls, value: "MarketType | str") -> "MarketType":
        if isinstance(value, cls):
            return value
        try:
            return cls(str(value).strip().lower())
        except ValueError as exc:
            expected = ", ".join(item.value for item in cls)
            raise ValueError(f"Unknown market type {value!r}; expected one of: {expected}.") from exc


__all__ = ["MarketType", "TradingMode"]
