import asyncio
import json
import shutil
import threading
import time
import zipfile
from datetime import date
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from liang.api import (
    BACKTEST_TASKS,
    BarWarehouseSyncRequest,
    BacktestCreateRequest,
    FuturesOrderRequest,
    _apply_snapshot_strategy_params,
    _emit_backtest_event,
    _futures_order_payload,
    app,
    backtest_stream,
    build_futures_stream_names,
    build_market_stream_names,
    normalize_depth_event,
    normalize_exchange_symbol,
    normalize_futures_account,
    normalize_futures_mark_price,
    normalize_futures_order,
    normalize_futures_position,
    normalize_futures_symbol_rules,
    normalize_kline_event,
    normalize_market_symbol_listing,
    normalize_order_item,
    normalize_trade_event,
    normalize_trade_history_item,
    run_bar_warehouse_sync_task,
    run_validation_task,
)
from liang.futures_adapter import (
    normalize_futures_funding_rate,
    normalize_futures_income,
    normalize_futures_leverage_bracket,
    normalize_futures_trade,
)
from liang.network import ensure_binance_no_proxy


@pytest.fixture(autouse=True)
def _clean_api_tmp_dirs():
    tmp_root = Path(".tmp").resolve()
    yield
    if tmp_root.is_dir():
        for directory in tmp_root.glob("test-api-*"):
            shutil.rmtree(directory, ignore_errors=True)


def test_backtest_stream_broadcasts_terminal_event_to_every_subscriber():
    class ConnectedRequest:
        async def is_disconnected(self) -> bool:
            return False

    async def scenario() -> None:
        task_id = "bt_broadcast_test"
        task = {
            "status": "running",
            "events": [],
            "subscribers": set(),
        }
        BACKTEST_TASKS[task_id] = task
        first = await backtest_stream(task_id, ConnectedRequest())
        second = await backtest_stream(task_id, ConnectedRequest())
        readers = [
            asyncio.create_task(anext(first.body_iterator)),
            asyncio.create_task(anext(second.body_iterator)),
        ]
        try:
            for _attempt in range(10):
                await asyncio.sleep(0)
                if len(task["subscribers"]) == 2:
                    break
            assert len(task["subscribers"]) == 2

            task["status"] = "completed"
            _emit_backtest_event(task, task_id, "completed", reportPath="report.json")
            lines = await asyncio.wait_for(asyncio.gather(*readers), timeout=1.0)

            assert all(line.startswith("event: completed\ndata: ") for line in lines)
            assert all(line.endswith("\n\n") for line in lines)
        finally:
            for reader in readers:
                if not reader.done():
                    reader.cancel()
            await first.body_iterator.aclose()
            await second.body_iterator.aclose()
            BACKTEST_TASKS.pop(task_id, None)

        assert task["subscribers"] == set()

    asyncio.run(scenario())


def test_snapshot_market_defaults_script_execution_market():
    request = BacktestCreateRequest.model_validate({
        "configSnapshot": {
            "strategy": {
                "interface": "script",
                "params": {"sourceCode": "def initialize(c): pass\ndef handle_data(c, d): pass"},
            },
            "dataset": {"marketType": "spot"},
            "execution": {"matchingMode": "bar", "executionDelayBars": 1},
        },
    })

    mapped = _apply_snapshot_strategy_params(request)

    assert mapped.config_snapshot["strategy"]["market"] == "spot"
    assert mapped.config_snapshot["strategy"]["params"]["market"] == "spot"
    assert mapped.config_snapshot["strategy"]["params"]["fillLatencyBars"] == 0


def test_health_reports_demo_environment():
    client = TestClient(app)

    response = client.get("/api/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["environment"] == "BINANCE_DEMO"
    assert payload["baseUrl"] == "https://demo-api.binance.com"


def test_bar_warehouse_sync_reuses_task_status_and_stream(monkeypatch):
    BACKTEST_TASKS.clear()
    monkeypatch.setattr(
        "liang.backtest.bar_collector.on_demand",
        lambda *args, **kwargs: {
            "writtenRows": 3,
            "missingRanges": [],
            "months": ["2026-07"],
        },
    )
    with TestClient(app) as client:
        created = client.post(
            "/api/market-data/bars/sync",
            json={
                "symbol": "BTCUSDT",
                "startTime": "2026-07-01",
                "endTime": "2026-07-01",
                "market": "spot",
                "mode": "increment",
            },
        )
        assert created.status_code == 200
        task_id = created.json()["backtestId"]
        body = client.get(f"/api/backtests/{task_id}/stream").text
        status = client.get(f"/api/backtests/{task_id}/status").json()

        assert "event: completed" in body
        assert status["status"] == "completed"
        assert status["processedBars"] == 3
        assert all(
            item["backtestId"] != task_id
            for item in client.get("/api/backtests").json()["items"]
        )


def test_bar_warehouse_sync_emits_progress_before_worker_finishes(monkeypatch):
    release = threading.Event()

    def blocked_on_demand(*args, **kwargs):
        kwargs["on_progress"](720, 1440)
        assert release.wait(timeout=2)
        return {"writtenRows": 1440, "missingRanges": [], "months": ["2026-07"]}

    monkeypatch.setattr("liang.backtest.bar_collector.on_demand", blocked_on_demand)

    async def scenario() -> None:
        task_id = "bars_live_progress"
        queue: asyncio.Queue = asyncio.Queue()
        BACKTEST_TASKS[task_id] = {
            "status": "queued", "progress": 0, "message": "queued",
            "processedBars": 0, "totalBars": 0, "events": [],
            "subscribers": {queue},
        }
        runner = asyncio.create_task(run_bar_warehouse_sync_task(
            task_id=task_id,
            request=BarWarehouseSyncRequest(
                symbol="BTCUSDT", startTime="2026-07-01", endTime="2026-07-01",
                market="spot", mode="increment",
            ),
        ))
        try:
            while True:
                event = await asyncio.wait_for(queue.get(), timeout=1)
                if event.get("processedBars") == 720:
                    break
            assert event["type"] == "progress"
            assert not runner.done()
        finally:
            release.set()
            await runner
            BACKTEST_TASKS.pop(task_id, None)

    asyncio.run(scenario())


def test_validation_emits_monte_carlo_progress_before_worker_finishes(monkeypatch):
    release = threading.Event()

    def blocked_validation_bundle(*args, **kwargs):
        kwargs["on_progress"]("monteCarlo", 72)
        assert release.wait(timeout=2)
        raise RuntimeError("controlled validation stop")

    monkeypatch.setattr(
        "liang.backtest.analysis.generate_validation_bundle",
        blocked_validation_bundle,
    )

    async def scenario() -> None:
        task_id = "btv_live_monte_carlo"
        queue: asyncio.Queue = asyncio.Queue()
        BACKTEST_TASKS[task_id] = {
            "status": "queued", "progress": 0, "message": "queued",
            "processedBars": 0, "totalBars": 0, "events": [],
            "subscribers": {queue},
        }
        request = BacktestCreateRequest.model_validate({
            "configSnapshot": {
                "strategy": {"strategyId": "trend-follow"},
                "dataset": {
                    "symbol": "BTCUSDT", "timeframe": "1h",
                    "startTime": "2026-07-01", "endTime": "2026-07-02",
                    "dataSource": "mock",
                },
                "capital": {"initialBalance": 10_000},
            },
        })
        runner = asyncio.create_task(run_validation_task(task_id=task_id, request=request))
        try:
            while True:
                event = await asyncio.wait_for(queue.get(), timeout=1)
                if event.get("progress") == 72:
                    break
            assert event["type"] == "progress"
            assert "Monte Carlo" in event["message"]
            assert not runner.done()
        finally:
            release.set()
            await runner
            BACKTEST_TASKS.pop(task_id, None)

    asyncio.run(scenario())


def test_binance_coverage_lists_backend_data_sources():
    client = TestClient(app)

    response = client.get("/api/binance/coverage")

    assert response.status_code == 200
    payload = response.json()
    assert "demo API" in payload["policy"]
    groups = {item["group"]: item for item in payload["groups"]}
    assert "public-market-rest" in groups
    assert "GET /api/v3/klines" in groups["public-market-rest"]["implemented"]
    assert "demo-account-rest" in groups
    assert "POST /api/v3/order" in groups["demo-account-rest"]["implemented"]


def test_cors_allows_local_vite_fallback_port():
    client = TestClient(app)

    response = client.get(
        "/api/backtests/reports",
        headers={"Origin": "http://127.0.0.1:7584"},
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://127.0.0.1:7584"


def test_place_order_requires_confirm():
    client = TestClient(app)

    response = client.post(
        "/api/orders/place",
        json={
            "symbol": "BTCUSDT",
            "side": "BUY",
            "type": "MARKET",
            "quoteOrderQty": 20,
            "confirm": False,
        },
    )

    assert response.status_code == 400
    assert "confirm=true" in response.json()["detail"]


def test_cancel_all_orders_requires_confirm():
    client = TestClient(app)

    response = client.post(
        "/api/orders/cancel-all",
        json={"symbol": "BTCUSDT", "confirm": False},
    )

    assert response.status_code == 400
    assert "confirm=true" in response.json()["detail"]


def test_backtest_report_path_rejects_escape():
    client = TestClient(app)

    response = client.get(
        "/api/backtests/report",
        params={"path": "../README.md", "kind": "strategy"},
    )

    assert response.status_code == 400


def test_backtest_analysis_generate_and_export(monkeypatch):
    root = Path(".tmp/test-api-backtest-analysis").resolve()
    reports_root = root / "reports"
    analysis_root = reports_root / "backtests"
    data_root = root / "data"
    analysis_root.mkdir(parents=True, exist_ok=True)
    data_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr("liang.api.REPORTS_ROOT", reports_root)
    monkeypatch.setattr("liang.api.ANALYSIS_REPORTS_ROOT", analysis_root)
    monkeypatch.setattr("liang.api.DATA_ROOT", data_root)
    client = TestClient(app)

    response = client.post(
        "/api/backtests/analysis/generate-sample",
        json={
            "symbol": "BTCUSDT",
            "interval": "1h",
            "startDate": "2026-06-20",
            "endDate": "2026-06-27",
            "initialCapital": 10000,
            "useBinanceData": False,
        },
    )

    assert response.status_code == 200
    payload = response.json()
    # Seven built-in presets now: four spot + two declarative futures
    # (futures-ma-cross, futures-breakout-ls) + one runtime demo (runtime-ema-cross).
    assert len(payload["created"]) == 7
    # macd-momentum trades most actively over this mock range; verify it exports
    # real signal-driven trades from the professional engine.
    macd_item = next(item for item in payload["created"] if "macd-momentum" in item["path"])
    path = macd_item["path"]

    runs_response = client.get("/api/backtests/analysis/runs")
    assert runs_response.status_code == 200
    assert "backtests/" in runs_response.json()["runs"][0]["path"]

    detail_response = client.get("/api/backtests/analysis/run", params={"path": path})
    assert detail_response.status_code == 200
    assert detail_response.json()["summary"]["tradeCount"] >= 1

    export_response = client.get(
        "/api/backtests/analysis/export",
        params={"path": path, "format": "csv"},
    )
    assert export_response.status_code == 200
    assert "tradeId" in export_response.text
    assert "grossPnl" in export_response.text
    assert "actualFillPrice" in export_response.text

    datasets_response = client.get("/api/backtests/analysis/datasets")
    assert datasets_response.status_code == 200
    datasets_payload = datasets_response.json()
    assert "inventory" in datasets_payload
    assert "hftDatasets" in datasets_payload["inventory"]


def test_create_backtest_task_status_stream_and_result(monkeypatch):
    root = Path(".tmp/test-api-backtest-task").resolve()
    reports_root = root / "reports"
    analysis_root = reports_root / "backtests"
    data_root = root / "data"
    analysis_root.mkdir(parents=True, exist_ok=True)
    data_root.mkdir(parents=True, exist_ok=True)
    BACKTEST_TASKS.clear()
    monkeypatch.setattr("liang.api.REPORTS_ROOT", reports_root)
    monkeypatch.setattr("liang.api.ANALYSIS_REPORTS_ROOT", analysis_root)
    monkeypatch.setattr("liang.api.DATA_ROOT", data_root)

    with TestClient(app) as client:
        response = client.post(
            "/api/backtests",
            json={
                "name": "PRD smoke backtest",
                "configSnapshot": {
                    "strategy": {"strategyId": "trend-follow"},
                    "dataset": {
                        "symbol": "BTCUSDT",
                        "timeframe": "1h",
                        "startTime": "2026-06-20",
                        "endTime": "2026-06-21",
                        "dataSource": "mock",
                    },
                    "capital": {"initialBalance": 10000},
                },
            },
        )

        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "queued"
        backtest_id = payload["backtestId"]

        with client.stream("GET", f"/api/backtests/{backtest_id}/stream") as stream_response:
            body = "".join(stream_response.iter_text())
        assert "event: progress" in body
        assert "event: completed" in body
        assert "Strategy snapshot locked" in body

        status_response = client.get(f"/api/backtests/{backtest_id}/status")
        assert status_response.status_code == 200
        status_payload = status_response.json()
        assert status_payload["status"] == "completed"
        assert status_payload["progress"] == 100

        result_response = client.get(f"/api/backtests/{backtest_id}/result")
        assert result_response.status_code == 200
        result = result_response.json()
        assert result["configSnapshot"]["locked"] is True
        assert result["costAudit"]["totalTradingCost"] == result["summary"]["totalTradingCost"]


def test_create_backtest_task_runs_ui_multi_symbol_script(monkeypatch):
    root = Path(".tmp/test-api-multi-symbol-task").resolve()
    reports_root = root / "reports"
    analysis_root = reports_root / "backtests"
    data_root = root / "data"
    analysis_root.mkdir(parents=True, exist_ok=True)
    data_root.mkdir(parents=True, exist_ok=True)
    BACKTEST_TASKS.clear()
    monkeypatch.setattr("liang.api.REPORTS_ROOT", reports_root)
    monkeypatch.setattr("liang.api.ANALYSIS_REPORTS_ROOT", analysis_root)
    monkeypatch.setattr("liang.api.DATA_ROOT", data_root)
    source = '''
def initialize(context):
    set_universe(["BTCUSDT", "ETHUSDT"])
    g.stage = 0

def handle_data(context, data):
    if g.stage == 0:
        order_target_percent("BTCUSDT", 0.1)
        order_target_percent("ETHUSDT", -0.1)
        g.stage = 1
    elif g.stage == 1:
        order_target_percent("BTCUSDT", 0)
        order_target_percent("ETHUSDT", 0)
        g.stage = 2
'''

    with TestClient(app) as client:
        response = client.post(
            "/api/backtests",
            json={
                "name": "UI multi-symbol script",
                "configSnapshot": {
                    "strategy": {
                        "strategyId": "ui-multi-symbol",
                        "strategyName": "UI multi-symbol",
                        "params": {"sourceCode": source},
                    },
                    "dataset": {
                        "symbol": "BTCUSDT",
                        "timeframe": "1h",
                        "startTime": "2026-06-20",
                        "endTime": "2026-06-21",
                        "dataSource": "mock",
                    },
                    "capital": {"initialBalance": 10_000},
                    "cost": {
                        "makerFeeRate": 0.001,
                        "takerFeeRate": 0.002,
                        "slippageModel": "percent",
                        "buySlippageRate": 0.001,
                        "sellSlippageRate": 0.002,
                    },
                },
            },
        )

        assert response.status_code == 200
        backtest_id = response.json()["backtestId"]
        with client.stream(
            "GET", f"/api/backtests/{backtest_id}/stream"
        ) as stream_response:
            body = "".join(stream_response.iter_text())
        assert "event: completed" in body
        trade_events = [
            json.loads(line.removeprefix("data: "))
            for line in body.splitlines()
            if line.startswith("data: ") and '"type": "trade"' in line
        ]
        assert {(event["symbol"], event["side"]) for event in trade_events} == {
            ("BTCUSDT", "buy"),
            ("ETHUSDT", "sell"),
        }

        result_response = client.get(f"/api/backtests/{backtest_id}/result")
        assert result_response.status_code == 200
        result = result_response.json()
        assert result["source"]["symbols"] == ["BTCUSDT", "ETHUSDT"]
        assert set(result["series"]["prices"]) == {"BTCUSDT", "ETHUSDT"}
        report_cost = result["configSnapshot"]["cost"]
        assert report_cost["makerFeeRate"] == pytest.approx(0.001)
        assert report_cost["takerFeeRate"] == pytest.approx(0.002)
        assert report_cost["buySlippageRate"] == pytest.approx(0.001)
        assert report_cost["sellSlippageRate"] == pytest.approx(0.002)
        assert report_cost["slippageModel"] == "percent"
        buy_fill = next(fill for fill in result["orderFills"] if fill["side"] == "BUY")
        sell_fill = next(fill for fill in result["orderFills"] if fill["side"] == "SELL")
        assert buy_fill["slippage"] / buy_fill["notional"] == pytest.approx(0.001, rel=0.02)
        assert sell_fill["slippage"] / sell_fill["notional"] == pytest.approx(0.002, rel=0.02)


def test_create_backtest_validation_task_status_stream_and_result(monkeypatch):
    root = Path(".tmp/test-api-backtest-validation-task").resolve()
    reports_root = root / "reports"
    analysis_root = reports_root / "backtests"
    data_root = root / "data"
    analysis_root.mkdir(parents=True, exist_ok=True)
    data_root.mkdir(parents=True, exist_ok=True)
    BACKTEST_TASKS.clear()
    monkeypatch.setattr("liang.api.REPORTS_ROOT", reports_root)
    monkeypatch.setattr("liang.api.ANALYSIS_REPORTS_ROOT", analysis_root)
    monkeypatch.setattr("liang.api.DATA_ROOT", data_root)

    with TestClient(app) as client:
        response = client.post(
            "/api/backtests/validate",
            json={
                "name": "validation smoke backtest",
                "configSnapshot": {
                    "strategy": {"strategyId": "trend-follow"},
                    "dataset": {
                        "symbol": "BTCUSDT",
                        "timeframe": "1h",
                        "startTime": "2026-06-20",
                        "endTime": "2026-06-23",
                        "dataSource": "mock",
                    },
                    "capital": {"initialBalance": 10000},
                    "validation": {"monteCarloIterations": 5, "pboBlocks": 4},
                },
            },
        )

        assert response.status_code == 200
        backtest_id = response.json()["backtestId"]

        with client.stream("GET", f"/api/backtests/{backtest_id}/stream") as stream_response:
            body = "".join(stream_response.iter_text())
        assert "event: progress" in body
        assert "event: completed" in body
        assert "Validation phase" in body

        result_response = client.get(f"/api/backtests/{backtest_id}/result")
        assert result_response.status_code == 200
        result = result_response.json()
        assert "validation" in result
        assert result["validation"]["trials"] == 9
        assert "overfitting" in result["validation"]


def test_create_multi_symbol_validation_task_streams_completed_report(monkeypatch):
    root = Path(".tmp/test-api-multi-symbol-validation-task").resolve()
    reports_root = root / "reports"
    analysis_root = reports_root / "backtests"
    data_root = root / "data"
    analysis_root.mkdir(parents=True, exist_ok=True)
    data_root.mkdir(parents=True, exist_ok=True)
    BACKTEST_TASKS.clear()
    monkeypatch.setattr("liang.api.REPORTS_ROOT", reports_root)
    monkeypatch.setattr("liang.api.ANALYSIS_REPORTS_ROOT", analysis_root)
    monkeypatch.setattr("liang.api.DATA_ROOT", data_root)
    source = '''
def initialize(context):
    set_universe(["BTCUSDT", "ETHUSDT"])

def handle_data(context, data):
    pass
'''

    with TestClient(app) as client:
        response = client.post(
            "/api/backtests/validate",
            json={
                "name": "multi-symbol validation smoke",
                "configSnapshot": {
                    "strategy": {
                        "strategyId": "multi-symbol-validation",
                        "strategyName": "Multi-symbol validation",
                        "params": {"sourceCode": source, "alpha": 1.0},
                    },
                    "dataset": {
                        "symbol": "BTCUSDT",
                        "symbols": ["BTCUSDT", "ETHUSDT"],
                        "timeframe": "1h",
                        "startTime": "2026-06-20",
                        "endTime": "2026-06-22",
                        "dataSource": "mock",
                    },
                    "capital": {"initialBalance": 10_000},
                    "validation": {
                        "folds": 1,
                        "paramAxes": {"alpha": [0.8, 1.2]},
                        "monteCarloIterations": 2,
                        "monteCarloMethods": ["blockBootstrap"],
                        "pboBlocks": 2,
                    },
                },
            },
        )

        assert response.status_code == 200
        backtest_id = response.json()["backtestId"]
        with client.stream(
            "GET", f"/api/backtests/{backtest_id}/stream"
        ) as stream_response:
            body = "".join(stream_response.iter_text())
        assert "event: completed" in body

        result_response = client.get(f"/api/backtests/{backtest_id}/result")
        assert result_response.status_code == 200
        result = result_response.json()
        assert result["source"]["symbols"] == ["BTCUSDT", "ETHUSDT"]
        assert set(result["series"]["prices"]) == {"BTCUSDT", "ETHUSDT"}
        assert result["validation"]["walkForward"]["folds"]
        assert result["validation"]["overfitting"]["trials"] == 2


def test_create_backtest_rejects_unknown_strategy_id():
    client = TestClient(app)

    response = client.post(
        "/api/backtests",
        json={
            "name": "invalid strategy",
            "configSnapshot": {
                "strategy": {"strategyId": "not-a-real-strategy"},
                "dataset": {"symbol": "BTCUSDT", "timeframe": "1h"},
                "capital": {"initialBalance": 10000},
            },
        },
    )

    assert response.status_code == 400


def test_create_backtest_rejects_non_positive_initial_balance():
    client = TestClient(app)

    response = client.post(
        "/api/backtests",
        json={
            "name": "invalid balance",
            "configSnapshot": {
                "strategy": {"strategyId": "trend-follow"},
                "dataset": {"symbol": "BTCUSDT", "timeframe": "1h"},
                "capital": {"initialBalance": -5},
            },
        },
    )

    assert response.status_code == 400


def test_concurrent_identical_backtests_do_not_collide_on_report_file(monkeypatch):
    root = Path(".tmp/test-api-backtest-concurrent").resolve()
    reports_root = root / "reports"
    analysis_root = reports_root / "backtests"
    data_root = root / "data"
    analysis_root.mkdir(parents=True, exist_ok=True)
    data_root.mkdir(parents=True, exist_ok=True)
    BACKTEST_TASKS.clear()
    monkeypatch.setattr("liang.api.REPORTS_ROOT", reports_root)
    monkeypatch.setattr("liang.api.ANALYSIS_REPORTS_ROOT", analysis_root)
    monkeypatch.setattr("liang.api.DATA_ROOT", data_root)

    payload = {
        "name": "identical params backtest",
        "configSnapshot": {
            "strategy": {"strategyId": "trend-follow"},
            "dataset": {
                "symbol": "BTCUSDT",
                "timeframe": "1h",
                "startTime": "2026-06-20",
                "endTime": "2026-06-21",
                "dataSource": "mock",
            },
            "capital": {"initialBalance": 10000},
        },
    }

    with TestClient(app) as client:
        first = client.post("/api/backtests", json=payload)
        second = client.post("/api/backtests", json=payload)

        report_files = []
        for backtest_id in (first.json()["backtestId"], second.json()["backtestId"]):
            with client.stream("GET", f"/api/backtests/{backtest_id}/stream") as stream_response:
                "".join(stream_response.iter_text())
            status_payload = client.get(f"/api/backtests/{backtest_id}/status").json()
            assert status_payload["status"] == "completed"
            report_files.append(BACKTEST_TASKS[backtest_id]["reportFile"])

    assert report_files[0] != report_files[1]
    assert Path(report_files[0]).exists()
    assert Path(report_files[1]).exists()


def test_backtest_task_uncaught_exception_marks_failed_instead_of_hanging(monkeypatch):
    root = Path(".tmp/test-api-backtest-failure").resolve()
    reports_root = root / "reports"
    analysis_root = reports_root / "backtests"
    data_root = root / "data"
    analysis_root.mkdir(parents=True, exist_ok=True)
    data_root.mkdir(parents=True, exist_ok=True)
    BACKTEST_TASKS.clear()
    monkeypatch.setattr("liang.api.REPORTS_ROOT", reports_root)
    monkeypatch.setattr("liang.api.ANALYSIS_REPORTS_ROOT", analysis_root)
    monkeypatch.setattr("liang.api.DATA_ROOT", data_root)

    def broken_generate_analysis_bundle(*args, **kwargs):
        raise KeyError("simulated unexpected failure not in the old narrow except tuple")

    monkeypatch.setattr("liang.backtest.analysis.generate_analysis_bundle", broken_generate_analysis_bundle)

    with TestClient(app) as client:
        response = client.post(
            "/api/backtests",
            json={
                "name": "failing backtest",
                "configSnapshot": {
                    "strategy": {"strategyId": "trend-follow"},
                    "dataset": {
                        "symbol": "BTCUSDT",
                        "timeframe": "1h",
                        "startTime": "2026-06-20",
                        "endTime": "2026-06-21",
                        "dataSource": "mock",
                    },
                    "capital": {"initialBalance": 10000},
                },
            },
        )
        backtest_id = response.json()["backtestId"]

        with client.stream("GET", f"/api/backtests/{backtest_id}/stream") as stream_response:
            body = "".join(stream_response.iter_text())
        assert "event: error" in body

        status_payload = client.get(f"/api/backtests/{backtest_id}/status").json()
        assert status_payload["status"] == "failed"
        assert "KeyError" in status_payload["message"]


def test_cancel_backtest_task_transitions_to_cancelled(monkeypatch):
    root = Path(".tmp/test-api-backtest-cancel").resolve()
    reports_root = root / "reports"
    analysis_root = reports_root / "backtests"
    data_root = root / "data"
    analysis_root.mkdir(parents=True, exist_ok=True)
    data_root.mkdir(parents=True, exist_ok=True)
    BACKTEST_TASKS.clear()
    monkeypatch.setattr("liang.api.REPORTS_ROOT", reports_root)
    monkeypatch.setattr("liang.api.ANALYSIS_REPORTS_ROOT", analysis_root)
    monkeypatch.setattr("liang.api.DATA_ROOT", data_root)

    def slow_generate_analysis_bundle(*args, **kwargs):
        time.sleep(2)
        raise AssertionError("generate_analysis_bundle should have been cancelled before completing")

    monkeypatch.setattr("liang.backtest.analysis.generate_analysis_bundle", slow_generate_analysis_bundle)

    with TestClient(app) as client:
        response = client.post(
            "/api/backtests",
            json={
                "name": "cancel smoke backtest",
                "configSnapshot": {
                    "strategy": {"strategyId": "trend-follow"},
                    "dataset": {
                        "symbol": "BTCUSDT",
                        "timeframe": "1h",
                        "startTime": "2026-06-20",
                        "endTime": "2026-06-21",
                        "dataSource": "mock",
                    },
                    "capital": {"initialBalance": 10000},
                },
            },
        )
        backtest_id = response.json()["backtestId"]

        cancel_response = client.post(f"/api/backtests/{backtest_id}/cancel")
        assert cancel_response.status_code == 200

        with client.stream("GET", f"/api/backtests/{backtest_id}/stream") as stream_response:
            body = "".join(stream_response.iter_text())
        assert "event: error" in body

        status_payload = client.get(f"/api/backtests/{backtest_id}/status").json()
        assert status_payload["status"] == "cancelled"

        second_cancel = client.post(f"/api/backtests/{backtest_id}/cancel")
        assert second_cancel.status_code == 409


def test_delete_backtest_analysis_run(monkeypatch):
    root = Path(".tmp/test-api-backtest-delete").resolve()
    reports_root = root / "reports"
    analysis_root = reports_root / "backtests"
    data_root = root / "data"
    analysis_root.mkdir(parents=True, exist_ok=True)
    data_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr("liang.api.REPORTS_ROOT", reports_root)
    monkeypatch.setattr("liang.api.ANALYSIS_REPORTS_ROOT", analysis_root)
    monkeypatch.setattr("liang.api.DATA_ROOT", data_root)
    client = TestClient(app)

    create_response = client.post(
        "/api/backtests/analysis/generate-sample",
        json={"symbol": "BTCUSDT", "useBinanceData": False},
    )
    path = create_response.json()["created"][0]["path"]

    delete_response = client.delete("/api/backtests/analysis/run", params={"path": path})

    assert delete_response.status_code == 200
    assert delete_response.json()["deleted"] is True
    assert client.get("/api/backtests/analysis/run", params={"path": path}).status_code == 404


def test_delete_backtest_analysis_run_rejects_escape(monkeypatch):
    root = Path(".tmp/test-api-backtest-delete-paths").resolve()
    reports_root = root / "reports"
    analysis_root = reports_root / "backtests"
    sibling_root = reports_root / "backtests2"
    analysis_root.mkdir(parents=True, exist_ok=True)
    sibling_root.mkdir(parents=True, exist_ok=True)
    escape = sibling_root / "escape.json"
    escape.write_text("{}", encoding="utf-8")
    monkeypatch.setattr("liang.api.REPORTS_ROOT", reports_root)
    monkeypatch.setattr("liang.api.ANALYSIS_REPORTS_ROOT", analysis_root)
    client = TestClient(app)

    response = client.delete(
        "/api/backtests/analysis/run",
        params={"path": escape.relative_to(Path.cwd()).as_posix()},
    )

    assert response.status_code == 400
    assert escape.exists()


def test_backtest_analysis_prepare_data(monkeypatch):
    root = Path(".tmp/test-api-backtest-prepare").resolve()
    data_root = root / "data"
    data_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr("liang.api.DATA_ROOT", data_root)

    def fake_download_public_zip(dataset, symbol, day, output_dir, interval=None):
        assert dataset == "klines"
        assert symbol == "BTCUSDT"
        assert interval == "1h"
        assert isinstance(day, date)
        output_dir.mkdir(parents=True, exist_ok=True)
        path = output_dir / f"{symbol}-{interval}-{day:%Y-%m-%d}.zip"
        csv_name = path.name.replace(".zip", ".csv")
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(
                csv_name,
                "1760918400000,100,110,95,105,12,1760921999999,0,1,0,0,0\n"
                "1760922000000,105,111,101,108,14,1760925599999,0,1,0,0,0\n",
            )
        return path

    monkeypatch.setattr("liang.backtest.analysis.download_public_zip", fake_download_public_zip)
    client = TestClient(app)

    response = client.post(
        "/api/backtests/analysis/prepare-data",
        json={
            "symbol": "BTCUSDT",
            "interval": "1h",
            "startDate": "2025-10-20",
            "endDate": "2025-10-20",
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["mode"] == "binance-download"
    assert payload["fileCount"] == 1
    assert payload["barCount"] == 2
    assert payload["files"][0]["path"].endswith(
        "data/binance/klines/BTCUSDT/1h/BTCUSDT-1h-2025-10-20.zip"
    )
    kline_item = payload["inventory"]["binanceKlines"][0]
    assert kline_item["symbol"] == "BTCUSDT"
    assert kline_item["interval"] == "1h"
    assert kline_item["date"] == "2025-10-20"
    assert kline_item["bars"] == 2
    assert kline_item["qualityScore"] == 100.0
    assert kline_item["status"] == "Ready"
    assert kline_item["missingBars"] == 0
    assert kline_item["duplicateBars"] == 0
    assert kline_item["ohlcAnomalies"] == 0


def test_backtest_analysis_upload_csv_dataset(monkeypatch):
    root = Path(".tmp/test-api-backtest-csv-upload").resolve()
    data_root = root / "data"
    data_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr("liang.api.DATA_ROOT", data_root)
    client = TestClient(app)

    response = client.post(
        "/api/backtests/analysis/upload-csv",
        json={
            "fileName": "custom-btc.csv",
            "symbol": "BTCUSDT",
            "interval": "1h",
            "exchange": "Custom",
            "marketType": "Spot",
            "content": (
                "open_time,open,high,low,close,volume\n"
                "2026-07-01T00:00:00Z,100,110,95,105,12\n"
                "2026-07-01T01:00:00Z,105,111,101,108,14\n"
            ),
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["fieldMapping"]["timestamp"] == "open_time"
    assert payload["rowCount"] == 2
    assert len(payload["preview"]) == 2
    assert payload["dataset"]["source"] == "CSV"
    assert payload["dataset"]["qualityScore"] == 100.0
    assert payload["dataset"]["status"] == "Ready"
    assert payload["dataset"]["path"].endswith("data/csv/klines/BTCUSDT/1h/custom-btc.csv")
    assert payload["inventory"]["csvKlines"][0]["name"] == "custom-btc.csv"

    datasets_response = client.get("/api/backtests/analysis/datasets")
    assert datasets_response.status_code == 200
    datasets_payload = datasets_response.json()
    assert datasets_payload["inventory"]["csvKlines"][0]["rows"] == 2
    assert datasets_payload["datasets"][0]["source"] == "CSV"


def test_backtest_analysis_upload_csv_rejects_missing_fields(monkeypatch):
    root = Path(".tmp/test-api-backtest-csv-upload-invalid").resolve()
    data_root = root / "data"
    data_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr("liang.api.DATA_ROOT", data_root)
    client = TestClient(app)

    response = client.post(
        "/api/backtests/analysis/upload-csv",
        json={
            "fileName": "bad.csv",
            "symbol": "BTCUSDT",
            "interval": "1h",
            "content": "time,open,high,low,close\n2026-07-01T00:00:00Z,100,110,95,105\n",
        },
    )

    assert response.status_code == 400
    assert "volume" in response.json()["detail"]


def test_backtest_analysis_run_hft_is_archived():
    client = TestClient(app)

    response = client.post(
        "/api/backtests/analysis/run-hft",
        json={"data": "data/hft/BTCUSDT-quick-feed.npz"},
    )

    assert response.status_code == 410
    assert response.json()["detail"] == "HftBacktest is archived and frozen"

    legacy_response = client.post("/api/backtests/run-tiny-maker", json={})
    assert legacy_response.status_code == 410

    datasets_response = client.get("/api/backtests/analysis/datasets")
    assert datasets_response.status_code == 200
    assert datasets_response.json()["inventory"]["hftDatasets"] == []


def test_backtest_analysis_report_rejects_sibling_prefix_escape(monkeypatch):
    root = Path(".tmp/test-api-analysis-paths").resolve()
    reports_root = root / "reports"
    analysis_root = reports_root / "backtests"
    sibling_root = reports_root / "backtests2"
    analysis_root.mkdir(parents=True, exist_ok=True)
    sibling_root.mkdir(parents=True, exist_ok=True)
    escape = sibling_root / "escape.json"
    escape.write_text("{}", encoding="utf-8")
    monkeypatch.setattr("liang.api.REPORTS_ROOT", reports_root)
    monkeypatch.setattr("liang.api.ANALYSIS_REPORTS_ROOT", analysis_root)
    client = TestClient(app)

    response = client.get(
        "/api/backtests/analysis/run",
        params={"path": escape.relative_to(Path.cwd()).as_posix()},
    )

    assert response.status_code == 400


def test_backtest_hft_data_endpoint_stays_frozen(monkeypatch):
    root = Path(".tmp/test-api-data-paths").resolve()
    reports_root = root / "reports"
    analysis_root = reports_root / "backtests"
    data_root = root / "data"
    sibling_root = root / "data2"
    data_root.mkdir(parents=True, exist_ok=True)
    sibling_root.mkdir(parents=True, exist_ok=True)
    escape = sibling_root / "escape.npz"
    escape.write_bytes(b"not a real npz")
    monkeypatch.setattr("liang.api.REPORTS_ROOT", reports_root)
    monkeypatch.setattr("liang.api.ANALYSIS_REPORTS_ROOT", analysis_root)
    monkeypatch.setattr("liang.api.DATA_ROOT", data_root)
    client = TestClient(app)

    response = client.post(
        "/api/backtests/analysis/run-hft",
        json={"data": escape.relative_to(Path.cwd()).as_posix()},
    )

    assert response.status_code == 410


def test_l1_dataset_api_reports_empty_inventory_and_validation_error(monkeypatch):
    data_root = Path(".tmp/test-api-l1-empty").resolve()
    data_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr("liang.api.DATA_ROOT", data_root)
    client = TestClient(app)

    inventory = client.get("/api/market-data/l1/datasets")
    validation = client.post(
        "/api/market-data/l1/validate",
        json={"symbol": "BTCUSDT"},
    )

    assert inventory.status_code == 200
    assert inventory.json() == {"datasets": []}
    assert validation.status_code == 200
    assert validation.json()["status"] == "Error"
    assert validation.json()["errors"][0].startswith("no-data:")


def test_l1_collector_api_proxies_loopback_control(monkeypatch):
    calls = []

    async def fake_request(method, path, *, json_payload=None):
        calls.append((method, path, json_payload))
        return {"status": "collecting", "watchlist": ["BTCUSDT"]}

    monkeypatch.setattr("liang.api._collector_request", fake_request)
    client = TestClient(app)

    status = client.get("/api/market-data/l1/collector")
    watchlist = client.put(
        "/api/market-data/l1/collector/watchlist",
        json={"symbols": ["btcusdt"]},
    )

    assert status.status_code == 200
    assert watchlist.status_code == 200
    assert calls == [
        ("GET", "/status", None),
        ("PUT", "/watchlist", {"symbols": ["BTCUSDT"]}),
    ]


def test_l1_backtest_requires_runtime_strategy_and_bar_validation_is_rejected(monkeypatch):
    data_root = Path(".tmp/test-api-l1-request").resolve()
    dataset = data_root / "l1" / "venue=binance" / "market=usdm_futures" / "symbol=BTCUSDT"
    dataset.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr("liang.api.DATA_ROOT", data_root)
    client = TestClient(app)
    base_snapshot = {
        "dataset": {
            "datasetId": str(dataset),
            "dataPath": str(dataset),
            "dataSource": "l1-parquet",
            "symbol": "BTCUSDT",
            "timeframe": "tick",
        },
        "execution": {"matchingMode": "l1_observed"},
        "capital": {"initialBalance": 10_000},
    }

    invalid = client.post(
        "/api/backtests",
        json={
            "configSnapshot": {
                **base_snapshot,
                "strategy": {"strategyId": "trend-follow", "params": {}},
            }
        },
    )
    validation = client.post(
        "/api/backtests/validate",
        json={
            "configSnapshot": {
                **base_snapshot,
                "strategy": {"strategyId": "runtime-ema-cross", "params": {}},
            }
        },
    )

    assert invalid.status_code == 400
    assert "runtime or script" in invalid.json()["detail"]
    assert validation.status_code == 400
    assert "bar-based" in validation.json()["detail"]


def test_fund_pool_saves_local_items(monkeypatch):
    data_root = Path(".tmp/test-api-fund-pool").resolve()
    data_root.mkdir(parents=True, exist_ok=True)
    (data_root / "fund_pool.json").unlink(missing_ok=True)
    monkeypatch.setattr("liang.api.DATA_ROOT", data_root)
    client = TestClient(app)

    response = client.put(
        "/api/fund-pool",
        json={
            "items": [
                {
                    "id": "spot",
                    "name": "Spot Pool",
                    "asset": "usdt",
                    "available": 100,
                    "reserved": 20,
                    "targetPercent": 75,
                    "note": "demo only",
                }
            ]
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["items"][0]["asset"] == "USDT"
    assert payload["totals"]["USDT"] == {
        "available": 100.0,
        "reserved": 20.0,
        "total": 120.0,
    }

    response = client.get("/api/fund-pool")
    assert response.status_code == 200
    assert response.json()["items"][0]["name"] == "Spot Pool"


def test_fund_pool_rejects_negative_amount(monkeypatch):
    data_root = Path(".tmp/test-api-fund-pool").resolve()
    data_root.mkdir(parents=True, exist_ok=True)
    (data_root / "fund_pool.json").unlink(missing_ok=True)
    monkeypatch.setattr("liang.api.DATA_ROOT", data_root)
    client = TestClient(app)

    response = client.put(
        "/api/fund-pool",
        json={
            "items": [
                {
                    "id": "bad",
                    "name": "Bad Pool",
                    "asset": "USDT",
                    "available": -1,
                    "reserved": 0,
                }
            ]
        },
    )

    assert response.status_code == 400


def test_fund_pool_allows_short_asset_codes(monkeypatch):
    data_root = Path(".tmp/test-api-fund-pool").resolve()
    data_root.mkdir(parents=True, exist_ok=True)
    (data_root / "fund_pool.json").unlink(missing_ok=True)
    monkeypatch.setattr("liang.api.DATA_ROOT", data_root)
    client = TestClient(app)

    response = client.put(
        "/api/fund-pool",
        json={
            "items": [
                {
                    "id": "a-token",
                    "name": "A Token",
                    "asset": "A",
                    "available": 1,
                    "reserved": 0,
                }
            ]
        },
    )

    assert response.status_code == 200
    assert response.json()["items"][0]["asset"] == "A"


def test_market_klines_returns_normalized_rows(monkeypatch):
    async def fake_fetch_public_klines(symbol: str, interval: str, limit: int):
        assert symbol == "BTCUSDT"
        assert interval == "1m"
        assert limit == 2
        return [
            [
                1700000000000,
                "100.0",
                "110.0",
                "95.0",
                "105.5",
                "12.25",
                1700000059999,
                "0",
                1,
                "0",
                "0",
                "0",
            ]
        ]

    monkeypatch.setattr("liang.api.fetch_public_klines", fake_fetch_public_klines)
    client = TestClient(app)

    response = client.get(
        "/api/market/klines",
        params={"symbol": "btcusdt", "interval": "1m", "limit": 2},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["symbol"] == "BTCUSDT"
    assert payload["interval"] == "1m"
    assert payload["klines"] == [
        {
            "time": 1700000000,
            "closeTime": 1700000059999,
            "symbol": "BTCUSDT",
            "interval": "1m",
            "open": 100.0,
            "high": 110.0,
            "low": 95.0,
            "close": 105.5,
            "volume": 12.25,
        }
    ]


def test_market_klines_rejects_illegal_interval():
    client = TestClient(app)

    response = client.get(
        "/api/market/klines",
        params={"symbol": "BTCUSDT", "interval": "2m", "limit": 10},
    )

    assert response.status_code == 400
    assert "Interval" in response.json()["detail"]


def test_market_symbol_info_returns_trading_rules(monkeypatch):
    async def fake_fetch_public_symbol_info(symbol: str):
        assert symbol == "BTCUSDT"
        return {
            "symbol": "BTCUSDT",
            "baseAsset": "BTC",
            "quoteAsset": "USDT",
            "status": "TRADING",
            "baseAssetPrecision": 8,
            "quoteAssetPrecision": 8,
            "priceFilter": {"tickSize": 0.01},
            "lotSize": {"minQty": 0.00001, "stepSize": 0.00001},
            "marketLotSize": {"minQty": 0.0, "stepSize": 0.0},
            "notional": {"minNotional": 5.0},
        }

    monkeypatch.setattr("liang.api.fetch_public_symbol_info", fake_fetch_public_symbol_info)
    client = TestClient(app)

    response = client.get("/api/market/symbol-info", params={"symbol": "btcusdt"})

    assert response.status_code == 200
    payload = response.json()
    assert payload["symbol"] == "BTCUSDT"
    assert payload["priceFilter"]["tickSize"] == 0.01
    assert payload["lotSize"]["stepSize"] == 0.00001
    assert payload["notional"]["minNotional"] == 5.0


def test_market_depth_snapshot_returns_real_book_shape(monkeypatch):
    async def fake_fetch_public_depth(symbol: str, limit: int):
        assert symbol == "BTCUSDT"
        assert limit == 100
        return {
            "lastUpdateId": 123,
            "bids": [["100.00", "0.50"]],
            "asks": [["100.10", "0.25"]],
        }

    monkeypatch.setattr("liang.api.fetch_public_depth", fake_fetch_public_depth)
    client = TestClient(app)

    response = client.get("/api/market/depth", params={"symbol": "btcusdt", "limit": 100})

    assert response.status_code == 200
    assert response.json()["bids"] == [{"price": 100.0, "quantity": 0.5}]
    assert response.json()["asks"] == [{"price": 100.1, "quantity": 0.25}]


def test_market_recent_trades_returns_normalized_public_trades(monkeypatch):
    async def fake_fetch_public_recent_trades(symbol: str, limit: int):
        assert symbol == "BTCUSDT"
        assert limit == 2
        return [{"a": 10, "p": "100.00", "q": "0.25", "T": 1700000000000, "m": True}]

    monkeypatch.setattr("liang.api.fetch_public_recent_trades", fake_fetch_public_recent_trades)
    client = TestClient(app)

    response = client.get("/api/market/recent-trades", params={"symbol": "btcusdt", "limit": 2})

    assert response.status_code == 200
    assert response.json()["trades"] == [
        {
            "type": "trade",
            "symbol": "BTCUSDT",
            "eventTime": 1700000000000,
            "tradeId": 10,
            "time": 1700000000000,
            "price": 100.0,
            "quantity": 0.25,
            "isBuyerMaker": True,
        }
    ]


def test_market_symbols_returns_filtered_pairs(monkeypatch):
    async def fake_fetch_public_symbols(quote_asset: str, limit: int):
        assert quote_asset == "USDT"
        assert limit == 5
        return [
            {
                "symbol": "BTCUSDT",
                "baseAsset": "BTC",
                "quoteAsset": "USDT",
                "status": "TRADING",
            }
        ]

    monkeypatch.setattr("liang.api.fetch_public_symbols", fake_fetch_public_symbols)
    client = TestClient(app)

    response = client.get(
        "/api/market/symbols",
        params={"quoteAsset": "usdt", "limit": 5},
    )

    assert response.status_code == 200
    assert response.json() == {
        "quoteAsset": "USDT",
        "symbols": [
            {
                "symbol": "BTCUSDT",
                "baseAsset": "BTC",
                "quoteAsset": "USDT",
                "status": "TRADING",
            }
        ],
    }


def test_market_normalizes_exchange_symbol():
    event = normalize_exchange_symbol(
        {
            "symbol": "ETHBTC",
            "baseAsset": "ETH",
            "quoteAsset": "BTC",
            "status": "TRADING",
            "ignored": True,
        }
    )

    assert event == {
        "symbol": "ETHBTC",
        "baseAsset": "ETH",
        "quoteAsset": "BTC",
        "status": "TRADING",
    }


def test_market_normalizes_symbol_listing_with_ticker():
    event = normalize_market_symbol_listing(
        {
            "symbol": "ETHUSDT",
            "baseAsset": "ETH",
            "quoteAsset": "USDT",
            "status": "TRADING",
        },
        {
            "lastPrice": 3000.5,
            "priceChangePercent": -1.25,
            "quoteVolume": 5000000.0,
        },
    )

    assert event == {
        "symbol": "ETHUSDT",
        "baseAsset": "ETH",
        "quoteAsset": "USDT",
        "status": "TRADING",
        "lastPrice": 3000.5,
        "priceChangePercent": -1.25,
        "quoteVolume": 5000000.0,
    }


def test_market_normalizes_order_item_for_tables():
    event = normalize_order_item(
        {
            "orderId": 10,
            "clientOrderId": "abc",
            "time": 1700000000000,
            "symbol": "BTCUSDT",
            "type": "LIMIT",
            "side": "BUY",
            "status": "PARTIALLY_FILLED",
            "price": "100.0",
            "origQty": "2.0",
            "executedQty": "0.5",
            "cummulativeQuoteQty": "50.0",
            "icebergQty": "0.1",
            "stopPrice": "95.0",
            "usedSor": True,
        }
    )

    assert event["orderId"] == 10
    assert event["date"] == 1700000000000
    assert event["quantity"] == 2.0
    assert event["executedQuantity"] == 0.5
    assert event["filledPercent"] == 25.0
    assert event["amount"] == 50.0
    assert event["triggerCondition"] == "95.0"
    assert event["sor"] is True
    assert event["takeProfitStopLoss"] == "95.0"


def test_market_normalizes_trade_history_item_for_tables():
    event = normalize_trade_history_item(
        {
            "id": 20,
            "orderId": 10,
            "time": 1700000000000,
            "price": "100.0",
            "qty": "0.25",
            "quoteQty": "25.0",
            "commission": "0.001",
            "commissionAsset": "BNB",
            "isBuyer": False,
            "isMaker": True,
        },
        symbol="BTCUSDT",
    )

    assert event["id"] == 20
    assert event["symbol"] == "BTCUSDT"
    assert event["side"] == "SELL"
    assert event["quantity"] == 0.25
    assert event["amount"] == 25.0
    assert event["commission"] == 0.001


def test_market_normalizes_depth_event():
    event = normalize_depth_event(
        {
            "e": "depthUpdate",
            "E": 1700000000123,
            "s": "BTCUSDT",
            "u": 123,
            "b": [["100.10", "0.50"]],
            "a": [["100.20", "0.25"]],
        }
    )

    assert event == {
        "type": "depth",
        "symbol": "BTCUSDT",
        "eventTime": 1700000000123,
        "lastUpdateId": 123,
        "bids": [{"price": 100.1, "quantity": 0.5}],
        "asks": [{"price": 100.2, "quantity": 0.25}],
    }


def test_market_normalizes_kline_event():
    event = normalize_kline_event(
        {
            "e": "kline",
            "E": 1700000060000,
            "s": "BTCUSDT",
            "k": {
                "t": 1700000000000,
                "T": 1700000059999,
                "s": "BTCUSDT",
                "i": "1m",
                "o": "100.0",
                "h": "110.0",
                "l": "95.0",
                "c": "105.5",
                "v": "12.25",
                "x": False,
            },
        }
    )

    assert event["type"] == "kline"
    assert event["time"] == 1700000000
    assert event["close"] == 105.5
    assert event["isFinal"] is False


def test_market_normalizes_trade_event():
    event = normalize_trade_event(
        {
            "e": "trade",
            "E": 1700000000123,
            "s": "BTCUSDT",
            "t": 100,
            "p": "105.5",
            "q": "0.20",
            "T": 1700000000111,
            "m": True,
        }
    )

    assert event == {
        "type": "trade",
        "symbol": "BTCUSDT",
        "eventTime": 1700000000123,
        "tradeId": 100,
        "time": 1700000000111,
        "price": 105.5,
        "quantity": 0.2,
        "isBuyerMaker": True,
    }


def test_market_builds_selective_stream_names():
    assert (
        build_market_stream_names(
            "BTCUSDT",
            "1m",
            20,
            include_depth=True,
            include_kline=False,
            include_trades=True,
        )
        == "btcusdt@depth20@100ms/btcusdt@trade"
    )


def test_market_stream_names_require_at_least_one_channel():
    try:
        build_market_stream_names(
            "BTCUSDT",
            "1m",
            20,
            include_depth=False,
            include_kline=False,
            include_trades=False,
        )
    except ValueError as exc:
        assert "At least one market stream" in str(exc)
    else:  # pragma: no cover - explicit failure branch
        raise AssertionError("Expected ValueError when all market streams are disabled.")


def test_dead_proxy_replaced_with_project_proxy(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")

    ensure_binance_no_proxy()

    environ = __import__("os").environ
    assert environ["HTTPS_PROXY"] == "http://127.0.0.1:7897"
    assert environ["HTTP_PROXY"] == "http://127.0.0.1:7897"


def test_futures_builds_selective_stream_names_with_mark_price():
    assert (
        build_futures_stream_names(
            "BTCUSDT",
            "1m",
            20,
            include_depth=True,
            include_kline=True,
            include_trades=False,
            include_mark_price=True,
        )
        == "btcusdt@depth20@100ms/btcusdt@kline_1m/btcusdt@markPrice@1s"
    )


def test_futures_stream_names_use_agg_trade_channel():
    names = build_futures_stream_names(
        "ETHUSDT",
        "5m",
        10,
        include_depth=False,
        include_kline=False,
        include_trades=True,
        include_mark_price=False,
    )
    assert names == "ethusdt@aggTrade"


def test_normalize_futures_mark_price_extracts_funding_fields():
    result = normalize_futures_mark_price(
        {
            "symbol": "BTCUSDT",
            "markPrice": "63000.5",
            "indexPrice": "63010.0",
            "lastFundingRate": "0.0001",
            "nextFundingTime": 1700000000000,
        }
    )
    assert result["symbol"] == "BTCUSDT"
    assert result["markPrice"] == 63000.5
    assert result["lastFundingRate"] == 0.0001
    assert result["nextFundingTime"] == 1700000000000


def test_normalize_futures_position_computes_roe_and_keeps_sign():
    result = normalize_futures_position(
        {
            "symbol": "BTCUSDT",
            "positionSide": "LONG",
            "positionAmt": "0.5",
            "entryPrice": "60000",
            "markPrice": "61000",
            "liquidationPrice": "54000",
            "unRealizedProfit": "500",
            "leverage": "10",
            "notional": "30500",
        }
    )
    assert result["positionAmt"] == 0.5
    assert result["unrealizedProfit"] == 500.0
    # initialMargin = notional / leverage = 3050; roe = 500 / 3050
    assert result["initialMargin"] == 3050.0
    assert abs(result["roe"] - (500.0 / 3050.0)) < 1e-9
    # breakEvenPrice falls back to entryPrice when Binance omits it.
    assert result["breakEvenPrice"] == 60000.0
    # marginRatio is None without a maintenance margin figure.
    assert result["marginRatio"] is None


def test_normalize_futures_position_break_even_and_margin_ratio():
    result = normalize_futures_position(
        {
            "symbol": "ETHUSDT",
            "positionSide": "SHORT",
            "positionAmt": "-2",
            "entryPrice": "3000",
            "breakEvenPrice": "2995",
            "markPrice": "2950",
            "unRealizedProfit": "100",
            "leverage": "5",
            "notional": "-5900",
            "marginType": "isolated",
            "isolatedMargin": "1180",
            "maintMargin": "23.6",
        }
    )
    assert result["breakEvenPrice"] == 2995.0
    # marginRatio = maintMargin / (isolatedMargin + unrealized) = 23.6 / 1280
    assert abs(result["marginRatio"] - (23.6 / 1280.0)) < 1e-9


def test_normalize_futures_account_filters_zero_assets():
    result = normalize_futures_account(
        {
            "totalWalletBalance": "1000",
            "totalMarginBalance": "1050",
            "totalUnrealizedProfit": "50",
            "availableBalance": "900",
            "assets": [
                {"asset": "USDT", "walletBalance": "1000", "marginBalance": "1050", "availableBalance": "900", "unrealizedProfit": "50"},
                {"asset": "BNB", "walletBalance": "0", "marginBalance": "0", "availableBalance": "0", "unrealizedProfit": "0"},
            ],
        }
    )
    assert result["totalWalletBalance"] == 1000.0
    assert [item["asset"] for item in result["assets"]] == ["USDT"]


def test_normalize_futures_order_reports_filled_percent():
    result = normalize_futures_order(
        {
            "orderId": 42,
            "symbol": "BTCUSDT",
            "side": "BUY",
            "positionSide": "LONG",
            "type": "LIMIT",
            "status": "PARTIALLY_FILLED",
            "price": "60000",
            "origQty": "1",
            "executedQty": "0.25",
            "reduceOnly": False,
        }
    )
    assert result["orderId"] == 42
    assert result["positionSide"] == "LONG"
    assert result["filledPercent"] == 25.0
    assert result["closePosition"] is False


def test_normalize_futures_order_flags_close_position():
    result = normalize_futures_order(
        {
            "orderId": 99,
            "symbol": "BTCUSDT",
            "side": "SELL",
            "positionSide": "LONG",
            "type": "TAKE_PROFIT_MARKET",
            "status": "NEW",
            "stopPrice": "65000",
            "closePosition": True,
            "workingType": "MARK_PRICE",
        }
    )
    assert result["closePosition"] is True
    assert result["stopPrice"] == 65000.0
    assert result["workingType"] == "MARK_PRICE"


def test_normalize_futures_trade_derives_quote_qty():
    result = normalize_futures_trade(
        {
            "id": 7,
            "orderId": 3,
            "symbol": "BTCUSDT",
            "side": "BUY",
            "positionSide": "LONG",
            "price": "60000",
            "qty": "0.5",
            "realizedPnl": "12.5",
            "commission": "0.9",
            "commissionAsset": "USDT",
            "maker": False,
            "time": 1234,
        }
    )
    assert result["quoteQuantity"] == 30000.0  # price * qty when quoteQty absent
    assert result["realizedPnl"] == 12.5
    assert result["commissionAsset"] == "USDT"
    assert result["maker"] is False


def test_normalize_futures_income_keeps_type_and_amount():
    result = normalize_futures_income(
        {
            "symbol": "BTCUSDT",
            "incomeType": "FUNDING_FEE",
            "income": "-0.0123",
            "asset": "USDT",
            "time": 999,
            "tranId": 42,
        }
    )
    assert result["incomeType"] == "FUNDING_FEE"
    assert result["income"] == -0.0123
    assert result["asset"] == "USDT"


def test_normalize_futures_leverage_bracket_maps_tiers():
    result = normalize_futures_leverage_bracket(
        {
            "symbol": "BTCUSDT",
            "brackets": [
                {
                    "bracket": 1,
                    "initialLeverage": "125",
                    "notionalCap": "50000",
                    "notionalFloor": "0",
                    "maintMarginRatio": "0.004",
                    "cum": "0",
                },
            ],
        }
    )
    assert result["symbol"] == "BTCUSDT"
    tier = result["brackets"][0]
    assert tier["initialLeverage"] == 125
    assert tier["maintMarginRatio"] == 0.004
    assert tier["notionalCap"] == 50000.0


def test_normalize_futures_funding_rate_row():
    result = normalize_futures_funding_rate(
        {"symbol": "BTCUSDT", "fundingRate": "0.0001", "fundingTime": 1710000000000, "markPrice": "61000"}
    )
    assert result["fundingRate"] == 0.0001
    assert result["fundingTime"] == 1710000000000
    assert result["markPrice"] == 61000.0


def test_normalize_futures_symbol_rules_extracts_filters():
    result = normalize_futures_symbol_rules(
        {
            "symbol": "BTCUSDT",
            "baseAsset": "BTC",
            "quoteAsset": "USDT",
            "marginAsset": "USDT",
            "status": "TRADING",
            "contractType": "PERPETUAL",
            "pricePrecision": 2,
            "quantityPrecision": 3,
            "filters": [
                {"filterType": "PRICE_FILTER", "tickSize": "0.10"},
                {"filterType": "LOT_SIZE", "stepSize": "0.001", "minQty": "0.001"},
                {"filterType": "MIN_NOTIONAL", "notional": "5"},
            ],
        }
    )
    assert result["priceFilter"]["tickSize"] == 0.1
    assert result["lotSize"]["stepSize"] == 0.001


def _order(**overrides):
    base = {
        "symbol": "BTCUSDT",
        "side": "BUY",
        "positionSide": "LONG",
        "type": "MARKET",
        "quantity": 0.5,
        "confirm": True,
    }
    base.update(overrides)
    return FuturesOrderRequest.model_validate(base)


def test_futures_order_payload_market_has_quantity_no_price():
    payload = _futures_order_payload(_order(type="MARKET"))
    assert payload["type"] == "MARKET"
    assert payload["quantity"] == 0.5
    assert "price" not in payload
    assert "stop_price" not in payload


def test_futures_order_payload_limit_defaults_time_in_force_gtc():
    payload = _futures_order_payload(
        _order(type="LIMIT", price=60000, quantity=1)
    )
    assert payload["price"] == 60000
    assert payload["time_in_force"] == "GTC"


def test_futures_order_payload_stop_market_keeps_trigger_and_working_type():
    payload = _futures_order_payload(
        _order(type="STOP_MARKET", stopPrice=58000, quantity=0.3, workingType="MARK_PRICE")
    )
    assert payload["type"] == "STOP_MARKET"
    assert payload["stop_price"] == 58000
    assert payload["working_type"] == "MARK_PRICE"
    assert "price" not in payload  # market trigger carries no limit price
    assert payload["quantity"] == 0.3


def test_futures_order_payload_stop_limit_carries_price_and_working_type():
    # The order form emits this exact shape for a conditional (STOP) limit order:
    # trigger price + limit price + trigger reference.
    payload = _futures_order_payload(
        _order(
            type="STOP",
            price=59000,
            stopPrice=58000,
            quantity=0.3,
            workingType="CONTRACT_PRICE",
        )
    )
    assert payload["type"] == "STOP"
    assert payload["price"] == 59000
    assert payload["time_in_force"] == "GTC"
    assert payload["stop_price"] == 58000
    assert payload["working_type"] == "CONTRACT_PRICE"


def test_futures_order_payload_close_position_omits_quantity_and_reduce_only():
    payload = _futures_order_payload(
        _order(
            side="SELL",
            type="TAKE_PROFIT_MARKET",
            stopPrice=70000,
            closePosition=True,
            reduceOnly=True,
            quantity=None,
        )
    )
    assert payload["close_position"] == "true"
    assert "quantity" not in payload
    assert "reduce_only" not in payload


def test_futures_order_payload_requires_stop_price_for_trigger():
    with pytest.raises(HTTPException) as exc:
        _futures_order_payload(_order(type="STOP_MARKET", quantity=0.3))
    assert exc.value.status_code == 400


def test_futures_order_payload_requires_price_for_limit():
    with pytest.raises(HTTPException) as exc:
        _futures_order_payload(_order(type="LIMIT", quantity=0.3))
    assert exc.value.status_code == 400


def test_futures_place_order_rejected_without_confirm():
    client = TestClient(app)
    response = client.post(
        "/api/futures/orders/place",
        json={"symbol": "BTCUSDT", "side": "BUY", "type": "MARKET", "quantity": 0.1},
    )
    assert response.status_code == 400


def test_futures_cancel_order_rejected_without_confirm():
    client = TestClient(app)
    response = client.post(
        "/api/futures/orders/cancel",
        json={"symbol": "BTCUSDT", "orderId": 123},
    )
    assert response.status_code == 400


@pytest.mark.parametrize(
    ("path", "payload"),
    [
        ("/api/futures/leverage", {"symbol": "BTCUSDT", "leverage": 5}),
        (
            "/api/futures/margin-type",
            {"symbol": "BTCUSDT", "marginType": "ISOLATED"},
        ),
    ],
)
def test_futures_account_changes_require_confirm(path, payload):
    response = TestClient(app).post(path, json=payload)

    assert response.status_code == 400
    assert "confirm=true" in response.json()["detail"]


def test_normalize_futures_symbol_rules_extracts_min_notional():
    result = normalize_futures_symbol_rules(
        {
            "symbol": "BTCUSDT",
            "filters": [{"filterType": "MIN_NOTIONAL", "notional": "5"}],
        }
    )
    assert result["notional"]["minNotional"] == 5.0
