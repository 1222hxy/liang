"""Normalized market events shared by historical and observed-liquidity replay."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class MarketEventType(str, Enum):
    BAR_LIQUIDITY = "bar_liquidity"
    BBO = "bbo"
    TRADE = "trade"
    MARK_PRICE = "mark_price"
    BAR_CLOSE = "bar_close"


@dataclass(frozen=True, slots=True, kw_only=True)
class MarketEvent:
    event_id: str
    symbol: str
    exchange_ts_ns: int
    local_receive_ts_ns: int
    receive_seq: int
    event_type: MarketEventType


@dataclass(frozen=True, slots=True, kw_only=True)
class BarLiquidityPulse(MarketEvent):
    bar_index: int
    open_ticks: int
    high_ticks: int
    low_ticks: int
    close_ticks: int
    volume_lots: int
    event_type: MarketEventType = MarketEventType.BAR_LIQUIDITY


@dataclass(frozen=True, slots=True, kw_only=True)
class BboUpdate(MarketEvent):
    bid_price_ticks: int
    bid_quantity_lots: int
    ask_price_ticks: int
    ask_quantity_lots: int
    update_id: int
    source: str = "depth"
    event_type: MarketEventType = MarketEventType.BBO


@dataclass(frozen=True, slots=True, kw_only=True)
class TradeTick(MarketEvent):
    price_ticks: int
    quantity_lots: int
    aggressor_side: str
    trade_id: int
    event_type: MarketEventType = MarketEventType.TRADE


@dataclass(frozen=True, slots=True, kw_only=True)
class MarkPriceUpdate(MarketEvent):
    price_ticks: int
    event_type: MarketEventType = MarketEventType.MARK_PRICE


@dataclass(frozen=True, slots=True, kw_only=True)
class BarClose(MarketEvent):
    interval: str
    open_ticks: int
    high_ticks: int
    low_ticks: int
    close_ticks: int
    volume_lots: int
    event_type: MarketEventType = MarketEventType.BAR_CLOSE


__all__ = [
    "BarClose",
    "BarLiquidityPulse",
    "BboUpdate",
    "MarketEvent",
    "MarketEventType",
    "MarkPriceUpdate",
    "TradeTick",
]
