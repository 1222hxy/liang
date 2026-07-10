"""Binance USD-M public adapter and sequence-checked in-memory depth book."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import httpx

from liang.backtest.engine.runtime.liquidity.fixed_point import InstrumentPrecision
from liang.network import ensure_binance_no_proxy


FUTURES_REST_URL = "https://fapi.binance.com"
FUTURES_WS_URL = "wss://fstream.binance.com"


class SequenceGap(RuntimeError):
    pass


@dataclass(slots=True)
class DepthBook:
    symbol: str
    precision: InstrumentPrecision
    bids: dict[int, int] = field(default_factory=dict)
    asks: dict[int, int] = field(default_factory=dict)
    last_update_id: int | None = None
    synchronized: bool = False
    _last_bbo: tuple[int, int, int, int] | None = None

    def apply_snapshot(self, payload: dict[str, Any]) -> None:
        self.bids = self._levels(payload.get("bids", []))
        self.asks = self._levels(payload.get("asks", []))
        self._validate_book("snapshot")
        self.last_update_id = int(payload["lastUpdateId"])
        self.synchronized = False
        self._last_bbo = None

    def apply_depth(self, payload: dict[str, Any]) -> tuple[int, int, int, int] | None:
        first = int(payload["U"])
        final = int(payload["u"])
        previous = int(payload.get("pu", first - 1))
        if first > final:
            raise SequenceGap(f"{self.symbol}: invalid range U={first}, u={final}")
        if self.last_update_id is None:
            raise SequenceGap(f"{self.symbol}: depth before snapshot")
        if final <= self.last_update_id:
            return None
        if not self.synchronized:
            expected = self.last_update_id + 1
            if not (first <= expected <= final):
                raise SequenceGap(
                    f"{self.symbol}: snapshot bridge failed: U={first}, expected={expected}, u={final}"
                )
            self.synchronized = True
        elif previous != self.last_update_id:
            raise SequenceGap(
                f"{self.symbol}: pu={previous} does not match prior u={self.last_update_id}"
            )
        self._apply(self.bids, payload.get("b", []))
        self._apply(self.asks, payload.get("a", []))
        self.last_update_id = final
        self._validate_book("depth update")
        bbo = (
            max(self.bids),
            self.bids[max(self.bids)],
            min(self.asks),
            self.asks[min(self.asks)],
        )
        if bbo == self._last_bbo:
            return None
        self._last_bbo = bbo
        return bbo

    def _levels(self, rows: list[list[str]]) -> dict[int, int]:
        result: dict[int, int] = {}
        self._apply(result, rows)
        return result

    def _apply(self, side: dict[int, int], rows: list[list[str]]) -> None:
        for price, quantity in rows:
            ticks = self.precision.price_to_ticks(price)
            lots = self.precision.quantity_to_lots(quantity)
            if lots == 0:
                side.pop(ticks, None)
            else:
                side[ticks] = lots

    def _validate_book(self, source: str) -> None:
        if not self.bids or not self.asks:
            raise SequenceGap(
                f"{self.symbol}: {source} left one side of the book empty"
            )
        best_bid = max(self.bids)
        best_ask = min(self.asks)
        if best_bid >= best_ask:
            raise SequenceGap(
                f"{self.symbol}: crossed {source} book bid={best_bid}, ask={best_ask}"
            )


@dataclass(slots=True)
class BinanceUsdmL1Adapter:
    rest_url: str = FUTURES_REST_URL
    ws_url: str = FUTURES_WS_URL
    timeout: float = 15.0
    proxy_url: str | None = None

    async def depth_snapshot(self, symbol: str, limit: int = 1000) -> dict[str, Any]:
        return await self._get("/fapi/v1/depth", {"symbol": symbol, "limit": limit})

    async def exchange_info(self, symbol: str) -> dict[str, Any]:
        return await self._get("/fapi/v1/exchangeInfo", {"symbol": symbol})

    async def server_time(self) -> int:
        payload = await self._get("/fapi/v1/time", None)
        return int(payload["serverTime"])

    async def klines(
        self,
        symbol: str,
        interval: str,
        *,
        limit: int = 2,
    ) -> list[list[Any]]:
        payload = await self._request(
            "/fapi/v1/klines",
            {"symbol": symbol, "interval": interval, "limit": limit},
        )
        if not isinstance(payload, list):
            raise ValueError("Unexpected Binance response for /fapi/v1/klines")
        return payload

    async def precision(
        self, symbol: str
    ) -> tuple[InstrumentPrecision, dict[str, Any]]:
        payload = await self.exchange_info(symbol)
        symbols = payload.get("symbols") or []
        if not symbols:
            raise ValueError(f"Unknown Binance USD-M symbol: {symbol}")
        row = symbols[0]
        filters = {item.get("filterType"): item for item in row.get("filters", [])}
        tick = filters["PRICE_FILTER"]["tickSize"]
        lot = filters["LOT_SIZE"]["stepSize"]
        precision = InstrumentPrecision.from_values(tick, lot)
        rules = {
            "tickSize": str(Decimal(tick).normalize()),
            "stepSize": str(Decimal(lot).normalize()),
            "minNotional": str(
                Decimal(
                    (filters.get("MIN_NOTIONAL") or {}).get("notional", "0")
                ).normalize()
            ),
            "pricePrecision": row.get("pricePrecision"),
            "quantityPrecision": row.get("quantityPrecision"),
        }
        return precision, rules

    def stream_urls(self, symbols: list[str], interval: str) -> dict[str, str]:
        public_streams: list[str] = []
        market_streams: list[str] = []
        for symbol in sorted({item.lower() for item in symbols}):
            public_streams.extend(
                [
                    f"{symbol}@depth@100ms",
                    f"{symbol}@bookTicker",
                ]
            )
            market_streams.extend(
                [
                    f"{symbol}@aggTrade",
                    f"{symbol}@markPrice@1s",
                    f"{symbol}@kline_{interval}",
                ]
            )
        base_url = self.ws_url.removesuffix("/stream").rstrip("/")
        return {
            "public": f"{base_url}/public/stream?streams={'/'.join(public_streams)}",
            "market": f"{base_url}/market/stream?streams={'/'.join(market_streams)}",
        }

    async def _get(self, path: str, params: dict[str, Any] | None) -> dict[str, Any]:
        payload = await self._request(path, params)
        if not isinstance(payload, dict):
            raise ValueError(f"Unexpected Binance response for {path}")
        return payload

    async def _request(self, path: str, params: dict[str, Any] | None) -> Any:
        if self.proxy_url is None:
            ensure_binance_no_proxy()
        async with httpx.AsyncClient(
            base_url=self.rest_url,
            timeout=self.timeout,
            proxy=self.proxy_url,
            headers={"User-Agent": "liang-l1-collector/1"},
        ) as client:
            response = await client.get(path, params=params)
            response.raise_for_status()
            payload = response.json()
        return payload


__all__ = [
    "BinanceUsdmL1Adapter",
    "DepthBook",
    "FUTURES_REST_URL",
    "FUTURES_WS_URL",
    "SequenceGap",
]
