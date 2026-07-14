"""End-to-end: a user script strategy flows through the report/bundle path.

Covers the plumbing the API relies on: ``normalize_custom_strategy`` fills a
minimal user dict out to the preset shape, ``build_analysis_report`` runs it and
carries ``orderLifecycle`` + ``orderFills``, ``generate_analysis_bundle`` accepts
custom strategies, and a broken script surfaces as a clean ``ValueError`` (→ 400)
rather than a 500.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from liang.backtest import analysis
from liang.backtest.analysis import (
    build_analysis_report,
    build_mock_price_bars,
    generate_analysis_bundle,
    load_analysis_report,
    normalize_custom_strategy,
    write_analysis_report,
)
from liang.risk import validate_risk_report_payload
from liang.strategy_bundles import freeze_strategy_bundle

_SRC = """
def initialize(context):
    context.g.opened = False
    set_universe("BTCUSDT")

def handle_data(context, data):
    if not context.g.opened:
        order_target_percent("BTCUSDT", 0.5)
        context.g.opened = True
"""


def _bars():
    return build_mock_price_bars(symbol="BTCUSDT", interval="1h",
                                 start_date="2025-01-01", end_date="2025-01-08")


def test_normalize_fills_defaults_and_requires_source():
    strat = normalize_custom_strategy({"id": "my", "sourceCode": _SRC,
                                       "parameters": {"leverage": 2}})
    assert strat["interface"] == "script" and strat["market"] == "futures"
    assert strat["parameterSetId"] == "custom" and strat["name"]
    assert strat["parameters"]["sourceCode"] == _SRC
    # sourceCode at the top level is folded into parameters
    strat2 = normalize_custom_strategy({"id": "m2", "sourceCode": _SRC})
    assert strat2["parameters"]["sourceCode"] == _SRC
    with pytest.raises(ValueError):
        normalize_custom_strategy({"id": "no-src", "parameters": {}})


def test_build_report_runs_script_and_carries_fills():
    strat = normalize_custom_strategy({"id": "my", "sourceCode": _SRC, "parameters": {}})
    report = build_analysis_report(bars=_bars(), strategy=strat, symbol="BTCUSDT",
                                   interval="1h", initial_capital=10_000.0, data_files=[],
                                   source_mode="mock")
    assert report["meta"]["engine"] == "futures-runtime-engine"
    assert report["strategy"]["market"] == "futures"
    assert report["orderLifecycle"], "lifecycle events expected"
    assert report["orderFills"], "order fills expected in the report"
    assert "custom" not in report["series"]
    for fill in report["orderFills"]:
        assert fill["engineOrderId"] and fill["clientOrderId"]
    assert report["runtime"]["runConfig"]["executionMode"] == "bar"
    assert report["runtime"]["driver"] == {
        "contractVersion": 1,
        "kind": "replay",
        "model": "bar-next-open-v1",
        "executionMode": "bar",
    }
    assert report["riskCapabilityStatus"] == "active"
    assert report["riskEnforcementStatus"] == "enforced"
    validate_risk_report_payload(report["riskEvidence"])


def test_zero_order_report_is_enforced_and_tampering_loads_as_invalid(tmp_path):
    source = """
def initialize(context):
    set_universe("BTCUSDT")

def handle_data(context, data):
    pass
"""
    strategy = normalize_custom_strategy({
        "id": "no-order", "sourceCode": source, "parameters": {},
    })
    report = build_analysis_report(
        bars=_bars(),
        strategy=strategy,
        symbol="BTCUSDT",
        interval="1h",
        initial_capital=10_000.0,
        data_files=[],
        source_mode="mock",
    )

    assert report["orderLifecycle"] == []
    assert report["riskEvidence"]["decisions"] == []
    assert report["riskEvidence"]["riskSnapshots"]
    assert report["riskEnforcementStatus"] == "enforced"

    report["riskEvidence"]["generatedAtMs"] += 1
    path = tmp_path / "tampered.json"
    write_analysis_report(path, report)
    loaded = load_analysis_report(path)
    assert loaded["riskEnforcementStatus"] == "invalid"
    assert loaded["riskEvidenceError"] == "RiskStrategyInputError"


def test_bundle_report_records_exact_code_and_environment_identity():
    bundle = freeze_strategy_bundle(Path("strategies/example-sma-cross"))
    strategy = normalize_custom_strategy({
        "id": bundle.manifest.id,
        "name": bundle.manifest.name,
        "description": bundle.manifest.description,
        "interface": "ctx-v1",
        "market": "spot",
        "parameters": {},
        "ctxParams": {},
        "bundleSnapshot": bundle.snapshot.to_dict(),
    })
    report = build_analysis_report(
        bars=_bars(),
        strategy=strategy,
        symbol="BTCUSDT",
        interval="1h",
        initial_capital=10_000.0,
        data_files=[],
        source_mode="mock",
    )

    runtime = report["runtime"]
    assert runtime["bundleSha256"] == bundle.snapshot.bundle_sha256
    assert runtime["environmentFingerprint"]["sha256"]
    assert runtime["environmentFingerprint"]["loaderPolicyVersion"]
    assert runtime["environmentFingerprint"]["installedDistributions"]


def test_spot_script_uses_cash_long_only_runtime():
    source = """
def initialize(context):
    set_universe("BTCUSDT")
    g.stage = 0

def handle_data(context, data):
    if g.stage == 0:
        order_target_percent("BTCUSDT", 1.0)
        g.stage = 1
    elif g.stage == 1:
        order_target_percent("BTCUSDT", 0)
        g.stage = 2
"""
    strategy = normalize_custom_strategy({
        "id": "spot-script",
        "market": "spot",
        "sourceCode": source,
        "parameters": {"market": "spot", "feeRate": 0.001, "slippageRate": 0.0005},
    })

    report = build_analysis_report(
        bars=_bars(), strategy=strategy, symbol="BTCUSDT", interval="1h",
        initial_capital=10_000.0, data_files=[], source_mode="mock",
    )

    assert report["configSnapshot"]["dataset"]["marketType"] == "spot"
    assert report["meta"]["engine"] == "spot-runtime-engine"
    assert {trade["direction"] for trade in report["trades"]} == {"LONG"}
    assert report["orderLifecycle"] and report["orderFills"]
    assert report["trades"][0]["quantity"] > 0
    assert report["trades"][0]["netCapitalAfterTrade"] >= 0
    futures_keys = {"positionSide", "marginMode", "leverage", "fundingPaid", "liquidation"}
    assert all(not futures_keys.intersection(trade) for trade in report["trades"])
    assert "futures" not in report["configSnapshot"]


def test_spot_script_rejects_short_from_flat():
    source = """
def initialize(context):
    set_universe("BTCUSDT")
    g.placed = False

def handle_data(context, data):
    if not g.placed:
        order_target_percent("BTCUSDT", -0.5)
        g.placed = True
"""
    strategy = normalize_custom_strategy({
        "id": "spot-short",
        "market": "spot",
        "sourceCode": source,
        "parameters": {"market": "spot"},
    })

    with pytest.raises(ValueError, match="spot-short-not-allowed"):
        build_analysis_report(
            bars=_bars(), strategy=strategy, symbol="BTCUSDT", interval="1h",
            initial_capital=10_000.0, data_files=[], source_mode="mock",
        )


def test_record_series_are_reported_deterministically():
    source = """
def initialize(context):
    set_universe("BTCUSDT")
    g.n = 0

def handle_data(context, data):
    g.n += 1
    record(signal=g.n, threshold=0.25)
    record(signal=g.n * 10)
"""
    strategy = normalize_custom_strategy({
        "id": "record-series", "sourceCode": source, "parameters": {},
    })
    reports = [
        build_analysis_report(
            bars=_bars(),
            strategy=strategy,
            symbol="BTCUSDT",
            interval="1h",
            initial_capital=10_000.0,
            data_files=[],
            source_mode="mock",
        )
        for _ in range(2)
    ]

    first = reports[0]["series"]["custom"]
    second = reports[1]["series"]["custom"]
    assert first == second
    assert list(first) == ["signal", "threshold"]
    assert len(first["signal"]) == len(reports[0]["series"]["price"]) - 1
    assert [point["value"] for point in first["signal"][:3]] == [10.0, 20.0, 30.0]
    assert all(point["value"] == 0.25 for point in first["threshold"])


def test_bad_script_is_clean_value_error_not_500():
    bad = normalize_custom_strategy({
        "id": "bad",
        "sourceCode": "import binance\ndef initialize(c):\n pass\ndef handle_data(c, d):\n pass\n",
        "parameters": {},
    })
    with pytest.raises(ValueError):
        build_analysis_report(bars=_bars(), strategy=bad, symbol="BTCUSDT", interval="1h",
                              initial_capital=10_000.0, data_files=[], source_mode="mock")


def test_generate_bundle_accepts_custom_strategy():
    scratch = Path(".tmp") / "tests" / uuid.uuid4().hex
    reports_root = scratch / "reports"
    data_root = scratch / "data"
    bundle = generate_analysis_bundle(
        symbol="BTCUSDT", interval="1h", start_date="2025-01-01", end_date="2025-01-06",
        initial_capital=10_000.0, reports_root=reports_root, data_root=data_root,
        use_binance_data=False,
        custom_strategies=[{"id": "my-script", "sourceCode": _SRC, "parameters": {}}],
    )
    assert len(bundle["created"]) == 1
    assert bundle["created"][0]["strategyId"] == "my-script"
    assert list(reports_root.glob("*.json")), "a report file should be written"


_MULTI_SRC = """
def initialize(context):
    set_universe(["BTCUSDT", "ETHUSDT"])
    g.placed = False

def handle_data(context, data):
    if not g.placed:
        order("ETHUSDT", 1.5)
        g.placed = True
"""


def test_generate_bundle_loads_literal_script_universe_for_mock_data():
    scratch = Path(".tmp") / "tests" / uuid.uuid4().hex
    bundle = generate_analysis_bundle(
        symbol="BTCUSDT",
        interval="1h",
        start_date="2025-01-01",
        end_date="2025-01-02",
        initial_capital=10_000.0,
        reports_root=scratch / "reports",
        data_root=scratch / "data",
        use_binance_data=False,
        custom_strategies=[{
            "id": "multi-script",
            "sourceCode": _MULTI_SRC,
            "parameters": {"feeRate": 0.0, "slippageRate": 0.0},
        }],
    )

    report = load_analysis_report(Path(bundle["created"][0]["path"]))
    assert report["source"]["symbols"] == ["BTCUSDT", "ETHUSDT"]


def test_generate_bundle_routes_real_multi_symbol_market_configuration(monkeypatch):
    scratch = Path(".tmp") / "tests" / uuid.uuid4().hex
    start = 1_735_689_600

    def bars(symbol: str, price: float) -> list[dict]:
        return [
            {
                "symbol": symbol,
                "interval": "1h",
                "time": start + index * 3600,
                "open": price,
                "high": price,
                "low": price,
                "close": price,
                "volume": 1_000_000.0,
            }
            for index in range(12)
        ]

    def loaded(symbol: str, price: float, step_size: float, rate: float) -> dict:
        rows = bars(symbol, price)
        return {
            "bars": rows,
            "klineFiles": [f"{symbol}.zip"],
            "rules": {
                "tickSize": 0.1,
                "stepSize": step_size,
                "minNotional": 0.0,
            },
            "funding": {
                "rates": [{
                    "fundingTime": (start + 2 * 3600) * 1000,
                    "fundingRate": rate,
                    "markPrice": price,
                }],
                "metadata": {"symbol": symbol, "settlementIntervalHours": 8},
            },
            "markPrices": {
                "bars": rows,
                "metadata": {"symbol": symbol, "source": "test", "fallback": False},
            },
            "brackets": {
                "brackets": [{
                    "bracket": 1,
                    "initialLeverage": 125,
                    "notionalFloor": 0.0,
                    "notionalCap": 1e30,
                    "maintMarginRatio": 0.004,
                    "cum": 0.0,
                }],
                "metadata": {"symbol": symbol, "source": "test"},
            },
        }

    calls = []

    def fake_loader(symbols, **kwargs):
        calls.append((list(symbols), kwargs["interval"]))
        return {
            "BTCUSDT": loaded("BTCUSDT", 100.0, 0.1, 0.01),
            "ETHUSDT": loaded("ETHUSDT", 20.0, 1.0, 0.02),
        }

    monkeypatch.setattr(
        analysis, "load_multi_symbol_market_data", fake_loader, raising=False
    )
    bundle = generate_analysis_bundle(
        symbol="BTCUSDT",
        interval="1h",
        start_date="2025-01-01",
        end_date="2025-01-01",
        initial_capital=10_000.0,
        reports_root=scratch / "reports",
        data_root=scratch / "data",
        use_binance_data=True,
        custom_strategies=[{
            "id": "multi-real-script",
            "sourceCode": _MULTI_SRC,
            "parameters": {"feeRate": 0.0, "slippageRate": 0.0},
        }],
    )

    report = load_analysis_report(Path(bundle["created"][0]["path"]))
    assert calls == [(["BTCUSDT", "ETHUSDT"], "1h")]
    opening_fill = next(fill for fill in report["orderFills"] if fill["role"] == "open")
    assert opening_fill["symbol"] == "ETHUSDT"
    assert opening_fill["quantity"] == 1.0
    assert report["perSymbol"]["ETHUSDT"]["funding"] == pytest.approx(-0.4)
    assert report["configSnapshot"]["futures"]["markPriceFallbackRatio"] == 0.0


def test_generate_bundle_skips_usdm_datasets_for_spot_multi_symbol(monkeypatch):
    scratch = Path(".tmp") / "tests" / uuid.uuid4().hex
    start = 1_735_689_600
    calls = []

    def fake_loader(symbols, **kwargs):
        calls.append((list(symbols), kwargs))
        return {
            symbol: {
                "bars": [
                    {
                        "symbol": symbol,
                        "interval": "1h",
                        "time": start + index * 3600,
                        "open": price,
                        "high": price,
                        "low": price,
                        "close": price,
                        "volume": 1_000.0,
                    }
                    for index in range(12)
                ],
                "klineFiles": [f"{symbol}.zip"],
            }
            for symbol, price in (("BTCUSDT", 100.0), ("SPOTONLY", 10.0))
        }

    monkeypatch.setattr(analysis, "load_multi_symbol_market_data", fake_loader)
    generate_analysis_bundle(
        symbol="BTCUSDT",
        universe=["BTCUSDT", "SPOTONLY"],
        interval="1h",
        start_date="2025-01-01",
        end_date="2025-01-01",
        initial_capital=10_000.0,
        reports_root=scratch / "reports",
        data_root=scratch / "data",
        use_binance_data=True,
        custom_strategies=[{
            "id": "spot-multi-script",
            "market": "spot",
            "sourceCode": (
                "def initialize(context):\n"
                "    set_universe(['BTCUSDT', 'SPOTONLY'])\n"
                "def handle_data(context, data):\n"
                "    pass\n"
            ),
            "parameters": {},
        }],
    )

    assert len(calls) == 1
    _, kwargs = calls[0]
    assert kwargs["include_funding"] is False
    assert kwargs["include_mark_prices"] is False
    assert kwargs["include_brackets"] is False
    assert kwargs["include_rules"] is False
