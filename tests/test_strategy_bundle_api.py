from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from liang.api import BACKTEST_TASKS, app
from liang.strategy_bundles import freeze_strategy_bundle
from strategy_bundle_testkit import manifest_text, write_bundle


def _payload(bundle_hash: str, params: dict | None = None) -> dict:
    return {
        "name": "ctx-v1 Bundle smoke",
        "configSnapshot": {
            "strategy": {
                "strategyId": "sample-alpha",
                "expectedBundleSha256": bundle_hash,
                "params": params or {},
            },
            "dataset": {
                "symbol": "BTCUSDT",
                "symbols": ["BTCUSDT"],
                "marketType": "futures",
                "timeframe": "1h",
                "startTime": "2026-06-20",
                "endTime": "2026-06-21",
                "dataSource": "mock",
            },
            "capital": {"initialBalance": 10_000},
        },
    }


def _bundle(tmp_path: Path) -> Path:
    parameters = '''
    [parameters.lookback]
    type = "integer"
    title = "Lookback"
    default = 20
    minimum = 2
    maximum = 200
    '''
    strategy = '''
    def initialize(ctx):
        ctx.state.setdefault("bars", 0)

    def on_bar(ctx):
        assert ctx.params["lookback"] >= 2
        ctx.state["bars"] += 1
    '''
    return write_bundle(
        tmp_path,
        manifest=manifest_text(parameters=parameters),
        strategy=strategy,
    )


def test_bundle_backtest_freezes_before_queue_and_persists_provenance(
    monkeypatch,
    tmp_path: Path,
):
    strategy_root = tmp_path / "strategies"
    reports_root = tmp_path / "reports"
    data_root = tmp_path / "data"
    strategy_root.mkdir()
    reports_root.mkdir()
    data_root.mkdir()
    bundle = _bundle(strategy_root)
    frozen = freeze_strategy_bundle(bundle)
    monkeypatch.setattr("liang.local_strategies.STRATEGIES_ROOT", strategy_root)
    monkeypatch.setattr("liang.api.ANALYSIS_REPORTS_ROOT", reports_root)
    monkeypatch.setattr("liang.api.DATA_ROOT", data_root)
    BACKTEST_TASKS.clear()

    with TestClient(app) as client:
        response = client.post(
            "/api/backtests",
            json=_payload(frozen.snapshot.bundle_sha256, {"lookback": 30}),
        )
        assert response.status_code == 200, response.text
        task_id = response.json()["backtestId"]
        (bundle / "strategy.py").write_text("raise RuntimeError('changed')\n", encoding="utf-8")
        assert "event: completed" in client.get(f"/api/backtests/{task_id}/stream").text
        report = client.get(f"/api/backtests/{task_id}/result").json()

    strategy = report["configSnapshot"]["strategy"]
    assert strategy["strategyId"] == "sample-alpha"
    assert strategy["bundleSha256"] == frozen.snapshot.bundle_sha256
    assert strategy["params"] == {"lookback": 30}
    assert strategy["riskDeclaration"] == {
        "mode": "dynamic",
        "clipPolicy": "auto",
    }
    assert strategy["bundleSnapshot"]["files"]
    assert report["strategy"]["id"] == "sample-alpha"


def test_bundle_request_rejects_stale_hash_and_unknown_params(monkeypatch, tmp_path: Path):
    strategy_root = tmp_path / "strategies"
    strategy_root.mkdir()
    bundle = _bundle(strategy_root)
    frozen = freeze_strategy_bundle(bundle)
    monkeypatch.setattr("liang.local_strategies.STRATEGIES_ROOT", strategy_root)

    with TestClient(app) as client:
        stale = client.post("/api/backtests", json=_payload("0" * 64))
        unknown = client.post(
            "/api/backtests",
            json=_payload(frozen.snapshot.bundle_sha256, {"missing": 1}),
        )

    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "BUNDLE_VERSION_MISMATCH"
    assert unknown.status_code == 422
    assert unknown.json()["detail"]["code"] == "INVALID_STRATEGY_PARAMS"


def test_bundle_request_requires_version_and_rejects_legacy_source_mix(
    monkeypatch,
    tmp_path: Path,
):
    strategy_root = tmp_path / "strategies"
    strategy_root.mkdir()
    frozen = freeze_strategy_bundle(_bundle(strategy_root))
    monkeypatch.setattr("liang.local_strategies.STRATEGIES_ROOT", strategy_root)
    missing_version = _payload(frozen.snapshot.bundle_sha256)
    missing_version["configSnapshot"]["strategy"].pop("expectedBundleSha256")
    mixed_source = _payload(
        frozen.snapshot.bundle_sha256,
        {"sourcePath": "legacy.py"},
    )

    with TestClient(app) as client:
        missing = client.post("/api/backtests", json=missing_version)
        mixed = client.post("/api/backtests", json=mixed_source)

    assert missing.status_code == 422
    assert missing.json()["detail"]["code"] == "BUNDLE_VERSION_REQUIRED"
    assert mixed.status_code == 422
    assert mixed.json()["detail"]["code"] == "BUNDLE_SOURCE_CONFLICT"
