from __future__ import annotations

from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import math
import pytest

from liang.marketdata.l1.feature_store import (
    collector_writer_lock,
    inventory_l1_features,
    merge_rows,
    missing_buckets,
    read_range,
    validate_manifest,
)


def _row(timestamp: int, *, volume: float = 0.0) -> dict[str, object]:
    return {
        "time": timestamp,
        "quoteUpdates": 1,
        "spreadTwBps": 2.0,
        "spreadMinBps": 1.0,
        "spreadMaxBps": 3.0,
        "bidQtyTw": 4.0,
        "askQtyTw": 5.0,
        "bboCoverage": 1.0,
        "midOpen": 100.0,
        "midHigh": 101.0,
        "midLow": 99.0,
        "midClose": 100.5,
        "trades": 1 if volume else 0,
        "volume": volume,
        "quoteVolume": volume * 100.0,
        "takerBuyVolume": volume,
        "vwap": 100.0 if volume else None,
        "markPriceClose": 100.25,
    }


def test_merge_read_round_trip_is_idempotent_and_new_row_wins(tmp_path: Path) -> None:
    root = tmp_path / "l1"
    merge_rows("BTCUSDT", [_row(0), _row(10)], root=root)
    merge_rows("BTCUSDT", [_row(10), _row(20)], root=root)
    replacement = _row(10, volume=3.0)
    merge_rows("BTCUSDT", [replacement], root=root)

    rows = read_range("BTCUSDT", 0, 20, root=root)

    assert [row["time"] for row in rows] == [0, 10, 20]
    assert rows[1]["volume"] == 3.0


def test_merge_splits_utc_days_and_writes_valid_manifest(tmp_path: Path) -> None:
    root = tmp_path / "l1"
    merge_rows("BTCUSDT", [_row(86_390), _row(86_400)], root=root)

    directory = root / "features" / "usdm_futures" / "BTCUSDT"
    assert sorted(path.name for path in directory.glob("*.parquet")) == [
        "1970-01-01.parquet",
        "1970-01-02.parquet",
    ]
    assert validate_manifest("BTCUSDT", root=root) == []

    first_file = directory / "1970-01-01.parquet"
    first_file.write_bytes(first_file.read_bytes() + b"damaged")
    assert validate_manifest("BTCUSDT", root=root) == [
        "1970-01-01: checksum mismatch"
    ]


def test_missing_buckets_groups_inclusive_gaps(tmp_path: Path) -> None:
    root = tmp_path / "l1"
    merge_rows("BTCUSDT", [_row(0), _row(30), _row(40)], root=root)

    assert missing_buckets("BTCUSDT", 0, 60, root=root) == [(10, 20), (50, 60)]


def test_inventory_uses_feature_manifest_shape(tmp_path: Path) -> None:
    root = tmp_path / "l1"
    merge_rows("BTCUSDT", [_row(0)], root=root)

    item = inventory_l1_features(root)[0]

    assert item["kind"] == "l1-features"
    assert item["name"] == "BTCUSDT L1 features (10s)"
    assert item["interval"] == "10s"
    assert item["rows"] == 1
    assert item["status"] == "Unverified"
    assert item["path"].endswith("features/usdm_futures/BTCUSDT")


def test_concurrent_symbol_writers_do_not_lose_rows(tmp_path: Path) -> None:
    root = tmp_path / "l1"

    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = [
            executor.submit(merge_rows, "BTCUSDT", [_row(index * 10)], root=root)
            for index in range(8)
        ]
        for future in futures:
            future.result()

    assert [row["time"] for row in read_range("BTCUSDT", 0, 70, root=root)] == [
        index * 10 for index in range(8)
    ]


def test_invalid_financial_values_are_rejected(tmp_path: Path) -> None:
    invalid = _row(0, volume=1.0)
    invalid["vwap"] = 99.0
    with pytest.raises(ValueError, match="vwap"):
        merge_rows("BTCUSDT", [invalid], root=tmp_path)

    invalid = _row(0)
    invalid["midOpen"] = math.nan
    with pytest.raises(ValueError, match="finite"):
        merge_rows("BTCUSDT", [invalid], root=tmp_path)


def test_collector_writer_lock_rejects_a_second_writer(tmp_path: Path) -> None:
    with collector_writer_lock(tmp_path):
        with pytest.raises(RuntimeError, match="already held"):
            with collector_writer_lock(tmp_path):
                pass
