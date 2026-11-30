from __future__ import annotations

import json
import os
from pathlib import Path

from liang.backtest.analysis import generate_l1_analysis_bundle
from liang.marketdata.l1 import ParquetEventWriter, inventory_l1_datasets


HELPER = (
    Path(__file__).resolve().parents[1]
    / "bin"
    / ("l1-parquet.exe" if os.name == "nt" else "l1-parquet")
)


def test_l1_dataset_runs_runtime_strategy_and_writes_standard_report(tmp_path: Path) -> None:
    data_root = tmp_path / "l1"
    reports_root = tmp_path / "reports"
    writer = ParquetEventWriter(data_root, helper_path=HELPER)
    writer.set_rules("BTCUSDT", {
        "tickSize": "1",
        "stepSize": "1",
        "minNotional": "0",
        "ruleVersion": "test-rules",
    })
    base_ns = 1_700_000_000_000_000_000
    sequence = 0
    for index in range(32):
        price = 100 + index
        sequence += 1
        writer.write({
            **_common(sequence, base_ns + index * 60_000_000_000),
            "event_type": "bbo",
            "event_id": f"bbo-{index}",
            "source": "depth",
            "sequence_last": 10_000 + index,
            "bid_price_ticks": price - 1,
            "bid_quantity_lots": 1_000,
            "ask_price_ticks": price + 1,
            "ask_quantity_lots": 1_000,
        })
        sequence += 1
        writer.write({
            **_common(sequence, base_ns + index * 60_000_000_000 + 1),
            "event_type": "bar_close",
            "event_id": f"bar-{index}",
            "interval": "1m",
            "bar_open_ticks": price - 1,
            "bar_high_ticks": price + 2,
            "bar_low_ticks": price - 2,
            "bar_close_ticks": price,
            "bar_volume_lots": 10_000,
        })
    writer.close()

    dataset = inventory_l1_datasets(data_root, helper_path=HELPER)[0]
    result = generate_l1_analysis_bundle(
        dataset_path=Path(dataset["path"]),
        symbol="BTCUSDT",
        strategy_snapshot={"strategyId": "runtime-ema-cross", "params": {}},
        initial_capital=10_000.0,
        reports_root=reports_root,
        start_ns=dataset["startNs"],
        end_ns=dataset["endNs"],
        execution_snapshot={"matchingMode": "l1_observed"},
    )

    assert result["mode"] == "l1-observed-replay"
    report_path = Path(result["created"][0]["path"])
    report = json.loads(report_path.read_text("utf-8"))
    assert report["meta"]["engine"] == "l1-observed-liquidity-engine"
    assert report["configSnapshot"]["execution"]["artificialSlippage"] is False
    assert report["configSnapshot"]["dataset"]["schemaVersion"] == "l1-v1"
    assert report["series"]["price"]
    assert report["series"]["equity"]
    assert report["orderLifecycle"]
    assert report["orderFills"]


def _common(sequence: int, receive_ns: int) -> dict[str, object]:
    return {
        "venue": "binance",
        "market": "usdm_futures",
        "symbol": "BTCUSDT",
        "session_id": "session-1",
        "segment_id": "segment-1",
        "source": "test",
        "exchange_ts_ns": receive_ns - 1_000,
        "local_receive_ts_ns": receive_ns,
        "receive_seq": sequence,
        "rule_version": "test-rules",
    }
