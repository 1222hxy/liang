import asyncio
from copy import deepcopy
import hashlib
import json
import math
import re
import time
import traceback
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
from typing import Any, Literal

import httpx
from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from binance_common.errors import Error as BinanceSDKError
from binance_sdk_spot.rest_api.models import (
    NewOrderSideEnum,
    NewOrderTimeInForceEnum,
    NewOrderTypeEnum,
    OrderTestSideEnum,
    OrderTestTimeInForceEnum,
    OrderTestTypeEnum,
)

from binance_sdk_derivatives_trading_usds_futures.rest_api.models import (
    ChangeMarginTypeMarginTypeEnum,
)

from .binance_gateway import BINANCE_INTERFACE_COVERAGE
from .cli import to_jsonable
from .exchange import MarketType, TradingMode, configured_exchange_adapter
from .futures_gateway import (
    FUTURES_PUBLIC_WS_BASE_URLS,
)
from .futures_adapter import (
    normalize_futures_account as normalize_futures_account,
    normalize_futures_funding_rate as normalize_futures_funding_rate,
    normalize_futures_income as normalize_futures_income,
    normalize_futures_leverage_bracket as normalize_futures_leverage_bracket,
    normalize_futures_mark_price as normalize_futures_mark_price,
    normalize_futures_order as normalize_futures_order,
    normalize_futures_position as normalize_futures_position,
    normalize_futures_trade as normalize_futures_trade,
)
from .network import ensure_binance_no_proxy
from .risk.api import router as risk_router

APP_ROOT = Path(__file__).resolve().parent.parent
DATA_ROOT = APP_ROOT / "data"
REPORTS_ROOT = APP_ROOT / "reports"
ANALYSIS_REPORTS_ROOT = REPORTS_ROOT / "backtests"
HFT_RAW_REPORTS_ROOT = REPORTS_ROOT / "hft-raw"
BINANCE_PUBLIC_REST_BASE_URLS = (
    "https://data-api.binance.vision",
    "https://api.binance.com",
)
BINANCE_PUBLIC_WS_BASE_URLS = (
    "wss://data-stream.binance.vision/stream",
    "wss://stream.binance.com:443/stream",
    "wss://stream.binance.com:9443/stream",
)
MARKET_INTERVALS = {"1m", "5m", "15m", "1h", "4h", "1d"}
MARKET_DEPTH_LEVELS = {5, 10, 20}
MARKET_BASE_PRIORITY = [
    "BTC",
    "ETH",
    "BNB",
    "SOL",
    "XRP",
    "DOGE",
    "ADA",
    "TRX",
    "LINK",
    "AVAX",
    "DOT",
    "LTC",
    "BCH",
]
SYMBOL_RE = re.compile(r"^[A-Z0-9]{3,20}$")
ASSET_RE = re.compile(r"^[A-Z0-9]{1,20}$")
BACKTEST_TASKS: dict[str, dict[str, Any]] = {}
BACKTEST_TASK_TERMINAL_STATUSES = {"completed", "failed", "cancelled"}
BACKTEST_TASK_TTL_SECONDS = 3600
BACKTEST_TASK_MAX_COUNT = 200
PLAYGROUND_DEFAULTS_PROFILE = "playground-v1"
PLAYGROUND_DEFAULTS = {
    "spot": {
        "makerFeeRate": 0.001,
        "takerFeeRate": 0.001,
        "slippageRate": 0.0005,
        "maxDrawdownStopPercent": 0.25,
    },
    "futures": {
        "makerFeeRate": 0.0002,
        "takerFeeRate": 0.0004,
        "slippageRate": 0.0005,
        "maxDrawdownStopPercent": 0.25,
        "marginMode": "cross",
    },
}

app = FastAPI(title="Liang Trading Workbench API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:7584",
        "http://127.0.0.1:7584",
        "http://localhost:7586",
        "http://127.0.0.1:7586",
    ],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(risk_router)


class ApiError(BaseModel):
    detail: str


class OrderRequest(BaseModel):
    symbol: str = "BTCUSDT"
    side: Literal["BUY", "SELL"]
    type: Literal["MARKET", "LIMIT", "LIMIT_MAKER"] = "MARKET"
    quantity: float | None = None
    quote_order_qty: float | None = Field(default=None, alias="quoteOrderQty")
    price: float | None = None
    time_in_force: Literal["GTC", "IOC", "FOK"] | None = Field(
        default=None, alias="timeInForce"
    )
    recv_window: float = Field(default=5000, alias="recvWindow")
    confirm: bool = False
    live_confirmation: str | None = Field(default=None, alias="liveConfirmation")


class CancelAllOrdersRequest(BaseModel):
    symbol: str = "BTCUSDT"
    recv_window: float = Field(default=5000, alias="recvWindow")
    confirm: bool = False
    live_confirmation: str | None = Field(default=None, alias="liveConfirmation")


class FuturesOrderRequest(BaseModel):
    symbol: str = "BTCUSDT"
    side: Literal["BUY", "SELL"]
    position_side: Literal["BOTH", "LONG", "SHORT"] = Field(
        default="BOTH", alias="positionSide"
    )
    type: Literal[
        "MARKET",
        "LIMIT",
        "STOP",
        "STOP_MARKET",
        "TAKE_PROFIT",
        "TAKE_PROFIT_MARKET",
    ] = "MARKET"
    quantity: float | None = None
    price: float | None = None
    stop_price: float | None = Field(default=None, alias="stopPrice")
    close_position: bool = Field(default=False, alias="closePosition")
    working_type: Literal["MARK_PRICE", "CONTRACT_PRICE"] | None = Field(
        default=None, alias="workingType"
    )
    price_protect: bool = Field(default=False, alias="priceProtect")
    time_in_force: Literal["GTC", "IOC", "FOK", "GTX"] | None = Field(
        default=None, alias="timeInForce"
    )
    reduce_only: bool = Field(default=False, alias="reduceOnly")
    recv_window: int = Field(default=5000, alias="recvWindow")
    confirm: bool = False
    live_confirmation: str | None = Field(default=None, alias="liveConfirmation")


class FuturesCancelRequest(BaseModel):
    symbol: str = "BTCUSDT"
    order_id: int = Field(alias="orderId")
    recv_window: int = Field(default=5000, alias="recvWindow")
    confirm: bool = False
    live_confirmation: str | None = Field(default=None, alias="liveConfirmation")


class FuturesCancelAllRequest(BaseModel):
    symbol: str = "BTCUSDT"
    recv_window: int = Field(default=5000, alias="recvWindow")
    confirm: bool = False
    live_confirmation: str | None = Field(default=None, alias="liveConfirmation")


class FuturesLeverageRequest(BaseModel):
    symbol: str = "BTCUSDT"
    leverage: int = Field(default=20, ge=1, le=125)
    recv_window: int = Field(default=5000, alias="recvWindow")
    confirm: bool = False
    live_confirmation: str | None = Field(default=None, alias="liveConfirmation")


class FuturesMarginTypeRequest(BaseModel):
    symbol: str = "BTCUSDT"
    margin_type: Literal["ISOLATED", "CROSSED"] = Field(alias="marginType")
    recv_window: int = Field(default=5000, alias="recvWindow")
    confirm: bool = False
    live_confirmation: str | None = Field(default=None, alias="liveConfirmation")


class FuturesPositionModeRequest(BaseModel):
    dual_side_position: bool = Field(alias="dualSidePosition")
    recv_window: int = Field(default=5000, alias="recvWindow")
    confirm: bool = False
    live_confirmation: str | None = Field(default=None, alias="liveConfirmation")


class FundPoolItem(BaseModel):
    id: str
    name: str
    asset: str = "USDT"
    available: float = 0
    reserved: float = 0
    target_percent: float | None = Field(default=None, alias="targetPercent")
    note: str = ""


class FundPoolRequest(BaseModel):
    items: list[FundPoolItem] = Field(default_factory=list)


class TinyMakerRequest(BaseModel):
    data: str = "data/hft/BTCUSDT-quick-feed.npz"
    output: str = "reports/BTCUSDT-tiny-maker-web.npz"
    tick_size: float = Field(default=0.01, alias="tickSize")
    lot_size: float = Field(default=0.00001, alias="lotSize")
    maker_fee: float = Field(default=0.001, alias="makerFee")
    taker_fee: float = Field(default=0.001, alias="takerFee")
    order_qty: float = Field(default=0.0001, alias="orderQty")
    interval_ns: int = Field(default=1_000_000_000, alias="intervalNs")
    max_steps: int = Field(default=1000, alias="maxSteps")


class BacktestAnalysisGenerateRequest(BaseModel):
    symbol: str = "BTCUSDT"
    interval: Literal["1m", "5m", "15m", "1h", "4h", "1d"] = "1h"
    start_date: str = Field(default="2026-06-20", alias="startDate")
    end_date: str = Field(default="2026-06-27", alias="endDate")
    initial_capital: float = Field(default=10_000.0, alias="initialCapital")
    use_binance_data: bool = Field(default=True, alias="useBinanceData")
    strategies: list[str] = Field(default_factory=list)
    # A user-authored script strategy (initialize/handle_data .py source). When
    # present it is run instead of the preset ids in ``strategies``.
    custom_strategy: dict[str, Any] | None = Field(default=None, alias="customStrategy")


class BacktestDataPrepareRequest(BaseModel):
    symbol: str = "BTCUSDT"
    interval: Literal["1m", "5m", "15m", "1h", "4h", "1d"] = "1h"
    start_date: str = Field(default="2026-06-20", alias="startDate")
    end_date: str = Field(default="2026-06-27", alias="endDate")


class BacktestCsvUploadRequest(BaseModel):
    file_name: str = Field(default="uploaded-klines.csv", alias="fileName")
    content: str
    symbol: str = "BTCUSDT"
    interval: Literal["1m", "5m", "15m", "1h", "4h", "1d"] = "1h"
    exchange: str = "Custom"
    market_type: str = Field(default="Spot", alias="marketType")


class BacktestHftRunRequest(BaseModel):
    data: str = "data/hft/BTCUSDT-quick-feed.npz"
    symbol: str = "BTCUSDT"
    interval: str = "1m"
    strategy: Literal["aggressive-replay", "tiny-maker"] = "aggressive-replay"
    initial_capital: float = Field(default=10_000.0, alias="initialCapital")
    tick_size: float = Field(default=0.01, alias="tickSize")
    lot_size: float = Field(default=0.00001, alias="lotSize")
    maker_fee: float = Field(default=0.001, alias="makerFee")
    taker_fee: float = Field(default=0.001, alias="takerFee")
    order_qty: float = Field(default=0.0001, alias="orderQty")
    interval_ns: int = Field(default=1_000_000_000, alias="intervalNs")
    max_steps: int = Field(default=1000, alias="maxSteps")


class BacktestCreateRequest(BaseModel):
    name: str = "专业回测任务"
    config_snapshot: dict[str, Any] = Field(default_factory=dict, alias="configSnapshot")
    quick: bool = False
    defaults_profile: str | None = Field(default=None, alias="defaultsProfile")


class BarWarehouseSyncRequest(BaseModel):
    symbol: str = "BTCUSDT"
    start_time: str | int = Field(alias="startTime")
    end_time: str | int | None = Field(default=None, alias="endTime")
    market: Literal["spot", "futures"] = "spot"
    mode: Literal["increment", "backfill"] = "increment"


class L1DatasetValidateRequest(BaseModel):
    symbol: str = "BTCUSDT"
    start_ns: int | None = Field(default=None, alias="startNs")
    end_ns: int | None = Field(default=None, alias="endNs")


class L1WatchlistRequest(BaseModel):
    symbols: list[str] = Field(default_factory=list)


def _spot_adapter():
    return configured_exchange_adapter(MarketType.SPOT)


def _futures_adapter():
    return configured_exchange_adapter(MarketType.USDM_FUTURES)


@app.get("/api/health")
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


@app.get("/api/binance/coverage")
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


@app.get("/api/market/ticker")
def ticker(symbol: str = "BTCUSDT") -> dict[str, Any]:
    try:
        adapter = _spot_adapter()
        client = adapter.client(require_credentials=False)
        return adapter.response_payload(client.rest_api.ticker_price(symbol=symbol.upper()))
    except (BinanceSDKError, ValueError) as exc:
        raise _http_error(exc)


@app.get("/api/market/klines")
async def market_klines(
    symbol: str = "BTCUSDT",
    interval: str = "1m",
    limit: int = Query(default=500, ge=1, le=1000),
) -> dict[str, Any]:
    try:
        symbol = _market_symbol(symbol)
        _market_interval(interval)
        klines = await fetch_public_klines(symbol=symbol, interval=interval, limit=limit)
        return {
            "symbol": symbol,
            "interval": interval,
            "klines": [normalize_kline_row(item, symbol=symbol, interval=interval) for item in klines],
        }
    except (httpx.HTTPError, ValueError) as exc:
        raise _http_error(exc)


@app.get("/api/market/ticker24")
async def market_ticker24(symbol: str = "BTCUSDT") -> dict[str, Any]:
    try:
        symbol = _market_symbol(symbol)
        return await fetch_public_ticker24(symbol=symbol)
    except (httpx.HTTPError, ValueError) as exc:
        raise _http_error(exc)


@app.get("/api/market/symbol-info")
async def market_symbol_info(symbol: str = "BTCUSDT") -> dict[str, Any]:
    try:
        symbol = _market_symbol(symbol)
        return await fetch_public_symbol_info(symbol=symbol)
    except (httpx.HTTPError, ValueError) as exc:
        raise _http_error(exc)


@app.get("/api/market/depth")
async def market_depth_snapshot(
    symbol: str = "BTCUSDT",
    limit: int = Query(default=100, ge=5, le=1000),
) -> dict[str, Any]:
    try:
        symbol = _market_symbol(symbol)
        payload = await fetch_public_depth(symbol=symbol, limit=_market_depth_limit(limit))
        return normalize_depth_snapshot(payload, symbol=symbol)
    except (httpx.HTTPError, ValueError) as exc:
        raise _http_error(exc)


@app.get("/api/market/recent-trades")
async def market_recent_trades(
    symbol: str = "BTCUSDT",
    limit: int = Query(default=40, ge=1, le=1000),
) -> dict[str, Any]:
    try:
        symbol = _market_symbol(symbol)
        payload = await fetch_public_recent_trades(symbol=symbol, limit=limit)
        return {
            "symbol": symbol,
            "trades": [normalize_agg_trade(item, symbol=symbol) for item in payload],
        }
    except (httpx.HTTPError, ValueError) as exc:
        raise _http_error(exc)


@app.get("/api/market/symbols")
async def market_symbols(
    quote_asset: str = Query(default="USDT", alias="quoteAsset"),
    limit: int = Query(default=300, ge=1, le=2000),
) -> dict[str, Any]:
    try:
        quote_asset = _market_asset(quote_asset)
        symbols = await fetch_public_symbols(quote_asset=quote_asset, limit=limit)
        return {"quoteAsset": quote_asset, "symbols": symbols}
    except (httpx.HTTPError, ValueError) as exc:
        raise _http_error(exc)


@app.websocket("/ws/market")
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
        async with connect_public_market_stream(streams) as upstream:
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


def normalize_market_stream_message(message: str | dict[str, Any]) -> dict[str, Any] | None:
    payload = json.loads(message) if isinstance(message, str) else message
    data = payload.get("data", payload)
    event_type = data.get("e")
    if event_type is None and {"bids", "asks"}.issubset(data):
        return normalize_depth_event(data)
    if event_type == "depthUpdate" or {"b", "a"}.issubset(data):
        return normalize_depth_event(data)
    if event_type == "kline" or "k" in data:
        return normalize_kline_event(data)
    if event_type == "trade":
        return normalize_trade_event(data)
    return None


def build_market_stream_names(
    symbol: str,
    interval: str,
    depth: int,
    *,
    include_depth: bool = True,
    include_kline: bool = True,
    include_trades: bool = True,
) -> str:
    lower_symbol = symbol.lower()
    streams = []
    if include_depth:
        streams.append(f"{lower_symbol}@depth{depth}@100ms")
    if include_kline:
        streams.append(f"{lower_symbol}@kline_{interval}")
    if include_trades:
        streams.append(f"{lower_symbol}@trade")
    if not streams:
        raise ValueError("At least one market stream must be enabled.")
    return "/".join(streams)


def normalize_kline_row(
    item: list[Any],
    *,
    symbol: str,
    interval: str,
) -> dict[str, Any]:
    if len(item) < 7:
        raise ValueError("Malformed kline row.")
    return {
        "time": int(item[0]) // 1000,
        "closeTime": int(item[6]),
        "symbol": symbol,
        "interval": interval,
        "open": _float(item[1]),
        "high": _float(item[2]),
        "low": _float(item[3]),
        "close": _float(item[4]),
        "volume": _float(item[5]),
    }


def normalize_depth_event(data: dict[str, Any]) -> dict[str, Any]:
    bids = data.get("bids", data.get("b", []))
    asks = data.get("asks", data.get("a", []))
    return {
        "type": "depth",
        "symbol": data.get("s"),
        "eventTime": data.get("E"),
        "lastUpdateId": data.get("lastUpdateId", data.get("u")),
        "bids": [_price_qty(item) for item in bids],
        "asks": [_price_qty(item) for item in asks],
    }


def normalize_depth_snapshot(data: dict[str, Any], *, symbol: str) -> dict[str, Any]:
    return {
        "type": "depth",
        "symbol": symbol,
        "lastUpdateId": data.get("lastUpdateId"),
        "bids": [_price_qty(item) for item in data.get("bids", [])],
        "asks": [_price_qty(item) for item in data.get("asks", [])],
    }


def normalize_kline_event(data: dict[str, Any]) -> dict[str, Any]:
    kline = data["k"]
    return {
        "type": "kline",
        "symbol": kline.get("s", data.get("s")),
        "eventTime": data.get("E"),
        "time": int(kline["t"]) // 1000,
        "closeTime": int(kline["T"]),
        "interval": kline.get("i"),
        "open": _float(kline["o"]),
        "high": _float(kline["h"]),
        "low": _float(kline["l"]),
        "close": _float(kline["c"]),
        "volume": _float(kline["v"]),
        "isFinal": bool(kline.get("x")),
    }


def normalize_trade_event(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "trade",
        "symbol": data.get("s"),
        "eventTime": data.get("E"),
        "tradeId": data.get("t"),
        "time": data.get("T"),
        "price": _float(data["p"]),
        "quantity": _float(data["q"]),
        "isBuyerMaker": bool(data.get("m")),
    }


def normalize_agg_trade(data: dict[str, Any], *, symbol: str) -> dict[str, Any]:
    return {
        "type": "trade",
        "symbol": symbol,
        "eventTime": data.get("T"),
        "tradeId": data.get("a"),
        "time": data.get("T"),
        "price": _float(data["p"]),
        "quantity": _float(data["q"]),
        "isBuyerMaker": bool(data.get("m")),
    }


def normalize_ticker24(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "symbol": data.get("symbol"),
        "priceChangePercent": _float(data.get("priceChangePercent", 0)),
        "lastPrice": _float(data.get("lastPrice", 0)),
        "highPrice": _float(data.get("highPrice", 0)),
        "lowPrice": _float(data.get("lowPrice", 0)),
        "volume": _float(data.get("volume", 0)),
        "quoteVolume": _float(data.get("quoteVolume", 0)),
    }


def normalize_exchange_symbol(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "symbol": data["symbol"],
        "baseAsset": data["baseAsset"],
        "quoteAsset": data["quoteAsset"],
        "status": data["status"],
    }


def normalize_symbol_trading_rules(data: dict[str, Any]) -> dict[str, Any]:
    filters = {item.get("filterType"): item for item in data.get("filters", []) if isinstance(item, dict)}
    price_filter = filters.get("PRICE_FILTER", {})
    lot_size = filters.get("LOT_SIZE", {})
    market_lot_size = filters.get("MARKET_LOT_SIZE", {})
    min_notional = filters.get("MIN_NOTIONAL") or filters.get("NOTIONAL") or {}
    percent_price = filters.get("PERCENT_PRICE_BY_SIDE") or filters.get("PERCENT_PRICE") or {}
    min_notional_value = _optional_float(min_notional.get("minNotional")) or 0.0
    return {
        **normalize_exchange_symbol(data),
        "baseAssetPrecision": data.get("baseAssetPrecision"),
        "quoteAssetPrecision": data.get("quoteAssetPrecision"),
        "baseCommissionPrecision": data.get("baseCommissionPrecision"),
        "quoteCommissionPrecision": data.get("quoteCommissionPrecision"),
        "isSpotTradingAllowed": bool(data.get("isSpotTradingAllowed", True)),
        "orderTypes": data.get("orderTypes", []),
        "permissions": data.get("permissions", []),
        "priceFilter": {
            "minPrice": _optional_float(price_filter.get("minPrice")) or 0.0,
            "maxPrice": _optional_float(price_filter.get("maxPrice")) or 0.0,
            "tickSize": _optional_float(price_filter.get("tickSize")) or 0.0,
        },
        "lotSize": {
            "minQty": _optional_float(lot_size.get("minQty")) or 0.0,
            "maxQty": _optional_float(lot_size.get("maxQty")) or 0.0,
            "stepSize": _optional_float(lot_size.get("stepSize")) or 0.0,
        },
        "marketLotSize": {
            "minQty": _optional_float(market_lot_size.get("minQty")) or 0.0,
            "maxQty": _optional_float(market_lot_size.get("maxQty")) or 0.0,
            "stepSize": _optional_float(market_lot_size.get("stepSize")) or 0.0,
        },
        "notional": {
            "minNotional": min_notional_value,
            "maxNotional": _optional_float(min_notional.get("maxNotional")) or 0.0,
            "applyToMarket": bool(min_notional.get("applyToMarket", min_notional.get("applyMinToMarket", True))),
        },
        "percentPrice": percent_price,
        "rawFilters": data.get("filters", []),
    }


def normalize_market_symbol_listing(
    data: dict[str, Any],
    ticker: dict[str, Any] | None = None,
) -> dict[str, Any]:
    item = normalize_exchange_symbol(data)
    if ticker:
        item.update(
            {
                "lastPrice": ticker.get("lastPrice"),
                "priceChangePercent": ticker.get("priceChangePercent"),
                "quoteVolume": ticker.get("quoteVolume"),
            }
        )
    return item


def normalize_order_item(data: dict[str, Any]) -> dict[str, Any]:
    quantity = _optional_float(data.get("origQty", data.get("quantity")))
    executed = _optional_float(data.get("executedQty")) or 0.0
    quote_amount = _optional_float(
        data.get("cummulativeQuoteQty", data.get("cumulativeQuoteQty"))
    )
    price = _optional_float(data.get("price")) or 0.0
    amount = quote_amount if quote_amount and quote_amount > 0 else price * (quantity or 0.0)
    filled_percent = None
    if quantity and quantity > 0:
        filled_percent = min(100.0, executed / quantity * 100.0)

    return {
        "orderId": data.get("orderId"),
        "clientOrderId": data.get("clientOrderId"),
        "date": data.get("time") or data.get("updateTime") or data.get("transactTime") or data.get("workingTime"),
        "updateTime": data.get("updateTime"),
        "symbol": data.get("symbol"),
        "type": data.get("type"),
        "side": data.get("side"),
        "status": data.get("status"),
        "price": price,
        "quantity": quantity,
        "executedQuantity": executed,
        "icebergQuantity": _optional_float(data.get("icebergQty")),
        "filledPercent": filled_percent,
        "amount": amount,
        "triggerCondition": _first_present(
            data,
            ["stopPrice", "trailingDelta", "trailingTime", "strategyType"],
        ),
        "sor": bool(data.get("usedSor") or data.get("workingFloor") == "SOR"),
        "takeProfitStopLoss": _joined_present(data, ["stopPrice", "trailingDelta"]),
        "timeInForce": data.get("timeInForce"),
        "raw": data,
    }


def normalize_trade_history_item(data: dict[str, Any], *, symbol: str) -> dict[str, Any]:
    price = _optional_float(data.get("price")) or 0.0
    quantity = _optional_float(data.get("qty", data.get("quantity"))) or 0.0
    amount = _optional_float(data.get("quoteQty")) or price * quantity
    is_buyer = data.get("isBuyer")
    side = "BUY" if is_buyer is True else "SELL" if is_buyer is False else data.get("side")
    return {
        "id": data.get("id"),
        "orderId": data.get("orderId"),
        "date": data.get("time"),
        "symbol": data.get("symbol") or symbol,
        "side": side,
        "price": price,
        "quantity": quantity,
        "amount": amount,
        "commission": _optional_float(data.get("commission")),
        "commissionAsset": data.get("commissionAsset"),
        "isMaker": data.get("isMaker"),
        "raw": data,
    }


@app.get("/api/account/balances")
def balances(nonzero_only: bool = True) -> dict[str, Any]:
    try:
        adapter = _spot_adapter()
        client = adapter.client(require_credentials=True)
        account = client.rest_api.get_account(omit_zero_balances=nonzero_only).data()
        items = to_jsonable(account).get("balances", [])
        if nonzero_only:
            items = [
                item
                for item in items
                if float(item.get("free", 0)) != 0
                or float(item.get("locked", 0)) != 0
            ]
        return {"baseUrl": adapter.base_url, "mode": adapter.mode.value, "balances": items}
    except (BinanceSDKError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


@app.get("/api/orders/open")
def open_orders(symbol: str = "BTCUSDT") -> dict[str, Any]:
    try:
        symbol = _market_symbol(symbol)
        adapter = _spot_adapter()
        client = adapter.client(require_credentials=True)
        payload = adapter.response_payload(client.rest_api.get_open_orders(symbol=symbol))
        payload["data"] = [normalize_order_item(item) for item in payload.get("data", [])]
        return payload
    except (BinanceSDKError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


@app.get("/api/orders/history")
def order_history(
    symbol: str = "BTCUSDT",
    limit: int = Query(default=100, ge=1, le=1000),
) -> dict[str, Any]:
    try:
        symbol = _market_symbol(symbol)
        adapter = _spot_adapter()
        client = adapter.client(require_credentials=True)
        payload = adapter.response_payload(
            client.rest_api.all_orders(
                symbol=symbol,
                limit=limit,
                recv_window=5000,
            )
        )
        payload["data"] = [normalize_order_item(item) for item in payload.get("data", [])]
        return payload
    except (BinanceSDKError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


@app.get("/api/orders/trades")
def trade_history(
    symbol: str = "BTCUSDT",
    limit: int = Query(default=100, ge=1, le=1000),
) -> dict[str, Any]:
    try:
        symbol = _market_symbol(symbol)
        adapter = _spot_adapter()
        client = adapter.client(require_credentials=True)
        payload = adapter.response_payload(
            client.rest_api.my_trades(
                symbol=symbol,
                limit=limit,
                recv_window=5000,
            )
        )
        payload["data"] = [
            normalize_trade_history_item(item, symbol=symbol)
            for item in payload.get("data", [])
        ]
        return payload
    except (BinanceSDKError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


@app.post("/api/orders/test")
def test_order(order: OrderRequest) -> dict[str, Any]:
    try:
        adapter = _spot_adapter()
        client = adapter.client(require_credentials=True)
        return adapter.response_payload(
            client.rest_api.order_test(
                symbol=order.symbol.upper(),
                side=OrderTestSideEnum(order.side),
                type=OrderTestTypeEnum(order.type),
                time_in_force=(
                    OrderTestTimeInForceEnum(order.time_in_force)
                    if order.time_in_force
                    else None
                ),
                quantity=order.quantity,
                quote_order_qty=order.quote_order_qty,
                price=order.price,
                recv_window=order.recv_window,
            )
        )
    except (BinanceSDKError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


@app.post("/api/orders/place")
def place_order(order: OrderRequest) -> dict[str, Any]:
    if not order.confirm:
        raise HTTPException(
            status_code=400,
            detail="Order refused without confirm=true.",
        )
    try:
        adapter = _spot_adapter()
        notional = order.quote_order_qty
        if notional is None and order.quantity is not None and order.price is not None:
            notional = order.quantity * order.price
        adapter.validate_write(
            confirmation=order.live_confirmation,
            order_notional=notional,
        )
        client = adapter.client(require_credentials=True)
        return adapter.response_payload(
            client.rest_api.new_order(
                symbol=order.symbol.upper(),
                side=NewOrderSideEnum(order.side),
                type=NewOrderTypeEnum(order.type),
                time_in_force=(
                    NewOrderTimeInForceEnum(order.time_in_force)
                    if order.time_in_force
                    else None
                ),
                quantity=order.quantity,
                quote_order_qty=order.quote_order_qty,
                price=order.price,
                recv_window=order.recv_window,
            )
        )
    except (BinanceSDKError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


@app.post("/api/orders/cancel-all")
def cancel_all_orders(request: CancelAllOrdersRequest) -> dict[str, Any]:
    if not request.confirm:
        raise HTTPException(
            status_code=400,
            detail="Cancel-all refused without confirm=true.",
        )
    try:
        symbol = _market_symbol(request.symbol)
        adapter = _spot_adapter()
        adapter.validate_write(
            confirmation=request.live_confirmation,
            reduces_exposure=True,
        )
        client = adapter.client(require_credentials=True)
        return adapter.response_payload(
            client.rest_api.delete_open_orders(
                symbol=symbol,
                recv_window=request.recv_window,
            )
        )
    except (BinanceSDKError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


# ---------------------------------------------------------------------------
# USD-M Futures (合约) — public market data plus signed account/order calls
# resolved through the configured venue adapter. Hedge (dual-side) mode.
# ---------------------------------------------------------------------------


@app.get("/api/futures/klines")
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


@app.get("/api/futures/ticker24")
async def futures_ticker24(symbol: str = "BTCUSDT") -> dict[str, Any]:
    try:
        symbol = _market_symbol(symbol)
        payload = await _futures_adapter().public().ticker_24hr(symbol=symbol)
        return normalize_ticker24(payload)
    except (httpx.HTTPError, ValueError) as exc:
        raise _http_error(exc)


@app.get("/api/futures/depth")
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


@app.get("/api/futures/recent-trades")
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


@app.get("/api/futures/mark-price")
async def futures_mark_price(symbol: str = "BTCUSDT") -> dict[str, Any]:
    try:
        return await _futures_adapter().mark_price(symbol=_market_symbol(symbol))
    except (httpx.HTTPError, ValueError) as exc:
        raise _http_error(exc)


@app.get("/api/futures/symbols")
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


@app.get("/api/futures/symbol-info")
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


@app.get("/api/futures/account")
def futures_account() -> dict[str, Any]:
    try:
        return _futures_adapter().account()
    except (BinanceSDKError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


@app.get("/api/futures/positions")
def futures_positions(symbol: str | None = None) -> dict[str, Any]:
    try:
        adapter = _futures_adapter()
        positions = adapter.positions(
            symbol=_market_symbol(symbol) if symbol else None
        )
        return {
            "baseUrl": adapter.base_url,
            "mode": adapter.mode.value,
            "positions": [
                position
                for position in positions
                if float(position.get("positionAmt") or 0.0) != 0.0
            ],
        }
    except (BinanceSDKError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


@app.get("/api/futures/position-mode")
def futures_position_mode() -> dict[str, Any]:
    try:
        return _futures_adapter().position_mode()
    except (BinanceSDKError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


@app.get("/api/futures/orders/open")
def futures_open_orders(symbol: str = "BTCUSDT") -> dict[str, Any]:
    try:
        adapter = _futures_adapter()
        data = adapter.open_orders(symbol=_market_symbol(symbol))
        return {"baseUrl": adapter.base_url, "mode": adapter.mode.value, "data": data}
    except (BinanceSDKError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


@app.get("/api/futures/orders/history")
def futures_order_history(
    symbol: str = "BTCUSDT",
    limit: int = Query(default=100, ge=1, le=1000),
) -> dict[str, Any]:
    try:
        symbol = _market_symbol(symbol)
        adapter = _futures_adapter()
        return {
            "baseUrl": adapter.base_url,
            "mode": adapter.mode.value,
            "data": adapter.order_history(symbol=symbol, limit=limit),
        }
    except (BinanceSDKError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


@app.get("/api/futures/trades/history")
def futures_trade_history(
    symbol: str = "BTCUSDT",
    limit: int = Query(default=100, ge=1, le=1000),
) -> dict[str, Any]:
    try:
        adapter = _futures_adapter()
        data = adapter.trades(symbol=_market_symbol(symbol), limit=limit)
        return {"baseUrl": adapter.base_url, "mode": adapter.mode.value, "data": data}
    except (BinanceSDKError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


@app.get("/api/futures/income")
def futures_income(
    symbol: str | None = None,
    income_type: str | None = Query(default=None, alias="incomeType"),
    limit: int = Query(default=100, ge=1, le=1000),
) -> dict[str, Any]:
    try:
        adapter = _futures_adapter()
        data = adapter.income(
            symbol=_market_symbol(symbol) if symbol else None,
            income_type=income_type,
            limit=limit,
        )
        return {"baseUrl": adapter.base_url, "mode": adapter.mode.value, "data": data}
    except (BinanceSDKError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


@app.get("/api/futures/leverage-brackets")
def futures_leverage_brackets(symbol: str = "BTCUSDT") -> dict[str, Any]:
    try:
        adapter = _futures_adapter()
        data = adapter.leverage_brackets(symbol=_market_symbol(symbol))
        return {"baseUrl": adapter.base_url, "mode": adapter.mode.value, "data": data}
    except (BinanceSDKError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


@app.get("/api/futures/funding-rate-history")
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


def _futures_order_payload(order: FuturesOrderRequest) -> dict[str, Any]:
    """Build the /fapi/v1/order payload (snake_case keys) from a request DTO.

    Pure + validating so it can be unit-tested without network or credentials.
    Raises HTTPException(400) on inconsistent field combinations.
    """
    is_market = order.type in ("MARKET", "STOP_MARKET", "TAKE_PROFIT_MARKET")
    needs_trigger = order.type in (
        "STOP",
        "STOP_MARKET",
        "TAKE_PROFIT",
        "TAKE_PROFIT_MARKET",
    )

    if needs_trigger and not (order.stop_price and order.stop_price > 0):
        raise HTTPException(status_code=400, detail="Trigger order requires stopPrice.")
    if not is_market and not (order.price and order.price > 0):
        raise HTTPException(status_code=400, detail="Limit order requires price.")
    if not order.close_position and not (order.quantity and order.quantity > 0):
        raise HTTPException(status_code=400, detail="Order requires quantity.")

    payload: dict[str, Any] = {
        "symbol": _market_symbol(order.symbol),
        "side": order.side,
        "type": order.type,
        "position_side": order.position_side,
        "recv_window": order.recv_window,
    }
    if not is_market:
        payload["price"] = order.price
        payload["time_in_force"] = order.time_in_force or "GTC"
    if needs_trigger:
        payload["stop_price"] = order.stop_price
        if order.working_type:
            payload["working_type"] = order.working_type
        if order.price_protect:
            payload["price_protect"] = "true"
    if order.close_position:
        # closePosition auto-closes the whole position; quantity/reduceOnly are invalid.
        payload["close_position"] = "true"
    else:
        payload["quantity"] = order.quantity
        if order.reduce_only:
            payload["reduce_only"] = "true"
    return payload


@app.post("/api/futures/orders/place")
def futures_place_order(order: FuturesOrderRequest) -> dict[str, Any]:
    if not order.confirm:
        raise HTTPException(
            status_code=400,
            detail="Futures order refused without confirm=true.",
        )
    payload = _futures_order_payload(order)
    try:
        adapter = _futures_adapter()
        reference_price = order.price or order.stop_price
        notional = (
            order.quantity * reference_price
            if order.quantity is not None and reference_price is not None
            else None
        )
        adapter.validate_write(
            confirmation=order.live_confirmation,
            order_notional=notional,
            reduces_exposure=order.reduce_only or order.close_position,
        )
        return adapter.response_payload(
            adapter.place_order(
                payload,
                live_confirmation=order.live_confirmation,
            )
        )
    except (BinanceSDKError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


@app.post("/api/futures/orders/cancel")
def futures_cancel_order(request: FuturesCancelRequest) -> dict[str, Any]:
    if not request.confirm:
        raise HTTPException(
            status_code=400,
            detail="Futures cancel refused without confirm=true.",
        )
    try:
        adapter = _futures_adapter()
        adapter.validate_write(
            confirmation=request.live_confirmation,
            reduces_exposure=True,
        )
        return adapter.response_payload(
            adapter.cancel_order(
                symbol=_market_symbol(request.symbol),
                order_id=request.order_id,
                recv_window=request.recv_window,
                live_confirmation=request.live_confirmation,
            )
        )
    except (BinanceSDKError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


@app.post("/api/futures/orders/cancel-all")
def futures_cancel_all(request: FuturesCancelAllRequest) -> dict[str, Any]:
    if not request.confirm:
        raise HTTPException(
            status_code=400,
            detail="Futures cancel-all refused without confirm=true.",
        )
    try:
        adapter = _futures_adapter()
        adapter.validate_write(
            confirmation=request.live_confirmation,
            reduces_exposure=True,
        )
        return adapter.response_payload(
            adapter.cancel_all_orders(
                symbol=_market_symbol(request.symbol),
                recv_window=request.recv_window,
                live_confirmation=request.live_confirmation,
            )
        )
    except (BinanceSDKError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


@app.post("/api/futures/leverage")
def futures_change_leverage(request: FuturesLeverageRequest) -> dict[str, Any]:
    if not request.confirm:
        raise HTTPException(
            status_code=400,
            detail="Futures leverage change refused without confirm=true.",
        )
    try:
        adapter = _futures_adapter()
        adapter.validate_write(
            confirmation=request.live_confirmation,
            leverage=request.leverage,
            requires_order_notional=False,
        )
        return adapter.response_payload(
            adapter.change_leverage(
                symbol=_market_symbol(request.symbol),
                leverage=request.leverage,
                recv_window=request.recv_window,
                live_confirmation=request.live_confirmation,
            )
        )
    except (BinanceSDKError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


@app.post("/api/futures/margin-type")
def futures_change_margin_type(request: FuturesMarginTypeRequest) -> dict[str, Any]:
    if not request.confirm:
        raise HTTPException(
            status_code=400,
            detail="Futures margin-type change refused without confirm=true.",
        )
    try:
        adapter = _futures_adapter()
        adapter.validate_write(
            confirmation=request.live_confirmation,
            requires_order_notional=False,
        )
        return adapter.response_payload(
            adapter.change_margin_type(
                symbol=_market_symbol(request.symbol),
                margin_type=ChangeMarginTypeMarginTypeEnum(request.margin_type),
                recv_window=request.recv_window,
                live_confirmation=request.live_confirmation,
            )
        )
    except (BinanceSDKError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


@app.post("/api/futures/position-mode")
def futures_set_position_mode(request: FuturesPositionModeRequest) -> dict[str, Any]:
    if not request.confirm:
        raise HTTPException(
            status_code=400,
            detail="Futures position-mode change refused without confirm=true.",
        )
    try:
        adapter = _futures_adapter()
        adapter.validate_write(
            confirmation=request.live_confirmation,
            requires_order_notional=False,
        )
        return adapter.response_payload(
            adapter.change_position_mode(
                dual_side_position=request.dual_side_position,
                recv_window=request.recv_window,
                live_confirmation=request.live_confirmation,
            )
        )
    except (BinanceSDKError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


@app.websocket("/ws/futures")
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
        async with connect_public_futures_stream(streams) as upstream:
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


def build_futures_stream_names(
    symbol: str,
    interval: str,
    depth: int,
    *,
    include_depth: bool = True,
    include_kline: bool = True,
    include_trades: bool = True,
    include_mark_price: bool = False,
) -> str:
    lower_symbol = symbol.lower()
    streams: list[str] = []
    if include_depth:
        streams.append(f"{lower_symbol}@depth{depth}@100ms")
    if include_kline:
        streams.append(f"{lower_symbol}@kline_{interval}")
    if include_trades:
        streams.append(f"{lower_symbol}@aggTrade")
    if include_mark_price:
        streams.append(f"{lower_symbol}@markPrice@1s")
    if not streams:
        raise ValueError("At least one futures market stream must be enabled.")
    return "/".join(streams)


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


def normalize_futures_symbol_rules(data: dict[str, Any]) -> dict[str, Any]:
    filters = {item.get("filterType"): item for item in data.get("filters", []) if isinstance(item, dict)}
    price_filter = filters.get("PRICE_FILTER", {})
    lot_size = filters.get("LOT_SIZE", {})
    market_lot_size = filters.get("MARKET_LOT_SIZE", {})
    min_notional = filters.get("MIN_NOTIONAL", {})
    return {
        "symbol": data.get("symbol"),
        "baseAsset": data.get("baseAsset"),
        "quoteAsset": data.get("quoteAsset"),
        "marginAsset": data.get("marginAsset"),
        "status": data.get("status"),
        "contractType": data.get("contractType"),
        "pricePrecision": data.get("pricePrecision"),
        "quantityPrecision": data.get("quantityPrecision"),
        "baseAssetPrecision": data.get("baseAssetPrecision"),
        "quoteAssetPrecision": data.get("quotePrecision"),
        "priceFilter": {
            "minPrice": _optional_float(price_filter.get("minPrice")) or 0.0,
            "maxPrice": _optional_float(price_filter.get("maxPrice")) or 0.0,
            "tickSize": _optional_float(price_filter.get("tickSize")) or 0.0,
        },
        "lotSize": {
            "minQty": _optional_float(lot_size.get("minQty")) or 0.0,
            "maxQty": _optional_float(lot_size.get("maxQty")) or 0.0,
            "stepSize": _optional_float(lot_size.get("stepSize")) or 0.0,
        },
        "marketLotSize": {
            "minQty": _optional_float(market_lot_size.get("minQty")) or 0.0,
            "maxQty": _optional_float(market_lot_size.get("maxQty")) or 0.0,
            "stepSize": _optional_float(market_lot_size.get("stepSize")) or 0.0,
        },
        "notional": {
            "minNotional": _optional_float(min_notional.get("notional")) or 0.0,
        },
    }


@app.get("/api/fund-pool")
def get_fund_pool() -> dict[str, Any]:
    payload = _load_fund_pool()
    return _fund_pool_response(payload.get("items", []))


@app.put("/api/fund-pool")
def put_fund_pool(request: FundPoolRequest) -> dict[str, Any]:
    items = [_normalize_fund_pool_item(item) for item in request.items]
    path = _fund_pool_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"items": items}, indent=2, sort_keys=True), encoding="utf-8")
    return _fund_pool_response(items)


@app.get("/api/backtests/reports")
def reports() -> dict[str, Any]:
    REPORTS_ROOT.mkdir(parents=True, exist_ok=True)
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    files = []
    for root in [REPORTS_ROOT, DATA_ROOT / "hft"]:
        if not root.exists():
            continue
        for path in root.glob("*.npz"):
            stat = path.stat()
            files.append(
                {
                    "path": _relative_path(path),
                    "name": path.name,
                    "bytes": stat.st_size,
                    "modified": stat.st_mtime,
                    "kind": _guess_report_kind(path),
                }
            )
    return {"reports": sorted(files, key=lambda item: item["modified"], reverse=True)}


@app.get("/api/backtests/report")
def report(
    path: str = Query(...),
    kind: Literal["strategy", "bbo", "hft-data"] = "strategy",
) -> dict[str, Any]:
    target = _resolve_report_or_data(path)
    try:
        if kind == "strategy":
            from .backtest.microstructure.hftbacktest.runner import summarize_tiny_maker_output

            return summarize_tiny_maker_output(target)
        if kind == "bbo":
            from .backtest.microstructure.hftbacktest.runner import report_bbo_probe

            return report_bbo_probe(target)
        from .backtest.microstructure.hftbacktest.data import summarize_hft_npz

        return summarize_hft_npz(target)
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        raise _http_error(exc)


@app.post("/api/backtests/run-tiny-maker")
def run_tiny_maker(request: TinyMakerRequest) -> dict[str, Any]:
    raise HTTPException(status_code=410, detail="HftBacktest is archived and frozen")


@app.post("/api/backtests")
async def create_backtest(request: BacktestCreateRequest) -> dict[str, Any]:
    request = _freeze_strategy_bundle_source(request)
    request = _apply_snapshot_strategy_params(request)
    request = _freeze_backtest_source(request)
    request = _apply_playground_defaults(request)
    _validate_backtest_request(request)
    _evict_stale_backtest_tasks()
    task_id = f"bt_{uuid.uuid4().hex[:12]}"
    task: dict[str, Any] = {
        "status": "queued",
        "progress": 0,
        "message": "queued: 回测任务已创建",
        "processedBars": 0,
        "totalBars": 0,
        "createdAt": int(time.time()),
        "configSnapshotId": "",
        "reportPath": "",
        "reportFile": "",
        "events": [],
        "subscribers": set(),
    }
    if request.quick or request.defaults_profile:
        _persist_playground_attempt(task_id, request, status="queued")
    BACKTEST_TASKS[task_id] = task
    _emit_backtest_event(task, task_id, "progress", progress=0, processedBars=0, totalBars=0, message=task["message"])
    task["runner"] = asyncio.create_task(run_backtest_task(task_id=task_id, request=request))
    return {
        "backtestId": task_id,
        "configSnapshotId": task["configSnapshotId"],
        "status": task["status"],
        "progress": task["progress"],
        "reportPath": task["reportPath"],
    }


@app.post("/api/market-data/bars/sync")
async def create_bar_warehouse_sync(request: BarWarehouseSyncRequest) -> dict[str, Any]:
    symbol = _market_symbol(request.symbol)
    _evict_stale_backtest_tasks()
    task_id = f"bars_{uuid.uuid4().hex[:12]}"
    task: dict[str, Any] = {
        "kind": "bar-sync",
        "status": "queued",
        "progress": 0,
        "message": "queued: Bar 仓库同步任务已创建",
        "processedBars": 0,
        "totalBars": 0,
        "createdAt": int(time.time()),
        "configSnapshotId": "",
        "reportPath": "",
        "reportFile": "",
        "events": [],
        "subscribers": set(),
    }
    BACKTEST_TASKS[task_id] = task
    _emit_backtest_event(
        task, task_id, "progress", progress=0, processedBars=0,
        totalBars=0, message=task["message"],
    )
    task["runner"] = asyncio.create_task(
        run_bar_warehouse_sync_task(
            task_id=task_id,
            request=request.model_copy(update={"symbol": symbol}),
        )
    )
    return {
        "backtestId": task_id,
        "configSnapshotId": "",
        "status": task["status"],
        "progress": task["progress"],
        "reportPath": "",
    }


@app.post("/api/backtests/validate")
async def create_backtest_validation(request: BacktestCreateRequest) -> dict[str, Any]:
    request = _freeze_strategy_bundle_source(request)
    request = _apply_snapshot_strategy_params(request)
    request = _freeze_backtest_source(request)
    _validate_backtest_request(request)
    dataset = (request.config_snapshot or {}).get("dataset") or {}
    execution = (request.config_snapshot or {}).get("execution") or {}
    if (
        dataset.get("dataSource") == "l1-parquet"
        or execution.get("matchingMode") == "l1_observed"
    ):
        raise HTTPException(
            status_code=400,
            detail="The validation suite is bar-based; L1 observed replay does not support it yet.",
        )
    _evict_stale_backtest_tasks()
    task_id = f"btv_{uuid.uuid4().hex[:12]}"
    task: dict[str, Any] = {
        "status": "queued",
        "progress": 0,
        "message": "queued: 验证任务已创建",
        "processedBars": 0,
        "totalBars": 0,
        "createdAt": int(time.time()),
        "configSnapshotId": "",
        "reportPath": "",
        "reportFile": "",
        "events": [],
        "subscribers": set(),
    }
    BACKTEST_TASKS[task_id] = task
    _emit_backtest_event(task, task_id, "progress", progress=0, processedBars=0, totalBars=0, message=task["message"])
    task["runner"] = asyncio.create_task(run_validation_task(task_id=task_id, request=request))
    return {
        "backtestId": task_id,
        "configSnapshotId": task["configSnapshotId"],
        "status": task["status"],
        "progress": task["progress"],
        "reportPath": task["reportPath"],
    }


@app.get("/api/backtests")
def list_backtests() -> dict[str, Any]:
    return {
        "items": [
            {
                "backtestId": task_id,
                "status": task["status"],
                "progress": task["progress"],
                "message": task["message"],
                "reportPath": task.get("reportPath", ""),
                "createdAt": task["createdAt"],
            }
            for task_id, task in sorted(BACKTEST_TASKS.items(), key=lambda item: item[1]["createdAt"], reverse=True)
            if task.get("kind") != "bar-sync"
        ]
    }


@app.get("/api/backtests/{backtest_id}/status")
def backtest_status(backtest_id: str) -> dict[str, Any]:
    task = require_backtest_task(backtest_id)
    return {
        "backtestId": backtest_id,
        "status": task["status"],
        "progress": task["progress"],
        "message": task["message"],
        "processedBars": task["processedBars"],
        "totalBars": task["totalBars"],
        "reportPath": task.get("reportPath", ""),
    }


@app.get("/api/backtests/{backtest_id}/stream")
async def backtest_stream(backtest_id: str, request: Request) -> StreamingResponse:
    task = require_backtest_task(backtest_id)

    async def event_source():
        queue: asyncio.Queue = asyncio.Queue()
        subscribers: set[asyncio.Queue] = task.setdefault("subscribers", set())
        subscribers.add(queue)
        historical_events = list(task["events"])
        terminal_at_subscription = task["status"] in BACKTEST_TASK_TERMINAL_STATUSES
        try:
            for event in historical_events:
                yield _sse_frame(event)
            if terminal_at_subscription:
                return
            while True:
                if await request.is_disconnected():
                    return
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=1.0)
                except asyncio.TimeoutError:
                    if (
                        task["status"] in BACKTEST_TASK_TERMINAL_STATUSES
                        and queue.empty()
                    ):
                        return
                    continue
                yield _sse_frame(event)
                if event["type"] in ("completed", "error"):
                    return
        finally:
            subscribers.discard(queue)

    return StreamingResponse(
        event_source(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        },
    )


def _sse_frame(event: dict[str, Any]) -> str:
    return (
        f"event: {event['type']}\n"
        f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
    )


@app.get("/api/backtests/{backtest_id}/result")
def backtest_result(backtest_id: str) -> dict[str, Any]:
    from .backtest.analysis import load_analysis_report

    task = require_backtest_task(backtest_id)
    if task["status"] != "completed":
        raise HTTPException(status_code=409, detail="Backtest result is not ready.")
    report_path = task.get("reportFile")
    if not report_path:
        raise HTTPException(status_code=404, detail="Backtest report not found.")
    try:
        return load_analysis_report(Path(report_path))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise _http_error(exc)


@app.post("/api/backtests/{backtest_id}/cancel")
def cancel_backtest(backtest_id: str) -> dict[str, Any]:
    task = require_backtest_task(backtest_id)
    if task["status"] in BACKTEST_TASK_TERMINAL_STATUSES:
        raise HTTPException(status_code=409, detail=f"Backtest is already {task['status']}.")
    task["runner"].cancel()
    return {"backtestId": backtest_id, "status": task["status"]}


@app.delete("/api/backtests/{backtest_id}")
def delete_backtest(backtest_id: str) -> dict[str, Any]:
    task = require_backtest_task(backtest_id)
    if task["status"] not in BACKTEST_TASK_TERMINAL_STATUSES:
        raise HTTPException(status_code=409, detail="Cannot delete a backtest task that is still running.")
    del BACKTEST_TASKS[backtest_id]
    return {"backtestId": backtest_id, "deleted": True}


@app.get("/api/backtests/analysis/runs")
def analysis_runs(
    include_drafts: bool = Query(default=False, alias="includeDrafts"),
    strategy_path: str | None = Query(default=None, alias="strategyPath"),
) -> dict[str, Any]:
    from .backtest.analysis import ensure_mock_reports, list_analysis_reports

    ANALYSIS_REPORTS_ROOT.mkdir(parents=True, exist_ok=True)
    if not list(ANALYSIS_REPORTS_ROOT.glob("*.json")):
        ensure_mock_reports(ANALYSIS_REPORTS_ROOT)
    items = []
    for item in list_analysis_reports(ANALYSIS_REPORTS_ROOT):
        if item.get("draft") and not include_drafts:
            continue
        if strategy_path and item.get("sourcePath") != strategy_path:
            continue
        path = Path(item["path"])
        item = {**item, "path": _path_for_client(path, ANALYSIS_REPORTS_ROOT)}
        items.append(item)
    return {"runs": items}


@app.get("/api/backtests/analysis/run")
def analysis_run(path: str = Query(...)) -> dict[str, Any]:
    from .backtest.analysis import load_analysis_report

    target = _resolve_analysis_report_path(path)
    try:
        return load_analysis_report(target)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise _http_error(exc)


@app.delete("/api/backtests/analysis/run")
def delete_analysis_run(path: str = Query(...)) -> dict[str, Any]:
    target = _resolve_analysis_report_path(path)
    try:
        target.unlink()
        (target.parent / "_report_index" / f"{target.name}.index.json").unlink(missing_ok=True)
    except OSError as exc:
        raise _http_error(exc)
    return {
        "deleted": True,
        "path": _path_for_client(target, ANALYSIS_REPORTS_ROOT),
        "name": target.name,
    }


@app.post("/api/backtests/analysis/generate-sample")
def generate_analysis_sample(request: BacktestAnalysisGenerateRequest) -> dict[str, Any]:
    from .backtest.analysis import generate_analysis_bundle

    try:
        result = generate_analysis_bundle(
            symbol=_market_symbol(request.symbol),
            interval=_market_interval(request.interval),
            start_date=request.start_date,
            end_date=request.end_date,
            initial_capital=request.initial_capital,
            reports_root=ANALYSIS_REPORTS_ROOT,
            data_root=DATA_ROOT,
            use_binance_data=request.use_binance_data,
            strategies=request.strategies or None,
            custom_strategies=[request.custom_strategy] if request.custom_strategy else None,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)

    created = [{**item, "path": _path_for_client(Path(item["path"]), ANALYSIS_REPORTS_ROOT)} for item in result["created"]]
    return {**result, "created": created}


@app.get("/api/backtests/strategies")
def list_backtest_strategies() -> dict[str, Any]:
    """All selectable preset strategies (spot + futures + runtime), for the picker."""
    from .backtest.analysis import STRATEGY_PRESETS

    seen: set[str] = set()
    items: list[dict[str, Any]] = []
    for preset in STRATEGY_PRESETS:
        if preset["id"] in seen:
            continue
        seen.add(preset["id"])
        items.append({
            "id": preset["id"],
            "name": preset.get("name", preset["id"]),
            "description": preset.get("description", ""),
            "market": preset.get("market", "spot"),
            "interface": preset.get("interface", ""),
            "parameterSetId": preset.get("parameterSetId", ""),
            "parameterLabel": preset.get("parameterLabel", ""),
        })
    return {"strategies": items}


@app.get("/api/strategies/local")
def local_strategies() -> dict[str, Any]:
    from .strategy_bundles import list_strategy_descriptors

    return {"schemaVersion": 2, "strategies": list_strategy_descriptors()}


@app.get("/api/strategies/local/runs")
def local_strategy_runs(
    source_path: str | None = Query(default=None, alias="sourcePath"),
    strategy_id: str | None = Query(default=None, alias="strategyId"),
) -> dict[str, Any]:
    from .backtest.analysis import list_analysis_reports
    from .local_strategies import LocalStrategyPathError, resolve_local_strategy_path

    if bool(source_path) == bool(strategy_id):
        raise HTTPException(
            status_code=400,
            detail="Provide exactly one of sourcePath or strategyId.",
        )
    resolved_source = None
    if source_path:
        try:
            resolved_source = resolve_local_strategy_path(source_path, require_exists=False)
        except LocalStrategyPathError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    def matches(item: dict[str, Any]) -> bool:
        if strategy_id:
            return item.get("strategyId") == strategy_id
        return item.get("sourcePath") == resolved_source.name
    root = ANALYSIS_REPORTS_ROOT / "_quick_runs"
    items: list[dict[str, Any]] = []
    if root.exists():
        for path in root.glob("*.json"):
            try:
                item = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if matches(item):
                items.append(item)
    report_paths = {str(item.get("reportPath") or "") for item in items}
    for index in list_analysis_reports(ANALYSIS_REPORTS_ROOT):
        if not matches(index):
            continue
        path = Path(index["path"])
        client_path = _path_for_client(path, ANALYSIS_REPORTS_ROOT)
        if client_path in report_paths:
            continue
        created_at = index.get("createdAt") or index.get("modified")
        if isinstance(created_at, (int, float)):
            created_at = _iso_utc(int(created_at))
        items.append({
            "runId": index.get("id") or path.stem,
            "taskId": "",
            "status": "completed",
            "createdAt": created_at,
            "updatedAt": created_at,
            "runKind": index.get("runKind") or "formal",
            "draft": bool(index.get("draft", False)),
            "strategyId": index.get("strategyId") or strategy_id or "",
            "bundlePath": index.get("bundlePath") or "",
            "bundleSha256": index.get("bundleSha256") or "",
            "sourcePath": index.get("sourcePath") or "",
            "sourceSha256": index.get("sourceSha256") or "",
            "sourceMtime": index.get("sourceMtime"),
            "scenarioKey": index.get("scenarioKey") or "",
            "defaultsProfile": index.get("defaultsProfile"),
            "marketType": index.get("marketType") or "spot",
            "symbol": index.get("symbol"),
            "interval": index.get("interval"),
            "range": index.get("requestedRange") or index.get("timeRange"),
            "initialCapital": index.get("initialCapital"),
            "leverage": index.get("leverage"),
            "dataOrigin": index.get("dataOrigin") or index.get("mode"),
            "reportPath": client_path,
            "summary": {
                "initialCapital": index.get("initialCapital"),
                "finalCapital": index.get("finalCapital"),
                "totalReturn": index.get("totalReturn"),
                "maxDrawdown": index.get("maxDrawdown"),
                "tradeCount": index.get("tradeCount"),
                "sharpeRatio": index.get("sharpeRatio"),
            },
            "error": None,
        })
    normalized = [
        _normalize_local_strategy_run(
            item,
            resolved_source.name if resolved_source is not None else "",
        )
        for item in items
    ]
    normalized.sort(key=lambda item: item["createdAt"], reverse=True)
    return {"runs": normalized}


def _normalize_local_strategy_run(item: dict[str, Any], source_path: str) -> dict[str, Any]:
    def timestamp(value: Any) -> str:
        if isinstance(value, (int, float)):
            return _iso_utc(int(value))
        return str(value or "")

    def number(value: Any) -> float:
        try:
            parsed = float(value)
        except (TypeError, ValueError, OverflowError):
            return 0.0
        return parsed if math.isfinite(parsed) else 0.0

    value = dict(item)
    created_at = timestamp(value.get("createdAt"))
    raw_range = value.get("range")
    run_range = raw_range if isinstance(raw_range, dict) else {}
    value.update({
        "runId": str(value.get("runId") or value.get("taskId") or ""),
        "taskId": str(value.get("taskId") or ""),
        "status": str(value.get("status") or "completed"),
        "createdAt": created_at,
        "updatedAt": timestamp(value.get("updatedAt") or created_at),
        "runKind": str(value.get("runKind") or "formal"),
        "draft": bool(value.get("draft", False)),
        "sourcePath": source_path,
        "sourceSha256": str(value.get("sourceSha256") or ""),
        "strategyId": str(value.get("strategyId") or ""),
        "bundlePath": str(value.get("bundlePath") or ""),
        "bundleSha256": str(value.get("bundleSha256") or value.get("sourceSha256") or ""),
        "scenarioKey": str(value.get("scenarioKey") or ""),
        "marketType": str(value.get("marketType") or "spot"),
        "symbol": str(value.get("symbol") or ""),
        "interval": str(value.get("interval") or ""),
        "range": {
            "start": str(run_range.get("start") or ""),
            "end": str(run_range.get("end") or ""),
        },
        "initialCapital": number(value.get("initialCapital")),
    })
    return value


@app.get("/api/backtests/playground/defaults")
def playground_defaults(market: Literal["spot", "futures"] = "spot") -> dict[str, Any]:
    defaults = PLAYGROUND_DEFAULTS[market]
    return {
        "profile": PLAYGROUND_DEFAULTS_PROFILE,
        "market": market,
        "intervals": ["1m", "5m", "15m", "1h", "4h", "1d"],
        "execution": {
            "matchingMode": "bar",
            "signalPriceModel": "current_close",
            "fillPriceModel": "next_open",
            "executionDelayBars": 1,
            "orderType": "market",
        },
        "cost": {
            "makerFeeRate": defaults["makerFeeRate"],
            "takerFeeRate": defaults["takerFeeRate"],
            "buySlippageRate": defaults["slippageRate"],
            "sellSlippageRate": defaults["slippageRate"],
        },
        "risk": {"maxDrawdownStopPercent": defaults["maxDrawdownStopPercent"]},
        "futures": (
            {"defaultLeverage": 1, "minLeverage": 1, "maxLeverage": 125,
             "marginMode": defaults["marginMode"], "fundingModelled": True,
             "liquidationModelled": True}
            if market == "futures" else None
        ),
    }


@app.get("/api/backtests/analysis/datasets")
def analysis_datasets() -> dict[str, Any]:
    from .backtest.analysis import dataset_inventory

    inventory = dataset_inventory(DATA_ROOT)
    client_inventory = _client_dataset_inventory(inventory)
    return {
        "datasets": [
            *client_inventory["warehouseBars"],
            *client_inventory["csvKlines"],
            *client_inventory["binanceKlines"],
            *client_inventory["l1Datasets"],
        ],
        "inventory": client_inventory,
    }


@app.get("/api/market-data/l1/datasets")
def l1_datasets() -> dict[str, Any]:
    from .marketdata.l1 import inventory_l1_datasets, inventory_l1_features

    try:
        root = DATA_ROOT / "l1"
        items = [*inventory_l1_datasets(root), *inventory_l1_features(root)]
        return {"datasets": _client_dataset_inventory({"l1Datasets": items})["l1Datasets"]}
    except (OSError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


@app.post("/api/market-data/l1/validate")
def validate_l1_data(request: L1DatasetValidateRequest) -> dict[str, Any]:
    from .marketdata.l1 import validate_l1_dataset

    try:
        return validate_l1_dataset(
            DATA_ROOT / "l1",
            symbol=_market_symbol(request.symbol),
            start_ns=request.start_ns,
            end_ns=request.end_ns,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


@app.get("/api/market-data/l1/collector")
async def l1_collector_status() -> dict[str, Any]:
    return await _collector_request("GET", "/status")


@app.put("/api/market-data/l1/collector/watchlist")
async def update_l1_collector_watchlist(request: L1WatchlistRequest) -> dict[str, Any]:
    symbols = [_market_symbol(symbol) for symbol in request.symbols]
    return await _collector_request("PUT", "/watchlist", json_payload={"symbols": symbols})


@app.post("/api/backtests/analysis/upload-csv")
def analysis_upload_csv(request: BacktestCsvUploadRequest) -> dict[str, Any]:
    from .backtest.analysis import dataset_inventory, import_csv_klines

    try:
        result = import_csv_klines(
            file_name=request.file_name,
            content=request.content,
            symbol=_market_symbol(request.symbol),
            interval=_market_interval(request.interval),
            exchange=request.exchange,
            market_type=request.market_type,
            data_root=DATA_ROOT,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)

    inventory = dataset_inventory(DATA_ROOT)
    client_inventory = _client_dataset_inventory(inventory)
    dataset = {**result["dataset"], "path": _path_for_client(Path(result["dataset"]["path"]), DATA_ROOT)}
    return {
        **result,
        "dataset": dataset,
        "inventory": client_inventory,
    }


@app.post("/api/backtests/analysis/prepare-data")
def analysis_prepare_data(request: BacktestDataPrepareRequest) -> dict[str, Any]:
    from .backtest.analysis import dataset_inventory, prepare_binance_klines

    try:
        result = prepare_binance_klines(
            symbol=_market_symbol(request.symbol),
            interval=_market_interval(request.interval),
            start_date=request.start_date,
            end_date=request.end_date,
            data_root=DATA_ROOT,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)

    files = [{**item, "path": _path_for_client(Path(item["path"]), DATA_ROOT)} for item in result["files"]]
    inventory = dataset_inventory(DATA_ROOT)
    client_inventory = _client_dataset_inventory(inventory)
    return {
        **result,
        "files": files,
        "inventory": client_inventory,
    }


@app.post("/api/backtests/analysis/run-hft")
def analysis_run_hft(request: BacktestHftRunRequest) -> dict[str, Any]:
    raise HTTPException(status_code=410, detail="HftBacktest is archived and frozen")


@app.get("/api/backtests/analysis/export")
def export_analysis(
    path: str = Query(...),
    format: Literal["json", "csv"] = "json",
) -> Response:
    from .backtest.analysis import export_trades_csv, load_analysis_report

    target = _resolve_analysis_report_path(path)
    try:
        report = load_analysis_report(target)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise _http_error(exc)

    if format == "csv":
        payload = export_trades_csv(report)
        filename = f"{target.stem}-trades.csv"
        return Response(
            content=payload,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    return Response(
        content=json.dumps(report, indent=2),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{target.stem}.json"'},
    )


def _emit_backtest_event(task: dict[str, Any], task_id: str, event_type: str, **payload: Any) -> None:
    event = {
        "type": event_type,
        "backtestId": task_id,
        "timestamp": _iso_utc(int(time.time())),
        **payload,
    }
    events = task["events"]
    if event_type == "progress" and events and events[-1].get("type") == "progress":
        events[-1] = event
    else:
        events.append(event)
    for queue in tuple(task.setdefault("subscribers", set())):
        queue.put_nowait(event)


async def run_backtest_task(*, task_id: str, request: BacktestCreateRequest) -> None:
    from .backtest.analysis import (
        generate_analysis_bundle,
        load_analysis_report,
        write_analysis_report,
    )

    task = BACKTEST_TASKS[task_id]
    snapshot = request.config_snapshot or {}
    strategy_snapshot = snapshot.get("strategy") or {}
    dataset_snapshot = snapshot.get("dataset") or {}
    execution_snapshot = snapshot.get("execution") or {}
    capital_snapshot = snapshot.get("capital") or {}
    strategy_id = str(strategy_snapshot.get("strategyId") or "trend-follow")
    strategies = [strategy_id] if strategy_id not in {"all", ""} else None
    # A script strategy carries its .py source in the snapshot (fresh run or a
    # rerun of a saved script report). Route it as a custom strategy, bypassing
    # the preset registry — same streaming path as presets.
    strategy_params = strategy_snapshot.get("params") or {}
    script_source = strategy_params.get("sourceCode") or strategy_snapshot.get("sourceCode")
    bundle_snapshot = strategy_snapshot.get("bundleSnapshot")
    custom_strategies = None
    if bundle_snapshot and strategy_snapshot.get("interface") == "ctx-v1":
        custom_strategies = [{
            "id": strategy_id,
            "name": strategy_snapshot.get("strategyName") or strategy_id,
            "description": strategy_snapshot.get("description") or "ctx-v1 Strategy Bundle",
            "interface": "ctx-v1",
            "market": strategy_snapshot.get("market") or "futures",
            "parameters": strategy_snapshot.get("engineParams") or {},
            "ctxParams": strategy_params,
            "bundleSnapshot": bundle_snapshot,
        }]
        strategies = None
    elif script_source:
        custom_strategies = [{
            "id": strategy_id if strategy_id not in {"all", ""} else "script-strategy",
            "name": strategy_snapshot.get("strategyName") or "脚本策略",
            "sourceCode": script_source,
            "parameters": strategy_params,
            "market": strategy_params.get("market") or strategy_snapshot.get("market") or "futures",
        }]
        strategies = None
    symbol = _market_symbol(str(dataset_snapshot.get("symbol") or "BTCUSDT"))
    raw_interval = str(dataset_snapshot.get("timeframe") or dataset_snapshot.get("interval") or "1h")
    interval = "1m" if raw_interval == "tick" else _market_interval(raw_interval)
    start_date = _date_only(dataset_snapshot.get("startTime") or dataset_snapshot.get("dataStartTime") or "2026-06-20")
    end_date = _date_only(dataset_snapshot.get("endTime") or dataset_snapshot.get("dataEndTime") or "2026-06-27")
    data_source = str(dataset_snapshot.get("dataSource") or "mock")
    is_l1_replay = (
        data_source == "l1-parquet"
        or execution_snapshot.get("matchingMode") == "l1_observed"
    )
    initial_capital = float(capital_snapshot.get("initialBalance") or 10_000.0)

    def update_task(**fields: Any) -> None:
        task.update(fields)

    try:
        update_task(status="loading", message=f"loading: 正在加载 {symbol} {interval} 行情数据")
        _emit_backtest_event(
            task,
            task_id,
            "log",
            level="info",
            message=f"Loading dataset: {symbol} {interval}",
        )

        # Real per-bar progress: the engine (running in a worker thread) calls
        # on_progress ~100 times; we bounce each onto the event loop thread to
        # push a real SSE progress event. 10%..90% maps to the bar sweep.
        loop = asyncio.get_running_loop()

        def _emit_progress(done: int, total: int) -> None:
            pct = 10 + int(80 * done / max(total, 1))
            update_task(status="simulating", progress=pct, processedBars=done,
                        totalBars=total, message=f"simulating: 回放 {done}/{total} 根 K 线")
            _emit_backtest_event(task, task_id, "progress", progress=pct,
                                 processedBars=done, totalBars=total,
                                 message=f"simulating: 回放 {done}/{total} 根 K 线")

        def on_progress(done: int, total: int) -> None:
            loop.call_soon_threadsafe(_emit_progress, done, total)

        if is_l1_replay:
            from .backtest.analysis import generate_l1_analysis_bundle

            data_path_value = str(
                dataset_snapshot.get("dataPath")
                or dataset_snapshot.get("datasetId")
                or ""
            )
            if not data_path_value:
                raise ValueError("L1 replay requires dataset.dataPath")
            data_path = _resolve_data_path(data_path_value)
            if dataset_snapshot.get("startNs") is not None and dataset_snapshot.get("endNs") is not None:
                start_ns = int(dataset_snapshot["startNs"])
                end_ns = int(dataset_snapshot["endNs"])
            else:
                start_ns, end_ns = _utc_date_range_ns(start_date, end_date)
            result = await asyncio.to_thread(
                generate_l1_analysis_bundle,
                dataset_path=data_path,
                symbol=symbol,
                strategy_snapshot=strategy_snapshot,
                initial_capital=initial_capital,
                reports_root=ANALYSIS_REPORTS_ROOT,
                start_ns=start_ns,
                end_ns=end_ns,
                execution_snapshot=execution_snapshot,
                cost_snapshot=snapshot.get("cost") or {},
                allow_incomplete_data=bool(dataset_snapshot.get("allowIncompleteData", False)),
                on_progress=on_progress,
            )
        else:
            requested_universe = (
                dataset_snapshot.get("symbols")
                or dataset_snapshot.get("universe")
                or strategy_params.get("universe")
            )
            local_data_path = None
            if data_source == "local-kline":
                data_path_value = str(dataset_snapshot.get("dataPath") or dataset_snapshot.get("datasetId") or "")
                if not data_path_value:
                    raise ValueError("Local K-line replay requires dataset.dataPath")
                local_data_path = _resolve_data_path(data_path_value)
            report_metadata = None
            if request.quick or request.defaults_profile:
                playground = snapshot.get("playground") or {}
                report_metadata = {
                    "draft": bool(request.quick),
                    "runKind": playground.get("runKind") or ("quick-test" if request.quick else "formal"),
                    "strategyId": strategy_snapshot.get("strategyId"),
                    "sourceKind": strategy_snapshot.get("sourceKind"),
                    "interface": strategy_snapshot.get("interface"),
                    "bundlePath": strategy_snapshot.get("bundlePath"),
                    "bundleSha256": strategy_snapshot.get("bundleSha256"),
                    "bundleHashAlgorithm": (
                        strategy_snapshot.get("bundleSnapshot") or {}
                    ).get("hashAlgorithm"),
                    "sourcePath": strategy_params.get("sourcePath"),
                    "sourceSha256": strategy_params.get("sourceSha256"),
                    "sourceMtime": strategy_params.get("sourceMtime"),
                    "defaultsProfile": request.defaults_profile,
                    "scenarioKey": playground.get("scenarioKey"),
                    "playground": playground,
                }
            result = await asyncio.to_thread(
                generate_analysis_bundle,
                symbol=symbol,
                interval=interval,
                start_date=start_date,
                end_date=end_date,
                initial_capital=initial_capital,
                reports_root=ANALYSIS_REPORTS_ROOT,
                data_root=DATA_ROOT,
                use_binance_data=data_source == "binance-download",
                use_warehouse_data=data_source == "warehouse",
                local_data_path=local_data_path,
                strategies=strategies,
                custom_strategies=custom_strategies,
                universe=requested_universe,
                on_progress=on_progress,
                strict_warehouse=bool(request.defaults_profile),
                report_metadata=report_metadata,
                strategy_overrides=(
                    strategy_snapshot.get("engineParams") or strategy_params
                ),
            )
        created = result["created"]
        if not created:
            raise ValueError("Backtest did not create any report.")
        report_file = Path(created[0]["path"])
        report = await asyncio.to_thread(load_analysis_report, report_file)
        if strategy_snapshot.get("interface") == "ctx-v1":
            report.setdefault("configSnapshot", {})["strategy"] = deepcopy(strategy_snapshot)
            await asyncio.to_thread(write_analysis_report, report_file, report)
        total_bars = len(report.get("series", {}).get("price") or [])
        report_path = _path_for_client(report_file, ANALYSIS_REPORTS_ROOT)

        update_task(
            status="finalizing",
            progress=95,
            processedBars=total_bars,
            totalBars=total_bars,
            message="finalizing: 正在生成报告与指标",
        )
        _emit_backtest_event(
            task,
            task_id,
            "progress",
            progress=95,
            processedBars=total_bars,
            totalBars=total_bars,
            message="finalizing: 正在生成报告与指标",
        )
        _emit_backtest_event(
            task,
            task_id,
            "log",
            level="info",
            message=f"Data quality check passed: {report['configSnapshot']['dataset']['dataQualityScore']:.1f}%",
        )
        _emit_backtest_event(
            task,
            task_id,
            "log",
            level="info",
            message=f"Strategy snapshot locked: {report['configSnapshot']['id']}",
        )
        _emit_backtest_event(
            task,
            task_id,
            "log",
            level="info",
            message=(
                "Cost model enabled: "
                f"fees {report['summary']['fees']:.6f}, slippage {report['summary']['slippage']:.6f}"
            ),
        )
        for trade in report.get("trades") or []:
            direction = str(trade.get("direction") or "LONG").upper()
            _emit_backtest_event(
                task,
                task_id,
                "trade",
                side="sell" if direction == "SHORT" else "buy",
                symbol=str(trade.get("symbol") or symbol).upper(),
                quantity=trade.get("quantity", 0.0),
                signalPrice=trade.get("entryPrice", 0.0),
                fillPrice=trade.get("entryPrice", 0.0),
                fee=round(float(trade.get("fees", 0.0)) / 2, 6),
                slippageCost=round(float(trade.get("slippage", 0.0)) / 2, 6),
            )
        _emit_backtest_event(
            task,
            task_id,
            "metric",
            equity=report["summary"]["finalCapital"],
            returnPercent=report["summary"]["totalReturn"],
            maxDrawdownPercent=report["summary"]["maxDrawdown"],
            totalTrades=report["summary"]["tradeCount"],
            totalFees=report["summary"]["fees"],
            totalSlippageCost=report["summary"]["slippage"],
            costToProfitRatio=report["summary"]["costToProfitRatio"],
        )
        update_task(
            status="completed",
            progress=100,
            processedBars=total_bars,
            totalBars=total_bars,
            message="completed: 回测报告已生成",
            configSnapshotId=report["configSnapshot"]["id"],
            reportPath=report_path,
            reportFile=str(report_file),
        )
        if request.quick or request.defaults_profile:
            _safe_persist_playground_attempt(
                task, task_id, request, status="completed", report=report,
                report_path=report_path,
            )
        _emit_backtest_event(
            task,
            task_id,
            "progress",
            progress=100,
            processedBars=total_bars,
            totalBars=total_bars,
            message="completed: 回测报告已生成",
        )
        _emit_backtest_event(
            task,
            task_id,
            "completed",
            reportId=report["reportId"],
            reportPath=report_path,
        )
    except asyncio.CancelledError:
        update_task(status="cancelled", message="cancelled: 回测任务已取消")
        _emit_backtest_event(task, task_id, "log", level="warning", message="Backtest cancelled")
        _emit_backtest_event(task, task_id, "error", message="Backtest cancelled")
        if request.quick or request.defaults_profile:
            _safe_persist_playground_attempt(task, task_id, request, status="cancelled")
        raise
    except Exception as exc:  # noqa: BLE001 - any failure must resolve the task, never hang it
        error = _playground_error_payload(exc)
        message = f"{error['errorType']}: {error['message']}"
        update_task(status="failed", progress=0, message=message)
        _emit_backtest_event(task, task_id, "log", level="error", message=message)
        _emit_backtest_event(task, task_id, "error", **error)
        if request.quick or request.defaults_profile:
            _safe_persist_playground_attempt(task, task_id, request, status="failed", error=error)


async def run_bar_warehouse_sync_task(
    *, task_id: str, request: BarWarehouseSyncRequest
) -> None:
    from .backtest.bar_collector import backfill, on_demand
    from .backtest.warehouse import timestamp_seconds

    task = BACKTEST_TASKS[task_id]
    try:
        start_time = timestamp_seconds(request.start_time)
        if request.end_time is None:
            end_time = int(time.time()) // 60 * 60 - 60
        else:
            end_time = timestamp_seconds(request.end_time)
            if isinstance(request.end_time, str) and len(request.end_time.strip()) == 10:
                end_time += 86400 - 60
        expected_bars = max(0, (end_time - start_time) // 60 + 1)
        task.update(
            status="loading",
            progress=10,
            processedBars=0,
            totalBars=expected_bars,
            message="loading: 正在检查仓库覆盖与缺口",
        )
        _emit_backtest_event(
            task, task_id, "progress", progress=10, processedBars=0,
            totalBars=expected_bars,
            message=task["message"],
        )
        loop = asyncio.get_running_loop()
        last_progress_bucket = -1

        def emit_collection_progress(done: int, total: int) -> None:
            nonlocal last_progress_bucket
            effective_total = total or expected_bars
            ratio = done / max(effective_total, 1)
            progress = min(90, 10 + int(80 * ratio))
            bucket = progress // 5
            if bucket <= last_progress_bucket:
                return
            last_progress_bucket = bucket
            message = f"loading: 已处理 {done}/{effective_total} 根 1min Bar"
            task.update(
                status="loading", progress=progress, processedBars=done,
                totalBars=effective_total, message=message,
            )
            _emit_backtest_event(
                task, task_id, "progress", progress=progress,
                processedBars=done, totalBars=effective_total, message=message,
            )

        def on_progress(done: int, total: int) -> None:
            loop.call_soon_threadsafe(emit_collection_progress, done, total)

        if request.mode == "backfill":
            result = await asyncio.to_thread(
                backfill,
                request.symbol,
                start_time,
                end_time,
                root=DATA_ROOT / "bars",
                download_root=DATA_ROOT / "binance" / "klines",
                market=request.market,
                on_progress=on_progress,
            )
        else:
            result = await asyncio.to_thread(
                on_demand,
                request.symbol,
                start_time,
                end_time,
                root=DATA_ROOT / "bars",
                market=request.market,
                on_progress=on_progress,
            )
        written = int(result.get("writtenRows", 0))
        missing = result.get("missingRanges") or []
        status = "completed" if not missing else "failed"
        message = (
            f"completed: 已写入 {written} 根 1min Bar"
            if not missing
            else f"Bar 仓库仍有缺口: {missing}"
        )
        task.update(
            status=status,
            progress=100 if status == "completed" else 0,
            processedBars=written if status == "completed" else task["processedBars"],
            totalBars=written if status == "completed" else expected_bars,
            message=message,
            barResult=result,
        )
        _emit_backtest_event(
            task, task_id, "completed" if status == "completed" else "error",
            message=message, result=result,
        )
    except asyncio.CancelledError:
        task.update(status="cancelled", message="cancelled: Bar 仓库同步已取消")
        _emit_backtest_event(task, task_id, "error", message=task["message"])
        raise
    except Exception as exc:  # noqa: BLE001 - task failures must become terminal events
        message = f"{type(exc).__name__}: {exc}"
        task.update(status="failed", progress=0, message=message)
        _emit_backtest_event(task, task_id, "error", message=message)


async def run_validation_task(*, task_id: str, request: BacktestCreateRequest) -> None:
    from .backtest.analysis import (
        generate_validation_bundle,
        load_analysis_report,
        write_analysis_report,
    )

    task = BACKTEST_TASKS[task_id]
    snapshot = request.config_snapshot or {}
    strategy_snapshot = snapshot.get("strategy") or {}
    dataset_snapshot = snapshot.get("dataset") or {}
    capital_snapshot = snapshot.get("capital") or {}
    validation_snapshot = snapshot.get("validation") or {}
    strategy_id = str(strategy_snapshot.get("strategyId") or "trend-follow")
    strategies = [strategy_id] if strategy_id not in {"all", ""} else None
    strategy_params = strategy_snapshot.get("params") or {}
    script_source = strategy_params.get("sourceCode") or strategy_snapshot.get("sourceCode")
    bundle_snapshot = strategy_snapshot.get("bundleSnapshot")
    custom_strategies = None
    if bundle_snapshot and strategy_snapshot.get("interface") == "ctx-v1":
        custom_strategies = [{
            "id": strategy_id,
            "name": strategy_snapshot.get("strategyName") or strategy_id,
            "description": strategy_snapshot.get("description") or "ctx-v1 Strategy Bundle",
            "interface": "ctx-v1",
            "market": strategy_snapshot.get("market") or "futures",
            "parameters": strategy_snapshot.get("engineParams") or {},
            "ctxParams": strategy_params,
            "bundleSnapshot": bundle_snapshot,
        }]
        strategies = None
    elif script_source:
        custom_strategies = [{
            "id": strategy_id if strategy_id not in {"all", ""} else "script-strategy",
            "name": strategy_snapshot.get("strategyName") or "脚本策略",
            "sourceCode": script_source,
            "parameters": strategy_params,
            "market": strategy_params.get("market") or strategy_snapshot.get("market") or "futures",
        }]
        strategies = None

    symbol = _market_symbol(str(dataset_snapshot.get("symbol") or "BTCUSDT"))
    interval = _market_interval(str(dataset_snapshot.get("timeframe") or dataset_snapshot.get("interval") or "1h"))
    start_date = _date_only(dataset_snapshot.get("startTime") or dataset_snapshot.get("dataStartTime") or "2026-06-20")
    end_date = _date_only(dataset_snapshot.get("endTime") or dataset_snapshot.get("dataEndTime") or "2026-06-27")
    data_source = str(dataset_snapshot.get("dataSource") or "mock")
    initial_capital = float(capital_snapshot.get("initialBalance") or 10_000.0)
    requested_universe = (
        dataset_snapshot.get("symbols")
        or dataset_snapshot.get("universe")
        or strategy_params.get("universe")
    )
    local_data_path = None
    if data_source == "local-kline":
        data_path_value = str(dataset_snapshot.get("dataPath") or dataset_snapshot.get("datasetId") or "")
        if not data_path_value:
            raise ValueError("Local K-line replay requires dataset.dataPath")
        local_data_path = _resolve_data_path(data_path_value)

    def update_task(**fields: Any) -> None:
        task.update(fields)

    try:
        update_task(status="loading", message=f"loading: 正在加载 {symbol} {interval} 验证数据")
        _emit_backtest_event(task, task_id, "log", level="info", message=f"Loading validation dataset: {symbol} {interval}")

        loop = asyncio.get_running_loop()
        last_validation_phase = ""
        last_validation_progress = -1

        def _emit_validation_phase(phase: str, pct: int) -> None:
            nonlocal last_validation_phase, last_validation_progress
            if pct <= last_validation_progress:
                return
            phase_changed = phase != last_validation_phase
            last_validation_phase = phase
            last_validation_progress = pct
            phase_label = {
                "costSensitivity": "成本敏感性",
                "walkForward": "Walk-forward",
                "paramSensitivity": "参数敏感性",
                "monteCarlo": "Monte Carlo",
                "overfitting": "过拟合分析",
                "complete": "报告整理",
            }.get(phase, phase)
            message = f"validating: {phase_label} ({pct}%)"
            update_task(
                status="validating",
                progress=pct,
                message=message,
            )
            if phase_changed:
                _emit_backtest_event(
                    task, task_id, "log", level="info",
                    message=f"Validation phase: {phase_label}",
                )
            _emit_backtest_event(
                task,
                task_id,
                "progress",
                progress=pct,
                processedBars=task.get("processedBars", 0),
                totalBars=task.get("totalBars", 0),
                message=message,
            )

        def on_validation_progress(phase: str, pct: int) -> None:
            loop.call_soon_threadsafe(_emit_validation_phase, phase, pct)

        result = await asyncio.to_thread(
            generate_validation_bundle,
            symbol=symbol,
            interval=interval,
            start_date=start_date,
            end_date=end_date,
            initial_capital=initial_capital,
            reports_root=ANALYSIS_REPORTS_ROOT,
            data_root=DATA_ROOT,
            use_binance_data=data_source == "binance-download",
            use_warehouse_data=data_source == "warehouse",
            local_data_path=local_data_path,
            strategies=strategies,
            custom_strategies=custom_strategies,
            universe=requested_universe,
            validation_config=validation_snapshot,
            on_progress=on_validation_progress,
            strategy_overrides=(strategy_snapshot.get("engineParams") or strategy_params),
        )
        created = result["created"]
        if not created:
            raise ValueError("Validation did not create any report.")
        report_file = Path(created[0]["path"])
        report = await asyncio.to_thread(load_analysis_report, report_file)
        if strategy_snapshot.get("interface") == "ctx-v1":
            report.setdefault("configSnapshot", {})["strategy"] = deepcopy(strategy_snapshot)
            await asyncio.to_thread(write_analysis_report, report_file, report)
        total_bars = len(report.get("series", {}).get("price") or [])
        validation = report.get("validation") or {}
        overfitting = validation.get("overfitting") or {}
        report_path = _path_for_client(report_file, ANALYSIS_REPORTS_ROOT)

        _emit_backtest_event(
            task,
            task_id,
            "metric",
            equity=report["summary"]["finalCapital"],
            returnPercent=report["summary"]["totalReturn"],
            maxDrawdownPercent=report["summary"]["maxDrawdown"],
            totalTrades=report["summary"]["tradeCount"],
            pbo=overfitting.get("pbo"),
            deflatedSharpe=overfitting.get("deflatedSharpe"),
        )
        update_task(
            status="completed",
            progress=100,
            processedBars=total_bars,
            totalBars=total_bars,
            message="completed: 验证报告已生成",
            configSnapshotId=report["configSnapshot"]["id"],
            reportPath=report_path,
            reportFile=str(report_file),
        )
        _emit_backtest_event(
            task,
            task_id,
            "progress",
            progress=100,
            processedBars=total_bars,
            totalBars=total_bars,
            message="completed: 验证报告已生成",
        )
        _emit_backtest_event(task, task_id, "completed", reportId=report["reportId"], reportPath=report_path)
    except asyncio.CancelledError:
        update_task(status="cancelled", message="cancelled: 验证任务已取消")
        _emit_backtest_event(task, task_id, "log", level="warning", message="Validation cancelled")
        _emit_backtest_event(task, task_id, "error", message="Validation cancelled")
        raise
    except Exception as exc:  # noqa: BLE001 - any failure must resolve the task, never hang it
        message = f"{type(exc).__name__}: {exc}"
        update_task(status="failed", progress=0, message=message)
        _emit_backtest_event(task, task_id, "log", level="error", message=message)
        _emit_backtest_event(task, task_id, "error", message=message)


def require_backtest_task(backtest_id: str) -> dict[str, Any]:
    task = BACKTEST_TASKS.get(backtest_id)
    if not task:
        raise HTTPException(status_code=404, detail="Backtest task not found.")
    return task


def _evict_stale_backtest_tasks() -> None:
    now = int(time.time())
    for task_id, task in list(BACKTEST_TASKS.items()):
        if task["status"] in BACKTEST_TASK_TERMINAL_STATUSES and now - task["createdAt"] > BACKTEST_TASK_TTL_SECONDS:
            del BACKTEST_TASKS[task_id]

    overflow = len(BACKTEST_TASKS) - BACKTEST_TASK_MAX_COUNT
    if overflow <= 0:
        return
    terminal_tasks = sorted(
        (item for item in BACKTEST_TASKS.items() if item[1]["status"] in BACKTEST_TASK_TERMINAL_STATUSES),
        key=lambda item: item[1]["createdAt"],
    )
    for task_id, _task in terminal_tasks[:overflow]:
        del BACKTEST_TASKS[task_id]


def _apply_playground_defaults(request: BacktestCreateRequest) -> BacktestCreateRequest:
    if not request.quick and request.defaults_profile is None:
        return request.model_copy(deep=True)
    if request.defaults_profile not in {None, PLAYGROUND_DEFAULTS_PROFILE}:
        raise HTTPException(status_code=400, detail="Unknown Playground defaults profile.")

    snapshot = deepcopy(request.config_snapshot or {})
    strategy = dict(snapshot.get("strategy") or {})
    params = dict(strategy.get("params") or {})
    dataset = dict(snapshot.get("dataset") or {})
    capital = dict(snapshot.get("capital") or {})
    market = str(dataset.get("marketType") or "spot").strip().lower()
    if market not in PLAYGROUND_DEFAULTS:
        raise HTTPException(status_code=400, detail="dataset.marketType must be spot or futures.")
    symbol = _market_symbol(str(dataset.get("symbol") or ""))
    interval = _market_interval(str(dataset.get("timeframe") or dataset.get("interval") or ""))
    start_date = _parse_playground_date(dataset.get("startTime"), "dataset.startTime")
    end_date = _parse_playground_date(dataset.get("endTime"), "dataset.endTime")
    if end_date < start_date:
        raise HTTPException(status_code=400, detail="dataset.endTime must not be before dataset.startTime.")
    yesterday = datetime.now(timezone.utc).date() - timedelta(days=1)
    if end_date > yesterday:
        raise HTTPException(status_code=400, detail="Playground end date must be a complete UTC day.")

    try:
        initial_balance = float(capital.get("initialBalance", 10_000))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="capital.initialBalance must be a number.") from None
    defaults = PLAYGROUND_DEFAULTS[market]
    from .backtest.analysis import declared_script_config, declared_script_universe

    is_bundle = strategy.get("interface") == "ctx-v1"
    source = str(params.get("sourceCode") or "")
    if is_bundle:
        manifest = strategy.get("manifest") or {}
        if market not in set((manifest.get("market") or {}).get("supported") or []):
            raise HTTPException(
                status_code=422,
                detail={"code": "UNSUPPORTED_BUNDLE_MARKET", "market": market},
            )
        if interval not in set((manifest.get("timeframes") or {}).get("supported") or []):
            raise HTTPException(
                status_code=422,
                detail={"code": "UNSUPPORTED_BUNDLE_TIMEFRAME", "timeframe": interval},
            )
        strategy_config: dict[str, Any] = {}
    else:
        if not source:
            raise HTTPException(
                status_code=400,
                detail="Playground requires a local script or Bundle strategy.",
            )
        try:
            strategy_config = declared_script_config(source)
        except (SyntaxError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=f"Invalid strategy config: {exc}") from None
    defaults = PLAYGROUND_DEFAULTS[market]
    leverage = 1.0
    if market == "futures":
        try:
            leverage = float((snapshot.get("futures") or {}).get("leverage", 1))
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="futures.leverage must be a number.") from None
        if not math.isfinite(leverage) or not 1 <= leverage <= 125:
            raise HTTPException(status_code=400, detail="futures.leverage must be between 1 and 125.")

    if is_bundle:
        universe_contract = (strategy.get("manifest") or {}).get("universe") or {}
        declared = [str(item).upper() for item in universe_contract.get("default") or []]
        requested = dataset.get("symbols") or [symbol]
        requested_symbols = list(
            dict.fromkeys(str(item).strip().upper() for item in requested if str(item).strip())
        )
        if universe_contract.get("configurable"):
            declared = requested_symbols or declared
        elif requested_symbols and requested_symbols != declared:
            raise HTTPException(
                status_code=422,
                detail={"code": "BUNDLE_UNIVERSE_NOT_CONFIGURABLE", "symbols": declared},
            )
    else:
        try:
            declared = declared_script_universe(source)
        except SyntaxError:
            declared = []
    if not declared:
        raise HTTPException(status_code=400, detail="Strategy universe must contain at least one symbol.")
    if request.quick and symbol not in declared:
        raise HTTPException(status_code=400, detail=f"{symbol} is not available to the strategy.")
    run_symbols = [symbol] if request.quick else list(dict.fromkeys(declared))
    primary_symbol = symbol if request.quick else run_symbols[0]

    runtime_params = dict(strategy.get("engineParams") or {}) if is_bundle else params
    runtime_params.update({
        "market": market,
        "makerFee": defaults["makerFeeRate"],
        "takerFee": defaults["takerFeeRate"],
        "slippageModel": "percent",
        "slippageRate": defaults["slippageRate"],
        "leverage": leverage,
        "marginMode": strategy_config.get("marginMode", defaults.get("marginMode", "cross")),
        "fundingEnabled": market == "futures",
        "maxDrawdownStop": defaults["maxDrawdownStopPercent"],
    })
    runtime_params.update(strategy_config)
    workflow_overrides = {
        "market": market,
        "leverage": leverage,
        "marginMode": strategy_config.get("marginMode", defaults.get("marginMode", "cross")),
    }
    runtime_params.update(workflow_overrides)
    runtime_params.update({
        "workflowOverrides": workflow_overrides,
        "quickSingleSymbol": request.quick,
        "quickSymbol": primary_symbol,
    })
    if is_bundle:
        strategy.update(
            {
                "interface": "ctx-v1",
                "market": market,
                "params": params,
                "engineParams": runtime_params,
            }
        )
    else:
        strategy.update({"interface": "script", "market": market, "params": runtime_params})
    dataset.update({
        "symbol": primary_symbol,
        "symbols": run_symbols,
        "timeframe": interval,
        "startTime": start_date.isoformat(),
        "endTime": end_date.isoformat(),
        "dataSource": "warehouse",
        "marketType": market,
    })
    capital.update({"initialBalance": initial_balance, "quoteCurrency": "USDT"})
    scenario_body = {
        "marketType": market,
        "symbol": primary_symbol,
        "symbols": run_symbols,
        "timeframe": interval,
        "startTime": start_date.isoformat(),
        "endTime": end_date.isoformat(),
        "initialBalance": initial_balance,
        "leverage": leverage if market == "futures" else None,
        "defaultsProfile": PLAYGROUND_DEFAULTS_PROFILE,
    }
    scenario_key = hashlib.sha256(
        json.dumps(scenario_body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    snapshot.update({
        "strategy": strategy,
        "dataset": dataset,
        "capital": capital,
        "cost": {
            "makerFeeRate": defaults["makerFeeRate"],
            "takerFeeRate": defaults["takerFeeRate"],
            "slippageModel": "percent",
            "buySlippageRate": defaults["slippageRate"],
            "sellSlippageRate": defaults["slippageRate"],
        },
        "execution": {
            "matchingMode": "bar", "signalPriceModel": "current_close",
            "fillPriceModel": "next_open", "executionDelayBars": 1,
            "orderType": "market", "allowPartialFill": False,
        },
        "risk": {"maxDrawdownStopPercent": defaults["maxDrawdownStopPercent"]},
        "futures": ({"leverage": leverage, "marginMode": runtime_params["marginMode"]}
                    if market == "futures" else {}),
        "playground": {
            "defaultsProfile": PLAYGROUND_DEFAULTS_PROFILE,
            "scenarioKey": scenario_key,
            "runKind": "quick-test" if request.quick else "formal",
        },
    })
    return request.model_copy(
        update={"config_snapshot": snapshot, "defaults_profile": PLAYGROUND_DEFAULTS_PROFILE},
        deep=True,
    )


def _parse_playground_date(value: Any, field: str):
    try:
        return datetime.strptime(str(value or "")[:10], "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=400, detail=f"{field} must be YYYY-MM-DD.") from None


def _playground_error_payload(exc: Exception) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "errorType": type(exc).__name__,
        "message": str(exc),
        "traceback": traceback.format_exc(),
    }
    if isinstance(exc, SyntaxError):
        payload.update({"line": exc.lineno, "column": exc.offset})
    missing_ranges = getattr(exc, "missing_ranges", None)
    if missing_ranges:
        payload["missingRanges"] = missing_ranges
    return payload


def _persist_playground_attempt(
    task_id: str,
    request: BacktestCreateRequest,
    *,
    status: str,
    report: dict[str, Any] | None = None,
    report_path: str = "",
    error: dict[str, Any] | None = None,
) -> None:
    snapshot = request.config_snapshot or {}
    strategy = snapshot.get("strategy") or {}
    params = strategy.get("params") or {}
    dataset = snapshot.get("dataset") or {}
    capital = snapshot.get("capital") or {}
    playground = snapshot.get("playground") or {}
    root = ANALYSIS_REPORTS_ROOT / "_quick_runs"
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{task_id}.json"
    existing: dict[str, Any] = {}
    if path.exists():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            existing = {}
    now = _iso_utc(int(time.time()))
    payload: dict[str, Any] = {
        "runId": task_id,
        "taskId": task_id,
        "status": status,
        "createdAt": existing.get("createdAt") or now,
        "updatedAt": now,
        "runKind": playground.get("runKind") or ("quick-test" if request.quick else "formal"),
        "draft": bool(request.quick),
        "strategyId": strategy.get("strategyId"),
        "sourceKind": strategy.get("sourceKind") or params.get("sourceKind"),
        "interface": strategy.get("interface"),
        "bundlePath": strategy.get("bundlePath"),
        "bundleSha256": strategy.get("bundleSha256"),
        "bundleHashAlgorithm": (strategy.get("bundleSnapshot") or {}).get("hashAlgorithm"),
        "sourcePath": params.get("sourcePath"),
        "sourceSha256": params.get("sourceSha256"),
        "sourceMtime": params.get("sourceMtime"),
        "scenarioKey": playground.get("scenarioKey"),
        "defaultsProfile": request.defaults_profile,
        "marketType": dataset.get("marketType"),
        "symbol": dataset.get("symbol"),
        "interval": dataset.get("timeframe"),
        "range": {"start": dataset.get("startTime"), "end": dataset.get("endTime")},
        "initialCapital": capital.get("initialBalance"),
        "leverage": (snapshot.get("futures") or {}).get("leverage"),
        "dataOrigin": ((report or {}).get("source") or {}).get("mode"),
        "reportPath": report_path,
        "summary": (report or {}).get("summary"),
        "error": error,
    }
    temp = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(json.dumps(payload, indent=2, ensure_ascii=True), encoding="utf-8")
        temp.replace(path)
    finally:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass


def _safe_persist_playground_attempt(
    task: dict[str, Any],
    task_id: str,
    request: BacktestCreateRequest,
    **values: Any,
) -> None:
    try:
        _persist_playground_attempt(task_id, request, **values)
    except (OSError, TypeError, ValueError) as exc:
        task["persistenceError"] = f"{type(exc).__name__}: {exc}"


def _validate_backtest_request(request: BacktestCreateRequest) -> None:
    from .backtest.analysis import STRATEGY_PRESETS

    snapshot = request.config_snapshot or {}
    strategy_snapshot = snapshot.get("strategy") or {}
    dataset_snapshot = snapshot.get("dataset") or {}
    execution_snapshot = snapshot.get("execution") or {}
    capital_snapshot = snapshot.get("capital") or {}

    requested_market = str(dataset_snapshot.get("marketType") or "").strip().lower()
    if requested_market and requested_market not in {"spot", "futures"}:
        raise HTTPException(
            status_code=400,
            detail="dataset.marketType must be spot or futures.",
        )

    # A script strategy is validated by the engine (compile/guard), not the
    # preset registry — skip the preset-id check when source is present.
    strategy_params = strategy_snapshot.get("params") or {}
    is_script = bool(strategy_params.get("sourceCode") or strategy_snapshot.get("sourceCode")
                     or strategy_snapshot.get("interface") == "script")
    is_bundle = bool(
        strategy_snapshot.get("interface") == "ctx-v1"
        and strategy_snapshot.get("bundleSnapshot")
    )
    strategy_id = strategy_snapshot.get("strategyId")
    if not is_script and not is_bundle and strategy_id not in (None, "", "all"):
        valid_ids = {preset["id"] for preset in STRATEGY_PRESETS}
        if strategy_id not in valid_ids:
            raise HTTPException(status_code=400, detail=f"Unknown strategyId: {strategy_id!r}")
        preset = next(item for item in STRATEGY_PRESETS if item["id"] == strategy_id)
        preset_market = str(
            preset.get("market") or preset.get("parameters", {}).get("market") or "spot"
        ).lower()
        if requested_market and requested_market != preset_market:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"dataset.marketType {requested_market!r} does not match "
                    f"strategy market {preset_market!r}."
                ),
            )
    if is_script:
        script_market = str(
            strategy_params.get("market") or strategy_snapshot.get("market") or ""
        ).strip().lower()
        if requested_market and script_market and requested_market != script_market:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"dataset.marketType {requested_market!r} does not match "
                    f"strategy market {script_market!r}."
                ),
            )
    if is_bundle:
        _validate_bundle_workflow(strategy_snapshot, dataset_snapshot)

    is_l1 = (
        dataset_snapshot.get("dataSource") == "l1-parquet"
        or execution_snapshot.get("matchingMode") == "l1_observed"
    )
    if is_l1:
        if not (is_script or is_bundle):
            preset = next(
                (item for item in STRATEGY_PRESETS if item["id"] == strategy_id),
                None,
            )
            interface = (preset or {}).get("interface") or (preset or {}).get("parameters", {}).get("interface")
            if interface != "runtime":
                raise HTTPException(
                    status_code=400,
                    detail="L1 observed replay requires a runtime or script strategy.",
                )
        data_path = str(
            dataset_snapshot.get("dataPath")
            or dataset_snapshot.get("datasetId")
            or ""
        )
        if not data_path:
            raise HTTPException(status_code=400, detail="L1 replay requires dataset.dataPath.")
        _resolve_data_path(data_path)

    if dataset_snapshot.get("dataSource") == "local-kline":
        data_path = str(dataset_snapshot.get("dataPath") or dataset_snapshot.get("datasetId") or "")
        if not data_path:
            raise HTTPException(status_code=400, detail="Local K-line replay requires dataset.dataPath.")
        target = _resolve_data_path(data_path)
        if target.suffix.lower() not in {".csv", ".zip"}:
            raise HTTPException(status_code=400, detail="Local K-line replay supports .csv and .zip files only.")

    initial_balance = capital_snapshot.get("initialBalance")
    if initial_balance is not None:
        try:
            initial_balance = float(initial_balance)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="capital.initialBalance must be a number.") from None
        if not math.isfinite(initial_balance) or initial_balance <= 0:
            raise HTTPException(status_code=400, detail="capital.initialBalance must be a positive number.")


def _validate_bundle_workflow(
    strategy: dict[str, Any],
    dataset: dict[str, Any],
) -> None:
    manifest = strategy.get("manifest") or {}
    market_contract = manifest.get("market") or {}
    timeframe_contract = manifest.get("timeframes") or {}
    universe_contract = manifest.get("universe") or {}
    market = str(dataset.get("marketType") or "")
    timeframe = str(dataset.get("timeframe") or dataset.get("interval") or "")
    symbols = dataset.get("symbols") or dataset.get("universe") or [dataset.get("symbol")]
    normalized_symbols = [str(item).strip().upper() for item in symbols if str(item or "").strip()]
    if market not in set(market_contract.get("supported") or []):
        raise HTTPException(
            status_code=422,
            detail={"code": "UNSUPPORTED_BUNDLE_MARKET", "market": market},
        )
    if timeframe not in set(timeframe_contract.get("supported") or []):
        raise HTTPException(
            status_code=422,
            detail={"code": "UNSUPPORTED_BUNDLE_TIMEFRAME", "timeframe": timeframe},
        )
    minimum = int(universe_contract.get("minSize") or 1)
    maximum = int(universe_contract.get("maxSize") or minimum)
    if len(normalized_symbols) != len(set(normalized_symbols)) or not (
        minimum <= len(normalized_symbols) <= maximum
    ):
        raise HTTPException(
            status_code=422,
            detail={"code": "INVALID_BUNDLE_UNIVERSE", "symbols": normalized_symbols},
        )
    defaults = [str(item).upper() for item in universe_contract.get("default") or []]
    if not universe_contract.get("configurable") and normalized_symbols != defaults:
        raise HTTPException(
            status_code=422,
            detail={"code": "BUNDLE_UNIVERSE_NOT_CONFIGURABLE", "symbols": defaults},
        )


def _apply_snapshot_strategy_params(request: BacktestCreateRequest) -> BacktestCreateRequest:
    """Make the locked UI snapshot authoritative for the engine inputs."""
    snapshot = deepcopy(request.config_snapshot or {})
    strategy = dict(snapshot.get("strategy") or {})
    params = dict(strategy.get("params") or {})
    is_bundle = strategy.get("interface") == "ctx-v1"
    engine_params = dict(strategy.get("engineParams") or {})
    parameter_target = engine_params if is_bundle else params
    cost = dict(snapshot.get("cost") or {})
    risk = dict(snapshot.get("risk") or {})
    execution = dict(snapshot.get("execution") or {})
    capital = dict(snapshot.get("capital") or {})
    futures = dict(snapshot.get("futures") or {})
    dataset = dict(snapshot.get("dataset") or {})

    dataset_market = str(dataset.get("marketType") or "").strip().lower()
    if dataset_market and "market" not in parameter_target:
        parameter_target["market"] = dataset_market
        strategy.setdefault("market", dataset_market)

    mappings = (
        (cost, "makerFeeRate", "makerFee"),
        (cost, "takerFeeRate", "takerFee"),
        (cost, "slippageModel", "slippageModel"),
        (cost, "buySlippageRate", "buySlippageRate"),
        (cost, "sellSlippageRate", "sellSlippageRate"),
        (risk, "maxDrawdownStopPercent", "maxDrawdownStop"),
        (risk, "maxOpenOrders", "riskMaxOpenOrders"),
        (risk, "maxOrderNotional", "riskMaxOrderNotional"),
        (risk, "maxSymbolNotional", "riskMaxSymbolNotional"),
        (risk, "maxTotalNotional", "riskMaxTotalNotional"),
        (execution, "maxParticipation", "maxParticipation"),
        (futures, "leverage", "leverage"),
        (futures, "marginMode", "marginMode"),
        (capital, "maxPositionPercent", "capitalFraction"),
        (capital, "maxTotalExposurePercent", "maxTotalExposure"),
    )
    for source, source_key, target_key in mappings:
        if source.get(source_key) is not None:
            value = source[source_key]
            if source is capital and source_key.endswith("Percent"):
                try:
                    numeric = float(value)
                except (TypeError, ValueError):
                    raise HTTPException(
                        status_code=400,
                        detail=f"capital.{source_key} must be a number.",
                    ) from None
                if not math.isfinite(numeric) or numeric < 0:
                    raise HTTPException(
                        status_code=400,
                        detail=f"capital.{source_key} must be a non-negative number.",
                    )
                value = numeric / 100.0 if numeric > 10.0 else numeric
            parameter_target[target_key] = value

    if execution.get("executionDelayBars") is not None:
        try:
            execution_delay = int(execution["executionDelayBars"])
        except (TypeError, ValueError):
            raise HTTPException(
                status_code=400,
                detail="execution.executionDelayBars must be an integer.",
            ) from None
        is_observed = execution.get("matchingMode") == "l1_observed"
        minimum_delay = 0 if is_observed else 1
        if execution_delay < minimum_delay:
            raise HTTPException(
                status_code=400,
                detail=(
                    "execution.executionDelayBars must be >= 0 for observed replay "
                    "and >= 1 for bar execution."
                ),
            )
        parameter_target["executionDelayBars"] = execution_delay
        parameter_target["fillLatencyBars"] = (
            execution_delay if is_observed else execution_delay - 1
        )

    strategy["params"] = params
    if is_bundle:
        strategy["engineParams"] = engine_params
    snapshot["strategy"] = strategy
    return request.model_copy(update={"config_snapshot": snapshot}, deep=True)


def _freeze_strategy_bundle_source(request: BacktestCreateRequest) -> BacktestCreateRequest:
    """Resolve a Bundle by immutable id and freeze all runtime bytes once."""
    from .local_strategies import STRATEGIES_ROOT
    from .strategy import SDK_VERSION
    from .strategy_bundles import (
        LOADER_POLICY_VERSION,
        BundleChangedError,
        BundleValidationError,
        BundleVersionMismatchError,
        freeze_strategy_bundle,
        list_strategy_descriptors,
    )

    snapshot = deepcopy(request.config_snapshot or {})
    strategy = dict(snapshot.get("strategy") or {})
    params = dict(strategy.get("params") or {})
    strategy_id = str(strategy.get("strategyId") or "").strip()
    explicit_bundle = bool(
        strategy.get("interface") == "ctx-v1"
        or strategy.get("sourceKind") == "bundle"
        or strategy.get("expectedBundleSha256")
        or strategy.get("bundleSha256")
    )
    has_legacy_source = bool(
        params.get("sourceCode")
        or params.get("sourcePath")
        or strategy.get("sourceCode")
    )
    if explicit_bundle and has_legacy_source:
        raise HTTPException(
            status_code=422,
            detail={"code": "BUNDLE_SOURCE_CONFLICT", "strategyId": strategy_id},
        )
    if has_legacy_source:
        return request.model_copy(deep=True)
    descriptors = [
        item
        for item in list_strategy_descriptors(root=STRATEGIES_ROOT)
        if item.get("sourceKind") == "bundle" and item.get("strategyId") == strategy_id
    ]
    if not descriptors:
        if explicit_bundle:
            raise HTTPException(
                status_code=404,
                detail={"code": "STRATEGY_BUNDLE_NOT_FOUND", "strategyId": strategy_id},
            )
        return request.model_copy(deep=True)
    descriptor = descriptors[0]
    if not descriptor.get("ready"):
        raise HTTPException(
            status_code=422,
            detail={
                "code": "BUNDLE_INVALID",
                "strategyId": strategy_id,
                "diagnostics": descriptor.get("diagnostics") or [],
            },
        )
    expected = strategy.get("expectedBundleSha256") or strategy.get("bundleSha256")
    if not expected:
        raise HTTPException(
            status_code=422,
            detail={"code": "BUNDLE_VERSION_REQUIRED", "strategyId": strategy_id},
        )
    try:
        frozen = freeze_strategy_bundle(
            STRATEGIES_ROOT / str(descriptor["bundlePath"]),
            expected_bundle_sha256=str(expected),
        )
        resolved_params = frozen.manifest.resolved_params(params)
    except BundleVersionMismatchError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": exc.code,
                "expectedBundleSha256": exc.expected,
                "bundleSha256": exc.actual,
            },
        ) from exc
    except BundleChangedError as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    except BundleValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "code": exc.code,
                "diagnostics": [item.to_dict() for item in exc.diagnostics],
            },
        ) from exc
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "INVALID_STRATEGY_PARAMS", "message": str(exc)},
        ) from exc

    dataset = dict(snapshot.get("dataset") or {})
    dataset.setdefault("marketType", frozen.manifest.market.default)
    dataset.setdefault("timeframe", frozen.manifest.timeframes.default)
    dataset.setdefault("symbols", list(frozen.manifest.universe.default))
    dataset.setdefault("symbol", dataset["symbols"][0])
    strategy.update(
        {
            "strategyId": frozen.manifest.id,
            "strategyName": frozen.manifest.name,
            "description": frozen.manifest.description,
            "sourceKind": "bundle",
            "interface": "ctx-v1",
            "market": str(dataset.get("marketType") or frozen.manifest.market.default),
            "bundlePath": frozen.bundle_path,
            "bundleSha256": frozen.snapshot.bundle_sha256,
            "strategyHash": frozen.snapshot.bundle_sha256,
            "params": resolved_params,
            "manifest": frozen.manifest.to_dict(),
            "riskDeclaration": frozen.manifest.risk.to_dict(),
            "bundleSnapshot": frozen.snapshot.to_dict(),
            "loaderPolicyVersion": LOADER_POLICY_VERSION,
            "sdkVersion": SDK_VERSION,
        }
    )
    strategy.pop("expectedBundleSha256", None)
    snapshot["strategy"] = strategy
    snapshot["dataset"] = dataset
    return request.model_copy(update={"config_snapshot": snapshot}, deep=True)


def _freeze_backtest_source(request: BacktestCreateRequest) -> BacktestCreateRequest:
    """Resolve script source once, before a task can be queued."""
    from .backtest.analysis import declared_script_config
    from .local_strategies import (
        LocalStrategyPathError,
        LocalStrategyReadError,
        read_local_strategy,
    )

    snapshot = deepcopy(request.config_snapshot or {})
    strategy = snapshot.get("strategy") or {}
    params = dict(strategy.get("params") or {})
    if strategy.get("interface") == "ctx-v1":
        return request.model_copy(deep=True)
    legacy_source = strategy.get("sourceCode")
    source_code = params.get("sourceCode") or legacy_source
    source_path = params.get("sourcePath")
    is_script = bool(
        strategy.get("interface") == "script"
        or source_code is not None
        or source_path is not None
    )
    if not is_script:
        return request.model_copy(deep=True)
    if bool(source_code) == bool(source_path):
        raise HTTPException(
            status_code=400,
            detail="Script strategy params must provide exactly one of sourcePath or sourceCode.",
        )

    if source_path:
        try:
            frozen = read_local_strategy(str(source_path))
        except LocalStrategyPathError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except (FileNotFoundError, LocalStrategyReadError, OSError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        params.update({
            "sourcePath": frozen["path"].name,
            "sourceCode": frozen["sourceCode"],
            "sourceSha256": frozen["sourceSha256"],
            "sourceMtime": frozen["sourceMtime"],
            "sourceKind": "local",
        })
    else:
        source = str(source_code)
        params.update({
            "sourceCode": source,
            "sourceSha256": hashlib.sha256(source.encode("utf-8")).hexdigest(),
            "sourceKind": "inline",
        })

    source = str(params["sourceCode"])
    try:
        declared_config = declared_script_config(source)
    except (SyntaxError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid strategy config: {exc}") from None
    params.update(declared_config)
    strategy = {
        **strategy,
        "interface": "script",
        "market": declared_config.get("market", strategy.get("market", "futures")),
        "params": params,
    }
    strategy.pop("sourceCode", None)
    snapshot["strategy"] = strategy
    if declared_config and not (request.quick or request.defaults_profile is not None):
        market = str(declared_config.get("market", "futures"))
        dataset = dict(snapshot.get("dataset") or {})
        dataset["marketType"] = market
        snapshot["dataset"] = dataset
        snapshot["futures"] = (
            {
                "leverage": declared_config.get("leverage", 1.0),
                "marginMode": declared_config.get("marginMode", "cross"),
            }
            if market == "futures"
            else {}
        )
    return request.model_copy(update={"config_snapshot": snapshot}, deep=True)


def _date_only(value: Any) -> str:
    text = str(value or "")
    return text[:10]


def _utc_date_range_ns(start_date: str, end_date: str) -> tuple[int, int]:
    start = datetime.strptime(start_date[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    end = datetime.strptime(end_date[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    if end < start:
        raise ValueError("end date must not be before start date")
    return (
        int(start.timestamp() * 1_000_000_000),
        int((end + timedelta(days=1)).timestamp() * 1_000_000_000) - 1,
    )


def _iso_utc(timestamp: int) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(timestamp))


def _resolve_data_path(value: str) -> Path:
    path = _resolve_client_path(value, DATA_ROOT)
    data_root = DATA_ROOT.resolve()
    if not _is_relative_to(path, data_root):
        raise HTTPException(status_code=400, detail="Data path must be under data/.")
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"Data file not found: {value}")
    return path


def _resolve_output_path(value: str) -> Path:
    path = _resolve_client_path(value, REPORTS_ROOT)
    reports_root = REPORTS_ROOT.resolve()
    if not _is_relative_to(path, reports_root):
        raise HTTPException(status_code=400, detail="Output path must be under reports/.")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _resolve_report_or_data(value: str) -> Path:
    path = _resolve_client_path(value, REPORTS_ROOT)
    if not path.exists() and not _is_relative_to(path, REPORTS_ROOT.resolve()):
        path = _resolve_client_path(value, DATA_ROOT)
    roots = [REPORTS_ROOT.resolve(), (DATA_ROOT / "hft").resolve()]
    if not any(_is_relative_to(path, root) for root in roots):
        raise HTTPException(
            status_code=400,
            detail="Report path must be under reports/ or data/hft/.",
        )
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"Report file not found: {value}")
    return path


def _resolve_reports_child_path(path: Path) -> Path:
    resolved = path.resolve()
    reports_root = REPORTS_ROOT.resolve()
    if not _is_relative_to(resolved, reports_root):
        raise HTTPException(status_code=400, detail="Output path must be under reports/.")
    resolved.parent.mkdir(parents=True, exist_ok=True)
    return resolved


def _resolve_analysis_report_path(value: str) -> Path:
    path = _resolve_client_path(value, ANALYSIS_REPORTS_ROOT)
    reports_root = ANALYSIS_REPORTS_ROOT.resolve()
    if not _is_relative_to(path, reports_root):
        raise HTTPException(status_code=400, detail="Analysis report path must be under reports/backtests/.")
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"Analysis report file not found: {value}")
    return path


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _resolve_client_path(value: str, root: Path) -> Path:
    raw = Path(value)
    if raw.is_absolute():
        return raw.resolve()

    root = root.resolve()
    candidates = []
    parts = raw.parts
    if parts:
        first = parts[0].lower()
        if first == root.name.lower():
            candidates.append(root.parent / raw)
        if root.parent.name and first == root.parent.name.lower():
            candidates.append(root.parent.parent / raw)
    candidates.append(APP_ROOT / raw)

    for candidate in candidates:
        resolved = candidate.resolve()
        if _is_relative_to(resolved, root):
            return resolved
    return candidates[0].resolve()


def _relative_path(path: Path) -> str:
    resolved = path.resolve()
    roots = [
        (DATA_ROOT.resolve(), "data"),
        (REPORTS_ROOT.resolve(), "reports"),
        (APP_ROOT.resolve(), ""),
    ]
    for root, prefix in roots:
        if _is_relative_to(resolved, root):
            relative = resolved.relative_to(root).as_posix()
            return f"{prefix}/{relative}".strip("/")
    return resolved.as_posix()


def _path_for_client(path: Path, preferred_root: Path) -> str:
    resolved = path.resolve()
    app_root = APP_ROOT.resolve()
    if _is_relative_to(resolved, app_root):
        return resolved.relative_to(app_root).as_posix()
    root = preferred_root.resolve()
    if _is_relative_to(resolved, root):
        return resolved.relative_to(root.parent).as_posix()
    return resolved.as_posix()


def _client_dataset_inventory(inventory: dict[str, Any]) -> dict[str, Any]:
    def convert(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{**item, "path": _path_for_client(Path(item["path"]), DATA_ROOT)} for item in items]

    return {
        "hftDatasets": convert(inventory.get("hftDatasets", [])),
        "l1Datasets": convert(inventory.get("l1Datasets", [])),
        "rawFeeds": convert(inventory.get("rawFeeds", [])),
        "warehouseBars": convert(inventory.get("warehouseBars", [])),
        "binanceKlines": convert(inventory.get("binanceKlines", [])),
        "csvKlines": convert(inventory.get("csvKlines", [])),
    }


async def _collector_request(
    method: str,
    path: str,
    *,
    json_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    base_url = os.getenv("LIANG_COLLECTOR_URL", "http://127.0.0.1:8010").rstrip("/")
    if not re.fullmatch(r"https?://(127\.0\.0\.1|localhost|\[::1\])(?::\d+)?", base_url):
        raise HTTPException(status_code=500, detail="Collector URL must use a loopback host.")
    try:
        async with httpx.AsyncClient(base_url=base_url, timeout=5.0, proxy=None) as client:
            response = await client.request(method, path, json=json_payload)
            response.raise_for_status()
            payload = response.json()
    except httpx.RequestError as exc:
        raise HTTPException(status_code=503, detail=f"L1 collector is unavailable: {exc}") from exc
    except (httpx.HTTPStatusError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=f"L1 collector request failed: {exc}") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=502, detail="L1 collector returned an invalid response.")
    return payload


def _guess_report_kind(path: Path) -> str:
    name = path.name.lower()
    if "bbo" in name:
        return "bbo"
    if "feed" in name:
        return "hft-data"
    return "strategy"


def _fund_pool_path() -> Path:
    return DATA_ROOT / "fund_pool.json"


def _load_fund_pool() -> dict[str, Any]:
    path = _fund_pool_path()
    if not path.exists():
        return {
            "items": [
                {
                    "id": "trading",
                    "name": "交易资金池",
                    "asset": "USDT",
                    "available": 0,
                    "reserved": 0,
                    "targetPercent": 60,
                    "note": "Demo trading budget",
                },
                {
                    "id": "reserve",
                    "name": "风险预留",
                    "asset": "USDT",
                    "available": 0,
                    "reserved": 0,
                    "targetPercent": 40,
                    "note": "Do not allocate to orders",
                },
            ]
        }
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"Fund pool file is invalid JSON: {exc}")
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise HTTPException(status_code=400, detail="Fund pool file must contain an items list.")
    return payload


def _fund_pool_response(items: list[dict[str, Any]]) -> dict[str, Any]:
    totals: dict[str, dict[str, float]] = {}
    for item in items:
        asset = str(item.get("asset", "USDT")).upper()
        bucket = totals.setdefault(asset, {"available": 0.0, "reserved": 0.0, "total": 0.0})
        available = float(item.get("available", 0) or 0)
        reserved = float(item.get("reserved", 0) or 0)
        bucket["available"] += available
        bucket["reserved"] += reserved
        bucket["total"] += available + reserved
    return {"items": items, "totals": totals, "path": _relative_path(_fund_pool_path())}


def _normalize_fund_pool_item(item: FundPoolItem) -> dict[str, Any]:
    if item.available < 0 or item.reserved < 0:
        raise HTTPException(status_code=400, detail="Fund pool amounts must be non-negative.")
    if item.target_percent is not None and not 0 <= item.target_percent <= 100:
        raise HTTPException(status_code=400, detail="Target percent must be between 0 and 100.")
    name = item.name.strip()
    asset = item.asset.strip().upper()
    if not name:
        raise HTTPException(status_code=400, detail="Fund pool name is required.")
    _market_asset(asset)
    return {
        "id": item.id.strip() or str(int(time.time() * 1000)),
        "name": name,
        "asset": asset,
        "available": float(item.available),
        "reserved": float(item.reserved),
        "targetPercent": item.target_percent,
        "note": item.note.strip(),
    }


def _market_symbol(value: str) -> str:
    symbol = value.strip().upper()
    if not SYMBOL_RE.fullmatch(symbol):
        raise ValueError("Symbol must be 3-20 uppercase letters or digits.")
    return symbol


def _market_interval(value: str) -> str:
    if value not in MARKET_INTERVALS:
        raise ValueError(f"Interval must be one of: {', '.join(sorted(MARKET_INTERVALS))}.")
    return value


def _market_asset(value: str) -> str:
    asset = value.strip().upper()
    if not ASSET_RE.fullmatch(asset):
        raise ValueError("Asset must be 1-20 uppercase letters or digits.")
    return asset


def _market_depth(value: int) -> int:
    if value not in MARKET_DEPTH_LEVELS:
        raise ValueError("Depth must be one of: 5, 10, 20.")
    return value


def _market_depth_limit(value: int) -> int:
    allowed = {5, 10, 20, 50, 100, 500, 1000}
    if value not in allowed:
        raise ValueError("Depth limit must be one of: 5, 10, 20, 50, 100, 500, 1000.")
    return value


def _price_qty(item: list[Any] | tuple[Any, ...]) -> dict[str, float]:
    return {"price": _float(item[0]), "quantity": _float(item[1])}


def _float(value: Any) -> float:
    return float(value)


def _optional_float(value: Any) -> float | None:
    if value in {None, ""}:
        return None
    return float(value)


def _first_present(data: dict[str, Any], keys: list[str]) -> Any:
    for key in keys:
        value = data.get(key)
        if value not in {None, "", 0, "0", -1, "-1"}:
            return value
    return None


def _joined_present(data: dict[str, Any], keys: list[str]) -> str | None:
    values = [str(data[key]) for key in keys if data.get(key) not in {None, "", 0, "0", -1, "-1"}]
    if not values:
        return None
    return " / ".join(values)


def _http_error(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))
