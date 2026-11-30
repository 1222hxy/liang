"""LiangQuant Workbench FastAPI application package."""
# ruff: noqa: F401

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from ..futures_adapter import (
    normalize_futures_account as normalize_futures_account,
    normalize_futures_funding_rate as normalize_futures_funding_rate,
    normalize_futures_income as normalize_futures_income,
    normalize_futures_leverage_bracket as normalize_futures_leverage_bracket,
    normalize_futures_mark_price as normalize_futures_mark_price,
    normalize_futures_order as normalize_futures_order,
    normalize_futures_position as normalize_futures_position,
    normalize_futures_trade as normalize_futures_trade,
)
from ..risk.api import router as risk_router
from .helpers import (
    ASSET_RE,
    BACKTEST_TASK_MAX_COUNT,
    BACKTEST_TASK_TERMINAL_STATUSES,
    BACKTEST_TASK_TTL_SECONDS,
    BINANCE_PUBLIC_REST_BASE_URLS,
    BINANCE_PUBLIC_WS_BASE_URLS,
    MARKET_BASE_PRIORITY,
    MARKET_DEPTH_LEVELS,
    MARKET_INTERVALS,
    PLAYGROUND_DEFAULTS,
    PLAYGROUND_DEFAULTS_PROFILE,
    SYMBOL_RE,
    _client_dataset_inventory,
    _collector_request,
    _date_only,
    _first_present,
    _float,
    _fund_pool_path,
    _fund_pool_response,
    _futures_adapter,
    _guess_report_kind,
    _http_error,
    _is_relative_to,
    _iso_utc,
    _joined_present,
    _load_fund_pool,
    _market_asset,
    _market_depth,
    _market_depth_limit,
    _market_interval,
    _market_symbol,
    _normalize_fund_pool_item,
    _optional_float,
    _path_for_client,
    _price_qty,
    _relative_path,
    _resolve_analysis_report_path,
    _resolve_client_path,
    _resolve_data_path,
    _resolve_output_path,
    _resolve_report_or_data,
    _resolve_reports_child_path,
    _spot_adapter,
    _utc_date_range_ns,
)
from .jobs import (
    _apply_playground_defaults,
    _apply_snapshot_strategy_params,
    _emit_backtest_event,
    _evict_stale_backtest_tasks,
    _freeze_backtest_source,
    _freeze_strategy_bundle_source,
    _parse_playground_date,
    _persist_playground_attempt,
    _playground_error_payload,
    _safe_persist_playground_attempt,
    _validate_backtest_request,
    _validate_bundle_workflow,
    require_backtest_task,
    run_backtest_task,
    run_bar_warehouse_sync_task,
    run_validation_task,
)
from .normalizers import (
    build_futures_stream_names,
    build_market_stream_names,
    normalize_agg_trade,
    normalize_depth_event,
    normalize_depth_snapshot,
    normalize_exchange_symbol,
    normalize_futures_symbol_rules,
    normalize_kline_event,
    normalize_kline_row,
    normalize_market_stream_message,
    normalize_market_symbol_listing,
    normalize_order_item,
    normalize_symbol_trading_rules,
    normalize_ticker24,
    normalize_trade_event,
    normalize_trade_history_item,
)
from .routes.backtests import (
    _normalize_local_strategy_run,
    _sse_frame,
    analysis_datasets,
    analysis_prepare_data,
    analysis_run,
    analysis_run_hft,
    analysis_runs,
    analysis_upload_csv,
    backtest_result,
    backtest_status,
    backtest_stream,
    cancel_backtest,
    create_backtest,
    create_backtest_validation,
    create_bar_warehouse_sync,
    delete_analysis_run,
    delete_backtest,
    export_analysis,
    generate_analysis_sample,
    get_fund_pool,
    l1_collector_status,
    l1_datasets,
    list_backtest_strategies,
    list_backtests,
    local_strategies,
    local_strategy_runs,
    playground_defaults,
    put_fund_pool,
    report,
    reports,
    router as backtests_router,
    run_tiny_maker,
    update_l1_collector_watchlist,
    validate_l1_data,
)
from .routes.market import (
    binance_coverage,
    connect_public_futures_stream,
    connect_public_market_stream,
    fetch_futures_symbols,
    fetch_public_depth,
    fetch_public_json,
    fetch_public_klines,
    fetch_public_recent_trades,
    fetch_public_symbol_info,
    fetch_public_symbols,
    fetch_public_ticker24,
    futures_depth,
    futures_funding_rate_history,
    futures_klines,
    futures_mark_price,
    futures_recent_trades,
    futures_symbol_info,
    futures_symbols,
    futures_ticker24,
    futures_ws,
    health,
    market_depth_snapshot,
    market_klines,
    market_recent_trades,
    market_symbol_info,
    market_symbols,
    market_ticker24,
    market_ws,
    router as market_router,
    ticker,
)
from .routes.trading import (
    _futures_order_payload,
    balances,
    cancel_all_orders,
    futures_account,
    futures_cancel_all,
    futures_cancel_order,
    futures_change_leverage,
    futures_change_margin_type,
    futures_income,
    futures_leverage_brackets,
    futures_open_orders,
    futures_order_history,
    futures_place_order,
    futures_position_mode,
    futures_positions,
    futures_set_position_mode,
    futures_trade_history,
    open_orders,
    order_history,
    place_order,
    router as trading_router,
    test_order,
    trade_history,
)
from .schemas import (
    ApiError,
    BacktestAnalysisGenerateRequest,
    BacktestCreateRequest,
    BacktestCsvUploadRequest,
    BacktestDataPrepareRequest,
    BacktestHftRunRequest,
    BarWarehouseSyncRequest,
    CancelAllOrdersRequest,
    FundPoolItem,
    FundPoolRequest,
    FuturesCancelAllRequest,
    FuturesCancelRequest,
    FuturesLeverageRequest,
    FuturesMarginTypeRequest,
    FuturesOrderRequest,
    FuturesPositionModeRequest,
    L1DatasetValidateRequest,
    L1WatchlistRequest,
    OrderRequest,
    TinyMakerRequest,
)

APP_ROOT = Path(__file__).resolve().parent.parent.parent
DATA_ROOT = APP_ROOT / "data"
REPORTS_ROOT = APP_ROOT / "reports"
ANALYSIS_REPORTS_ROOT = REPORTS_ROOT / "backtests"
HFT_RAW_REPORTS_ROOT = REPORTS_ROOT / "hft-raw"
BACKTEST_TASKS: dict[str, dict[str, Any]] = {}


def create_app() -> FastAPI:
    application = FastAPI(title="LiangQuant Workbench API", version="0.1.0")
    application.add_middleware(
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
    application.include_router(risk_router)
    application.include_router(market_router)
    application.include_router(trading_router)
    application.include_router(backtests_router)
    return application


app = create_app()
