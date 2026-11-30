"""Backtest jobs, SSE progress streams, analysis reports, datasets, and local strategies."""

from __future__ import annotations

import asyncio
import json
import math
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse

from ..helpers import (
    BACKTEST_TASK_TERMINAL_STATUSES,
    PLAYGROUND_DEFAULTS,
    PLAYGROUND_DEFAULTS_PROFILE,
    _client_dataset_inventory,
    _fund_pool_path,
    _fund_pool_response,
    _guess_report_kind,
    _http_error,
    _iso_utc,
    _load_fund_pool,
    _market_interval,
    _market_symbol,
    _normalize_fund_pool_item,
    _path_for_client,
    _relative_path,
    _resolve_analysis_report_path,
    _resolve_report_or_data,
)
from ..jobs import (
    _apply_playground_defaults,
    _apply_snapshot_strategy_params,
    _emit_backtest_event,
    _evict_stale_backtest_tasks,
    _freeze_backtest_source,
    _freeze_strategy_bundle_source,
    _validate_backtest_request,
    require_backtest_task,
    run_backtest_task,
    run_bar_warehouse_sync_task,
    run_validation_task,
)
from ..schemas import (
    BacktestAnalysisGenerateRequest,
    BacktestCreateRequest,
    BacktestCsvUploadRequest,
    BacktestDataPrepareRequest,
    BacktestHftRunRequest,
    BarWarehouseSyncRequest,
    FundPoolRequest,
    L1DatasetValidateRequest,
    L1WatchlistRequest,
    TinyMakerRequest,
)

router = APIRouter(tags=["backtests"])


def _api():
    return sys.modules["liang.api"]


@router.get("/api/fund-pool")
def get_fund_pool() -> dict[str, Any]:
    payload = _load_fund_pool()
    return _fund_pool_response(payload.get("items", []))


@router.put("/api/fund-pool")
def put_fund_pool(request: FundPoolRequest) -> dict[str, Any]:
    items = [_normalize_fund_pool_item(item) for item in request.items]
    path = _fund_pool_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"items": items}, indent=2, sort_keys=True), encoding="utf-8")
    return _fund_pool_response(items)


@router.get("/api/backtests/reports")
def reports() -> dict[str, Any]:
    _api().REPORTS_ROOT.mkdir(parents=True, exist_ok=True)
    _api().DATA_ROOT.mkdir(parents=True, exist_ok=True)
    files = []
    for root in [_api().REPORTS_ROOT, _api().DATA_ROOT / "hft"]:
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


@router.get("/api/backtests/report")
def report(
    path: str = Query(...),
    kind: Literal["strategy", "bbo", "hft-data"] = "strategy",
) -> dict[str, Any]:
    target = _resolve_report_or_data(path)
    try:
        if kind == "strategy":
            from ...backtest.microstructure.hftbacktest.runner import summarize_tiny_maker_output

            return summarize_tiny_maker_output(target)
        if kind == "bbo":
            from ...backtest.microstructure.hftbacktest.runner import report_bbo_probe

            return report_bbo_probe(target)
        from ...backtest.microstructure.hftbacktest.data import summarize_hft_npz

        return summarize_hft_npz(target)
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        raise _http_error(exc)


@router.post("/api/backtests/run-tiny-maker")
def run_tiny_maker(request: TinyMakerRequest) -> dict[str, Any]:
    raise HTTPException(status_code=410, detail="HftBacktest is archived and frozen")


@router.post("/api/backtests")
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
        _api()._persist_playground_attempt(task_id, request, status="queued")
    _api().BACKTEST_TASKS[task_id] = task
    _emit_backtest_event(task, task_id, "progress", progress=0, processedBars=0, totalBars=0, message=task["message"])
    task["runner"] = asyncio.create_task(run_backtest_task(task_id=task_id, request=request))
    return {
        "backtestId": task_id,
        "configSnapshotId": task["configSnapshotId"],
        "status": task["status"],
        "progress": task["progress"],
        "reportPath": task["reportPath"],
    }


@router.post("/api/market-data/bars/sync")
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
    _api().BACKTEST_TASKS[task_id] = task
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


@router.post("/api/backtests/validate")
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
    _api().BACKTEST_TASKS[task_id] = task
    _emit_backtest_event(task, task_id, "progress", progress=0, processedBars=0, totalBars=0, message=task["message"])
    task["runner"] = asyncio.create_task(run_validation_task(task_id=task_id, request=request))
    return {
        "backtestId": task_id,
        "configSnapshotId": task["configSnapshotId"],
        "status": task["status"],
        "progress": task["progress"],
        "reportPath": task["reportPath"],
    }


@router.get("/api/backtests")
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
            for task_id, task in sorted(_api().BACKTEST_TASKS.items(), key=lambda item: item[1]["createdAt"], reverse=True)
            if task.get("kind") != "bar-sync"
        ]
    }


@router.get("/api/backtests/{backtest_id}/status")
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


@router.get("/api/backtests/{backtest_id}/stream")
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


@router.get("/api/backtests/{backtest_id}/result")
def backtest_result(backtest_id: str) -> dict[str, Any]:
    from ...backtest.analysis import load_analysis_report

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


@router.post("/api/backtests/{backtest_id}/cancel")
def cancel_backtest(backtest_id: str) -> dict[str, Any]:
    task = require_backtest_task(backtest_id)
    if task["status"] in BACKTEST_TASK_TERMINAL_STATUSES:
        raise HTTPException(status_code=409, detail=f"Backtest is already {task['status']}.")
    task["runner"].cancel()
    return {"backtestId": backtest_id, "status": task["status"]}


@router.delete("/api/backtests/{backtest_id}")
def delete_backtest(backtest_id: str) -> dict[str, Any]:
    task = require_backtest_task(backtest_id)
    if task["status"] not in BACKTEST_TASK_TERMINAL_STATUSES:
        raise HTTPException(status_code=409, detail="Cannot delete a backtest task that is still running.")
    del _api().BACKTEST_TASKS[backtest_id]
    return {"backtestId": backtest_id, "deleted": True}


@router.get("/api/backtests/analysis/runs")
def analysis_runs(
    include_drafts: bool = Query(default=False, alias="includeDrafts"),
    strategy_path: str | None = Query(default=None, alias="strategyPath"),
) -> dict[str, Any]:
    from ...backtest.analysis import ensure_mock_reports, list_analysis_reports

    _api().ANALYSIS_REPORTS_ROOT.mkdir(parents=True, exist_ok=True)
    if not list(_api().ANALYSIS_REPORTS_ROOT.glob("*.json")):
        ensure_mock_reports(_api().ANALYSIS_REPORTS_ROOT)
    items = []
    for item in list_analysis_reports(_api().ANALYSIS_REPORTS_ROOT):
        if item.get("draft") and not include_drafts:
            continue
        if strategy_path and item.get("sourcePath") != strategy_path:
            continue
        path = Path(item["path"])
        item = {**item, "path": _path_for_client(path, _api().ANALYSIS_REPORTS_ROOT)}
        items.append(item)
    return {"runs": items}


@router.get("/api/backtests/analysis/run")
def analysis_run(path: str = Query(...)) -> dict[str, Any]:
    from ...backtest.analysis import load_analysis_report

    target = _resolve_analysis_report_path(path)
    try:
        return load_analysis_report(target)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise _http_error(exc)


@router.delete("/api/backtests/analysis/run")
def delete_analysis_run(path: str = Query(...)) -> dict[str, Any]:
    target = _resolve_analysis_report_path(path)
    try:
        target.unlink()
        (target.parent / "_report_index" / f"{target.name}.index.json").unlink(missing_ok=True)
    except OSError as exc:
        raise _http_error(exc)
    return {
        "deleted": True,
        "path": _path_for_client(target, _api().ANALYSIS_REPORTS_ROOT),
        "name": target.name,
    }


@router.post("/api/backtests/analysis/generate-sample")
def generate_analysis_sample(request: BacktestAnalysisGenerateRequest) -> dict[str, Any]:
    from ...backtest.analysis import generate_analysis_bundle

    try:
        result = generate_analysis_bundle(
            symbol=_market_symbol(request.symbol),
            interval=_market_interval(request.interval),
            start_date=request.start_date,
            end_date=request.end_date,
            initial_capital=request.initial_capital,
            reports_root=_api().ANALYSIS_REPORTS_ROOT,
            data_root=_api().DATA_ROOT,
            use_binance_data=request.use_binance_data,
            strategies=request.strategies or None,
            custom_strategies=[request.custom_strategy] if request.custom_strategy else None,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)

    created = [{**item, "path": _path_for_client(Path(item["path"]), _api().ANALYSIS_REPORTS_ROOT)} for item in result["created"]]
    return {**result, "created": created}


@router.get("/api/backtests/strategies")
def list_backtest_strategies() -> dict[str, Any]:
    """All selectable preset strategies (spot + futures + runtime), for the picker."""
    from ...backtest.analysis import STRATEGY_PRESETS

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


@router.get("/api/strategies/local")
def local_strategies() -> dict[str, Any]:
    from ...strategy_bundles import list_strategy_descriptors

    return {"schemaVersion": 2, "strategies": list_strategy_descriptors()}


@router.get("/api/strategies/local/runs")
def local_strategy_runs(
    source_path: str | None = Query(default=None, alias="sourcePath"),
    strategy_id: str | None = Query(default=None, alias="strategyId"),
) -> dict[str, Any]:
    from ...backtest.analysis import list_analysis_reports
    from ...local_strategies import LocalStrategyPathError, resolve_local_strategy_path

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
    root = _api().ANALYSIS_REPORTS_ROOT / "_quick_runs"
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
    for index in list_analysis_reports(_api().ANALYSIS_REPORTS_ROOT):
        if not matches(index):
            continue
        path = Path(index["path"])
        client_path = _path_for_client(path, _api().ANALYSIS_REPORTS_ROOT)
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


@router.get("/api/backtests/playground/defaults")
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


@router.get("/api/backtests/analysis/datasets")
def analysis_datasets() -> dict[str, Any]:
    from ...backtest.analysis import dataset_inventory

    inventory = dataset_inventory(_api().DATA_ROOT)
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


@router.get("/api/market-data/l1/datasets")
def l1_datasets() -> dict[str, Any]:
    from ...marketdata.l1 import inventory_l1_datasets, inventory_l1_features

    try:
        root = _api().DATA_ROOT / "l1"
        items = [*inventory_l1_datasets(root), *inventory_l1_features(root)]
        return {"datasets": _client_dataset_inventory({"l1Datasets": items})["l1Datasets"]}
    except (OSError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


@router.post("/api/market-data/l1/validate")
def validate_l1_data(request: L1DatasetValidateRequest) -> dict[str, Any]:
    from ...marketdata.l1 import validate_l1_dataset

    try:
        return validate_l1_dataset(
            _api().DATA_ROOT / "l1",
            symbol=_market_symbol(request.symbol),
            start_ns=request.start_ns,
            end_ns=request.end_ns,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)


@router.get("/api/market-data/l1/collector")
async def l1_collector_status() -> dict[str, Any]:
    return await _api()._collector_request("GET", "/status")


@router.put("/api/market-data/l1/collector/watchlist")
async def update_l1_collector_watchlist(request: L1WatchlistRequest) -> dict[str, Any]:
    symbols = [_market_symbol(symbol) for symbol in request.symbols]
    return await _api()._collector_request("PUT", "/watchlist", json_payload={"symbols": symbols})


@router.post("/api/backtests/analysis/upload-csv")
def analysis_upload_csv(request: BacktestCsvUploadRequest) -> dict[str, Any]:
    from ...backtest.analysis import dataset_inventory, import_csv_klines

    try:
        result = import_csv_klines(
            file_name=request.file_name,
            content=request.content,
            symbol=_market_symbol(request.symbol),
            interval=_market_interval(request.interval),
            exchange=request.exchange,
            market_type=request.market_type,
            data_root=_api().DATA_ROOT,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)

    inventory = dataset_inventory(_api().DATA_ROOT)
    client_inventory = _client_dataset_inventory(inventory)
    dataset = {**result["dataset"], "path": _path_for_client(Path(result["dataset"]["path"]), _api().DATA_ROOT)}
    return {
        **result,
        "dataset": dataset,
        "inventory": client_inventory,
    }


@router.post("/api/backtests/analysis/prepare-data")
def analysis_prepare_data(request: BacktestDataPrepareRequest) -> dict[str, Any]:
    from ...backtest.analysis import dataset_inventory, prepare_binance_klines

    try:
        result = prepare_binance_klines(
            symbol=_market_symbol(request.symbol),
            interval=_market_interval(request.interval),
            start_date=request.start_date,
            end_date=request.end_date,
            data_root=_api().DATA_ROOT,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        raise _http_error(exc)

    files = [{**item, "path": _path_for_client(Path(item["path"]), _api().DATA_ROOT)} for item in result["files"]]
    inventory = dataset_inventory(_api().DATA_ROOT)
    client_inventory = _client_dataset_inventory(inventory)
    return {
        **result,
        "files": files,
        "inventory": client_inventory,
    }


@router.post("/api/backtests/analysis/run-hft")
def analysis_run_hft(request: BacktestHftRunRequest) -> dict[str, Any]:
    raise HTTPException(status_code=410, detail="HftBacktest is archived and frozen")


@router.get("/api/backtests/analysis/export")
def export_analysis(
    path: str = Query(...),
    format: Literal["json", "csv"] = "json",
) -> Response:
    from ...backtest.analysis import export_trades_csv, load_analysis_report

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
