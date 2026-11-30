from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from liang.backtest.engine.runtime.liquidity.events import BboUpdate, TradeTick
from liang.marketdata.l1.storage import (
    L1DatasetError,
    ParquetEventWriter,
    compact_partition,
    load_l1_events,
    validate_l1_dataset,
)


HELPER = (
    Path(__file__).resolve().parents[1]
    / "bin"
    / ("l1-parquet.exe" if os.name == "nt" else "l1-parquet")
)


def _row(
    *,
    event_type: str,
    event_id: str,
    receive_seq: int,
    receive_ns: int,
    **values: object,
) -> dict[str, object]:
    return {
        "venue": "binance",
        "market": "usdm_futures",
        "symbol": "BTCUSDT",
        "event_type": event_type,
        "event_id": event_id,
        "session_id": "session-1",
        "segment_id": "segment-1",
        "source": "test",
        "exchange_ts_ns": receive_ns - 1_000,
        "local_receive_ts_ns": receive_ns,
        "receive_seq": receive_seq,
        "rule_version": "rules-1",
        **values,
    }


@pytest.fixture(autouse=True)
def _require_helper() -> None:
    if not HELPER.exists():
        pytest.fail("build bin/l1-parquet.exe before running L1 storage tests")


def test_parquet_writer_round_trip_and_manifest(tmp_path: Path) -> None:
    writer = ParquetEventWriter(tmp_path, helper_path=HELPER)
    writer.set_rules("BTCUSDT", {"tickSize": "0.1", "stepSize": "0.001"})
    writer.write(_row(
        event_type="bbo",
        event_id="bbo-1",
        receive_seq=1,
        receive_ns=1_700_000_000_000_000_000,
        sequence_last=100,
        bid_price_ticks=1_000,
        bid_quantity_lots=12,
        ask_price_ticks=1_001,
        ask_quantity_lots=8,
        quality="match",
    ))
    writer.write(_row(
        event_type="trade",
        event_id="trade-1",
        receive_seq=2,
        receive_ns=1_700_000_000_001_000_000,
        trade_id=55,
        trade_price_ticks=1_001,
        trade_quantity_lots=3,
        aggressor_side="BUY",
        quality="accepted",
    ))
    paths = writer.close()

    assert len(paths) == 2
    assert all(path.read_bytes()[:4] == b"PAR1" for path in paths)
    validation = validate_l1_dataset(tmp_path, symbol="BTCUSDT", helper_path=HELPER)
    assert validation == {
        "symbol": "BTCUSDT",
        "status": "Ready",
        "files": 2,
        "rows": 2,
        "gaps": [],
        "errors": [],
        "schemaVersion": "l1-v1",
    }

    events = load_l1_events(tmp_path, symbol="BTCUSDT", helper_path=HELPER)
    assert len(events) == 2
    assert isinstance(events[0], BboUpdate)
    assert events[0].bid_price_ticks == 1_000
    assert isinstance(events[1], TradeTick)
    assert events[1].trade_id == 55


def test_control_gap_rejects_replay_by_default(tmp_path: Path) -> None:
    receive_ns = 1_700_000_000_000_000_000
    writer = ParquetEventWriter(tmp_path, helper_path=HELPER)
    writer.write(_row(
        event_type="control",
        event_id="gap-1",
        receive_seq=1,
        receive_ns=receive_ns,
        quality="gap",
        message="sequence discontinuity",
    ))
    writer.write(_row(
        event_type="bbo",
        event_id="bbo-1",
        receive_seq=2,
        receive_ns=receive_ns + 1,
        sequence_last=100,
        bid_price_ticks=1_000,
        bid_quantity_lots=12,
        ask_price_ticks=1_001,
        ask_quantity_lots=8,
    ))
    writer.close()

    validation = validate_l1_dataset(tmp_path, symbol="BTCUSDT", helper_path=HELPER)
    assert validation["status"] == "Incomplete"
    assert validation["gaps"][0]["message"] == "sequence discontinuity"
    with pytest.raises(L1DatasetError, match="collection gaps"):
        load_l1_events(tmp_path, symbol="BTCUSDT", helper_path=HELPER)
    assert len(load_l1_events(
        tmp_path,
        symbol="BTCUSDT",
        allow_incomplete_data=True,
        helper_path=HELPER,
    )) == 1


def test_compaction_replaces_manifest_entries_without_duplicate_replay(tmp_path: Path) -> None:
    writer = ParquetEventWriter(tmp_path, helper_path=HELPER)
    for receive_seq in (1, 2):
        writer.write(_row(
            event_type="bbo",
            event_id=f"bbo-{receive_seq}",
            receive_seq=receive_seq,
            receive_ns=1_700_000_000_000_000_000 + receive_seq,
            sequence_last=100 + receive_seq,
            bid_price_ticks=1_000 + receive_seq,
            bid_quantity_lots=12,
            ask_price_ticks=1_010 + receive_seq,
            ask_quantity_lots=8,
        ))
        writer.flush()

    event_directory = next(tmp_path.rglob("event_type=bbo"))
    assert len(list(event_directory.glob("part-*.parquet"))) == 2
    compacted = compact_partition(event_directory, helper_path=HELPER)
    assert compacted == event_directory / "hour.parquet"
    assert list(event_directory.glob("part-*.parquet")) == []

    manifest = json.loads((event_directory.parent / "_manifest.json").read_text("utf-8"))
    bbo_parts = [part for part in manifest["parts"] if part["eventType"] == "bbo"]
    assert len(bbo_parts) == 1
    assert bbo_parts[0]["path"].endswith("event_type=bbo/hour.parquet")
    assert bbo_parts[0]["rows"] == 2
    assert len(load_l1_events(tmp_path, symbol="BTCUSDT", helper_path=HELPER)) == 2


def test_checksum_corruption_is_reported(tmp_path: Path) -> None:
    writer = ParquetEventWriter(tmp_path, helper_path=HELPER)
    writer.write(_row(
        event_type="bbo",
        event_id="bbo-1",
        receive_seq=1,
        receive_ns=1_700_000_000_000_000_000,
        sequence_last=100,
        bid_price_ticks=1_000,
        bid_quantity_lots=12,
        ask_price_ticks=1_001,
        ask_quantity_lots=8,
    ))
    path = writer.close()[0]
    path.write_bytes(path.read_bytes() + b"corrupt")

    validation = validate_l1_dataset(tmp_path, symbol="BTCUSDT", helper_path=HELPER)
    assert validation["status"] == "Error"
    assert validation["errors"] == [f"checksum:{path}"]


def test_mark_price_heartbeat_gap_marks_requested_range_incomplete(tmp_path: Path) -> None:
    writer = ParquetEventWriter(tmp_path, helper_path=HELPER)
    base = 1_700_000_000_000_000_000
    for sequence, receive_ns in ((1, base), (2, base + 10_000_000_000)):
        writer.write(_row(
            event_type="mark_price",
            event_id=f"mark-{sequence}",
            receive_seq=sequence,
            receive_ns=receive_ns,
            mark_price_ticks=1_000,
        ))
        writer.flush()

    validation = validate_l1_dataset(tmp_path, symbol="BTCUSDT", helper_path=HELPER)
    assert validation["status"] == "Incomplete"
    assert any(gap.get("kind") == "heartbeat" for gap in validation["gaps"])


def test_replay_deduplicates_stable_trade_id_and_rejects_conflict(tmp_path: Path) -> None:
    writer = ParquetEventWriter(tmp_path, helper_path=HELPER)
    base = 1_700_000_000_000_000_000
    for sequence in (1, 2):
        writer.write(_row(
            event_type="trade",
            event_id=f"session-{sequence}:trade",
            receive_seq=sequence,
            receive_ns=base + sequence,
            trade_id=55,
            trade_price_ticks=1_001,
            trade_quantity_lots=3,
            aggressor_side="BUY",
        ))
        writer.flush()

    events = load_l1_events(tmp_path, symbol="BTCUSDT", helper_path=HELPER)
    assert len(events) == 1

    writer = ParquetEventWriter(tmp_path, helper_path=HELPER)
    writer.write(_row(
        event_type="trade",
        event_id="conflicting-trade",
        receive_seq=3,
        receive_ns=base + 3,
        trade_id=55,
        trade_price_ticks=1_002,
        trade_quantity_lots=3,
        aggressor_side="BUY",
    ))
    writer.close()
    with pytest.raises(L1DatasetError, match="conflicting duplicate"):
        load_l1_events(tmp_path, symbol="BTCUSDT", helper_path=HELPER)
