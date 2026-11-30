"""Exchange payload normalizers for spot and USD-M futures market data and orders."""

from __future__ import annotations

import json
from typing import Any

from .helpers import (
    _first_present,
    _float,
    _joined_present,
    _optional_float,
    _price_qty,
)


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
