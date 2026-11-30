"""Monthly Parquet-backed 1-minute bar warehouse."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import duckdb

from .engine.runtime.resample import timeframe_seconds


BAR_COLUMNS = (
    "time",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "quoteVolume",
    "trades",
    "takerBuyVolume",
)
MARKETS = {"spot", "futures"}
_SYMBOL = re.compile(r"^[A-Z0-9][A-Z0-9._-]{0,39}$")


def _timestamp(value: int | float | str | date | datetime) -> int:
    if isinstance(value, bool):
        raise TypeError("bar time must not be a boolean")
    if isinstance(value, (int, float)):
        numeric = int(value)
        while abs(numeric) >= 10_000_000_000:
            numeric //= 1000
        return numeric
    if isinstance(value, str):
        text = value.strip()
        if text.lstrip("-").isdigit():
            return _timestamp(int(text))
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    elif isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    else:
        raise TypeError(f"unsupported bar time value: {type(value).__name__}")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp())


def timestamp_seconds(value: int | float | str | date | datetime) -> int:
    return _timestamp(value)


def _normalized_symbol(symbol: str) -> str:
    value = str(symbol).strip().upper()
    if not _SYMBOL.fullmatch(value):
        raise ValueError(f"invalid bar symbol: {symbol!r}")
    return value


def _normalized_market(market: str) -> str:
    value = str(market).strip().lower()
    if value not in MARKETS:
        raise ValueError("market must be 'spot' or 'futures'")
    return value


def _symbol_dir(root: Path, symbol: str, market: str) -> Path:
    return Path(root) / _normalized_market(market) / _normalized_symbol(symbol)


def _month_key(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime("%Y-%m")


def _normalize_row(row: dict[str, Any]) -> dict[str, Any]:
    timestamp = _timestamp(row["time"])
    if timestamp % 60:
        raise ValueError(f"1m bar time must align to a minute: {timestamp}")
    return {
        "time": timestamp,
        "open": float(row["open"]),
        "high": float(row["high"]),
        "low": float(row["low"]),
        "close": float(row["close"]),
        "volume": float(row.get("volume", 0.0)),
        "quoteVolume": float(row.get("quoteVolume", 0.0)),
        "trades": int(row.get("trades", 0)),
        "takerBuyVolume": float(row.get("takerBuyVolume", 0.0)),
    }


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _read_manifest(path: Path, symbol: str, market: str) -> dict[str, Any]:
    if not path.exists():
        return {
            "version": 1,
            "symbol": symbol,
            "market": market,
            "interval": "1m",
            "months": {},
        }
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("symbol") != symbol or payload.get("market") != market:
        raise ValueError(f"manifest identity mismatch: {path}")
    if not isinstance(payload.get("months"), dict):
        raise ValueError(f"manifest months must be an object: {path}")
    return payload


def _write_manifest(path: Path, payload: dict[str, Any]) -> None:
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _create_table(connection: duckdb.DuckDBPyConnection) -> None:
    connection.execute(
        """
        CREATE TEMP TABLE incoming (
            time BIGINT PRIMARY KEY,
            open DOUBLE NOT NULL,
            high DOUBLE NOT NULL,
            low DOUBLE NOT NULL,
            close DOUBLE NOT NULL,
            volume DOUBLE NOT NULL,
            quoteVolume DOUBLE NOT NULL,
            trades BIGINT NOT NULL,
            takerBuyVolume DOUBLE NOT NULL
        )
        """
    )


def write_month(
    symbol: str,
    rows: Iterable[dict[str, Any]],
    *,
    root: Path = Path("data/bars"),
    market: str = "spot",
) -> dict[str, Any]:
    """Merge one UTC month of 1m rows and atomically replace its Parquet file."""
    normalized_symbol = _normalized_symbol(symbol)
    normalized_market = _normalized_market(market)
    normalized = [_normalize_row(row) for row in rows]
    if not normalized:
        raise ValueError("write_month requires at least one bar")
    months = {_month_key(row["time"]) for row in normalized}
    if len(months) != 1:
        raise ValueError("write_month rows must belong to one UTC month")
    month = months.pop()
    deduped = list({row["time"]: row for row in normalized}.values())
    directory = _symbol_dir(root, normalized_symbol, normalized_market)
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / f"{month}.parquet"
    temp = directory / f".{month}.{uuid.uuid4().hex}.parquet.tmp"
    staging_csv = directory / f".{month}.{uuid.uuid4().hex}.staging.csv"
    connection = duckdb.connect()
    try:
        _create_table(connection)
        staging_csv.write_text(
            "\n".join(
                f"{row['time']},{row['open']!r},{row['high']!r},{row['low']!r},"
                f"{row['close']!r},{row['volume']!r},{row['quoteVolume']!r},"
                f"{row['trades']},{row['takerBuyVolume']!r}"
                for row in deduped
            ) + "\n",
            encoding="utf-8",
        )
        connection.execute(
            """
            INSERT OR REPLACE INTO incoming
            SELECT * FROM read_csv(
                ?,
                header=false,
                columns={
                    'time': 'BIGINT',
                    'open': 'DOUBLE',
                    'high': 'DOUBLE',
                    'low': 'DOUBLE',
                    'close': 'DOUBLE',
                    'volume': 'DOUBLE',
                    'quoteVolume': 'DOUBLE',
                    'trades': 'BIGINT',
                    'takerBuyVolume': 'DOUBLE'
                }
            )
            """,
            [str(staging_csv)],
        )
        if destination.exists():
            connection.execute(
                "INSERT OR IGNORE INTO incoming SELECT * FROM read_parquet(?)",
                [str(destination)],
            )
        connection.execute(
            "COPY (SELECT * FROM incoming ORDER BY time) TO ? "
            "(FORMAT PARQUET, COMPRESSION ZSTD)",
            [str(temp)],
        )
        stats = connection.execute(
            "SELECT min(time), max(time), count(*) FROM incoming"
        ).fetchone()
        temp.replace(destination)
    finally:
        connection.close()
        temp.unlink(missing_ok=True)
        staging_csv.unlink(missing_ok=True)

    manifest_path = directory / "_manifest.json"
    manifest = _read_manifest(
        manifest_path, normalized_symbol, normalized_market
    )
    entry = {
        "path": destination.name,
        "sha256": _sha256(destination),
        "startTime": int(stats[0]),
        "endTime": int(stats[1]),
        "rowCount": int(stats[2]),
        "sizeBytes": destination.stat().st_size,
    }
    manifest["months"][month] = entry
    manifest["months"] = dict(sorted(manifest["months"].items()))
    _write_manifest(manifest_path, manifest)
    return dict(entry)


def _month_paths(
    symbol: str,
    start: int,
    end: int,
    *,
    root: Path,
    market: str,
) -> list[Path]:
    directory = _symbol_dir(root, symbol, market)
    if not directory.exists():
        return []
    current = datetime.fromtimestamp(start, tz=timezone.utc).replace(
        day=1, hour=0, minute=0, second=0, microsecond=0
    )
    last = datetime.fromtimestamp(end, tz=timezone.utc).replace(
        day=1, hour=0, minute=0, second=0, microsecond=0
    )
    paths: list[Path] = []
    while current <= last:
        path = directory / f"{current:%Y-%m}.parquet"
        if path.exists():
            paths.append(path)
        current = current.replace(
            year=current.year + (1 if current.month == 12 else 0),
            month=1 if current.month == 12 else current.month + 1,
        )
    return paths


def read_range(
    symbol: str,
    start: int | float | str | date | datetime,
    end: int | float | str | date | datetime,
    *,
    root: Path = Path("data/bars"),
    market: str = "spot",
) -> list[dict[str, Any]]:
    start_time, end_time = _timestamp(start), _timestamp(end)
    if end_time < start_time:
        raise ValueError("bar end must be on or after start")
    normalized_symbol = _normalized_symbol(symbol)
    paths = _month_paths(
        normalized_symbol, start_time, end_time, root=Path(root), market=market
    )
    if not paths:
        return []
    connection = duckdb.connect()
    try:
        result = connection.execute(
            "SELECT * FROM read_parquet(?) WHERE time BETWEEN ? AND ? ORDER BY time",
            [[str(path) for path in paths], start_time, end_time],
        )
        names = [item[0] for item in result.description]
        return [dict(zip(names, row, strict=True)) for row in result.fetchall()]
    finally:
        connection.close()


def parquet_files(
    symbol: str,
    start: int | float | str | date | datetime,
    end: int | float | str | date | datetime,
    *,
    root: Path = Path("data/bars"),
    market: str = "spot",
) -> list[Path]:
    return _month_paths(
        _normalized_symbol(symbol),
        _timestamp(start),
        _timestamp(end),
        root=Path(root),
        market=market,
    )


def load_bars(
    symbol: str,
    interval: str,
    start: int | float | str | date | datetime,
    end: int | float | str | date | datetime,
    *,
    root: Path = Path("data/bars"),
    market: str = "spot",
) -> list[dict[str, Any]]:
    """Read 1m bars and return only complete target-timeframe buckets."""
    seconds = timeframe_seconds(interval)
    if seconds < 60 or seconds % 60:
        raise ValueError("warehouse intervals must be whole-minute multiples")
    normalized_symbol = _normalized_symbol(symbol)
    start_time, end_time = _timestamp(start), _timestamp(end)
    paths = _month_paths(
        normalized_symbol, start_time, end_time, root=Path(root), market=market
    )
    if not paths:
        return []
    if seconds == 60:
        rows = read_range(
            normalized_symbol, start_time, end_time, root=root, market=market
        )
        return [
            {
                **row,
                "symbol": normalized_symbol,
                "interval": interval,
            }
            for row in rows
        ]
    expected = seconds // 60
    connection = duckdb.connect()
    try:
        result = connection.execute(
            """
            WITH bucketed AS (
                SELECT *, floor(time / ?)::BIGINT * ? AS bucket
                FROM read_parquet(?)
                WHERE time BETWEEN ? AND ?
            )
            SELECT bucket,
                   first(open ORDER BY time), max(high), min(low),
                   last(close ORDER BY time), sum(volume)
            FROM bucketed
            GROUP BY bucket
            HAVING count(*) = ?
               AND min(time) = bucket
               AND max(time) = bucket + (? - 1) * 60
            ORDER BY bucket
            """,
            [
                seconds,
                seconds,
                [str(path) for path in paths],
                start_time,
                end_time,
                expected,
                expected,
            ],
        )
        return [{
            "time": int(row[0]),
            "open": float(row[1]),
            "high": float(row[2]),
            "low": float(row[3]),
            "close": float(row[4]),
            "volume": float(row[5]),
            "symbol": normalized_symbol,
            "interval": interval,
        } for row in result.fetchall()]
    finally:
        connection.close()


def missing_ranges(
    symbol: str,
    start: int | float | str | date | datetime,
    end: int | float | str | date | datetime,
    *,
    root: Path = Path("data/bars"),
    market: str = "spot",
) -> list[tuple[int, int]]:
    """Return inclusive minute-aligned gaps in the requested range."""
    start_time = (_timestamp(start) + 59) // 60 * 60
    end_time = _timestamp(end) // 60 * 60
    if end_time < start_time:
        return []
    present = {
        int(row["time"])
        for row in read_range(symbol, start_time, end_time, root=root, market=market)
    }
    gaps: list[tuple[int, int]] = []
    gap_start: int | None = None
    for timestamp in range(start_time, end_time + 1, 60):
        if timestamp not in present and gap_start is None:
            gap_start = timestamp
        elif timestamp in present and gap_start is not None:
            gaps.append((gap_start, timestamp - 60))
            gap_start = None
    if gap_start is not None:
        gaps.append((gap_start, end_time))
    return gaps


def validate_manifest(
    symbol: str,
    *,
    root: Path = Path("data/bars"),
    market: str = "spot",
) -> list[str]:
    normalized_symbol = _normalized_symbol(symbol)
    normalized_market = _normalized_market(market)
    directory = _symbol_dir(root, normalized_symbol, normalized_market)
    manifest = _read_manifest(
        directory / "_manifest.json", normalized_symbol, normalized_market
    )
    errors: list[str] = []
    for month, entry in manifest["months"].items():
        path = directory / str(entry.get("path") or f"{month}.parquet")
        if not path.is_file():
            errors.append(f"{month}: file missing")
        elif _sha256(path) != entry.get("sha256"):
            errors.append(f"{month}: checksum mismatch")
    return errors


def inventory(root: Path = Path("data/bars")) -> list[dict[str, Any]]:
    """Build a manifest-only warehouse inventory without scanning Parquet rows."""
    root = Path(root)
    items: list[dict[str, Any]] = []
    for market in sorted(MARKETS):
        market_root = root / market
        if not market_root.exists():
            continue
        for manifest_path in sorted(market_root.glob("*/_manifest.json")):
            symbol = manifest_path.parent.name
            try:
                manifest = _read_manifest(manifest_path, symbol, market)
                months = list(manifest["months"].values())
                first_time = min(int(item["startTime"]) for item in months) if months else None
                last_time = max(int(item["endTime"]) for item in months) if months else None
                rows = sum(int(item["rowCount"]) for item in months)
                size = sum(int(item.get("sizeBytes", 0)) for item in months)
                expected = (
                    ((last_time - first_time) // 60) + 1
                    if first_time is not None and last_time is not None else 0
                )
                missing = max(0, expected - rows)
                errors = validate_manifest(symbol, root=root, market=market)
                status = "Error" if errors else "Incomplete" if missing else "Ready"
                items.append({
                    "path": manifest_path.parent.as_posix(),
                    "name": f"{symbol} · {market}",
                    "bytes": size,
                    "modified": manifest_path.stat().st_mtime,
                    "exchange": "Binance",
                    "marketType": market,
                    "source": "1m Parquet warehouse",
                    "symbol": symbol,
                    "interval": "1m",
                    "rows": rows,
                    "firstTime": first_time,
                    "lastTime": last_time,
                    "missingBars": missing,
                    "gapCount": 1 if missing else 0,
                    "qualityScore": 0.0 if errors else 100.0 if not missing else round(rows / max(expected, 1) * 100, 2),
                    "status": status,
                    "error": "; ".join(errors) if errors else None,
                    "months": len(months),
                })
            except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
                items.append({
                    "path": manifest_path.parent.as_posix(),
                    "name": f"{symbol} · {market}",
                    "bytes": 0,
                    "modified": manifest_path.stat().st_mtime,
                    "marketType": market,
                    "source": "1m Parquet warehouse",
                    "symbol": symbol,
                    "interval": "1m",
                    "rows": 0,
                    "qualityScore": 0.0,
                    "status": "Error",
                    "error": str(exc),
                })
    return sorted(items, key=lambda item: float(item["modified"]), reverse=True)


__all__ = [
    "BAR_COLUMNS",
    "load_bars",
    "inventory",
    "missing_ranges",
    "parquet_files",
    "read_range",
    "timestamp_seconds",
    "validate_manifest",
    "write_month",
]
