from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from liang.api import (
    BACKTEST_TASKS,
    BacktestCreateRequest,
    _apply_playground_defaults,
    _apply_snapshot_strategy_params,
    _freeze_backtest_source,
    app,
)
from liang.backtest.analysis import build_mock_price_bars, write_standard_kline_csv
from liang.local_strategies import (
    LocalStrategyPathError,
    list_local_strategies,
    resolve_local_strategy_path,
)


def test_empty_strategy_directory_returns_empty_list(tmp_path: Path):
    assert list_local_strategies(root=tmp_path) == []


def test_formal_playground_defaults_keep_full_declared_universe():
    source = (
        "set_strategy_config(market='futures', leverage=3)\n"
        "set_universe(['BTCUSDT', 'ETHUSDT'])\n"
        "def initialize(context):\n    pass\n"
        "def handle_data(context, data):\n    pass\n"
    )
    request = BacktestCreateRequest.model_validate({
        "name": "formal multi-symbol",
        "defaultsProfile": "playground-v1",
        "quick": False,
        "configSnapshot": {
            "strategy": {"interface": "script", "params": {"sourceCode": source}},
            "dataset": {
                "symbol": "ETHUSDT", "symbols": ["ETHUSDT"],
                "timeframe": "1h", "startTime": "2026-06-01",
                "endTime": "2026-06-03", "marketType": "futures",
            },
            "capital": {"initialBalance": 10_000},
            "futures": {"leverage": 2},
        },
    })

    normalized = _apply_playground_defaults(request).config_snapshot

    assert normalized["dataset"]["symbol"] == "BTCUSDT"
    assert normalized["dataset"]["symbols"] == ["BTCUSDT", "ETHUSDT"]
    assert normalized["strategy"]["params"]["quickSingleSymbol"] is False


def test_full_playground_normalization_preserves_selected_market_and_leverage():
    source = (
        "set_strategy_config(market='spot')\n"
        "set_universe(['BTCUSDT'])\n"
        "def initialize(context):\n    pass\n"
        "def handle_data(context, data):\n    pass\n"
    )
    request = BacktestCreateRequest.model_validate({
        "name": "workflow overrides",
        "defaultsProfile": "playground-v1",
        "quick": True,
        "configSnapshot": {
            "strategy": {"interface": "script", "params": {"sourceCode": source}},
            "dataset": {
                "symbol": "BTCUSDT", "symbols": ["BTCUSDT"],
                "timeframe": "1h", "startTime": "2026-06-01",
                "endTime": "2026-06-03", "marketType": "futures",
            },
            "capital": {"initialBalance": 10_000},
            "futures": {"leverage": 7},
        },
    })

    normalized = _apply_playground_defaults(
        _freeze_backtest_source(_apply_snapshot_strategy_params(request))
    ).config_snapshot

    assert normalized["dataset"]["marketType"] == "futures"
    assert normalized["futures"]["leverage"] == 7
    assert normalized["strategy"]["params"]["workflowOverrides"] == {
        "market": "futures",
        "leverage": 7.0,
        "marginMode": "cross",
    }


def test_strategy_metadata_contains_static_fields(tmp_path: Path):
    source = (
        '"""Dual momentum strategy.\n\n'
        'A longer explanation is not part of the summary.\n'
        '"""\n'
        'set_strategy_config(market="futures", leverage=4, margin_mode="cross", '
        'max_position_fraction=0.6, max_total_exposure=2.0)\n'
        'set_universe(["btcusdt", "ETHUSDT", "BTCUSDT"])\n'
    )
    path = tmp_path / "momentum.py"
    path.write_text(source, encoding="utf-8")

    item = list_local_strategies(root=tmp_path)[0]

    assert item["id"] == "momentum"
    assert item["name"] == "momentum.py"
    assert item["path"] == "momentum.py"
    assert item["docstring"] == "Dual momentum strategy."
    assert item["declaredUniverse"] == ["BTCUSDT", "ETHUSDT"]
    assert item["strategyConfig"] == {
        "market": "futures",
        "leverage": 4,
        "marginMode": "cross",
        "capitalFraction": 0.6,
        "maxTotalExposure": 2.0,
    }
    assert item["syntaxOk"] is True
    assert item["syntaxError"] is None
    raw = path.read_bytes()
    assert item["sizeBytes"] == len(raw)
    assert item["sourceSha256"] == hashlib.sha256(raw).hexdigest()
    assert item["modifiedAt"].endswith("Z")


def test_missing_or_dynamic_universe_is_empty_without_execution(tmp_path: Path):
    (tmp_path / "plain.py").write_text("value = 1\n", encoding="utf-8")
    (tmp_path / "dynamic.py").write_text(
        "raise RuntimeError('must not execute')\nsymbols = ['BTCUSDT']\nset_universe(symbols)\n",
        encoding="utf-8",
    )

    items = {item["id"]: item for item in list_local_strategies(root=tmp_path)}

    assert items["plain"]["declaredUniverse"] == []
    assert items["dynamic"]["declaredUniverse"] == []
    assert items["dynamic"]["syntaxOk"] is True


def test_syntax_error_is_returned_with_location(tmp_path: Path):
    (tmp_path / "broken.py").write_text("def broken(\n", encoding="utf-8")

    item = list_local_strategies(root=tmp_path)[0]

    assert item["syntaxOk"] is False
    assert item["syntaxError"]["line"] == 1
    assert item["syntaxError"]["column"] is not None
    assert item["syntaxError"]["message"]


def test_scan_is_top_level_python_files_only(tmp_path: Path):
    (tmp_path / "visible.py").write_text("pass\n", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("ignored", encoding="utf-8")
    nested = tmp_path / "package"
    nested.mkdir()
    (nested / "hidden.py").write_text("pass\n", encoding="utf-8")

    assert [item["name"] for item in list_local_strategies(root=tmp_path)] == ["visible.py"]


@pytest.mark.parametrize("source_path", ["../escape.py", "nested/file.py", "C:/outside.py", "notes.txt"])
def test_strategy_path_rejects_escape_absolute_subdirectory_and_non_python(
    tmp_path: Path, source_path: str
):
    with pytest.raises(LocalStrategyPathError):
        resolve_local_strategy_path(source_path, root=tmp_path, require_exists=False)


def test_unreadable_file_does_not_hide_valid_file(tmp_path: Path):
    (tmp_path / "bad.py").write_bytes(b"\xff\xfe")
    (tmp_path / "good.py").write_text("pass\n", encoding="utf-8")

    items = {item["id"]: item for item in list_local_strategies(root=tmp_path)}

    assert items["bad"]["syntaxOk"] is False
    assert "UTF-8" in items["bad"]["syntaxError"]["message"]
    assert items["good"]["syntaxOk"] is True


def test_local_strategy_endpoint_uses_scanner(monkeypatch, tmp_path: Path):
    (tmp_path / "endpoint.py").write_text("set_universe(['BTCUSDT'])\n", encoding="utf-8")
    monkeypatch.setattr("liang.local_strategies.STRATEGIES_ROOT", tmp_path)

    response = TestClient(app).get("/api/strategies/local")

    assert response.status_code == 200
    assert response.json()["strategies"][0]["path"] == "endpoint.py"


def _script_payload(source_path: str | None = None, source_code: str | None = None):
    params = {}
    if source_path is not None:
        params["sourcePath"] = source_path
    if source_code is not None:
        params["sourceCode"] = source_code
    return {
        "name": "local strategy test",
        "configSnapshot": {
            "strategy": {
                "strategyId": "local-test",
                "strategyName": "local-test.py",
                "interface": "script",
                "params": params,
            },
            "dataset": {
                "symbol": "BTCUSDT",
                "timeframe": "1h",
                "startTime": "2026-06-20",
                "endTime": "2026-06-21",
                "dataSource": "mock",
            },
            "capital": {"initialBalance": 10_000},
        },
    }


def test_source_path_is_frozen_and_preserved_in_report(monkeypatch, tmp_path: Path):
    strategy_root = tmp_path / "strategies"
    reports_root = tmp_path / "reports" / "backtests"
    data_root = tmp_path / "data"
    strategy_root.mkdir()
    reports_root.mkdir(parents=True)
    data_root.mkdir()
    source = (
        "import math\n"
        "def initialize(context):\n"
        "    set_universe(['BTCUSDT'])\n"
        "    assert math.sqrt(4) == 2\n"
        "def handle_data(context, data):\n"
        "    pass\n"
    )
    path = strategy_root / "local.py"
    path.write_text(source, encoding="utf-8")
    monkeypatch.setattr("liang.local_strategies.STRATEGIES_ROOT", strategy_root)
    monkeypatch.setattr("liang.api.ANALYSIS_REPORTS_ROOT", reports_root)
    monkeypatch.setattr("liang.api.DATA_ROOT", data_root)

    with TestClient(app) as client:
        response = client.post("/api/backtests", json=_script_payload(source_path="local.py"))
        assert response.status_code == 200
        task_id = response.json()["backtestId"]
        path.write_text("raise RuntimeError('changed after queue')\n", encoding="utf-8")
        with client.stream("GET", f"/api/backtests/{task_id}/stream") as stream:
            body = "".join(stream.iter_text())
        assert "event: completed" in body
        report = client.get(f"/api/backtests/{task_id}/result").json()

    params = report["configSnapshot"]["strategy"]["params"]
    assert params["sourcePath"] == "local.py"
    assert params["sourceCode"] == source.replace("\n", "\r\n")
    assert params["sourceKind"] == "local"
    assert params["sourceMtime"].endswith("Z")
    assert report["configSnapshot"]["strategy"]["strategyHash"] == params["sourceSha256"]


@pytest.mark.parametrize(
    ("params", "status"),
    [
        ({}, 400),
        ({"sourcePath": "x.py", "sourceCode": "pass"}, 400),
        ({"sourcePath": "../x.py"}, 400),
        ({"sourcePath": "missing.py"}, 422),
    ],
)
def test_source_contract_errors(monkeypatch, tmp_path: Path, params: dict, status: int):
    monkeypatch.setattr("liang.local_strategies.STRATEGIES_ROOT", tmp_path)
    payload = _script_payload()
    payload["configSnapshot"]["strategy"]["params"] = params

    response = TestClient(app).post("/api/backtests", json=payload)

    assert response.status_code == status
    assert response.json()["detail"]


def test_inline_source_gets_hash_and_remains_supported(monkeypatch, tmp_path: Path):
    reports_root = tmp_path / "reports" / "backtests"
    data_root = tmp_path / "data"
    reports_root.mkdir(parents=True)
    data_root.mkdir()
    source = (
        "def initialize(context):\n    set_universe(['BTCUSDT'])\n"
        "def handle_data(context, data):\n    pass\n"
    )
    monkeypatch.setattr("liang.api.ANALYSIS_REPORTS_ROOT", reports_root)
    monkeypatch.setattr("liang.api.DATA_ROOT", data_root)

    with TestClient(app) as client:
        response = client.post("/api/backtests", json=_script_payload(source_code=source))
        assert response.status_code == 200
        task_id = response.json()["backtestId"]
        with client.stream("GET", f"/api/backtests/{task_id}/stream") as stream:
            assert "event: completed" in "".join(stream.iter_text())
        params = client.get(f"/api/backtests/{task_id}/result").json()["configSnapshot"]["strategy"]["params"]

    assert params["sourceKind"] == "inline"
    assert params["sourceSha256"] == hashlib.sha256(source.encode()).hexdigest()


def test_quick_test_retains_draft_and_strategy_attempt(monkeypatch, tmp_path: Path):
    strategy_root = tmp_path / "strategies"
    reports_root = tmp_path / "reports" / "backtests"
    data_root = tmp_path / "data"
    strategy_root.mkdir()
    reports_root.mkdir(parents=True)
    data_root.mkdir()
    source = (
        "def initialize(context):\n    set_universe(['BTCUSDT', 'ETHUSDT'])\n"
        "def handle_data(context, data):\n    pass\n"
    )
    (strategy_root / "quick.py").write_text(source, encoding="utf-8")
    bars = build_mock_price_bars(
        symbol="ETHUSDT", interval="1h", start_date="2026-06-01", end_date="2026-06-03",
    )
    monkeypatch.setattr("liang.local_strategies.STRATEGIES_ROOT", strategy_root)
    monkeypatch.setattr("liang.api.ANALYSIS_REPORTS_ROOT", reports_root)
    monkeypatch.setattr("liang.api.DATA_ROOT", data_root)
    monkeypatch.setattr(
        "liang.backtest.bar_collector.on_demand",
        lambda *args, **kwargs: {"missingRanges": [], "requestedGaps": [[1, 2]]},
    )
    monkeypatch.setattr("liang.backtest.warehouse.load_bars", lambda *args, **kwargs: bars)
    monkeypatch.setattr("liang.backtest.warehouse.parquet_files", lambda *args, **kwargs: [])
    BACKTEST_TASKS.clear()
    payload = _script_payload(source_path="quick.py")
    payload.update({"quick": True, "defaultsProfile": "playground-v1"})
    payload["configSnapshot"]["dataset"].update({
        "symbol": "ETHUSDT", "symbols": ["ETHUSDT"], "timeframe": "1h",
        "startTime": "2026-06-01", "endTime": "2026-06-03",
        "dataSource": "warehouse", "marketType": "spot",
    })

    with TestClient(app) as client:
        created = client.post("/api/backtests", json=payload)
        assert created.status_code == 200
        task_id = created.json()["backtestId"]
        assert "event: completed" in client.get(f"/api/backtests/{task_id}/stream").text
        report = client.get(f"/api/backtests/{task_id}/result").json()
        hidden = client.get("/api/backtests/analysis/runs").json()["runs"]
        visible = client.get("/api/backtests/analysis/runs", params={"includeDrafts": True}).json()["runs"]
        history = client.get("/api/strategies/local/runs", params={"sourcePath": "quick.py"}).json()["runs"]

    assert report["draft"] is True
    assert report["meta"]["dataOrigin"] == "warehouse-fetched"
    assert report["configSnapshot"]["dataset"]["symbol"] == "ETHUSDT"
    assert all(item.get("id") != report["reportId"] for item in hidden)
    assert any(item["id"] == report["reportId"] for item in visible)
    assert history[0]["status"] == "completed"
    assert history[0]["sourceSha256"]
    assert history[0]["scenarioKey"]
    assert any(path.name.endswith(".index.json") for path in (reports_root / "_report_index").iterdir())


def test_quick_attempt_persistence_failure_does_not_register_ghost_task(monkeypatch, tmp_path: Path):
    strategy_root = tmp_path / "strategies"
    strategy_root.mkdir()
    (strategy_root / "quick.py").write_text(
        "def initialize(context):\n    set_universe(['BTCUSDT'])\n"
        "def handle_data(context, data):\n    pass\n",
        encoding="utf-8",
    )
    monkeypatch.setattr("liang.local_strategies.STRATEGIES_ROOT", strategy_root)
    monkeypatch.setattr(
        "liang.api._persist_playground_attempt",
        lambda *args, **kwargs: (_ for _ in ()).throw(OSError("disk full")),
    )
    BACKTEST_TASKS.clear()
    payload = _script_payload(source_path="quick.py")
    payload.update({"quick": True, "defaultsProfile": "playground-v1"})
    payload["configSnapshot"]["dataset"].update({
        "dataSource": "warehouse", "marketType": "spot",
        "startTime": "2026-06-01", "endTime": "2026-06-03",
    })

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.post("/api/backtests", json=payload)

    assert response.status_code == 500
    assert BACKTEST_TASKS == {}


def test_analysis_runs_skips_corrupt_report(monkeypatch, tmp_path: Path):
    reports_root = tmp_path / "reports" / "backtests"
    reports_root.mkdir(parents=True)
    (reports_root / "broken.json").write_text("{", encoding="utf-8")
    monkeypatch.setattr("liang.api.ANALYSIS_REPORTS_ROOT", reports_root)

    response = TestClient(app).get("/api/backtests/analysis/runs")

    assert response.status_code == 200
    assert response.json() == {"runs": []}


def test_local_strategy_runs_normalizes_sparse_legacy_index(monkeypatch, tmp_path: Path):
    reports_root = tmp_path / "reports" / "backtests"
    reports_root.mkdir(parents=True)
    monkeypatch.setattr("liang.api.ANALYSIS_REPORTS_ROOT", reports_root)
    monkeypatch.setattr(
        "liang.backtest.analysis.list_analysis_reports",
        lambda _root: [{
            "id": "legacy-run",
            "path": (reports_root / "legacy.json").as_posix(),
            "sourcePath": "legacy.py",
            "modified": 1_700_000_000,
        }],
    )

    response = TestClient(app).get(
        "/api/strategies/local/runs",
        params={"sourcePath": "legacy.py"},
    )

    assert response.status_code == 200
    run = response.json()["runs"][0]
    assert run["runId"] == "legacy-run"
    assert run["createdAt"] == "2023-11-14T22:13:20Z"
    assert run["updatedAt"] == run["createdAt"]
    assert run["symbol"] == ""
    assert run["interval"] == ""
    assert run["range"] == {"start": "", "end": ""}
    assert run["initialCapital"] == 0.0


def test_existing_local_kline_dataset_runs_without_mock_fallback(monkeypatch, tmp_path: Path):
    data_root = tmp_path / "data"
    reports_root = tmp_path / "reports" / "backtests"
    csv_path = data_root / "csv" / "klines" / "BTCUSDT" / "1h" / "existing.csv"
    csv_path.parent.mkdir(parents=True)
    reports_root.mkdir(parents=True)
    bars = build_mock_price_bars(
        symbol="BTCUSDT",
        interval="1h",
        start_date="2026-06-20",
        end_date="2026-06-21",
    )
    write_standard_kline_csv(csv_path, bars, symbol="BTCUSDT", interval="1h")
    BACKTEST_TASKS.clear()
    monkeypatch.setattr("liang.api.DATA_ROOT", data_root)
    monkeypatch.setattr("liang.api.ANALYSIS_REPORTS_ROOT", reports_root)

    with TestClient(app) as client:
        response = client.post(
            "/api/backtests",
            json={
                "name": "existing local bars",
                "configSnapshot": {
                    "strategy": {"strategyId": "trend-follow"},
                    "dataset": {
                        "symbol": "BTCUSDT",
                        "symbols": ["BTCUSDT"],
                        "timeframe": "1h",
                        "startTime": "2026-06-20",
                        "endTime": "2026-06-21",
                        "dataSource": "local-kline",
                        "dataPath": csv_path.as_posix(),
                    },
                    "capital": {"initialBalance": 10_000},
                },
            },
        )
        assert response.status_code == 200
        task_id = response.json()["backtestId"]
        with client.stream("GET", f"/api/backtests/{task_id}/stream") as stream:
            assert "event: completed" in "".join(stream.iter_text())
        report = client.get(f"/api/backtests/{task_id}/result").json()

    assert report["source"]["mode"] == "local-kline"
    assert report["source"]["dataFiles"] == [csv_path.as_posix()]
