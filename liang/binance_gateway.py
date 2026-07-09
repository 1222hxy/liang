from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx

from .network import ensure_binance_no_proxy


BINANCE_PUBLIC_REST_BASE_URLS = (
    "https://data-api.binance.vision",
    "https://api.binance.com",
)


BINANCE_INTERFACE_COVERAGE: list[dict[str, Any]] = [
    {
        "group": "public-market-rest",
        "status": "partial",
        "scope": "Public spot market REST data used by the trading screen.",
        "implemented": [
            "GET /api/v3/exchangeInfo",
            "GET /api/v3/depth",
            "GET /api/v3/aggTrades",
            "GET /api/v3/klines",
            "GET /api/v3/ticker/24hr",
        ],
        "next": [
            "GET /api/v3/uiKlines",
            "GET /api/v3/trades",
            "GET /api/v3/avgPrice",
            "GET /api/v3/ticker/price",
            "GET /api/v3/ticker/bookTicker",
        ],
    },
    {
        "group": "public-market-websocket",
        "status": "partial",
        "scope": "Live book, trade, and kline streams for the active symbol.",
        "implemented": [
            "<symbol>@depth<levels>@100ms",
            "<symbol>@trade",
            "<symbol>@kline_<interval>",
        ],
        "next": [
            "<symbol>@aggTrade",
            "<symbol>@bookTicker",
            "<symbol>@miniTicker",
            "!ticker@arr",
        ],
    },
    {
        "group": "demo-account-rest",
        "status": "partial",
        "scope": "Signed Binance demo API for account state and simulated orders only.",
        "implemented": [
            "GET /api/v3/account",
            "GET /api/v3/openOrders",
            "GET /api/v3/allOrders",
            "GET /api/v3/myTrades",
            "POST /api/v3/order/test",
            "POST /api/v3/order",
            "DELETE /api/v3/openOrders",
        ],
        "next": [
            "GET /api/v3/order",
            "DELETE /api/v3/order",
            "GET /api/v3/rateLimit/order",
            "GET /api/v3/myAllocations",
            "GET /api/v3/myPreventedMatches",
        ],
    },
    {
        "group": "historical-data-download",
        "status": "partial",
        "scope": "Binance public data downloads for backtest datasets.",
        "implemented": [
            "daily klines zip downloads",
            "daily aggTrades zip downloads",
            "daily trades zip downloads",
        ],
        "next": [
            "monthly klines zip downloads",
            "monthly aggTrades zip downloads",
            "checksum validation",
            "dataset manifest and gaps report",
        ],
    },
]


@dataclass(slots=True)
class BinancePublicRestGateway:
    base_urls: tuple[str, ...] = BINANCE_PUBLIC_REST_BASE_URLS
    timeout: float = 15
    user_agent: str = "liang-workbench/0.1"
    _last_base_url: str | None = field(default=None, init=False)

    @property
    def last_base_url(self) -> str | None:
        return self._last_base_url

    async def get_json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        ensure_binance_no_proxy()
        last_error = None
        for base_url in self.base_urls:
            try:
                async with httpx.AsyncClient(
                    base_url=base_url,
                    headers={"User-Agent": self.user_agent},
                    timeout=self.timeout,
                    proxy=None,
                ) as client:
                    response = await client.get(path, params=params)
                    response.raise_for_status()
                    self._last_base_url = base_url
                    return response.json()
            except httpx.HTTPError as exc:
                last_error = exc
        if last_error is None:
            raise ValueError("No Binance public REST endpoints configured.")
        raise last_error

    async def exchange_info(self, **params: Any) -> dict[str, Any]:
        payload = await self.get_json("/api/v3/exchangeInfo", params={k: v for k, v in params.items() if v is not None})
        if not isinstance(payload, dict):
            raise ValueError("Unexpected Binance exchangeInfo response.")
        return payload

    async def klines(self, *, symbol: str, interval: str, limit: int) -> list[Any]:
        return await self._list_endpoint(
            "/api/v3/klines",
            params={"symbol": symbol, "interval": interval, "limit": limit},
            label="kline",
        )

    async def ui_klines(self, *, symbol: str, interval: str, limit: int) -> list[Any]:
        return await self._list_endpoint(
            "/api/v3/uiKlines",
            params={"symbol": symbol, "interval": interval, "limit": limit},
            label="ui kline",
        )

    async def depth(self, *, symbol: str, limit: int) -> dict[str, Any]:
        payload = await self.get_json("/api/v3/depth", params={"symbol": symbol, "limit": limit})
        if not isinstance(payload, dict):
            raise ValueError("Unexpected Binance depth response.")
        return payload

    async def agg_trades(self, *, symbol: str, limit: int) -> list[Any]:
        return await self._list_endpoint(
            "/api/v3/aggTrades",
            params={"symbol": symbol, "limit": limit},
            label="aggregate trade",
        )

    async def recent_trades(self, *, symbol: str, limit: int) -> list[Any]:
        return await self._list_endpoint(
            "/api/v3/trades",
            params={"symbol": symbol, "limit": limit},
            label="recent trade",
        )

    async def avg_price(self, *, symbol: str) -> dict[str, Any]:
        payload = await self.get_json("/api/v3/avgPrice", params={"symbol": symbol})
        if not isinstance(payload, dict):
            raise ValueError("Unexpected Binance avgPrice response.")
        return payload

    async def ticker_24hr(self, *, symbol: str | None = None) -> Any:
        return await self.get_json("/api/v3/ticker/24hr", params={"symbol": symbol} if symbol else None)

    async def ticker_price(self, *, symbol: str | None = None) -> Any:
        return await self.get_json("/api/v3/ticker/price", params={"symbol": symbol} if symbol else None)

    async def book_ticker(self, *, symbol: str | None = None) -> Any:
        return await self.get_json("/api/v3/ticker/bookTicker", params={"symbol": symbol} if symbol else None)

    async def _list_endpoint(self, path: str, *, params: dict[str, Any], label: str) -> list[Any]:
        payload = await self.get_json(path, params=params)
        if not isinstance(payload, list):
            raise ValueError(f"Unexpected Binance {label} response.")
        return payload


def public_rest_gateway() -> BinancePublicRestGateway:
    return BinancePublicRestGateway()
