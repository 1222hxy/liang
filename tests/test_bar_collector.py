from datetime import datetime, timezone
from pathlib import Path

from liang.backtest import bar_collector, warehouse


def _row(timestamp: int, value: float = 1.0) -> dict:
    return {
        "time": timestamp, "open": value, "high": value,
        "low": value, "close": value, "volume": value,
        "quoteVolume": value, "trades": 1, "takerBuyVolume": value,
    }


def test_on_demand_fetches_only_holes_and_is_idempotent(tmp_path):
    start = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())
    warehouse.write_month(
        "BTCUSDT", [_row(start), _row(start + 120)], root=tmp_path
    )
    calls = []

    def fetcher(symbol, interval, gap_start, gap_end, **kwargs):
        calls.append((symbol, interval, gap_start, gap_end, kwargs))
        return {
            "rows": [_row(timestamp) for timestamp in range(gap_start, gap_end + 1, 60)],
            "missingRanges": [],
        }

    first = bar_collector.on_demand(
        "BTCUSDT", start, start + 180, root=tmp_path, fetcher=fetcher
    )
    second = bar_collector.on_demand(
        "BTCUSDT", start, start + 180, root=tmp_path, fetcher=fetcher
    )

    assert calls == [
        ("BTCUSDT", "1m", start + 60, start + 60, {"market": "spot"}),
        ("BTCUSDT", "1m", start + 180, start + 180, {"market": "spot"}),
    ]
    assert first["missingRanges"] == []
    assert first["writtenRows"] == 2
    assert second["writtenRows"] == 0


def test_on_demand_forwards_page_progress_without_per_bar_events(monkeypatch, tmp_path):
    start = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())
    progress = []

    def fetcher(symbol, interval, gap_start, gap_end, **kwargs):
        callback = kwargs["on_progress"]
        callback(1000, 2000)
        callback(2000, 2000)
        return {
            "rows": [_row(timestamp) for timestamp in range(gap_start, gap_end + 1, 60)],
            "missingRanges": [],
        }

    monkeypatch.setattr(bar_collector, "fetch_klines", fetcher)
    bar_collector.on_demand(
        "BTCUSDT", start, start + 1999 * 60, root=tmp_path,
        fetcher=fetcher, on_progress=lambda done, total: progress.append((done, total)),
    )

    assert progress == [(1000, 2000), (2000, 2000)]


def test_on_demand_preserves_explicit_upstream_gap(tmp_path):
    start = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())

    result = bar_collector.on_demand(
        "BTCUSDT", start, start + 60, root=tmp_path,
        fetcher=lambda *args, **kwargs: {
            "rows": [_row(start)], "missingRanges": [[start + 60, start + 60]]
        },
    )

    assert result["upstreamGaps"] == [[start + 60, start + 60]]
    assert result["missingRanges"] == [[start + 60, start + 60]]


def test_backfill_groups_archive_rows_by_month(monkeypatch, tmp_path):
    january = int(datetime(2026, 1, 31, 23, 59, tzinfo=timezone.utc).timestamp())
    february = january + 60
    monkeypatch.setattr(
        bar_collector, "download_public_zip",
        lambda **kwargs: Path(f"{kwargs['day']}.zip"),
    )
    monkeypatch.setattr(
        bar_collector, "_read_kline_zip",
        lambda path, **kwargs: [_row(january), _row(february)],
    )

    result = bar_collector.backfill(
        "BTCUSDT", january, february, root=tmp_path, download_root=tmp_path / "raw"
    )

    assert result["months"] == ["2026-01", "2026-02"]
    assert result["missingRanges"] == []
    assert warehouse.read_range("BTCUSDT", january, february, root=tmp_path) == [
        _row(january), _row(february)
    ]
