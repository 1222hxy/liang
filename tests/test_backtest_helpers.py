import json
import uuid
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

import pytest

from liang.backtest.fees import FeeSchedule
from liang.backtest.filters import SymbolRules
from liang.backtest.analysis import (
    STRATEGY_PRESETS,
    build_analysis_report,
    build_mock_price_bars,
    build_analysis_report_from_hft_records,
    generate_analysis_bundle,
    list_analysis_reports,
    load_analysis_report,
    write_analysis_report,
)
from liang.backtest.microstructure.hftbacktest.data import (
    convert_binance_jsonl_to_hft_npz,
    summarize_hft_npz,
)
from liang.backtest.microstructure.hftbacktest.runner import summarize_tiny_maker_output


def test_report_index_rebuilds_when_report_file_changes(tmp_path: Path):
    root = tmp_path / "reports"
    root.mkdir()
    bars = build_mock_price_bars(
        symbol="BTCUSDT", interval="1h",
        start_date="2025-01-01", end_date="2025-01-03",
    )
    strategy = deepcopy(next(item for item in STRATEGY_PRESETS if item["id"] == "trend-follow"))
    report = build_analysis_report(
        bars=bars, strategy=strategy, symbol="BTCUSDT", interval="1h",
        initial_capital=10_000.0, data_files=[], source_mode="mock",
    )
    path = root / "report.json"
    write_analysis_report(path, report)
    assert list_analysis_reports(root)[0]["finalCapital"] == report["summary"]["finalCapital"]

    changed = json.loads(path.read_text(encoding="utf-8"))
    changed["summary"]["finalCapital"] = 12345.0
    path.write_text(json.dumps(changed), encoding="utf-8")

    rebuilt = list_analysis_reports(root)[0]
    assert rebuilt["finalCapital"] == 12345.0
    assert rebuilt["modifiedNs"] == path.stat().st_mtime_ns


def test_symbol_rules_quantize_and_notional():
    payload = {
        "symbols": [
            {
                "symbol": "BTCUSDT",
                "filters": [
                    {"filterType": "PRICE_FILTER", "tickSize": "0.01000000"},
                    {"filterType": "LOT_SIZE", "stepSize": "0.00001000"},
                    {"filterType": "MIN_NOTIONAL", "minNotional": "5.00000000"},
                ],
            }
        ]
    }

    rules = SymbolRules.from_exchange_info(payload)

    assert rules.quantize_price("100.019") == Decimal("100.01000000")
    assert rules.quantize_quantity("0.12345678") == Decimal("0.12345000")
    assert rules.validate_notional("100", "0.05")
    assert not rules.validate_notional("100", "0.01")


def test_fee_schedule_maker_taker():
    fees = FeeSchedule(maker=0.0002, taker=0.0007)

    assert fees.maker_fee(100, 2) == 0.04
    assert fees.taker_fee(100, 2) == 0.13999999999999999


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -1.0, 1.0])
def test_fee_schedule_rejects_invalid_rates(value):
    with pytest.raises(ValueError):
        FeeSchedule(maker=value)


def test_convert_binance_jsonl_to_hft_npz():
    pytest.importorskip("hftbacktest")
    scratch = Path(".tmp") / "tests" / uuid.uuid4().hex
    scratch.mkdir(parents=True, exist_ok=True)
    source = scratch / "feed.jsonl"
    output = scratch / "feed.npz"
    lines = [
        {
            "local_ts": 1_700_000_000_001_000_000,
            "message": {
                "stream": "btcusdt@depth@100ms",
                "data": {
                    "e": "depthUpdate",
                    "E": 1_700_000_000_000,
                    "s": "BTCUSDT",
                    "b": [["100.00", "1.0"]],
                    "a": [["100.10", "2.0"]],
                },
            },
        },
        {
            "local_ts": 1_700_000_000_002_000_000,
            "message": {
                "stream": "btcusdt@trade",
                "data": {
                    "e": "trade",
                    "E": 1_700_000_000_001,
                    "T": 1_700_000_000_001,
                    "s": "BTCUSDT",
                    "p": "100.05",
                    "q": "0.5",
                    "m": False,
                },
            },
        },
    ]
    source.write_text("\n".join(json.dumps(line) for line in lines), encoding="utf-8")

    counts = convert_binance_jsonl_to_hft_npz(source, output)
    summary = summarize_hft_npz(output)

    assert counts["depth"] == 1
    assert counts["trade"] == 1
    assert counts["rows"] == 3
    assert summary["rows"] == 3
    assert summary["min_price"] == 100.0


def test_summarize_tiny_maker_output_reports_risk_and_trade_metrics():
    np = pytest.importorskip("numpy")
    scratch = Path(".tmp") / "tests" / uuid.uuid4().hex
    scratch.mkdir(parents=True, exist_ok=True)
    output = scratch / "strategy.npz"
    records = np.array(
        [
            (1_000_000_000, 100.0, 0.00, 0.00, 0.0000, 0, 0.00),
            (2_000_000_000, 101.0, 0.10, 0.04, 0.0005, 1, 0.08),
            (3_000_000_000, 102.0, 0.05, 0.02, 0.0008, 2, -0.03),
            (4_000_000_000, 103.0, 0.00, 0.09, 0.0010, 3, 0.09),
        ],
        dtype=[
            ("timestamp", "<i8"),
            ("mid", "<f8"),
            ("position", "<f8"),
            ("balance", "<f8"),
            ("fee", "<f8"),
            ("num_trades", "<i8"),
            ("equity", "<f8"),
        ],
    )
    np.savez_compressed(output, strategy=records)

    summary = summarize_tiny_maker_output(output)

    assert summary["records"] == 4
    assert summary["span_seconds"] == 3.0
    assert summary["net_pnl"] == 0.09
    assert summary["num_trades"] == 3
    assert summary["trade_steps"] == 3
    assert summary["win_steps"] == 2
    assert summary["win_rate"] == pytest.approx(2 / 3)
    assert summary["pnl_per_trade"] == pytest.approx(0.03)
    assert summary["max_drawdown"] == pytest.approx(0.11)
    assert summary["max_abs_position"] == 0.1
    assert len(summary["equity_curve"]) == 4


def test_generate_analysis_bundle_creates_mock_reports():
    scratch = Path(".tmp") / "tests" / uuid.uuid4().hex
    reports_root = scratch / "reports" / "backtests"
    data_root = scratch / "data"

    result = generate_analysis_bundle(
        symbol="BTCUSDT",
        interval="1h",
        start_date="2026-06-20",
        end_date="2026-06-27",
        initial_capital=10_000,
        reports_root=reports_root,
        data_root=data_root,
        use_binance_data=False,
    )

    assert result["mode"] == "mock"
    # Seven built-in presets: four spot (trend-follow, mean-reversion, breakout-swing,
    # macd-momentum), two declarative futures (futures-ma-cross, futures-breakout-ls),
    # and one imperative runtime demo (runtime-ema-cross).
    assert len(result["created"]) == 7
    # macd-momentum trades most actively over this range; use it to assert the
    # engine produced real signal-driven trades with the new metric surface.
    macd_item = next(item for item in result["created"] if "macd-momentum" in item["path"])
    report_path = Path(macd_item["path"])
    report = load_analysis_report(report_path)

    assert report["summary"]["initialCapital"] == 10_000
    assert report["summary"]["tradeCount"] >= 1
    assert report["summary"]["maxDrawdown"] >= 0
    assert report["summary"]["totalTradingCost"] == report["summary"]["fees"] + report["summary"]["slippage"]
    assert report["costAudit"]["netReturn"] == report["summary"]["totalReturn"]
    assert report["configSnapshot"]["locked"] is True
    assert report["configSnapshot"]["cost"]["slippageModel"] == "percent"
    assert report["logs"]
    assert "参数快照已锁定" in report["logs"][1]["message"]
    assert report["orders"]
    assert report["positions"]
    assert report["series"]["price"]
    assert report["series"]["equity"]
    assert report["series"]["equityComparison"]
    # New engine surface: advanced metrics, exposure series, indicator curves,
    # engine order log, and per-trade R-multiple / precision loss.
    assert {"sharpeRatio", "sortinoRatio", "calmarRatio", "exposure", "turnover",
            "expectancy", "payoffRatio", "maxDrawdownDurationBars"}.issubset(report["summary"])
    assert report["series"]["exposure"]
    assert report["series"]["indicators"]
    assert report["engineOrders"]
    assert report["meta"]["engine"] == "liang-bar-engine-v2"
    assert "next-open-execution" in report["meta"]["engineFeatures"]
    assert {"netEquity", "grossEquity", "benchmarkEquity", "initialCapital", "drawdownPercent"}.issubset(
        report["series"]["equityComparison"][0]
    )
    assert report["series"]["monthlyReturns"]
    assert {
        "time",
        "symbol",
        "side",
        "orderType",
        "signalPrice",
        "expectedFillPrice",
        "actualFillPrice",
        "rawNotional",
        "fee",
        "slippageCost",
        "precisionLoss",
        "grossPnl",
        "netPnl",
        "balanceAfter",
        "positionAfter",
    }.issubset(report["trades"][0])
    assert "rMultiple" in report["trades"][0]
    assert report["trades"][0]["exitReason"]


def test_generate_analysis_bundle_allows_zero_trade_reports():
    scratch = Path(".tmp") / "tests" / uuid.uuid4().hex
    reports_root = scratch / "reports" / "backtests"
    data_root = scratch / "data"

    result = generate_analysis_bundle(
        symbol="BTCUSDT",
        interval="1h",
        start_date="2026-06-20",
        end_date="2026-06-21",
        initial_capital=10_000,
        reports_root=reports_root,
        data_root=data_root,
        use_binance_data=False,
        strategies=["trend-follow"],
    )
    report_path = Path(result["created"][0]["path"])
    report = load_analysis_report(report_path)

    assert report["summary"]["tradeCount"] == 0
    assert report["trades"] == []
    assert report["orders"] == []
    assert report["series"]["price"]
    assert report["series"]["equity"]
    assert report["costAudit"]["warnings"] == [
        "当前参数下策略未产生任何真实信号，报告仅反映无操作的空仓结果，不代表策略有效或无效。"
    ]


def test_load_analysis_report_enriches_legacy_report():
    scratch = Path(".tmp") / "tests" / uuid.uuid4().hex
    reports_root = scratch / "reports" / "backtests"
    data_root = scratch / "data"

    result = generate_analysis_bundle(
        symbol="BTCUSDT",
        interval="1h",
        start_date="2026-06-20",
        end_date="2026-06-27",
        initial_capital=10_000,
        reports_root=reports_root,
        data_root=data_root,
        use_binance_data=False,
        strategies=["macd-momentum"],
    )
    report_path = Path(result["created"][0]["path"])
    legacy = load_analysis_report(report_path)
    for key in ["configSnapshot", "costAudit", "orders", "positions", "logs"]:
        legacy.pop(key, None)
    legacy["summary"].pop("totalTradingCost", None)
    report_path.write_text(json.dumps(legacy, ensure_ascii=True), encoding="utf-8")

    loaded = load_analysis_report(report_path)

    assert loaded["configSnapshot"]["locked"] is True
    assert loaded["costAudit"]["totalTradingCost"] == loaded["summary"]["totalTradingCost"]
    assert loaded["orders"]
    assert loaded["positions"]
    assert loaded["logs"]
    assert loaded["series"]["equityComparison"]
    assert loaded["series"]["monthlyReturns"]
    assert "grossPnl" in loaded["trades"][0]
    assert "balanceAfter" in loaded["trades"][0]


def test_build_analysis_report_from_hft_records_reconstructs_trades():
    np = pytest.importorskip("numpy")
    records = np.array(
        [
            (1_700_000_000, 100.0, 0.0, 1000.0, 0.0, 0, 0.0, 0.0, 1000.0),
            (1_700_000_060, 100.2, 1.0, 899.8, 0.1, 1, 1.0, 100.1, 1000.0),
            (1_700_000_120, 101.0, 0.0, 1001.0, 0.2, 2, 2.0, 201.1, 1000.8),
        ],
        dtype=[
            ("timestamp", "<i8"),
            ("mid", "<f8"),
            ("position", "<f8"),
            ("balance", "<f8"),
            ("fee", "<f8"),
            ("num_trades", "<i8"),
            ("trading_volume", "<f8"),
            ("trading_value", "<f8"),
            ("equity", "<f8"),
        ],
    )

    report = build_analysis_report_from_hft_records(
        records=records,
        symbol="BTCUSDT",
        interval="1m",
        data_path=Path("data/hft/sample.npz"),
        strategy_id="aggressive-replay",
        strategy_name="Aggressive Replay",
        strategy_label="Replay+",
        strategy_description="test",
        initial_capital=1000.0,
        parameters={"orderQty": 1.0},
    )

    assert report["source"]["mode"] == "hftbacktest-replay"
    assert report["summary"]["tradeCount"] == 1
    assert report["costAudit"]["totalTradingCost"] >= report["summary"]["fees"]
    assert report["configSnapshot"]["dataset"]["dataSource"] == "hftbacktest-replay"
    assert report["configSnapshot"]["locked"] is True
    assert report["orders"][0]["status"] == "filled"
    assert report["positions"]
    assert report["trades"][0]["direction"] == "LONG"
    assert report["trades"][0]["exitReason"] == "position-flattened"
    assert report["series"]["markers"][0]["side"] == "BUY"
    assert {"netEquity", "grossEquity", "benchmarkEquity", "initialCapital", "drawdownPercent"}.issubset(
        report["series"]["equityComparison"][0]
    )
    assert report["series"]["monthlyReturns"]
    assert "actualFillPrice" in report["trades"][0]
    assert "netPnl" in report["trades"][0]


def test_hft_analysis_series_uses_unique_chart_timestamps():
    np = pytest.importorskip("numpy")
    records = np.array(
        [
            (1_700_000_000_000_000_000, 100.0, 0.0, 1000.0, 0.0, 0, 0.0, 0.0, 1000.0),
            (1_700_000_000_100_000_000, 100.2, 1.0, 899.8, 0.1, 1, 1.0, 100.1, 1000.0),
            (1_700_000_000_900_000_000, 100.8, 1.0, 899.8, 0.1, 1, 1.0, 100.1, 1000.6),
            (1_700_000_001_100_000_000, 101.0, 0.0, 1001.0, 0.2, 2, 2.0, 201.1, 1000.8),
        ],
        dtype=[
            ("timestamp", "<i8"),
            ("mid", "<f8"),
            ("position", "<f8"),
            ("balance", "<f8"),
            ("fee", "<f8"),
            ("num_trades", "<i8"),
            ("trading_volume", "<f8"),
            ("trading_value", "<f8"),
            ("equity", "<f8"),
        ],
    )

    report = build_analysis_report_from_hft_records(
        records=records,
        symbol="BTCUSDT",
        interval="1m",
        data_path=Path("data/hft/sample.npz"),
        strategy_id="aggressive-replay",
        strategy_name="Aggressive Replay",
        strategy_label="Replay+",
        strategy_description="test",
        initial_capital=1000.0,
        parameters={"orderQty": 1.0},
    )

    for key in ["price", "equity", "drawdown"]:
        times = [point["time"] for point in report["series"][key]]
        assert times == sorted(set(times))
    assert report["series"]["price"][0]["open"] == 100.0
    assert report["series"]["price"][0]["close"] == 100.8
    assert len(report["series"]["markers"]) == 2
    assert {marker["label"] for marker in report["series"]["markers"]} == {"B", "S"}
