from __future__ import annotations

from pathlib import Path

from liang.backtest.analysis import report_index_item


def _report(config_snapshot: dict) -> dict:
    return {
        "reportId": "report-1",
        "summary": {
            "initialCapital": 10_000.0,
            "finalCapital": 10_100.0,
            "totalReturn": 0.01,
            "maxDrawdown": 0.02,
            "tradeCount": 1,
        },
        "source": {
            "symbol": "BTCUSDT",
            "interval": "1h",
            "mode": "warehouse",
            "timeRange": {"start": 1, "end": 2},
        },
        "strategy": {
            "id": "runtime-id",
            "name": "Sample Alpha",
            "parameterSetId": "default",
            "parameterLabel": "Default",
        },
        "configSnapshot": config_snapshot,
        "riskEnforcementStatus": "enforced",
    }


def test_report_index_uses_bundle_identity_and_provenance(tmp_path: Path):
    path = tmp_path / "bundle-report.json"
    path.write_text("{}", encoding="utf-8")
    report = _report(
        {
            "strategy": {
                "strategyId": "sample-alpha",
                "sourceKind": "bundle",
                "interface": "ctx-v1",
                "bundlePath": "renamed-location",
                "bundleSha256": "a" * 64,
                "manifest": {"schemaVersion": 1},
                "riskDeclaration": {"enforcementStatus": "declared-only"},
                "bundleSnapshot": {"hashAlgorithm": "liang-bundle-sha256-v1"},
                "params": {"lookback": 20},
            },
            "dataset": {"marketType": "futures"},
        }
    )

    item = report_index_item(path, report)

    assert item["indexVersion"] == 4
    assert item["strategyId"] == "sample-alpha"
    assert item["bundleSha256"] == "a" * 64
    assert item["bundlePath"] == "renamed-location"
    assert item["sourceKind"] == "bundle"
    assert item["interface"] == "ctx-v1"
    assert item["bundleHashAlgorithm"] == "liang-bundle-sha256-v1"
    assert item["manifestSchemaVersion"] == 1
    assert item["riskEnforcementStatus"] == "enforced"
    assert item["sourcePath"] is None


def test_report_index_synthesizes_legacy_identity_without_rewriting_report(tmp_path: Path):
    path = tmp_path / "legacy-report.json"
    path.write_text("{}", encoding="utf-8")
    report = _report(
        {
            "strategy": {
                "strategyId": "local-old-alpha",
                "interface": "script",
                "params": {
                    "sourcePath": "Old_Alpha.py",
                    "sourceSha256": "b" * 64,
                    "sourceKind": "local",
                },
            }
        }
    )

    item = report_index_item(path, report)

    assert item["strategyId"] == "legacy:old_alpha.py"
    assert item["bundlePath"] == "Old_Alpha.py"
    assert item["bundleSha256"] == "b" * 64
    assert item["bundleHashAlgorithm"] == "legacy-source-sha256"
    assert item["sourcePath"] == "Old_Alpha.py"
    assert report["configSnapshot"]["strategy"]["strategyId"] == "local-old-alpha"
