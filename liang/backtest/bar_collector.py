"""Backfill, incremental, and on-demand maintenance for the bar warehouse."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from .binance_data import (
    _read_kline_zip,
    date_range,
    download_public_zip,
    fetch_klines,
)
from .warehouse import missing_ranges, timestamp_seconds, write_month


FetchKlines = Callable[..., dict[str, Any]]
ProgressCallback = Callable[[int, int], None]


def _closed_minute_now() -> int:
    return int(datetime.now(tz=timezone.utc).timestamp()) // 60 * 60 - 60


def _write_grouped(
    symbol: str,
    rows: Iterable[dict[str, Any]],
    *,
    root: Path,
    market: str,
) -> tuple[int, list[str]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        timestamp = timestamp_seconds(row["time"])
        month = datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime("%Y-%m")
        grouped[month].append(row)
    count = 0
    months: list[str] = []
    for month, month_rows in sorted(grouped.items()):
        write_month(symbol, month_rows, root=root, market=market)
        count += len(month_rows)
        months.append(month)
    return count, months


def backfill(
    symbol: str,
    start: int | float | str | datetime,
    end: int | float | str | datetime,
    *,
    root: Path = Path("data/bars"),
    download_root: Path = Path("data/binance/klines"),
    market: str = "spot",
    on_progress: ProgressCallback | None = None,
) -> dict[str, Any]:
    """Backfill 1m bars from immutable public daily archives."""
    start_time, end_time = timestamp_seconds(start), timestamp_seconds(end)
    if end_time < start_time:
        raise ValueError("backfill end must be on or after start")
    normalized_symbol = str(symbol).strip().upper()
    start_day = datetime.fromtimestamp(start_time, tz=timezone.utc).date()
    end_day = datetime.fromtimestamp(end_time, tz=timezone.utc).date()
    collected: list[dict[str, Any]] = []
    files: list[str] = []
    days = date_range(start_day, end_day)
    total = (end_time - start_time) // 60 + 1
    for day_index, day in enumerate(days):
        path = download_public_zip(
            dataset="klines",
            symbol=normalized_symbol,
            interval="1m",
            day=day,
            output_dir=Path(download_root) / market / normalized_symbol / "1m",
            market=market,
        )
        files.append(path.as_posix())
        collected.extend(
            row for row in _read_kline_zip(
                path, symbol=normalized_symbol, interval="1m"
            )
            if start_time <= int(row["time"]) <= end_time
        )
        if on_progress is not None:
            day_end = int(datetime.combine(day, datetime.max.time(), tzinfo=timezone.utc).timestamp()) // 60 * 60
            processed = min(total, max(0, (day_end - start_time) // 60 + 1))
            on_progress(processed, total)
    written, months = _write_grouped(
        normalized_symbol, collected, root=Path(root), market=market
    )
    remaining = missing_ranges(
        normalized_symbol, start_time, end_time, root=Path(root), market=market
    )
    return {
        "mode": "backfill",
        "symbol": normalized_symbol,
        "market": market,
        "writtenRows": written,
        "months": months,
        "archiveFiles": files,
        "missingRanges": [list(item) for item in remaining],
    }


def on_demand(
    symbol: str,
    start: int | float | str | datetime,
    end: int | float | str | datetime,
    *,
    root: Path = Path("data/bars"),
    market: str = "spot",
    fetcher: FetchKlines = fetch_klines,
    on_progress: ProgressCallback | None = None,
) -> dict[str, Any]:
    """Fill only warehouse gaps with public REST 1m pages."""
    normalized_symbol = str(symbol).strip().upper()
    start_time, end_time = timestamp_seconds(start), timestamp_seconds(end)
    if end_time < start_time:
        raise ValueError("collection end must be on or after start")
    gaps = missing_ranges(
        normalized_symbol, start_time, end_time, root=Path(root), market=market
    )
    fetched_rows: list[dict[str, Any]] = []
    upstream_gaps: list[list[int]] = []
    total = sum((gap_end - gap_start) // 60 + 1 for gap_start, gap_end in gaps)
    processed = 0
    for gap_start, gap_end in gaps:
        gap_total = (gap_end - gap_start) // 60 + 1
        reported_for_gap = 0
        if fetcher is fetch_klines:
            def report_gap_progress(done: int, _gap_total: int, *, offset: int = processed) -> None:
                nonlocal reported_for_gap
                reported_for_gap = max(reported_for_gap, done)
                if on_progress is not None:
                    on_progress(offset + done, total)

            payload = fetcher(
                normalized_symbol,
                "1m",
                gap_start,
                gap_end,
                market=market,
                on_progress=report_gap_progress if on_progress is not None else None,
            )
        else:
            payload = fetcher(
                normalized_symbol,
                "1m",
                gap_start,
                gap_end,
                market=market,
            )
        fetched_rows.extend(payload.get("rows") or [])
        upstream_gaps.extend(payload.get("missingRanges") or [])
        processed += gap_total
        if on_progress is not None and reported_for_gap < gap_total:
            on_progress(processed, total)
    written, months = _write_grouped(
        normalized_symbol, fetched_rows, root=Path(root), market=market
    )
    remaining = missing_ranges(
        normalized_symbol, start_time, end_time, root=Path(root), market=market
    )
    return {
        "mode": "on-demand",
        "symbol": normalized_symbol,
        "market": market,
        "requestedGaps": [list(item) for item in gaps],
        "upstreamGaps": upstream_gaps,
        "missingRanges": [list(item) for item in remaining],
        "writtenRows": written,
        "months": months,
    }


def increment(
    symbols: Iterable[str],
    start: int | float | str | datetime,
    end: int | float | str | datetime | None = None,
    *,
    root: Path = Path("data/bars"),
    market: str = "spot",
    fetcher: FetchKlines = fetch_klines,
) -> dict[str, Any]:
    """Synchronize a watchlist without re-fetching already stored minutes."""
    end_time = _closed_minute_now() if end is None else timestamp_seconds(end)
    results = [
        on_demand(
            symbol,
            start,
            end_time,
            root=root,
            market=market,
            fetcher=fetcher,
        )
        for symbol in sorted({str(item).strip().upper() for item in symbols if str(item).strip()})
    ]
    if not results:
        raise ValueError("increment requires at least one symbol")
    return {
        "mode": "increment",
        "market": market,
        "startTime": timestamp_seconds(start),
        "endTime": end_time,
        "symbols": results,
    }


__all__ = ["backfill", "increment", "on_demand"]
