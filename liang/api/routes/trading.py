"""Adapter-mediated spot and USD-M futures account and order routes."""

from __future__ import annotations

from typing import Any

from binance_common.errors import Error as BinanceSDKError
from binance_sdk_derivatives_trading_usds_futures.rest_api.models import (
    ChangeMarginTypeMarginTypeEnum,
)
from binance_sdk_spot.rest_api.models import (
    NewOrderSideEnum,
    NewOrderTimeInForceEnum,
    NewOrderTypeEnum,
    OrderTestSideEnum,
    OrderTestTimeInForceEnum,
    OrderTestTypeEnum,
)
from fastapi import APIRouter, HTTPException, Query

from ...cli import to_jsonable
from ..helpers import (
    _futures_adapter,
    _http_error,
    _market_symbol,
    _spot_adapter,
)
from ..normalizers import (
    normalize_order_item,
    normalize_trade_history_item,
)
from ..schemas import (
    CancelAllOrdersRequest,
    FuturesCancelAllRequest,
    FuturesCancelRequest,
    FuturesLeverageRequest,
    FuturesMarginTypeRequest,
    FuturesOrderRequest,
    FuturesPositionModeRequest,
    OrderRequest,
)

router = APIRouter(tags=["trading"])


@router.get("/api/account/balances")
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


@router.get("/api/orders/open")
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


@router.get("/api/orders/history")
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


@router.get("/api/orders/trades")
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


@router.post("/api/orders/test")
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


@router.post("/api/orders/place")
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


@router.post("/api/orders/cancel-all")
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


@router.get("/api/futures/account")
def futures_account() -> dict[str, Any]:
    try:
        return _futures_adapter().account()
    except (BinanceSDKError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


@router.get("/api/futures/positions")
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


@router.get("/api/futures/position-mode")
def futures_position_mode() -> dict[str, Any]:
    try:
        return _futures_adapter().position_mode()
    except (BinanceSDKError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


@router.get("/api/futures/orders/open")
def futures_open_orders(symbol: str = "BTCUSDT") -> dict[str, Any]:
    try:
        adapter = _futures_adapter()
        data = adapter.open_orders(symbol=_market_symbol(symbol))
        return {"baseUrl": adapter.base_url, "mode": adapter.mode.value, "data": data}
    except (BinanceSDKError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


@router.get("/api/futures/orders/history")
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


@router.get("/api/futures/trades/history")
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


@router.get("/api/futures/income")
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


@router.get("/api/futures/leverage-brackets")
def futures_leverage_brackets(symbol: str = "BTCUSDT") -> dict[str, Any]:
    try:
        adapter = _futures_adapter()
        data = adapter.leverage_brackets(symbol=_market_symbol(symbol))
        return {"baseUrl": adapter.base_url, "mode": adapter.mode.value, "data": data}
    except (BinanceSDKError, RuntimeError, ValueError) as exc:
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


@router.post("/api/futures/orders/place")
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


@router.post("/api/futures/orders/cancel")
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


@router.post("/api/futures/orders/cancel-all")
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


@router.post("/api/futures/leverage")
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


@router.post("/api/futures/margin-type")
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


@router.post("/api/futures/position-mode")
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
