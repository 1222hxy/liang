"""``FuturesExchangeAdapter`` — the environment-parameterized read/write boundary
over Binance USD-M futures.

This is the single place where *fetch + normalize* for each futures data class
lives, so both the FastAPI routes and the (future) live/demo strategy
``RuntimeContext`` consume the same normalized shape instead of each re-deriving
it from the SDK. It is the exchange-adapter boundary mandated by CLAUDE.md hard
constraint #1: Binance is the first adapter, the environment (``demo``/``live``)
is a parameter, and nothing above this line hardcodes the venue. Live stays OFF
by default — callers must pass ``environment="live"`` explicitly.

Scope this pass (incremental 归口): the phase-3/4 data — trades / income /
leverage brackets / funding-rate history — plus order place/cancel are wired
through the adapter. The existing account / positions / open-orders read routes
stay inline for now and migrate later. The strategy-facing *view-typed* accessors
(``AccountView`` / ``PositionView`` / …) arrive with the live ``RuntimeContext``
in a later pass; the normalized dicts returned here are their single source.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from contextlib import suppress
from contextvars import ContextVar
from dataclasses import dataclass, field
from decimal import Decimal
import json
import math
import re
from threading import Lock
import time
from typing import Any, Callable
from urllib.parse import quote

import binance_common.utils as _binance_utils
import websockets

from .cli import to_jsonable
from .exchange.modes import MarketType, TradingMode
from .exchange.safety import (
    LiveTradingDisabled,
    LiveTradingSafety,
    reject_backtest_network_mode,
)
from .futures_gateway import (
    FUTURES_DEMO_REST_BASE_URL,
    FUTURES_CREDENTIAL_ENVS,
    FUTURES_REST_BASE_URLS,
    FUTURES_USER_STREAM_BASE_URLS,
    FUTURES_USER_STREAM_URL_TEMPLATES,
    build_futures_client,
    futures_response_payload,
    futures_public_rest_gateway,
    place_futures_order,
)
from .network import ensure_binance_no_proxy
from .risk import (
    ExecutionBackend,
    GateDecision,
    InstrumentTradingRules,
    RiskDecision,
    RiskOrderIntent,
)


_SDK_TIMESTAMP_OFFSET_MS: ContextVar[int] = ContextVar(
    "liang_futures_sdk_timestamp_offset_ms",
    default=0,
)
_ORIGINAL_SDK_GET_TIMESTAMP = getattr(
    _binance_utils,
    "_liang_original_get_timestamp",
    _binance_utils.get_timestamp,
)
setattr(
    _binance_utils,
    "_liang_original_get_timestamp",
    _ORIGINAL_SDK_GET_TIMESTAMP,
)


def _local_timestamp_ms() -> int:
    return int(_ORIGINAL_SDK_GET_TIMESTAMP())


def _offset_aware_sdk_timestamp() -> int:
    return _local_timestamp_ms() + _SDK_TIMESTAMP_OFFSET_MS.get()


_binance_utils.get_timestamp = _offset_aware_sdk_timestamp


def _optional_float(value: Any) -> float | None:
    if value in {None, ""}:
        return None
    return float(value)


def _optional_int(value: Any) -> int | None:
    if value in {None, ""}:
        return None
    return int(value)


# ─── Normalizers (single source; re-exported by liang.api) ───────────────


def normalize_futures_trade(data: dict[str, Any]) -> dict[str, Any]:
    price = _optional_float(data.get("price")) or 0.0
    qty = _optional_float(data.get("qty")) or 0.0
    return {
        "id": data.get("id"),
        "orderId": data.get("orderId"),
        "symbol": data.get("symbol"),
        "side": data.get("side"),
        "positionSide": data.get("positionSide", "BOTH"),
        "price": price,
        "quantity": qty,
        "quoteQuantity": _optional_float(data.get("quoteQty")) or (price * qty),
        "realizedPnl": _optional_float(data.get("realizedPnl")) or 0.0,
        "commission": _optional_float(data.get("commission")) or 0.0,
        "commissionAsset": data.get("commissionAsset"),
        "maker": bool(data.get("maker")),
        "time": data.get("time"),
        "raw": data,
    }


def normalize_futures_income(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "symbol": data.get("symbol") or None,
        "incomeType": data.get("incomeType"),
        "income": _optional_float(data.get("income")) or 0.0,
        "asset": data.get("asset"),
        "info": data.get("info"),
        "time": data.get("time"),
        "tranId": data.get("tranId"),
        "raw": data,
    }


def instrument_trading_rules_from_exchange_info(
    payload: Mapping[str, Any],
    *,
    symbol: str,
) -> InstrumentTradingRules:
    normalized_symbol = str(symbol).strip().upper()
    symbols = payload.get("symbols")
    rows = symbols if isinstance(symbols, list) else []
    instrument = next(
        (
            item
            for item in rows
            if isinstance(item, Mapping)
            and str(item.get("symbol") or "").upper() == normalized_symbol
        ),
        None,
    )
    if instrument is None:
        raise ValueError(f"exchange info has no rules for {normalized_symbol}")
    raw_filters = instrument.get("filters")
    filters = {
        str(item.get("filterType")): item
        for item in (raw_filters if isinstance(raw_filters, list) else [])
        if isinstance(item, Mapping)
    }
    lot_size = filters.get("LOT_SIZE")
    notional = filters.get("MIN_NOTIONAL") or filters.get("NOTIONAL")
    if lot_size is None or notional is None:
        raise ValueError("exchange info is missing LOT_SIZE or notional filter")
    minimum_notional = notional.get("notional") or notional.get("minNotional")
    return InstrumentTradingRules(
        contract_multiplier=Decimal(1),
        quantity_step=Decimal(str(lot_size["stepSize"])),
        minimum_quantity=Decimal(str(lot_size["minQty"])),
        minimum_notional_amount=Decimal(str(minimum_notional)),
    )


def normalize_futures_leverage_bracket(data: dict[str, Any]) -> dict[str, Any]:
    brackets = data.get("brackets", []) if isinstance(data.get("brackets"), list) else []
    return {
        "symbol": data.get("symbol"),
        "notionalCoef": _optional_float(data.get("notionalCoef")),
        "brackets": [
            {
                "bracket": item.get("bracket"),
                "initialLeverage": _optional_int(item.get("initialLeverage")),
                "notionalCap": _optional_float(item.get("notionalCap")) or 0.0,
                "notionalFloor": _optional_float(item.get("notionalFloor")) or 0.0,
                "maintMarginRatio": _optional_float(item.get("maintMarginRatio")) or 0.0,
                "cum": _optional_float(item.get("cum")) or 0.0,
            }
            for item in brackets
        ],
    }


def normalize_futures_funding_rate(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "symbol": data.get("symbol"),
        "fundingRate": _optional_float(data.get("fundingRate")) or 0.0,
        "fundingTime": data.get("fundingTime"),
        "markPrice": _optional_float(data.get("markPrice")),
    }


def normalize_futures_mark_price(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "symbol": data.get("symbol"),
        "markPrice": _optional_float(data.get("markPrice")) or 0.0,
        "indexPrice": _optional_float(data.get("indexPrice")) or 0.0,
        "estimatedSettlePrice": _optional_float(data.get("estimatedSettlePrice")),
        "lastFundingRate": _optional_float(data.get("lastFundingRate")) or 0.0,
        "interestRate": _optional_float(data.get("interestRate")),
        "nextFundingTime": data.get("nextFundingTime"),
        "time": data.get("time"),
    }


def normalize_futures_account(
    data: dict[str, Any],
    *,
    base_url: str = FUTURES_DEMO_REST_BASE_URL,
    mode: TradingMode | str = TradingMode.DEMO,
) -> dict[str, Any]:
    assets = data.get("assets", []) if isinstance(data.get("assets"), list) else []
    return {
        "baseUrl": base_url,
        "mode": TradingMode.parse(mode).value,
        "totalWalletBalance": _optional_float(data.get("totalWalletBalance")) or 0.0,
        "totalMarginBalance": _optional_float(data.get("totalMarginBalance")) or 0.0,
        "totalUnrealizedProfit": _optional_float(data.get("totalUnrealizedProfit")) or 0.0,
        "availableBalance": _optional_float(data.get("availableBalance")) or 0.0,
        "totalInitialMargin": _optional_float(data.get("totalInitialMargin")) or 0.0,
        "totalMaintMargin": _optional_float(data.get("totalMaintMargin")) or 0.0,
        "totalPositionInitialMargin": _optional_float(data.get("totalPositionInitialMargin")) or 0.0,
        "totalOpenOrderInitialMargin": _optional_float(data.get("totalOpenOrderInitialMargin")) or 0.0,
        "maxWithdrawAmount": _optional_float(data.get("maxWithdrawAmount")) or 0.0,
        "assets": [
            {
                "asset": item.get("asset"),
                "walletBalance": _optional_float(item.get("walletBalance")) or 0.0,
                "marginBalance": _optional_float(item.get("marginBalance")) or 0.0,
                "availableBalance": _optional_float(item.get("availableBalance")) or 0.0,
                "unrealizedProfit": _optional_float(item.get("unrealizedProfit")) or 0.0,
            }
            for item in assets
            if (_optional_float(item.get("walletBalance")) or 0.0) != 0.0
            or (_optional_float(item.get("marginBalance")) or 0.0) != 0.0
        ],
    }


def normalize_futures_position(data: dict[str, Any]) -> dict[str, Any]:
    position_amt = _optional_float(data.get("positionAmt")) or 0.0
    entry_price = _optional_float(data.get("entryPrice")) or 0.0
    mark_price = _optional_float(data.get("markPrice")) or 0.0
    unrealized = _optional_float(data.get("unRealizedProfit", data.get("unrealizedProfit"))) or 0.0
    notional = _optional_float(data.get("notional")) or abs(position_amt) * mark_price
    leverage = _optional_float(data.get("leverage")) or 0.0
    initial_margin = _optional_float(data.get("initialMargin")) or (
        abs(notional) / leverage if leverage else 0.0
    )
    roe = None
    if initial_margin:
        roe = unrealized / initial_margin
    break_even_price = _optional_float(data.get("breakEvenPrice")) or entry_price
    maint_margin = _optional_float(data.get("maintMargin"))
    isolated_margin = _optional_float(data.get("isolatedMargin"))
    # Per-position margin ratio: maintenance margin over the position's margin
    # balance (isolated wallet, else initial margin, plus unrealized PnL). Cross
    # positions share account-level margin, so this is an isolated-oriented
    # approximation; the account panel carries the authoritative account ratio.
    margin_balance = (isolated_margin or initial_margin) + unrealized
    margin_ratio = (maint_margin / margin_balance) if (maint_margin and margin_balance > 0) else None
    return {
        "symbol": data.get("symbol"),
        "positionSide": data.get("positionSide", "BOTH"),
        "positionAmt": position_amt,
        "entryPrice": entry_price,
        "breakEvenPrice": break_even_price,
        "markPrice": mark_price,
        "liquidationPrice": _optional_float(data.get("liquidationPrice")) or 0.0,
        "unrealizedProfit": unrealized,
        "notional": notional,
        "leverage": leverage,
        "marginType": data.get("marginType"),
        "isolatedMargin": isolated_margin,
        "initialMargin": initial_margin,
        "maintMargin": maint_margin,
        "marginRatio": margin_ratio,
        "roe": roe,
        "updateTime": data.get("updateTime"),
        "raw": data,
    }


def normalize_futures_order(data: dict[str, Any]) -> dict[str, Any]:
    quantity = _optional_float(data.get("origQty")) or 0.0
    executed = _optional_float(data.get("executedQty")) or 0.0
    avg_price = _optional_float(data.get("avgPrice")) or 0.0
    price = _optional_float(data.get("price")) or 0.0
    filled_percent = None
    if quantity > 0:
        filled_percent = min(100.0, executed / quantity * 100.0)
    return {
        "orderId": data.get("orderId"),
        "clientOrderId": data.get("clientOrderId"),
        "date": data.get("time") or data.get("updateTime"),
        "updateTime": data.get("updateTime"),
        "symbol": data.get("symbol"),
        "type": data.get("type"),
        "side": data.get("side"),
        "positionSide": data.get("positionSide", "BOTH"),
        "status": data.get("status"),
        "price": price,
        "avgPrice": avg_price,
        "quantity": quantity,
        "executedQuantity": executed,
        "filledPercent": filled_percent,
        "reduceOnly": bool(data.get("reduceOnly")),
        "closePosition": bool(data.get("closePosition")),
        "timeInForce": data.get("timeInForce"),
        "stopPrice": _optional_float(data.get("stopPrice")),
        "workingType": data.get("workingType"),
        "raw": data,
    }


def normalize_futures_kline_bar(item: list[Any]) -> dict[str, Any]:
    """Map a raw Binance kline row to a runtime bar dict (time in seconds)."""
    if len(item) < 7:
        raise ValueError("Malformed kline row.")
    return {
        "time": int(item[0]) // 1000,
        "closeTime": int(item[6]),
        "open": float(item[1]),
        "high": float(item[2]),
        "low": float(item[3]),
        "close": float(item[4]),
        "volume": float(item[5]),
    }


def normalize_futures_user_stream_event(
    data: Mapping[str, Any],
) -> dict[str, Any]:
    """Normalize one Binance futures private-stream event without credentials."""
    source = dict(data)
    if isinstance(source.get("data"), Mapping):
        source = dict(source["data"])
    event_type = str(source.get("e") or source.get("eventType") or "").upper()
    if not event_type:
        raise ValueError("futures user-stream event type is missing")
    event_time_ms = _optional_non_negative_int(
        source.get("E", source.get("eventTimeMs")),
        label="event time",
    )
    transaction_time_ms = _optional_non_negative_int(
        source.get("T", source.get("transactionTimeMs")),
        label="transaction time",
    )
    normalized: dict[str, Any] = {
        "schemaVersion": 1,
        "eventType": event_type,
        "eventTimeMs": event_time_ms,
        "transactionTimeMs": transaction_time_ms,
    }
    if event_type == "ORDER_TRADE_UPDATE":
        order_payload = source.get("o")
        if not isinstance(order_payload, Mapping):
            raise ValueError("ORDER_TRADE_UPDATE is missing its order payload")
        order_source = dict(order_payload)
        normalized["order"] = _normalize_user_stream_order(
            order_source,
            transaction_time_ms=transaction_time_ms or event_time_ms,
        )
        trade = _normalize_user_stream_trade(order_source)
        if trade is not None:
            normalized["trade"] = trade
    elif event_type == "TRADE_LITE":
        trade = _normalize_trade_lite(source)
        if trade is not None:
            normalized["trade"] = trade
    elif event_type == "ACCOUNT_UPDATE":
        account = source.get("a")
        if not isinstance(account, Mapping):
            raise ValueError("ACCOUNT_UPDATE is missing its account payload")
        normalized["account"] = {
            "reason": account.get("m"),
            "balances": [
                {
                    "asset": row.get("a"),
                    "walletBalance": row.get("wb"),
                    "crossWalletBalance": row.get("cw"),
                    "balanceChange": row.get("bc"),
                }
                for row in account.get("B") or []
                if isinstance(row, Mapping)
            ],
            "positions": [
                {
                    "symbol": row.get("s"),
                    "quantity": row.get("pa"),
                    "entryPrice": row.get("ep"),
                    "breakEvenPrice": row.get("bep"),
                    "accumulatedRealized": row.get("cr"),
                    "unrealizedPnl": row.get("up"),
                    "marginType": row.get("mt"),
                    "isolatedWallet": row.get("iw"),
                    "positionSide": row.get("ps"),
                }
                for row in account.get("P") or []
                if isinstance(row, Mapping)
            ],
        }
    elif event_type == "MARGIN_CALL":
        normalized["marginCall"] = {
            "crossWalletBalance": source.get("cw"),
            "positions": _sanitize_user_stream_value(source.get("p") or []),
        }
    elif event_type == "LISTENKEYEXPIRED":
        normalized["expired"] = True
    else:
        normalized["payload"] = _sanitize_user_stream_value(source)
    return normalized


class BinanceFuturesUserStreamConnection:
    """One authenticated futures stream plus its listen-key keepalive."""

    def __init__(
        self,
        adapter: "FuturesExchangeAdapter",
        websocket: Any,
        *,
        keepalive_seconds: float,
    ) -> None:
        if not math.isfinite(keepalive_seconds) or keepalive_seconds <= 0:
            raise ValueError("user-stream keepalive_seconds must be positive")
        self._adapter = adapter
        self._websocket = websocket
        self._keepalive_seconds = float(keepalive_seconds)
        self._closed = False
        self._keepalive_task = asyncio.create_task(
            self._keepalive_loop(),
            name="liang-binance-user-stream-keepalive",
        )

    async def receive(self) -> dict[str, Any]:
        if self._closed:
            raise RuntimeError("futures user stream is closed")
        receive_task = asyncio.create_task(self._websocket.recv())
        try:
            done, _ = await asyncio.wait(
                {receive_task, self._keepalive_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
        except asyncio.CancelledError:
            receive_task.cancel()
            with suppress(asyncio.CancelledError):
                await receive_task
            raise
        if self._keepalive_task in done:
            receive_task.cancel()
            with suppress(asyncio.CancelledError):
                await receive_task
            await self._keepalive_task
            raise RuntimeError("futures user-stream keepalive stopped unexpectedly")
        raw = await receive_task
        return normalize_futures_user_stream_event(
            _loads_user_stream_message(raw)
        )

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._keepalive_task.cancel()
        with suppress(asyncio.CancelledError):
            await self._keepalive_task
        websocket_error: Exception | None = None
        try:
            await self._websocket.close()
        except Exception as exc:  # noqa: BLE001 - preserve cleanup attempt
            websocket_error = exc
        try:
            await asyncio.to_thread(self._adapter.close_user_data_stream)
        except Exception:
            if websocket_error is None:
                raise
        if websocket_error is not None:
            raise websocket_error

    async def _keepalive_loop(self) -> None:
        while True:
            await asyncio.sleep(self._keepalive_seconds)
            await asyncio.to_thread(self._adapter.keepalive_user_data_stream)


def _normalize_user_stream_order(
    source: Mapping[str, Any],
    *,
    transaction_time_ms: int | None,
) -> dict[str, Any]:
    normalized = normalize_futures_order({
        "orderId": source.get("i"),
        "clientOrderId": source.get("c"),
        "time": source.get("T") or transaction_time_ms,
        "updateTime": source.get("T") or transaction_time_ms,
        "symbol": source.get("s"),
        "type": source.get("o") or source.get("ot"),
        "side": source.get("S"),
        "positionSide": source.get("ps") or "BOTH",
        "status": source.get("X"),
        "price": source.get("p"),
        "avgPrice": source.get("ap"),
        "origQty": source.get("q"),
        "executedQty": source.get("z"),
        "reduceOnly": source.get("R"),
        "closePosition": source.get("cp"),
        "timeInForce": source.get("f"),
        "stopPrice": source.get("sp"),
        "workingType": source.get("wt"),
    })
    normalized.pop("raw", None)
    return normalized


def _normalize_user_stream_trade(
    source: Mapping[str, Any],
) -> dict[str, Any] | None:
    if str(source.get("x") or "").upper() != "TRADE":
        return None
    return _normalized_stream_trade(
        trade_id=source.get("t"),
        order_id=source.get("i"),
        symbol=source.get("s"),
        side=source.get("S"),
        position_side=source.get("ps"),
        price=source.get("L") or source.get("ap"),
        quantity=source.get("l"),
        realized_pnl=source.get("rp"),
        commission=source.get("n"),
        commission_asset=source.get("N"),
        maker=source.get("m"),
        trade_time=source.get("T"),
    )


def _normalize_trade_lite(source: Mapping[str, Any]) -> dict[str, Any] | None:
    return _normalized_stream_trade(
        trade_id=source.get("t"),
        order_id=source.get("i"),
        symbol=source.get("s"),
        side=source.get("S"),
        position_side="BOTH",
        price=source.get("L") or source.get("p"),
        quantity=source.get("l") or source.get("q"),
        realized_pnl=None,
        commission=None,
        commission_asset=None,
        maker=source.get("m"),
        trade_time=source.get("T"),
    )


def _normalized_stream_trade(
    *,
    trade_id: Any,
    order_id: Any,
    symbol: Any,
    side: Any,
    position_side: Any,
    price: Any,
    quantity: Any,
    realized_pnl: Any,
    commission: Any,
    commission_asset: Any,
    maker: Any,
    trade_time: Any,
) -> dict[str, Any] | None:
    parsed_price = _optional_float(price)
    parsed_quantity = _optional_float(quantity)
    if (
        parsed_price is None
        or parsed_price <= 0
        or parsed_quantity is None
        or parsed_quantity <= 0
    ):
        return None
    normalized = normalize_futures_trade({
        "id": trade_id,
        "orderId": order_id,
        "symbol": symbol,
        "side": side,
        "positionSide": position_side or "BOTH",
        "price": parsed_price,
        "qty": parsed_quantity,
        "quoteQty": parsed_price * parsed_quantity,
        "realizedPnl": realized_pnl,
        "commission": commission,
        "commissionAsset": commission_asset,
        "maker": maker,
        "time": trade_time,
    })
    normalized.pop("raw", None)
    return normalized


def _loads_user_stream_message(value: Any) -> dict[str, Any]:
    if isinstance(value, bytes):
        value = value.decode("utf-8")
    if not isinstance(value, str):
        raise ValueError("futures user-stream message must be text or UTF-8 bytes")
    try:
        payload = json.loads(
            value,
            object_pairs_hook=_reject_duplicate_user_stream_fields,
            parse_constant=_reject_non_finite_user_stream_value,
        )
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid futures user-stream JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("futures user-stream JSON root must be an object")
    return payload


def _reject_duplicate_user_stream_fields(
    pairs: list[tuple[str, Any]],
) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"duplicate futures user-stream field: {key}")
        value[key] = item
    return value


def _reject_non_finite_user_stream_value(value: str) -> None:
    raise ValueError(f"non-finite futures user-stream value: {value}")


def _optional_non_negative_int(value: Any, *, label: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"futures user-stream {label} is invalid")
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"futures user-stream {label} is invalid") from exc
    if parsed < 0:
        raise ValueError(f"futures user-stream {label} is invalid")
    return parsed


def _sanitize_user_stream_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            str(key): _sanitize_user_stream_value(item)
            for key, item in value.items()
            if str(key).lower() not in {
                "apikey",
                "api_key",
                "listenkey",
                "listen_key",
                "secret",
                "signature",
            }
        }
    if isinstance(value, (list, tuple)):
        return [_sanitize_user_stream_value(item) for item in value]
    return value



# ─── Adapter ────────────────────────────────────────────────────────────────


@dataclass(slots=True)
class FuturesExchangeAdapter:
    """Read/write surface over one venue+environment (Binance USD-M).

    Reads return normalized dicts; writes return the raw SDK response for the
    caller to serialize. Signed reads/writes build a credentialed client;
    ``funding_rate_history`` is public and needs no credentials.
    """

    environment: TradingMode | str = TradingMode.DEMO
    safety: LiveTradingSafety = field(default_factory=LiveTradingSafety.from_env)
    venue: str = field(default="binance", init=False)
    market: MarketType = field(default=MarketType.USDM_FUTURES, init=False)
    _consumed_risk_decisions: set[str] = field(default_factory=set, init=False, repr=False)
    _approval_lock: Lock = field(default_factory=Lock, init=False, repr=False)
    _clock_sync_lock: Lock = field(default_factory=Lock, init=False, repr=False)
    _clock_offset_ms: int = field(default=0, init=False, repr=False)
    _clock_synced_at: float = field(default=0.0, init=False, repr=False)

    def __post_init__(self) -> None:
        self.environment = TradingMode.parse(self.environment)
        reject_backtest_network_mode(self.environment)
        self.safety.validate_mode(self.environment)

    @property
    def mode(self) -> TradingMode:
        return self.environment

    @property
    def base_url(self) -> str:
        return FUTURES_REST_BASE_URLS[self.mode.value]

    @property
    def credential_env_names(self) -> tuple[str, str]:
        return FUTURES_CREDENTIAL_ENVS[self.mode.value]

    def client(self, *, require_credentials: bool = True):
        return build_futures_client(
            require_credentials=require_credentials,
            environment=self.mode,
            safety=self.safety,
        )

    def _client(self):
        return self.client(require_credentials=True)

    def public(self):
        return futures_public_rest_gateway(self.mode)

    async def instrument_trading_rules(
        self,
        *,
        symbol: str,
    ) -> InstrumentTradingRules:
        payload = await self.public().exchange_info(symbol=str(symbol).upper())
        return instrument_trading_rules_from_exchange_info(
            payload,
            symbol=symbol,
        )

    @property
    def user_stream_base_url(self) -> str:
        return FUTURES_USER_STREAM_BASE_URLS[self.mode.value]

    def start_user_data_stream(self) -> str:
        payload = to_jsonable(
            self._client().rest_api.start_user_data_stream().data()
        )
        listen_key = (
            payload.get("listenKey") if isinstance(payload, dict) else None
        )
        if not isinstance(listen_key, str) or not listen_key.strip():
            raise RuntimeError("exchange user-stream listen key is unavailable")
        return listen_key.strip()

    def keepalive_user_data_stream(self) -> None:
        self._client().rest_api.keepalive_user_data_stream().data()

    def close_user_data_stream(self) -> None:
        self._client().rest_api.close_user_data_stream().data()

    async def open_user_stream(
        self,
        *,
        keepalive_seconds: float = 30 * 60,
        open_timeout_seconds: float = 5.0,
    ) -> BinanceFuturesUserStreamConnection:
        """Open one mode-bound private stream without exposing its listen key."""
        if (
            isinstance(open_timeout_seconds, bool)
            or not math.isfinite(open_timeout_seconds)
            or open_timeout_seconds <= 0
        ):
            raise ValueError("user-stream open_timeout_seconds must be positive")
        ensure_binance_no_proxy()
        listen_key = await asyncio.to_thread(self.start_user_data_stream)
        encoded_key = quote(listen_key, safe="")
        websocket = None
        for template in FUTURES_USER_STREAM_URL_TEMPLATES[self.mode.value]:
            try:
                websocket = await websockets.connect(
                    template.format(listen_key=encoded_key),
                    ping_interval=20,
                    ping_timeout=20,
                    open_timeout=float(open_timeout_seconds),
                    close_timeout=10,
                    max_size=1_048_576,
                    proxy=None,
                )
                break
            except Exception:  # noqa: BLE001 - endpoint fallback
                pass
        if websocket is None:
            with suppress(Exception):
                await asyncio.to_thread(self.close_user_data_stream)
            raise RuntimeError(
                "exchange user-stream endpoints are unavailable"
            ) from None
        return BinanceFuturesUserStreamConnection(
            self,
            websocket,
            keepalive_seconds=keepalive_seconds,
        )

    @property
    def clock_offset_ms(self) -> int:
        return self._clock_offset_ms

    def _signed_call(self, call: Callable[[Any], Any]) -> Any:
        self._ensure_clock_sync()

        def invoke() -> Any:
            token = _SDK_TIMESTAMP_OFFSET_MS.set(self._clock_offset_ms)
            try:
                return call(self._client())
            finally:
                _SDK_TIMESTAMP_OFFSET_MS.reset(token)

        try:
            return invoke()
        except Exception as exc:
            if not _is_timestamp_error(exc):
                raise
            self._ensure_clock_sync(force=True)
            return invoke()

    def _ensure_clock_sync(self, *, force: bool = False) -> None:
        now = time.monotonic()
        if not force and self._clock_synced_at and now - self._clock_synced_at < 300:
            return
        with self._clock_sync_lock:
            now = time.monotonic()
            if not force and self._clock_synced_at and now - self._clock_synced_at < 300:
                return
            client = self._client()
            server_time = getattr(client.rest_api, "check_server_time", None)
            if not callable(server_time):
                self._clock_offset_ms = 0
                self._clock_synced_at = now
                return
            before = _local_timestamp_ms()
            payload = to_jsonable(server_time().data())
            after = _local_timestamp_ms()
            if not isinstance(payload, dict) or "serverTime" not in payload:
                raise RuntimeError("exchange server time response is invalid")
            midpoint = before + (after - before) // 2
            self._clock_offset_ms = int(payload["serverTime"]) - midpoint - 250
            self._clock_synced_at = time.monotonic()

    def response_payload(self, response: Any) -> dict[str, Any]:
        return futures_response_payload(response, environment=self.mode)

    def validate_write(
        self,
        *,
        confirmation: str | None,
        order_notional: float | None = None,
        leverage: float | None = None,
        reduces_exposure: bool = False,
        requires_order_notional: bool = True,
    ) -> None:
        self.safety.validate_write(
            self.mode,
            confirmation=confirmation,
            order_notional=order_notional,
            leverage=leverage,
            reduces_exposure=reduces_exposure,
            requires_order_notional=requires_order_notional,
        )

    # --- signed account/position/order reads ---------------------------------
    def account(self) -> dict[str, Any]:
        data = to_jsonable(self._signed_call(
            lambda client: client.rest_api.account_information_v3()
        ).data())
        return normalize_futures_account(
            data if isinstance(data, dict) else {},
            base_url=self.base_url,
            mode=self.mode,
        )

    def positions(self, *, symbol: str | None = None) -> list[dict[str, Any]]:
        kwargs = {"symbol": symbol} if symbol else {}
        rows = to_jsonable(self._signed_call(
            lambda client: client.rest_api.position_information_v3(**kwargs)
        ).data())
        rows = rows if isinstance(rows, list) else []
        return [normalize_futures_position(item) for item in rows]

    def position_configuration(self, *, symbol: str) -> dict[str, Any]:
        """Return flat-capable symbol margin/leverage configuration via V2."""
        normalized_symbol = str(symbol).strip().upper()
        rows = to_jsonable(self._signed_call(
            lambda client: client.rest_api.position_information_v2(
                symbol=normalized_symbol,
            )
        ).data())
        rows = rows if isinstance(rows, list) else []
        matches = [
            normalize_futures_position(item)
            for item in rows
            if str(item.get("symbol", "")).upper() == normalized_symbol
        ]
        if not matches:
            raise RuntimeError("venue position configuration is unavailable")
        return next(
            (item for item in matches if item["positionSide"] == "BOTH"),
            matches[0],
        )

    def open_orders(self, *, symbol: str | None = None) -> list[dict[str, Any]]:
        kwargs = {"symbol": symbol} if symbol else {}
        rows = to_jsonable(self._signed_call(
            lambda client: client.rest_api.current_all_open_orders(**kwargs)
        ).data())
        rows = rows if isinstance(rows, list) else []
        return [normalize_futures_order(item) for item in rows]

    def position_mode(self) -> dict[str, Any]:
        data = to_jsonable(self._signed_call(
            lambda client: client.rest_api.get_current_position_mode()
        ).data())
        data = data if isinstance(data, dict) else {}
        return {"dualSidePosition": bool(data.get("dualSidePosition"))}

    def order_history(self, *, symbol: str, limit: int = 100) -> list[dict[str, Any]]:
        rows = to_jsonable(self._signed_call(
            lambda client: client.rest_api.all_orders(symbol=symbol, limit=limit)
        ).data())
        rows = rows if isinstance(rows, list) else []
        return [normalize_futures_order(item) for item in rows]

    # --- public market reads -------------------------------------------------
    async def mark_price(self, *, symbol: str) -> dict[str, Any]:
        payload = await self.public().premium_index(symbol=symbol)
        return normalize_futures_mark_price(payload if isinstance(payload, dict) else {})

    async def klines(self, *, symbol: str, interval: str, limit: int = 500) -> list[dict[str, Any]]:
        rows = await self.public().klines(symbol=symbol, interval=interval, limit=limit)
        return [normalize_futures_kline_bar(item) for item in rows]

    # --- signed reads ---------------------------------------------------------
    def trades(self, *, symbol: str, limit: int = 100) -> list[dict[str, Any]]:
        rows = to_jsonable(self._signed_call(
            lambda client: client.rest_api.account_trade_list(
                symbol=symbol,
                limit=limit,
            )
        ).data())
        rows = rows if isinstance(rows, list) else []
        return [normalize_futures_trade(item) for item in rows]

    def income(
        self, *, symbol: str | None = None, income_type: str | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        kwargs: dict[str, Any] = {"limit": limit}
        if symbol:
            kwargs["symbol"] = symbol
        if income_type:
            kwargs["income_type"] = income_type
        rows = to_jsonable(self._signed_call(
            lambda client: client.rest_api.get_income_history(**kwargs)
        ).data())
        rows = rows if isinstance(rows, list) else []
        return [normalize_futures_income(item) for item in rows]

    def leverage_brackets(self, *, symbol: str) -> list[dict[str, Any]]:
        rows = to_jsonable(self._signed_call(
            lambda client: client.rest_api.notional_and_leverage_brackets(
                symbol=symbol
            )
        ).data())
        # Single-symbol queries may return one object or a one-item list.
        if isinstance(rows, dict):
            rows = [rows]
        rows = rows if isinstance(rows, list) else []
        return [normalize_futures_leverage_bracket(item) for item in rows]

    # --- public reads ---------------------------------------------------------
    async def funding_rate_history(self, *, symbol: str, limit: int = 100) -> list[dict[str, Any]]:
        payload = await self.public().funding_rate(symbol=symbol, limit=limit)
        return [normalize_futures_funding_rate(item) for item in payload]

    # --- writes ---------------------------------------------------------------
    def place_order(
        self,
        payload: dict[str, Any],
        *,
        live_confirmation: str | None = None,
        reference_price: float | None = None,
        risk_approval: Any = None,
    ) -> Any:
        """Place an order from a pre-built /fapi/v1/order payload (snake_case keys)."""
        quantity = _optional_float(payload.get("quantity"))
        reference_price = (
            _optional_float(payload.get("price"))
            or _optional_float(payload.get("stop_price"))
            or _optional_float(reference_price)
        )
        notional = (
            quantity * reference_price
            if quantity is not None and reference_price is not None
            else None
        )
        reduces_exposure = _truthy(payload.get("reduce_only")) or _truthy(
            payload.get("close_position")
        )
        self.validate_write(
            confirmation=live_confirmation,
            order_notional=notional,
            reduces_exposure=reduces_exposure,
        )
        decision_id: str | None = None
        if self.mode is TradingMode.LIVE and not reduces_exposure:
            decision_id = _validate_live_risk_approval(
                risk_approval,
                payload,
                order_notional=notional,
            )
        if decision_id is not None:
            leverage = self._signed_call(
                lambda client: _current_symbol_leverage(
                    client,
                    payload.get("symbol"),
                )
            )
            self.validate_write(
                confirmation=live_confirmation,
                order_notional=notional,
                leverage=leverage,
            )
            with self._approval_lock:
                if decision_id in self._consumed_risk_decisions:
                    raise LiveTradingDisabled(
                        "Live opening order refused: canonical risk approval was already consumed."
                    )
                self._consumed_risk_decisions.add(decision_id)
        return self._signed_call(
            lambda client: place_futures_order(client, payload)
        )

    def cancel_order(
        self,
        *,
        symbol: str,
        order_id: int,
        recv_window: int | None = None,
        live_confirmation: str | None = None,
    ) -> Any:
        self.validate_write(confirmation=live_confirmation, reduces_exposure=True)
        return self._signed_call(
            lambda client: client.rest_api.cancel_order(
                symbol=symbol,
                order_id=order_id,
                recv_window=recv_window,
            )
        )

    def cancel_all_orders(
        self,
        *,
        symbol: str,
        recv_window: int | None = None,
        live_confirmation: str | None = None,
    ) -> Any:
        self.validate_write(confirmation=live_confirmation, reduces_exposure=True)
        return self._signed_call(
            lambda client: client.rest_api.cancel_all_open_orders(
                symbol=symbol,
                recv_window=recv_window,
            )
        )

    def change_leverage(
        self,
        *,
        symbol: str,
        leverage: int,
        recv_window: int | None = None,
        live_confirmation: str | None = None,
    ) -> Any:
        self.validate_write(
            confirmation=live_confirmation,
            leverage=leverage,
            requires_order_notional=False,
        )
        def change(client: Any) -> Any:
            if self.mode is TradingMode.LIVE:
                _require_no_open_orders(client, symbol=symbol)
            return client.rest_api.change_initial_leverage(
                symbol=symbol,
                leverage=leverage,
                recv_window=recv_window,
            )

        return self._signed_call(change)

    def change_margin_type(
        self,
        *,
        symbol: str,
        margin_type: Any,
        recv_window: int | None = None,
        live_confirmation: str | None = None,
    ) -> Any:
        self.validate_write(
            confirmation=live_confirmation,
            requires_order_notional=False,
        )
        def change(client: Any) -> Any:
            if self.mode is TradingMode.LIVE:
                _require_no_open_orders(client, symbol=symbol)
                _require_flat_positions(client, symbol=symbol)
            return client.rest_api.change_margin_type(
                symbol=symbol,
                margin_type=margin_type,
                recv_window=recv_window,
            )

        return self._signed_call(change)

    def change_position_mode(
        self,
        *,
        dual_side_position: bool,
        recv_window: int | None = None,
        live_confirmation: str | None = None,
    ) -> Any:
        self.validate_write(
            confirmation=live_confirmation,
            requires_order_notional=False,
        )
        def change(client: Any) -> Any:
            if self.mode is TradingMode.LIVE:
                _require_no_open_orders(client)
                _require_flat_positions(client)
            return client.rest_api.change_position_mode(
                dual_side_position=("true" if dual_side_position else "false"),
                recv_window=recv_window,
            )

        return self._signed_call(change)


def _is_timestamp_error(exc: BaseException) -> bool:
    codes = (
        getattr(exc, "status_code", None),
        getattr(exc, "code", None),
        getattr(exc, "error_code", None),
    )
    return -1021 in codes or re.search(r"(?<!\d)-1021(?!\d)", str(exc)) is not None


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _current_symbol_leverage(client: Any, symbol: Any) -> float:
    normalized = str(symbol or "").strip().upper()
    if not normalized:
        raise LiveTradingDisabled("Live opening orders require a symbol for leverage validation.")
    payload = to_jsonable(
        client.rest_api.position_information_v3(symbol=normalized).data()
    )
    rows = payload if isinstance(payload, list) else [payload]
    leverages = [
        value
        for row in rows
        if isinstance(row, dict)
        and str(row.get("symbol") or normalized).upper() == normalized
        and (value := _optional_float(row.get("leverage"))) is not None
        and value > 0
    ]
    if not leverages:
        raise LiveTradingDisabled(
            "Live opening order refused: current venue leverage is unavailable."
        )
    return max(leverages)


def _validate_live_risk_approval(
    approval: Any,
    payload: dict[str, Any],
    *,
    order_notional: float | None,
) -> str:
    decision = getattr(approval, "decision", None)
    intent = getattr(approval, "intent", None)
    accepted = getattr(approval, "accepted", False)
    if (
        accepted is not True
        or not isinstance(decision, RiskDecision)
        or not isinstance(intent, RiskOrderIntent)
        or decision.outcome not in {GateDecision.PASS, GateDecision.CLIP}
        or decision.backend is not ExecutionBackend.LIVE
    ):
        raise LiveTradingDisabled(
            "Live opening order requires a canonical risk approval."
        )
    symbol = str(payload.get("symbol") or "").upper()
    side = str(payload.get("side") or "").upper()
    position_side = str(payload.get("position_side") or "BOTH").upper()
    quantity = _optional_float(payload.get("quantity"))
    if (
        symbol != intent.symbol
        or side != intent.side.value
        or position_side != intent.position_side.value
        or quantity is None
        or Decimal(str(quantity)) != decision.approved_quantity
    ):
        raise LiveTradingDisabled(
            "Live opening order differs from its canonical risk approval."
        )
    if order_notional is not None:
        approved = decision.approved_notional_amount
        observed = Decimal(str(order_notional))
        tolerance = max(abs(approved), abs(observed), Decimal(1)) * Decimal("1E-12")
        if abs(approved - observed) > tolerance:
            raise LiveTradingDisabled(
                "Live opening order notional differs from its canonical risk approval."
            )
    return decision.decision_id


def _require_no_open_orders(client: Any, *, symbol: str | None = None) -> None:
    kwargs = {"symbol": str(symbol).upper()} if symbol else {}
    payload = to_jsonable(client.rest_api.current_all_open_orders(**kwargs).data())
    rows = payload if isinstance(payload, list) else []
    if rows:
        scope = f" for {str(symbol).upper()}" if symbol else ""
        raise LiveTradingDisabled(
            f"Live account change requires no open orders{scope}."
        )


def _require_flat_positions(client: Any, *, symbol: str | None = None) -> None:
    kwargs = {"symbol": str(symbol).upper()} if symbol else {}
    payload = to_jsonable(client.rest_api.position_information_v3(**kwargs).data())
    rows = payload if isinstance(payload, list) else []
    nonflat = [
        row
        for row in rows
        if isinstance(row, dict)
        and abs(_optional_float(row.get("positionAmt")) or 0.0) > 0
    ]
    if nonflat:
        scope = f" for {str(symbol).upper()}" if symbol else ""
        raise LiveTradingDisabled(
            f"Live account change requires a flat position{scope}."
        )
