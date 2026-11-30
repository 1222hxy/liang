"""Pydantic request and response DTOs for the LiangQuant API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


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
