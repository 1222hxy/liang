"""Pure in-memory aggregation of L1 events into fixed feature buckets.

Order-book imbalance is intentionally not stored: it can be derived exactly as
``bidQtyTw / (bidQtyTw + askQtyTw)`` whenever the denominator is non-zero.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import TypedDict


class BucketRow(TypedDict):
    time: int
    quoteUpdates: int
    spreadTwBps: float | None
    spreadMinBps: float | None
    spreadMaxBps: float | None
    bidQtyTw: float | None
    askQtyTw: float | None
    bboCoverage: float
    midOpen: float | None
    midHigh: float | None
    midLow: float | None
    midClose: float | None
    trades: int
    volume: float
    quoteVolume: float
    takerBuyVolume: float
    vwap: float | None
    markPriceClose: float | None


@dataclass(slots=True)
class _QuoteState:
    last_ms: int
    bid: float
    bid_qty: float
    ask: float
    ask_qty: float


@dataclass(slots=True)
class _Bucket:
    start_ms: int
    quote_updates: int = 0
    spread_weighted: float = 0.0
    bid_qty_weighted: float = 0.0
    ask_qty_weighted: float = 0.0
    covered_ms: int = 0
    spread_min: float | None = None
    spread_max: float | None = None
    mid_open: float | None = None
    mid_high: float | None = None
    mid_low: float | None = None
    mid_close: float | None = None
    trades: int = 0
    volume: float = 0.0
    quote_volume: float = 0.0
    taker_buy_volume: float = 0.0
    mark_price_close: float | None = None
    mark_event_ms: int | None = None

    def observe_quote(self, state: _QuoteState) -> tuple[float, float]:
        mid = (state.bid + state.ask) / 2.0
        spread = (state.ask - state.bid) / mid * 10_000.0
        if self.mid_open is None:
            self.mid_open = mid
            self.mid_high = mid
            self.mid_low = mid
        else:
            self.mid_high = max(float(self.mid_high), mid)
            self.mid_low = min(float(self.mid_low), mid)
        self.mid_close = mid
        self.spread_min = spread if self.spread_min is None else min(self.spread_min, spread)
        self.spread_max = spread if self.spread_max is None else max(self.spread_max, spread)
        return mid, spread

    def row(self, bucket_ms: int) -> BucketRow | None:
        has_non_quote_data = self.trades > 0 or self.mark_event_ms is not None
        if self.covered_ms == 0 and not has_non_quote_data:
            return None
        if self.covered_ms:
            spread_tw = self.spread_weighted / self.covered_ms
            bid_qty_tw = self.bid_qty_weighted / self.covered_ms
            ask_qty_tw = self.ask_qty_weighted / self.covered_ms
            spread_min = self.spread_min
            spread_max = self.spread_max
            mid_open = self.mid_open
            mid_high = self.mid_high
            mid_low = self.mid_low
            mid_close = self.mid_close
        else:
            spread_tw = bid_qty_tw = ask_qty_tw = None
            spread_min = spread_max = None
            mid_open = mid_high = mid_low = mid_close = None
        return {
            "time": self.start_ms // 1000,
            "quoteUpdates": self.quote_updates,
            "spreadTwBps": spread_tw,
            "spreadMinBps": spread_min,
            "spreadMaxBps": spread_max,
            "bidQtyTw": bid_qty_tw,
            "askQtyTw": ask_qty_tw,
            "bboCoverage": min(1.0, self.covered_ms / bucket_ms),
            "midOpen": mid_open,
            "midHigh": mid_high,
            "midLow": mid_low,
            "midClose": mid_close,
            "trades": self.trades,
            "volume": self.volume,
            "quoteVolume": self.quote_volume,
            "takerBuyVolume": self.taker_buy_volume,
            "vwap": self.quote_volume / self.volume if self.volume else None,
            "markPriceClose": self.mark_price_close,
        }


class BucketAggregator:
    """Fold exchange-time L1 events into fixed-width in-memory buckets."""

    def __init__(self, bucket_seconds: int = 10, grace_ms: int = 5_000) -> None:
        if bucket_seconds <= 0:
            raise ValueError("bucket_seconds must be positive")
        if grace_ms < 0:
            raise ValueError("grace_ms must not be negative")
        self.bucket_seconds = int(bucket_seconds)
        self.bucket_ms = self.bucket_seconds * 1000
        self.grace_ms = int(grace_ms)
        self._buckets: dict[str, dict[int, _Bucket]] = {}
        self._quotes: dict[str, _QuoteState] = {}
        self._last_book_update: dict[str, int] = {}
        self._last_trade_id: dict[str, int] = {}
        self._last_event_ms: dict[str, int] = {}
        self._closed_before_ms: dict[str, int] = {}
        self._late_events = 0

    @property
    def open_bucket_count(self) -> int:
        return sum(len(items) for items in self._buckets.values())

    @property
    def late_event_count(self) -> int:
        return self._late_events

    def on_book_ticker(
        self,
        symbol: str,
        event_ms: int,
        bid: float,
        bid_qty: float,
        ask: float,
        ask_qty: float,
        update_id: int,
    ) -> None:
        symbol = self._symbol(symbol)
        event_ms = int(event_ms)
        update_id = int(update_id)
        if update_id <= self._last_book_update.get(symbol, -1):
            return
        if self._is_closed(symbol, event_ms):
            self._late_events += 1
            return
        values = tuple(float(value) for value in (bid, bid_qty, ask, ask_qty))
        if (
            not all(math.isfinite(value) for value in values)
            or values[0] <= 0
            or values[2] <= values[0]
            or values[1] < 0
            or values[3] < 0
        ):
            raise ValueError("book ticker must contain a positive, uncrossed BBO")
        current = self._quotes.get(symbol)
        if current is not None and event_ms < current.last_ms:
            self._late_events += 1
            return
        self._last_book_update[symbol] = update_id
        if current is not None:
            self._accrue(symbol, event_ms)
        state = _QuoteState(event_ms, *values)
        self._quotes[symbol] = state
        bucket = self._bucket(symbol, event_ms)
        bucket.quote_updates += 1
        bucket.observe_quote(state)
        self._touch(symbol, event_ms)

    def on_trade(
        self,
        symbol: str,
        trade_ms: int,
        price: float,
        qty: float,
        is_buyer_maker: bool,
        trade_id: int,
    ) -> None:
        symbol = self._symbol(symbol)
        trade_ms = int(trade_ms)
        trade_id = int(trade_id)
        if trade_id <= self._last_trade_id.get(symbol, -1):
            return
        if self._is_closed(symbol, trade_ms):
            self._late_events += 1
            return
        price_value, quantity = float(price), float(qty)
        if (
            not math.isfinite(price_value)
            or not math.isfinite(quantity)
            or price_value <= 0
            or quantity <= 0
        ):
            raise ValueError("trade price and quantity must be finite and positive")
        self._last_trade_id[symbol] = trade_id
        bucket = self._bucket(symbol, trade_ms)
        bucket.trades += 1
        bucket.volume += quantity
        bucket.quote_volume += price_value * quantity
        if not is_buyer_maker:
            bucket.taker_buy_volume += quantity
        self._touch(symbol, trade_ms)

    def on_mark_price(self, symbol: str, event_ms: int, price: float) -> None:
        symbol = self._symbol(symbol)
        event_ms = int(event_ms)
        if self._is_closed(symbol, event_ms):
            self._late_events += 1
            return
        value = float(price)
        if not math.isfinite(value) or value <= 0:
            raise ValueError("mark price must be finite and positive")
        bucket = self._bucket(symbol, event_ms)
        if bucket.mark_event_ms is None or event_ms >= bucket.mark_event_ms:
            bucket.mark_event_ms = event_ms
            bucket.mark_price_close = value
        self._touch(symbol, event_ms)

    def advance(
        self,
        symbol: str | None,
        virtual_now_ms: int,
        *,
        observed_only: bool = False,
    ) -> list[BucketRow]:
        symbols = [self._symbol(symbol)] if symbol is not None else sorted(self._known_symbols())
        rows: list[BucketRow] = []
        now_ms = int(virtual_now_ms)
        for item in symbols:
            virtual_boundary = ((now_ms - self.grace_ms) // self.bucket_ms) * self.bucket_ms
            boundary = virtual_boundary
            if observed_only:
                last_event = self._last_event_ms.get(item)
                if last_event is None:
                    continue
                observed_boundary = (last_event // self.bucket_ms) * self.bucket_ms
                boundary = min(boundary, observed_boundary)
            if now_ms < self.grace_ms:
                boundary = 0
            quote = self._quotes.get(item)
            accrue_to = boundary if observed_only else now_ms
            if quote is not None and accrue_to >= quote.last_ms:
                self._accrue(item, accrue_to)
            previous = self._closed_before_ms.get(item, 0)
            self._closed_before_ms[item] = max(previous, boundary)
            rows.extend(self._remove_before(item, boundary))
        return sorted(rows, key=lambda row: row["time"])

    def checkpoint(
        self, symbol: str | None = None, *, reset_quotes: bool = True
    ) -> list[BucketRow]:
        """Return cumulative open-bucket snapshots without closing the buckets."""
        symbols = [self._symbol(symbol)] if symbol is not None else sorted(self._known_symbols())
        rows: list[BucketRow] = []
        for item in symbols:
            last_event = self._last_event_ms.get(item)
            quote = self._quotes.get(item)
            if last_event is not None and quote is not None and last_event >= quote.last_ms:
                self._accrue(item, last_event)
            for start in sorted(self._buckets.get(item, {})):
                row = self._buckets[item][start].row(self.bucket_ms)
                if row is not None:
                    rows.append(row)
            if reset_quotes:
                self._quotes.pop(item, None)
        return sorted(rows, key=lambda row: row["time"])

    def restore(self, symbol: str, row: BucketRow | dict[str, object]) -> None:
        """Restore a cumulative bucket snapshot without restoring quote carry state."""
        symbol = self._symbol(symbol)
        start_ms = int(row["time"]) * 1000
        if start_ms % self.bucket_ms:
            raise ValueError("restored bucket time is not aligned")
        items = self._buckets.setdefault(symbol, {})
        if start_ms in items:
            return
        bucket = _Bucket(start_ms=start_ms)
        covered_ms = round(float(row["bboCoverage"]) * self.bucket_ms)
        bucket.covered_ms = covered_ms
        bucket.quote_updates = int(row["quoteUpdates"])
        if covered_ms:
            bucket.spread_weighted = float(row["spreadTwBps"]) * covered_ms
            bucket.bid_qty_weighted = float(row["bidQtyTw"]) * covered_ms
            bucket.ask_qty_weighted = float(row["askQtyTw"]) * covered_ms
            bucket.spread_min = float(row["spreadMinBps"])
            bucket.spread_max = float(row["spreadMaxBps"])
            bucket.mid_open = float(row["midOpen"])
            bucket.mid_high = float(row["midHigh"])
            bucket.mid_low = float(row["midLow"])
            bucket.mid_close = float(row["midClose"])
        bucket.trades = int(row["trades"])
        bucket.volume = float(row["volume"])
        bucket.quote_volume = float(row["quoteVolume"])
        bucket.taker_buy_volume = float(row["takerBuyVolume"])
        mark_price = row.get("markPriceClose")
        if mark_price is not None:
            bucket.mark_price_close = float(mark_price)
            bucket.mark_event_ms = start_ms
        items[start_ms] = bucket
        self._last_event_ms[symbol] = max(
            self._last_event_ms.get(symbol, start_ms), start_ms
        )

    def drain(self, symbol: str | None = None) -> list[BucketRow]:
        symbols = [self._symbol(symbol)] if symbol is not None else sorted(self._known_symbols())
        rows: list[BucketRow] = []
        for item in symbols:
            rows.extend(self.checkpoint(item))
            last_event = self._last_event_ms.get(item)
            self._buckets.pop(item, None)
            if last_event is not None:
                closed_before = (last_event // self.bucket_ms + 1) * self.bucket_ms
                self._closed_before_ms[item] = max(
                    self._closed_before_ms.get(item, 0), closed_before
                )
            self._quotes.pop(item, None)
            self._last_event_ms.pop(item, None)
        return sorted(rows, key=lambda row: row["time"])

    def _accrue(self, symbol: str, target_ms: int) -> None:
        state = self._quotes[symbol]
        cursor = state.last_ms
        while cursor < target_ms:
            bucket = self._bucket(symbol, cursor)
            bucket_end = bucket.start_ms + self.bucket_ms
            segment_end = min(target_ms, bucket_end)
            bucket.observe_quote(state)
            duration = segment_end - cursor
            mid = (state.bid + state.ask) / 2.0
            spread = (state.ask - state.bid) / mid * 10_000.0
            bucket.spread_weighted += spread * duration
            bucket.bid_qty_weighted += state.bid_qty * duration
            bucket.ask_qty_weighted += state.ask_qty * duration
            bucket.covered_ms += duration
            cursor = segment_end
        state.last_ms = target_ms

    def _bucket(self, symbol: str, event_ms: int) -> _Bucket:
        start = event_ms // self.bucket_ms * self.bucket_ms
        items = self._buckets.setdefault(symbol, {})
        return items.setdefault(start, _Bucket(start_ms=start))

    def _remove_before(self, symbol: str, boundary: int) -> list[BucketRow]:
        items = self._buckets.get(symbol, {})
        rows: list[BucketRow] = []
        for start in sorted(key for key in items if key < boundary):
            bucket = items.pop(start)
            row = bucket.row(self.bucket_ms)
            if row is not None:
                rows.append(row)
        if not items:
            self._buckets.pop(symbol, None)
        return rows

    def _is_closed(self, symbol: str, event_ms: int) -> bool:
        return event_ms < self._closed_before_ms.get(symbol, 0)

    def _touch(self, symbol: str, event_ms: int) -> None:
        self._last_event_ms[symbol] = max(self._last_event_ms.get(symbol, event_ms), event_ms)

    def _known_symbols(self) -> set[str]:
        return set(self._buckets) | set(self._quotes) | set(self._last_event_ms)

    @staticmethod
    def _symbol(symbol: str) -> str:
        value = str(symbol).strip().upper()
        if not value:
            raise ValueError("symbol must not be empty")
        return value


__all__ = ["BucketAggregator", "BucketRow"]
