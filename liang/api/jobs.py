"""Asynchronous task runners for backtests, validation suites, and bar warehouse sync."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import sys
import time
import traceback
import uuid
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from .helpers import (
    BACKTEST_TASK_MAX_COUNT,
    BACKTEST_TASK_TERMINAL_STATUSES,
    BACKTEST_TASK_TTL_SECONDS,
    PLAYGROUND_DEFAULTS,
    PLAYGROUND_DEFAULTS_PROFILE,
    _date_only,
    _iso_utc,
    _market_interval,
    _market_symbol,
    _path_for_client,
    _resolve_data_path,
    _utc_date_range_ns,
)
from .schemas import BacktestCreateRequest, BarWarehouseSyncRequest


def _api():
    return sys.modules["liang.api"]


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
    from ..backtest.analysis import (
        generate_analysis_bundle,
        load_analysis_report,
        write_analysis_report,
    )

    task = _api().BACKTEST_TASKS[task_id]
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
            from ..backtest.analysis import generate_l1_analysis_bundle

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
                reports_root=_api().ANALYSIS_REPORTS_ROOT,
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
                reports_root=_api().ANALYSIS_REPORTS_ROOT,
                data_root=_api().DATA_ROOT,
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
        report_path = _path_for_client(report_file, _api().ANALYSIS_REPORTS_ROOT)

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
    from ..backtest.bar_collector import backfill, on_demand
    from ..backtest.warehouse import timestamp_seconds

    task = _api().BACKTEST_TASKS[task_id]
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
                root=_api().DATA_ROOT / "bars",
                download_root=_api().DATA_ROOT / "binance" / "klines",
                market=request.market,
                on_progress=on_progress,
            )
        else:
            result = await asyncio.to_thread(
                on_demand,
                request.symbol,
                start_time,
                end_time,
                root=_api().DATA_ROOT / "bars",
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
    from ..backtest.analysis import (
        generate_validation_bundle,
        load_analysis_report,
        write_analysis_report,
    )

    task = _api().BACKTEST_TASKS[task_id]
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
            reports_root=_api().ANALYSIS_REPORTS_ROOT,
            data_root=_api().DATA_ROOT,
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
        report_path = _path_for_client(report_file, _api().ANALYSIS_REPORTS_ROOT)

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
    task = _api().BACKTEST_TASKS.get(backtest_id)
    if not task:
        raise HTTPException(status_code=404, detail="Backtest task not found.")
    return task


def _evict_stale_backtest_tasks() -> None:
    now = int(time.time())
    for task_id, task in list(_api().BACKTEST_TASKS.items()):
        if task["status"] in BACKTEST_TASK_TERMINAL_STATUSES and now - task["createdAt"] > BACKTEST_TASK_TTL_SECONDS:
            del _api().BACKTEST_TASKS[task_id]

    overflow = len(_api().BACKTEST_TASKS) - BACKTEST_TASK_MAX_COUNT
    if overflow <= 0:
        return
    terminal_tasks = sorted(
        (item for item in _api().BACKTEST_TASKS.items() if item[1]["status"] in BACKTEST_TASK_TERMINAL_STATUSES),
        key=lambda item: item[1]["createdAt"],
    )
    for task_id, _task in terminal_tasks[:overflow]:
        del _api().BACKTEST_TASKS[task_id]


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
    from ..backtest.analysis import declared_script_config, declared_script_universe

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
    root = _api().ANALYSIS_REPORTS_ROOT / "_quick_runs"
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
    from ..backtest.analysis import STRATEGY_PRESETS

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
    from ..local_strategies import STRATEGIES_ROOT
    from ..strategy import SDK_VERSION
    from ..strategy_bundles import (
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
    from ..backtest.analysis import declared_script_config
    from ..local_strategies import (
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
