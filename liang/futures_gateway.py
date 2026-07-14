from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

import httpx
from binance_common.configuration import ConfigurationRestAPI
from binance_common.utils import send_request
from binance_sdk_derivatives_trading_usds_futures import DerivativesTradingUsdsFutures
from binance_sdk_derivatives_trading_usds_futures.rest_api.models import NewOrderResponse
from dotenv import load_dotenv

from .cli import (
    API_KEY_ENV,
    API_SECRET_ENV,
    LIVE_API_KEY_ENV,
    LIVE_API_SECRET_ENV,
    ConfigError,
)
from .exchange.modes import TradingMode
from .exchange.safety import LiveTradingSafety, reject_backtest_network_mode
from .network import ensure_binance_no_proxy

# USD-M futures demo signing endpoint, mirroring the spot demo-api.binance.com pair.
FUTURES_DEMO_REST_BASE_URL = "https://demo-fapi.binance.com"
# Live/mainnet signing endpoint. Reserved for the eventual live target; kept behind
# an explicit environment switch and OFF by default (see CLAUDE.md hard constraint #1).
FUTURES_LIVE_REST_BASE_URL = "https://fapi.binance.com"
# Environment → signing base URL. Upper layers pick an environment; the Binance host
# never gets hardcoded past this adapter boundary.
FUTURES_REST_BASE_URLS = {
    TradingMode.DEMO.value: FUTURES_DEMO_REST_BASE_URL,
    TradingMode.LIVE.value: FUTURES_LIVE_REST_BASE_URL,
}
FUTURES_DEMO_USER_STREAM_BASE_URL = "wss://demo-fstream.binance.com"
FUTURES_LIVE_USER_STREAM_BASE_URL = "wss://fstream.binance.com"
FUTURES_LEGACY_DEMO_USER_STREAM_BASE_URL = "wss://fstream.binancefuture.com"
FUTURES_USER_STREAM_BASE_URLS = {
    TradingMode.DEMO.value: FUTURES_DEMO_USER_STREAM_BASE_URL,
    TradingMode.LIVE.value: FUTURES_LIVE_USER_STREAM_BASE_URL,
}
FUTURES_USER_STREAM_URL_TEMPLATES = {
    TradingMode.DEMO.value: (
        f"{FUTURES_DEMO_USER_STREAM_BASE_URL}/ws/{{listen_key}}",
        f"{FUTURES_DEMO_USER_STREAM_BASE_URL}/private/ws/{{listen_key}}",
        f"{FUTURES_LEGACY_DEMO_USER_STREAM_BASE_URL}/ws/{{listen_key}}",
    ),
    TradingMode.LIVE.value: (
        f"{FUTURES_LIVE_USER_STREAM_BASE_URL}/private/ws/{{listen_key}}",
        f"{FUTURES_LIVE_USER_STREAM_BASE_URL}/ws/{{listen_key}}",
    ),
}
FUTURES_CREDENTIAL_ENVS = {
    TradingMode.DEMO.value: (API_KEY_ENV, API_SECRET_ENV),
    TradingMode.LIVE.value: (LIVE_API_KEY_ENV, LIVE_API_SECRET_ENV),
}
# Public futures market data reads from the production fapi host.
FUTURES_PUBLIC_REST_BASE_URLS = (
    "https://fapi.binance.com",
)
FUTURES_PUBLIC_WS_BASE_URLS = (
    "wss://fstream.binancefuture.com/stream",
    "wss://fstream.binance.com/stream",
)


@dataclass(slots=True)
class BinanceFuturesPublicRestGateway:
    base_urls: tuple[str, ...] = FUTURES_PUBLIC_REST_BASE_URLS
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
            raise ValueError("No Binance futures public REST endpoints configured.")
        raise last_error

    async def exchange_info(self, **params: Any) -> dict[str, Any]:
        payload = await self.get_json(
            "/fapi/v1/exchangeInfo",
            params={k: v for k, v in params.items() if v is not None},
        )
        if not isinstance(payload, dict):
            raise ValueError("Unexpected Binance futures exchangeInfo response.")
        return payload

    async def klines(self, *, symbol: str, interval: str, limit: int) -> list[Any]:
        return await self._list_endpoint(
            "/fapi/v1/klines",
            params={"symbol": symbol, "interval": interval, "limit": limit},
            label="kline",
        )

    async def mark_price_klines(
        self,
        *,
        symbol: str,
        interval: str,
        limit: int,
        start_time: int | None = None,
        end_time: int | None = None,
    ) -> list[Any]:
        return await self._list_endpoint(
            "/fapi/v1/markPriceKlines",
            params={
                "symbol": symbol,
                "interval": interval,
                "limit": limit,
                "startTime": start_time,
                "endTime": end_time,
            },
            label="mark-price kline",
        )

    async def depth(self, *, symbol: str, limit: int) -> dict[str, Any]:
        payload = await self.get_json("/fapi/v1/depth", params={"symbol": symbol, "limit": limit})
        if not isinstance(payload, dict):
            raise ValueError("Unexpected Binance futures depth response.")
        return payload

    async def agg_trades(self, *, symbol: str, limit: int) -> list[Any]:
        return await self._list_endpoint(
            "/fapi/v1/aggTrades",
            params={"symbol": symbol, "limit": limit},
            label="aggregate trade",
        )

    async def ticker_24hr(self, *, symbol: str | None = None) -> Any:
        return await self.get_json("/fapi/v1/ticker/24hr", params={"symbol": symbol} if symbol else None)

    async def premium_index(self, *, symbol: str | None = None) -> Any:
        return await self.get_json("/fapi/v1/premiumIndex", params={"symbol": symbol} if symbol else None)

    async def funding_rate(
        self,
        *,
        symbol: str,
        limit: int,
        start_time: int | None = None,
        end_time: int | None = None,
    ) -> list[Any]:
        return await self._list_endpoint(
            "/fapi/v1/fundingRate",
            params={
                "symbol": symbol,
                "limit": limit,
                "startTime": start_time,
                "endTime": end_time,
            },
            label="funding rate",
        )

    async def funding_info(self) -> list[Any]:
        return await self._list_endpoint(
            "/fapi/v1/fundingInfo",
            params={},
            label="funding info",
        )

    async def _list_endpoint(self, path: str, *, params: dict[str, Any], label: str) -> list[Any]:
        payload = await self.get_json(
            path,
            params={key: value for key, value in params.items() if value is not None},
        )
        if not isinstance(payload, list):
            raise ValueError(f"Unexpected Binance futures {label} response.")
        return payload


def futures_public_rest_gateway(
    environment: TradingMode | str | None = None,
) -> BinanceFuturesPublicRestGateway:
    """Build a public REST boundary without crossing runtime environments.

    Historical data callers omit ``environment`` and retain the production
    public market-data source. Runtime adapters pass their explicit mode so a
    demo session never reaches a live/mainnet host.
    """
    if environment is None:
        return BinanceFuturesPublicRestGateway()
    mode = TradingMode.parse(environment)
    reject_backtest_network_mode(mode)
    return BinanceFuturesPublicRestGateway(
        base_urls=(FUTURES_REST_BASE_URLS[mode.value],),
    )


def build_futures_client(
    require_credentials: bool,
    *,
    environment: TradingMode | str | None = None,
    safety: LiveTradingSafety | None = None,
) -> DerivativesTradingUsdsFutures:
    load_dotenv()
    ensure_binance_no_proxy()

    mode = TradingMode.parse(environment)
    reject_backtest_network_mode(mode)
    resolved_safety = safety if safety is not None else LiveTradingSafety.from_env()
    resolved_safety.validate_mode(mode)
    base_path = FUTURES_REST_BASE_URLS[mode.value]

    api_key_env, api_secret_env = FUTURES_CREDENTIAL_ENVS[mode.value]
    api_key = os.getenv(api_key_env)
    api_secret = os.getenv(api_secret_env)

    if require_credentials and (not api_key or not api_secret):
        raise ConfigError(
            f"Missing credentials. Set {api_key_env} and {api_secret_env} in .env "
            "or in your shell environment."
        )

    config = ConfigurationRestAPI(
        api_key=api_key,
        api_secret=api_secret,
        base_path=base_path,
        timeout=5000,
        retries=1,
        backoff=250,
    )
    return DerivativesTradingUsdsFutures(config_rest_api=config)


def place_futures_order(
    client: DerivativesTradingUsdsFutures, params: dict[str, Any]
) -> Any:
    """Place a USD-M futures order with full parameter support.

    The SDK's ``new_order`` wrapper hard-codes its accepted fields and omits
    ``stopPrice`` / ``closePosition`` / ``workingType`` / ``priceProtect`` — the
    parameters conditional and TP/SL orders require. We therefore sign and send
    the request directly through the shared transport, reusing the client's
    session, configuration and signer. Snake_case keys are converted to
    camelCase (and the request signed) by the transport before sending.
    """
    rest = client.rest_api
    cleaned = {key: value for key, value in params.items() if value is not None}
    return send_request(
        rest._session,
        rest.configuration,
        method="POST",
        path="/fapi/v1/order",
        payload=cleaned,
        is_signed=True,
        signer=rest._signer,
        response_model=NewOrderResponse,
        time_unit=getattr(rest.configuration, "time_unit", None),
    )


def futures_response_payload(
    response: Any,
    *,
    environment: TradingMode | str | None = None,
) -> dict[str, Any]:
    from .cli import to_jsonable

    mode = TradingMode.parse(environment)
    reject_backtest_network_mode(mode)
    data = response.data()
    return {
        "baseUrl": FUTURES_REST_BASE_URLS[mode.value],
        "mode": mode.value,
        "status": response.status,
        "data": to_jsonable(data),
        "rateLimits": to_jsonable(response.rate_limits),
    }
