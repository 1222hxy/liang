import json
from datetime import datetime, timezone

import pytest

from liang.backtest import warehouse
from liang.backtest.analysis import load_price_bars
from liang.backtest.engine.runtime.resample import resample_complete_bars


def _row(timestamp: int, value: float) -> dict:
    return {
        "time": timestamp,
        "open": value,
        "high": value + 2,
        "low": value - 1,
        "close": value + 1,
        "volume": value * 10,
        "quoteVolume": value * 100,
        "trades": int(value),
        "takerBuyVolume": value * 4,
    }


def test_write_read_manifest_and_atomic_cleanup(tmp_path):
    start = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())
    rows = [_row(start, 1), _row(start + 60, 2)]

    entry = warehouse.write_month("btcusdt", rows, root=tmp_path, market="spot")
    loaded = warehouse.read_range(
        "BTCUSDT", start, start + 60, root=tmp_path, market="spot"
    )

    assert loaded == rows
    manifest = json.loads(
        (tmp_path / "spot" / "BTCUSDT" / "_manifest.json").read_text()
    )
    assert manifest["months"]["2026-01"] == entry
    assert entry["rowCount"] == 2
    assert warehouse.validate_manifest("BTCUSDT", root=tmp_path) == []
    assert not list(tmp_path.rglob("*.tmp"))


def test_write_month_merges_by_timestamp_idempotently(tmp_path):
    start = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())
    warehouse.write_month("BTCUSDT", [_row(start, 1)], root=tmp_path)
    warehouse.write_month(
        "BTCUSDT", [_row(start, 9), _row(start + 60, 2)], root=tmp_path
    )

    rows = warehouse.read_range("BTCUSDT", start, start + 60, root=tmp_path)
    assert [row["open"] for row in rows] == [9.0, 2.0]
    assert len(rows) == 2


def test_manifest_checksum_detects_tampering(tmp_path):
    start = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())
    warehouse.write_month("BTCUSDT", [_row(start, 1)], root=tmp_path)
    path = tmp_path / "spot" / "BTCUSDT" / "2026-01.parquet"
    path.write_bytes(path.read_bytes() + b"corrupt")

    assert warehouse.validate_manifest("BTCUSDT", root=tmp_path) == [
        "2026-01: checksum mismatch"
    ]


def test_load_bars_aggregates_complete_hour_and_drops_partial_bucket(tmp_path):
    start = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())
    rows = [_row(start + minute * 60, minute + 1) for minute in range(61)]
    warehouse.write_month("BTCUSDT", rows, root=tmp_path)

    loaded = warehouse.load_bars(
        "BTCUSDT", "1h", start, start + 60 * 60, root=tmp_path
    )

    assert loaded == [{
        "time": start,
        "open": 1.0,
        "high": 62.0,
        "low": 0.0,
        "close": 61.0,
        "volume": sum(value * 10 for value in range(1, 61)),
        "symbol": "BTCUSDT",
        "interval": "1h",
    }]


def test_missing_ranges_reports_precise_minute_holes(tmp_path):
    start = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())
    warehouse.write_month(
        "BTCUSDT",
        [_row(start, 1), _row(start + 120, 3), _row(start + 240, 5)],
        root=tmp_path,
    )

    assert warehouse.missing_ranges(
        "BTCUSDT", start, start + 240, root=tmp_path
    ) == [(start + 60, start + 60), (start + 180, start + 180)]


def test_spot_and_futures_are_isolated(tmp_path):
    start = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())
    warehouse.write_month("BTCUSDT", [_row(start, 1)], root=tmp_path, market="spot")
    warehouse.write_month("BTCUSDT", [_row(start, 2)], root=tmp_path, market="futures")

    assert warehouse.read_range("BTCUSDT", start, start, root=tmp_path, market="spot")[0]["open"] == 1
    assert warehouse.read_range("BTCUSDT", start, start, root=tmp_path, market="futures")[0]["open"] == 2


def test_write_month_rejects_cross_month_rows(tmp_path):
    january = int(datetime(2026, 1, 31, 23, 59, tzinfo=timezone.utc).timestamp())
    with pytest.raises(ValueError, match="one UTC month"):
        warehouse.write_month(
            "BTCUSDT", [_row(january, 1), _row(january + 60, 2)], root=tmp_path
        )


def test_duckdb_resample_matches_runtime_gold(tmp_path):
    start = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())
    rows = [_row(start + minute * 60, minute + 1) for minute in range(120)]
    warehouse.write_month("BTCUSDT", rows, root=tmp_path)

    actual = warehouse.load_bars(
        "BTCUSDT", "1h", start, start + 119 * 60, root=tmp_path
    )
    expected = resample_complete_bars(
        [{**row, "symbol": "BTCUSDT", "interval": "1m"} for row in rows],
        base_timeframe="1m",
        target_timeframe="1h",
    )
    expected = [{**row, "symbol": "BTCUSDT"} for row in expected]

    assert actual == expected


def test_analysis_loader_uses_warehouse_without_archive_download(monkeypatch, tmp_path):
    start = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())
    rows = [_row(start + minute * 60, minute + 1) for minute in range(60)]
    warehouse.write_month("BTCUSDT", rows, root=tmp_path / "bars")
    monkeypatch.setattr(
        "liang.backtest.bar_collector.on_demand",
        lambda *args, **kwargs: {"missingRanges": []},
    )
    monkeypatch.setattr(
        "liang.backtest.analysis.download_public_zip",
        lambda **kwargs: pytest.fail("archive fallback must not run"),
    )

    bars, files, mode, reason = load_price_bars(
        symbol="BTCUSDT",
        interval="1h",
        start_date="2026-01-01",
        end_date="2026-01-01",
        data_root=tmp_path,
        use_binance_data=False,
        use_warehouse_data=True,
    )

    assert len(bars) == 1
    assert files == [(tmp_path / "bars" / "spot" / "BTCUSDT" / "2026-01.parquet").as_posix()]
    assert mode == "warehouse"
    assert reason is None


def test_strict_warehouse_loader_never_falls_back_to_archive_or_mock(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "liang.backtest.bar_collector.on_demand",
        lambda *args, **kwargs: {"missingRanges": [[100, 160]], "requestedGaps": [[100, 160]]},
    )
    monkeypatch.setattr(
        "liang.backtest.analysis.download_public_zip",
        lambda **kwargs: pytest.fail("strict warehouse mode must not use archive fallback"),
    )

    with pytest.raises(RuntimeError, match="incomplete") as exc_info:
        load_price_bars(
            symbol="BTCUSDT", interval="1h", start_date="2026-01-01",
            end_date="2026-01-01", data_root=tmp_path, use_binance_data=False,
            use_warehouse_data=True, strict_warehouse=True,
        )

    assert getattr(exc_info.value, "missing_ranges") == [[100, 160]]


def test_inventory_uses_manifest_coverage_and_checksum(tmp_path):
    start = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())
    warehouse.write_month(
        "BTCUSDT", [_row(start, 1), _row(start + 120, 3)], root=tmp_path
    )

    item = warehouse.inventory(tmp_path)[0]

    assert item["symbol"] == "BTCUSDT"
    assert item["rows"] == 2
    assert item["missingBars"] == 1
    assert item["status"] == "Incomplete"
