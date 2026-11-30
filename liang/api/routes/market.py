"""Health, coverage, spot/futures market data, and WebSocket stream routes."""

from __future__ import annotations

import asyncio
import sys
from contextlib import asynccontextmanager
from typing import Any

import httpx
from binance_common.errors import Error as BinanceSDKError
from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from ...binance_gateway import BINANCE_INTERFACE_COVERAGE
from ...exchange import TradingMode
from ...futures_gateway import FUTURES_PUBLIC_WS_BASE_URLS
from ...network import ensure_binance_no_proxy
from ..helpers import (
    BINANCE_PUBLIC_WS_BASE_URLS,
    MARKET_BASE_PRIORITY,
    _futures_adapter,
    _http_error,
    _market_asset,
    _market_depth,
    _market_depth_limit,
    _market_interval,
    _market_symbol,
    _spot_adapter,
)
from ..normalizers import (
    build_futures_stream_names,
    build_market_stream_names,
    normalize_agg_trade,
    normalize_depth_snapshot,
    normalize_futures_symbol_rules,
    normalize_kline_row,
    normalize_market_stream_message,
    normalize_market_symbol_listing,
    normalize_symbol_trading_rules,
    normalize_ticker24,
)

router = APIRouter(tags=["market"])


def _api():
    return sys.modules["liang.api"]


@router.get("/api/health")
def health() -> dict[str, Any]:
    import os

    mode = TradingMode.parse(None)
    venue = os.getenv("LIANG_EXCHANGE", "binance").strip().lower()
    try:
        adapter = _spot_adapter()
    except (LookupError, RuntimeError, ValueError) as exc:
        return {
            "status": "configuration_error",
            "environment": f"{venue.upper()}_{mode.value.upper()}",
            "venue": venue,
            "mode": mode.value,
            "baseUrl": None,
            "adapterReady": False,
            "credentials": {
                "apiKey": False,
                "apiSecret": False,
            },
            "detail": str(exc),
        }
    api_key_env, api_secret_env = adapter.credential_env_names
    return {
        "status": "ok",
        "environment": f"{adapter.venue.upper()}_{mode.value.upper()}",
        "venue": adapter.venue,
        "mode": mode.value,
        "baseUrl": adapter.base_url,
        "adapterReady": True,
        "credentials": {
            "apiKey": bool(os.getenv(api_key_env)),
            "apiSecret": bool(os.getenv(api_secret_env)),
        },
    }


@router.get("/api/binance/coverage")
def binance_coverage() -> dict[str, Any]:
    return {
        "scope": "Binance exchange-adapter coverage",
        "policy": (
            "Public market data uses Binance public endpoints. Signed access defaults to the "
            "Binance demo API; "
            "live mode requires explicit enablement, confirmation, limits, and separate credentials."
        ),
        "groups": BINANCE_INTERFACE_COVERAGE,
    }


@router.get("/api/market/ticker")
def ticker(symbol: str = "BTCUSDT") -> dict[str, Any]:
    try:
        adapter = _spot_adapter()
        client = adapter.client(require_credentials=False)
        return adapter.response_payload(client.rest_api.ticker_price(symbol=symbol.upper()))
    except (BinanceSDKError, ValueError) as exc:
        raise _http_error(exc)


@router.get("/api/market/klines")
async def market_klines(
    symbol: str = "BTCUSDT",
    interval: str = "1m",
    limit: int = Query(default=500, ge=1, le=1000),
) -> dict[str, Any]:
    try:
        symbol = _market_symbol(symbol)
        _market_interval(interval)
        klines = await _api().fetch_public_klines(symbol=symbol, interval=interval, limit=limit)
        return {
            "symbol": symbol,
            "interval": interval,
            "klines": [normalize_kline_row(item, symbol=symbol, interval=interval) for item in klines],
        }
    except (httpx.HTTPError, ValueError) as exc:
        raise _http_error(exc)


@router.get("/api/market/ticker24")
async def market_ticker24(symbol: str = "BTCUSDT") -> dict[str, Any]:
    try:
        symbol = _market_symbol(symbol)
        return await _api().fetch_public_ticker24(symbol=symbol)
    except (httpx.HTTPError, ValueError) as exc:
        raise _http_error(exc)


@router.get("/api/market/symbol-info")
async def market_symbol_info(symbol: str = "BTCUSDT") -> dict[str, Any]:
    try:
        symbol = _market_symbol(symbol)
        return await _api().fetch_public_symbol_info(symbol=symbol)
    except (httpx.HTTPError, ValueError) as exc:
        raise _http_error(exc)


@router.get("/api/market/depth")
async def market_depth_snapshot(
    symbol: str = "BTCUSDT",
    limit: int = Query(default=100, ge=5, le=1000),
) -> dict[str, Any]:
    try:
        symbol = _market_symbol(symbol)
        payload = await _api().fetch_public_depth(symbol=symbol, limit=_market_depth_limit(limit))
        return normalize_depth_snapshot(payload, symbol=symbol)
    except (httpx.HTTPError, ValueError) as exc:
        raise _http_error(exc)


@router.get("/api/market/recent-trades")
async def market_recent_trades(
    symbol: str = "BTCUSDT",
    limit: int = Query(default=40, ge=1, le=1000),
) -> dict[str, Any]:
    try:
        symbol = _market_symbol(symbol)
        payload = await _api().fetch_public_recent_trades(symbol=symbol, limit=limit)
        return {
            "symbol": symbol,
            "trades": [normalize_agg_trade(item, symbol=symbol) for item in payload],
        }
    except (httpx.HTTPError, ValueError) as exc:
        raise _http_error(exc)


@router.get("/api/market/symbols")
async def market_symbols(
    quote_asset: str = Query(default="USDT", alias="quoteAsset"),
    limit: int = Query(default=300, ge=1, le=2000),
) -> dict[str, Any]:
    try:
        quote_asset = _market_asset(quote_asset)
        symbols = await _api().fetch_public_symbols(quote_asset=quote_asset, limit=limit)
        return {"quoteAsset": quote_asset, "symbols": symbols}
    except (httpx.HTTPError, ValueError) as exc:
        raise _http_error(exc)


@router.websocket("/ws/market")
async def market_ws(
    websocket: WebSocket,
    symbol: str = "BTCUSDT",
    interval: str = "1m",
    depth: int = 20,
    includeDepth: bool = True,
    includeKline: bool = True,
    includeTrades: bool = True,
) -> None:
    await websocket.accept()
    try:
        symbol = _market_symbol(symbol)
        if includeKline:
            _market_interval(interval)
        if includeDepth:
            _market_depth(depth)
        build_market_stream_names(
            symbol,
            interval,
            depth,
            include_depth=includeDepth,
            include_kline=includeKline,
            include_trades=includeTrades,
        )
    except ValueError as exc:
        await websocket.send_json({"type": "error", "message": str(exc)})
        await websocket.close(code=1008)
        return

    streams = build_market_stream_names(
        symbol,
        interval,
        depth,
        include_depth=includeDepth,
        include_kline=includeKline,
        include_trades=includeTrades,
    )
    await websocket.send_json(
        {"type": "status", "status": "connecting", "symbol": symbol, "interval": interval}
    )

    try:
        ensure_binance_no_proxy()
        async with _api().connect_public_market_stream(streams) as upstream:
            await websocket.send_json(
                {"type": "status", "status": "live", "symbol": symbol, "interval": interval}
            )
            while True:
                message = await upstream.recv()
                event = normalize_market_stream_message(message)
                if event:
                    await websocket.send_json(event)
                await asyncio.sleep(0)
    except WebSocketDisconnect:
        return
    except Exception as exc:
        try:
            await websocket.send_json({"type": "error", "message": str(exc)})
        except RuntimeError:
            return
        await websocket.close()


@asynccontextmanager
async def connect_public_market_stream(streams: str):
    import websockets

    last_error = None
    for base_url in BINANCE_PUBLIC_WS_BASE_URLS:
        url = f"{base_url}?streams={streams}"
        try:
            async with websockets.connect(
                url,
                ping_interval=20,
                ping_timeout=20,
                proxy=None,
            ) as upstream:
                yield upstream
                return
        except Exception as exc:  # pragma: no cover - network fallback path
            last_error = exc
    if last_error is None:
        raise RuntimeError("No Binance public market stream endpoints configured.")
    raise last_error


async def fetch_public_klines(symbol: str, interval: str, limit: int) -> list[Any]:
    return await _spot_adapter().public().klines(symbol=symbol, interval=interval, limit=limit)


async def fetch_public_ticker24(symbol: str) -> dict[str, Any]:
    payload = await _spot_adapter().public().ticker_24hr(symbol=symbol)
    return normalize_ticker24(payload)


async def fetch_public_symbol_info(symbol: str) -> dict[str, Any]:
    payload = await _spot_adapter().public().exchange_info(symbol=symbol)
    items = payload.get("symbols", [])
    if not isinstance(items, list) or not items:
        raise ValueError(f"Symbol not found: {symbol}")
    return normalize_symbol_trading_rules(items[0])


async def fetch_public_depth(symbol: str, limit: int) -> dict[str, Any]:
    return await _spot_adapter().public().depth(symbol=symbol, limit=limit)


async def fetch_public_recent_trades(symbol: str, limit: int) -> list[Any]:
    return await _spot_adapter().public().agg_trades(symbol=symbol, limit=limit)


async def fetch_public_symbols(quote_asset: str, limit: int) -> list[dict[str, Any]]:
    gateway = _spot_adapter().public()
    payload = await gateway.exchange_info()
    ticker_payload = await gateway.ticker_24hr()
    items = payload.get("symbols", [])
    if not isinstance(items, list):
        raise ValueError("Unexpected Binance exchangeInfo response.")
    if not isinstance(ticker_payload, list):
        raise ValueError("Unexpected Binance ticker response.")
    tickers = {
        item.get("symbol"): normalize_ticker24(item)
        for item in ticker_payload
        if isinstance(item, dict) and item.get("symbol")
    }
    symbols = [
        normalize_market_symbol_listing(item, tickers.get(item.get("symbol")))
        for item in items
        if item.get("status") == "TRADING"
        and item.get("isSpotTradingAllowed", True)
        and item.get("quoteAsset") == quote_asset
    ]
    priority = {asset: index for index, asset in enumerate(MARKET_BASE_PRIORITY)}
    symbols.sort(key=lambda item: (priority.get(item["baseAsset"], 999), item["baseAsset"]))
    return symbols[:limit]


async def fetch_public_json(path: str, params: dict[str, Any] | None = None) -> Any:
    return await _spot_adapter().public().get_json(path, params=params)


@router.get("/api/futures/klines")
async def futures_klines(
    symbol: str = "BTCUSDT",
    interval: str = "1m",
    limit: int = Query(default=500, ge=1, le=1000),
) -> dict[str, Any]:
    try:
        symbol = _market_symbol(symbol)
        _market_interval(interval)
        klines = await _futures_adapter().public().klines(
            symbol=symbol,
            interval=interval,
            limit=limit,
        )
        return {
            "symbol": symbol,
            "interval": interval,
            "klines": [normalize_kline_row(item, symbol=symbol, interval=interval) for item in klines],
        }
    except (httpx.HTTPError, ValueError) as exc:
        raise _http_error(exc)


@router.get("/api/futures/ticker24")
async def futures_ticker24(symbol: str = "BTCUSDT") -> dict[str, Any]:
    try:
        symbol = _market_symbol(symbol)
        payload = await _futures_adapter().public().ticker_24hr(symbol=symbol)
        return normalize_ticker24(payload)
    except (httpx.HTTPError, ValueError) as exc:
        raise _http_error(exc)


@router.get("/api/futures/depth")
async def futures_depth(
    symbol: str = "BTCUSDT",
    limit: int = Query(default=100, ge=5, le=1000),
) -> dict[str, Any]:
    try:
        symbol = _market_symbol(symbol)
        payload = await _futures_adapter().public().depth(
            symbol=symbol,
            limit=_market_depth_limit(limit),
        )
        return normalize_depth_snapshot(payload, symbol=symbol)
    except (httpx.HTTPError, ValueError) as exc:
        raise _http_error(exc)


@router.get("/api/futures/recent-trades")
async def futures_recent_trades(
    symbol: str = "BTCUSDT",
    limit: int = Query(default=40, ge=1, le=1000),
) -> dict[str, Any]:
    try:
        symbol = _market_symbol(symbol)
        payload = await _futures_adapter().public().agg_trades(symbol=symbol, limit=limit)
        return {
            "symbol": symbol,
            "trades": [normalize_agg_trade(item, symbol=symbol) for item in payload],
        }
    except (httpx.HTTPError, ValueError) as exc:
        raise _http_error(exc)


@router.get("/api/futures/mark-price")
async def futures_mark_price(symbol: str = "BTCUSDT") -> dict[str, Any]:
    try:
        return await _futures_adapter().mark_price(symbol=_market_symbol(symbol))
    except (httpx.HTTPError, ValueError) as exc:
        raise _http_error(exc)


@router.get("/api/futures/symbols")
async def futures_symbols(
    quote_asset: str = Query(default="USDT", alias="quoteAsset"),
    limit: int = Query(default=300, ge=1, le=2000),
) -> dict[str, Any]:
    try:
        quote_asset = _market_asset(quote_asset)
        symbols = await fetch_futures_symbols(quote_asset=quote_asset, limit=limit)
        return {"quoteAsset": quote_asset, "symbols": symbols}
    except (httpx.HTTPError, ValueError) as exc:
        raise _http_error(exc)


@router.get("/api/futures/symbol-info")
async def futures_symbol_info(symbol: str = "BTCUSDT") -> dict[str, Any]:
    try:
        symbol = _market_symbol(symbol)
        payload = await _futures_adapter().public().exchange_info()
        items = payload.get("symbols", [])
        match = next((item for item in items if item.get("symbol") == symbol), None)
        if match is None:
            raise ValueError(f"Symbol not found: {symbol}")
        return normalize_futures_symbol_rules(match)
    except (httpx.HTTPError, ValueError) as exc:
        raise _http_error(exc)


@router.get("/api/futures/funding-rate-history")
async def futures_funding_rate_history(
    symbol: str = "BTCUSDT",
    limit: int = Query(default=100, ge=1, le=1000),
) -> dict[str, Any]:
    try:
        symbol = _market_symbol(symbol)
        data = await _futures_adapter().funding_rate_history(symbol=symbol, limit=limit)
        return {"symbol": symbol, "data": data}
    except (httpx.HTTPError, ValueError) as exc:
        raise _http_error(exc)


@router.websocket("/ws/futures")
async def futures_ws(
    websocket: WebSocket,
    symbol: str = "BTCUSDT",
    interval: str = "1m",
    depth: int = 20,
    includeDepth: bool = True,
    includeKline: bool = True,
    includeTrades: bool = True,
    includeMarkPrice: bool = False,
) -> None:
    await websocket.accept()
    try:
        symbol = _market_symbol(symbol)
        if includeKline:
            _market_interval(interval)
        if includeDepth:
            _market_depth(depth)
        streams = build_futures_stream_names(
            symbol,
            interval,
            depth,
            include_depth=includeDepth,
            include_kline=includeKline,
            include_trades=includeTrades,
            include_mark_price=includeMarkPrice,
        )
    except ValueError as exc:
        await websocket.send_json({"type": "error", "message": str(exc)})
        await websocket.close(code=1008)
        return

    await websocket.send_json(
        {"type": "status", "status": "connecting", "symbol": symbol, "interval": interval}
    )

    try:
        ensure_binance_no_proxy()
        async with _api().connect_public_futures_stream(streams) as upstream:
            await websocket.send_json(
                {"type": "status", "status": "live", "symbol": symbol, "interval": interval}
            )
            while True:
                message = await upstream.recv()
                event = normalize_market_stream_message(message)
                if event:
                    await websocket.send_json(event)
                await asyncio.sleep(0)
    except WebSocketDisconnect:
        return
    except Exception as exc:
        try:
            await websocket.send_json({"type": "error", "message": str(exc)})
        except RuntimeError:
            return
        await websocket.close()


@asynccontextmanager
async def connect_public_futures_stream(streams: str):
    import websockets

    last_error = None
    for base_url in FUTURES_PUBLIC_WS_BASE_URLS:
        url = f"{base_url}?streams={streams}"
        try:
            async with websockets.connect(
                url,
                ping_interval=20,
                ping_timeout=20,
                proxy=None,
            ) as upstream:
                yield upstream
                return
        except Exception as exc:  # pragma: no cover - network fallback path
            last_error = exc
    if last_error is None:
        raise RuntimeError("No Binance futures public market stream endpoints configured.")
    raise last_error


async def fetch_futures_symbols(quote_asset: str, limit: int) -> list[dict[str, Any]]:
    gateway = _futures_adapter().public()
    payload = await gateway.exchange_info()
    ticker_payload = await gateway.ticker_24hr()
    items = payload.get("symbols", [])
    if not isinstance(items, list):
        raise ValueError("Unexpected Binance futures exchangeInfo response.")
    tickers: dict[str, dict[str, Any]] = {}
    if isinstance(ticker_payload, list):
        tickers = {
            item.get("symbol"): normalize_ticker24(item)
            for item in ticker_payload
            if isinstance(item, dict) and item.get("symbol")
        }
    symbols = [
        normalize_market_symbol_listing(
            {
                "symbol": item.get("symbol"),
                "baseAsset": item.get("baseAsset"),
                "quoteAsset": item.get("quoteAsset"),
                "status": item.get("status"),
            },
            tickers.get(item.get("symbol")),
        )
        for item in items
        if item.get("status") == "TRADING"
        and item.get("contractType") == "PERPETUAL"
        and item.get("quoteAsset") == quote_asset
    ]
    priority = {asset: index for index, asset in enumerate(MARKET_BASE_PRIORITY)}
    symbols.sort(key=lambda item: (priority.get(item["baseAsset"], 999), item["baseAsset"]))
    return symbols[:limit]
