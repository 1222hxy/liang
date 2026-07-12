"""Daily DuckDB/Parquet storage for aggregated L1 feature buckets."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

import duckdb

from .aggregator import BucketRow


SCHEMA_VERSION = "l1f-v1"
BUCKET_SECONDS = 10
FEATURE_COLUMNS = (
    "time",
    "quoteUpdates",
    "spreadTwBps",
    "spreadMinBps",
    "spreadMaxBps",
    "bidQtyTw",
    "askQtyTw",
    "bboCoverage",
    "midOpen",
    "midHigh",
    "midLow",
    "midClose",
    "trades",
    "volume",
    "quoteVolume",
    "takerBuyVolume",
    "vwap",
    "markPriceClose",
)
_SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9._-]{0,39}$")
_MARKET_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")


def _timestamp(value: int | float | str | date | datetime) -> int:
    if isinstance(value, bool):
        raise TypeError("feature time must not be a boolean")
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
        raise TypeError(f"unsupported feature time value: {type(value).__name__}")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp())


def _symbol(value: str) -> str:
    normalized = str(value).strip().upper()
    if not _SYMBOL_RE.fullmatch(normalized):
        raise ValueError(f"invalid L1 feature symbol: {value!r}")
    return normalized


def _market(value: str) -> str:
    normalized = str(value).strip().lower()
    if not _MARKET_RE.fullmatch(normalized):
        raise ValueError(f"invalid L1 feature market: {value!r}")
    return normalized


def _directory(root: Path, symbol: str, market: str) -> Path:
    return Path(root) / "features" / _market(market) / _symbol(symbol)


def _day_key(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime("%Y-%m-%d")


def _normalize_row(row: BucketRow | dict[str, Any]) -> BucketRow:
    timestamp = _timestamp(row["time"])
    if timestamp % BUCKET_SECONDS:
        raise ValueError(f"L1 feature time must align to 10 seconds: {timestamp}")
    coverage = float(row.get("bboCoverage", 0.0))
    if not math.isfinite(coverage) or not 0.0 <= coverage <= 1.0:
        raise ValueError("bboCoverage must be between 0 and 1")

    def optional(name: str) -> float | None:
        value = row.get(name)
        if value is None:
            return None
        normalized = float(value)
        if not math.isfinite(normalized):
            raise ValueError(f"{name} must be finite when present")
        return normalized

    normalized: BucketRow = {
        "time": timestamp,
        "quoteUpdates": int(row.get("quoteUpdates", 0)),
        "spreadTwBps": optional("spreadTwBps"),
        "spreadMinBps": optional("spreadMinBps"),
        "spreadMaxBps": optional("spreadMaxBps"),
        "bidQtyTw": optional("bidQtyTw"),
        "askQtyTw": optional("askQtyTw"),
        "bboCoverage": coverage,
        "midOpen": optional("midOpen"),
        "midHigh": optional("midHigh"),
        "midLow": optional("midLow"),
        "midClose": optional("midClose"),
        "trades": int(row.get("trades", 0)),
        "volume": float(row.get("volume", 0.0)),
        "quoteVolume": float(row.get("quoteVolume", 0.0)),
        "takerBuyVolume": float(row.get("takerBuyVolume", 0.0)),
        "vwap": optional("vwap"),
        "markPriceClose": optional("markPriceClose"),
    }
    _validate_row_values(normalized)
    return normalized


def _validate_row_values(row: BucketRow) -> None:
    if row["quoteUpdates"] < 0 or row["trades"] < 0:
        raise ValueError("feature counts must not be negative")
    if not all(
        math.isfinite(value)
        for value in (row["volume"], row["quoteVolume"], row["takerBuyVolume"])
    ):
        raise ValueError("feature volumes must be finite")
    if min(row["volume"], row["quoteVolume"], row["takerBuyVolume"]) < 0:
        raise ValueError("feature volumes must not be negative")
    if row["takerBuyVolume"] > row["volume"]:
        raise ValueError("takerBuyVolume must not exceed volume")
    quote_fields = (
        "spreadTwBps",
        "spreadMinBps",
        "spreadMaxBps",
        "bidQtyTw",
        "askQtyTw",
        "midOpen",
        "midHigh",
        "midLow",
        "midClose",
    )
    if row["bboCoverage"] > 0 and any(row[name] is None for name in quote_fields):
        raise ValueError("covered BBO rows require all quote and mid fields")
    if row["bboCoverage"] == 0 and any(row[name] is not None for name in quote_fields):
        raise ValueError("uncovered BBO rows must have null quote and mid fields")
    if row["bboCoverage"] > 0:
        if not (
            0 <= float(row["spreadMinBps"])
            <= float(row["spreadTwBps"])
            <= float(row["spreadMaxBps"])
        ):
            raise ValueError("spread min/mean/max are inconsistent")
        if float(row["bidQtyTw"]) < 0 or float(row["askQtyTw"]) < 0:
            raise ValueError("time-weighted BBO quantities must not be negative")
        if not (
            0 < float(row["midLow"])
            <= float(row["midOpen"])
            <= float(row["midHigh"])
            and float(row["midLow"])
            <= float(row["midClose"])
            <= float(row["midHigh"])
        ):
            raise ValueError("mid OHLC values are inconsistent")
    if row["trades"] == 0:
        if row["volume"] != 0 or row["quoteVolume"] != 0 or row["vwap"] is not None:
            raise ValueError("zero-trade rows require zero volume and null vwap")
    else:
        if row["volume"] <= 0 or row["quoteVolume"] <= 0 or row["vwap"] is None:
            raise ValueError("trade rows require positive volumes and vwap")
        expected_vwap = row["quoteVolume"] / row["volume"]
        if not math.isclose(float(row["vwap"]), expected_vwap, rel_tol=1e-12):
            raise ValueError("vwap does not match quoteVolume / volume")
    if row["markPriceClose"] is not None and row["markPriceClose"] <= 0:
        raise ValueError("markPriceClose must be positive")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _new_manifest(symbol: str, market: str) -> dict[str, Any]:
    return {
        "version": SCHEMA_VERSION,
        "schemaVersion": SCHEMA_VERSION,
        "bucketSeconds": BUCKET_SECONDS,
        "symbol": symbol,
        "market": market,
        "days": {},
    }


def _read_manifest(path: Path, symbol: str, market: str) -> dict[str, Any]:
    if not path.exists():
        return _new_manifest(symbol, market)
    payload = json.loads(path.read_text(encoding="utf-8"))
    expected = _new_manifest(symbol, market)
    for key in ("version", "schemaVersion", "bucketSeconds", "symbol", "market"):
        if payload.get(key) != expected[key]:
            raise ValueError(f"manifest {key} mismatch: {path}")
    if not isinstance(payload.get("days"), dict):
        raise ValueError(f"manifest days must be an object: {path}")
    return payload


def _write_manifest(path: Path, payload: dict[str, Any]) -> None:
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


@contextmanager
def _file_lock(path: Path, *, blocking: bool = True) -> Iterator[None]:
    """Serialize writers across processes for one symbol directory."""
    with path.open("a+b") as handle:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            mode = msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK
            try:
                msvcrt.locking(handle.fileno(), mode, 1)
            except OSError as exc:
                raise RuntimeError(f"L1 feature writer lock is already held: {path}") from exc
        else:
            import fcntl

            mode = fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB)
            try:
                fcntl.flock(handle.fileno(), mode)
            except BlockingIOError as exc:
                raise RuntimeError(f"L1 feature writer lock is already held: {path}") from exc
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextmanager
def collector_writer_lock(root: Path = Path("data/l1")) -> Iterator[None]:
    """Hold the exclusive collector lease for one feature output root."""
    features_root = Path(root) / "features"
    features_root.mkdir(parents=True, exist_ok=True)
    with _file_lock(features_root / "._collector.lock", blocking=False):
        yield


def _create_table(connection: duckdb.DuckDBPyConnection) -> None:
    connection.execute(
        """
        CREATE TEMP TABLE incoming (
            time BIGINT PRIMARY KEY,
            quoteUpdates BIGINT NOT NULL,
            spreadTwBps DOUBLE,
            spreadMinBps DOUBLE,
            spreadMaxBps DOUBLE,
            bidQtyTw DOUBLE,
            askQtyTw DOUBLE,
            bboCoverage DOUBLE NOT NULL,
            midOpen DOUBLE,
            midHigh DOUBLE,
            midLow DOUBLE,
            midClose DOUBLE,
            trades BIGINT NOT NULL,
            volume DOUBLE NOT NULL,
            quoteVolume DOUBLE NOT NULL,
            takerBuyVolume DOUBLE NOT NULL,
            vwap DOUBLE,
            markPriceClose DOUBLE
        )
        """
    )


def merge_rows(
    symbol: str,
    rows: Iterable[BucketRow | dict[str, Any]],
    *,
    root: Path = Path("data/l1"),
    market: str = "usdm_futures",
) -> list[dict[str, Any]]:
    """Idempotently merge feature rows into atomic daily Parquet files."""
    normalized_symbol = _symbol(symbol)
    normalized_market = _market(market)
    normalized = [_normalize_row(row) for row in rows]
    if not normalized:
        return []
    grouped: dict[str, list[BucketRow]] = {}
    for row in normalized:
        grouped.setdefault(_day_key(row["time"]), []).append(row)
    directory = _directory(root, normalized_symbol, normalized_market)
    directory.mkdir(parents=True, exist_ok=True)
    with _file_lock(directory / "._write.lock"):
        return _merge_locked(
            normalized_symbol, normalized_market, grouped, directory
        )


def _merge_locked(
    symbol: str,
    market: str,
    grouped: dict[str, list[BucketRow]],
    directory: Path,
) -> list[dict[str, Any]]:
    manifest_path = directory / "_manifest.json"
    manifest = _read_manifest(manifest_path, symbol, market)
    entries: list[dict[str, Any]] = []
    for day, day_rows in sorted(grouped.items()):
        destination = directory / f"{day}.parquet"
        temp = directory / f".{day}.{uuid.uuid4().hex}.parquet.tmp"
        connection = duckdb.connect()
        try:
            _create_table(connection)
            connection.executemany(
                f"INSERT OR REPLACE INTO incoming VALUES ({', '.join('?' for _ in FEATURE_COLUMNS)})",
                [tuple(row[column] for column in FEATURE_COLUMNS) for row in day_rows],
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
        entry = {
            "path": destination.name,
            "sha256": _sha256(destination),
            "startTime": int(stats[0]),
            "endTime": int(stats[1]),
            "rowCount": int(stats[2]),
            "sizeBytes": destination.stat().st_size,
        }
        manifest["days"][day] = entry
        entries.append(dict(entry))
    manifest["days"] = dict(sorted(manifest["days"].items()))
    _write_manifest(manifest_path, manifest)
    return entries


def _day_paths(
    symbol: str, start: int, end: int, *, root: Path, market: str
) -> list[Path]:
    directory = _directory(root, symbol, market)
    current = datetime.fromtimestamp(start, tz=timezone.utc).date()
    last = datetime.fromtimestamp(end, tz=timezone.utc).date()
    paths: list[Path] = []
    while current <= last:
        path = directory / f"{current:%Y-%m-%d}.parquet"
        if path.is_file():
            paths.append(path)
        current += timedelta(days=1)
    return paths


def read_range(
    symbol: str,
    start: int | float | str | date | datetime,
    end: int | float | str | date | datetime,
    *,
    root: Path = Path("data/l1"),
    market: str = "usdm_futures",
) -> list[BucketRow]:
    start_time, end_time = _timestamp(start), _timestamp(end)
    if end_time < start_time:
        raise ValueError("feature end must be on or after start")
    paths = _day_paths(_symbol(symbol), start_time, end_time, root=Path(root), market=_market(market))
    if not paths:
        return []
    connection = duckdb.connect()
    try:
        cursor = connection.execute(
            "SELECT * FROM read_parquet(?) WHERE time BETWEEN ? AND ? ORDER BY time",
            [[str(path) for path in paths], start_time, end_time],
        )
        names = [item[0] for item in cursor.description]
        return [dict(zip(names, row)) for row in cursor.fetchall()]  # type: ignore[return-value]
    finally:
        connection.close()


def missing_buckets(
    symbol: str,
    start: int | float | str | date | datetime,
    end: int | float | str | date | datetime,
    *,
    root: Path = Path("data/l1"),
    market: str = "usdm_futures",
) -> list[tuple[int, int]]:
    """Return inclusive, 10-second-aligned missing ranges."""
    start_time = (_timestamp(start) + BUCKET_SECONDS - 1) // BUCKET_SECONDS * BUCKET_SECONDS
    end_time = _timestamp(end) // BUCKET_SECONDS * BUCKET_SECONDS
    if end_time < start_time:
        return []
    present = {
        int(row["time"])
        for row in read_range(symbol, start_time, end_time, root=root, market=market)
    }
    gaps: list[tuple[int, int]] = []
    gap_start: int | None = None
    for timestamp in range(start_time, end_time + 1, BUCKET_SECONDS):
        if timestamp not in present and gap_start is None:
            gap_start = timestamp
        elif timestamp in present and gap_start is not None:
            gaps.append((gap_start, timestamp - BUCKET_SECONDS))
            gap_start = None
    if gap_start is not None:
        gaps.append((gap_start, end_time))
    return gaps


def validate_manifest(
    symbol: str,
    *,
    root: Path = Path("data/l1"),
    market: str = "usdm_futures",
) -> list[str]:
    normalized_symbol, normalized_market = _symbol(symbol), _market(market)
    directory = _directory(root, normalized_symbol, normalized_market)
    try:
        manifest = _read_manifest(
            directory / "_manifest.json", normalized_symbol, normalized_market
        )
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        return [str(exc)]
    errors: list[str] = []
    for day, entry in manifest["days"].items():
        path = directory / str(entry.get("path") or f"{day}.parquet")
        if not path.is_file():
            errors.append(f"{day}: file missing")
        elif _sha256(path) != entry.get("sha256"):
            errors.append(f"{day}: checksum mismatch")
    return errors


def inventory_l1_features(root: Path = Path("data/l1")) -> list[dict[str, Any]]:
    """Build a manifest-only inventory of L1 feature datasets."""
    features_root = Path(root) / "features"
    items: list[dict[str, Any]] = []
    if not features_root.exists():
        return items
    for manifest_path in sorted(features_root.glob("*/*/_manifest.json")):
        market = manifest_path.parent.parent.name
        symbol = manifest_path.parent.name
        try:
            manifest = _read_manifest(manifest_path, symbol, market)
            days = list(manifest["days"].values())
            first_time = min((int(item["startTime"]) for item in days), default=None)
            last_time = max((int(item["endTime"]) for item in days), default=None)
            rows = sum(int(item["rowCount"]) for item in days)
            size = sum(int(item.get("sizeBytes", 0)) for item in days)
            expected = (
                ((last_time - first_time) // BUCKET_SECONDS) + 1
                if first_time is not None and last_time is not None
                else 0
            )
            missing = max(0, expected - rows)
            items.append(
                {
                    "kind": "l1-features",
                    "path": manifest_path.parent.as_posix(),
                    "name": f"{symbol} L1 features (10s)",
                    "bytes": size,
                    "modified": manifest_path.stat().st_mtime,
                    "exchange": "Binance",
                    "marketType": market,
                    "source": "10s L1 feature Parquet",
                    "symbol": symbol,
                    "interval": "10s",
                    "rows": rows,
                    "firstTime": first_time,
                    "lastTime": last_time,
                    "days": len(days),
                    "missingBuckets": missing,
                    "gapCount": 1 if missing else 0,
                    "status": "Incomplete" if missing else "Unverified",
                }
            )
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            items.append(
                {
                    "kind": "l1-features",
                    "path": manifest_path.parent.as_posix(),
                    "name": f"{symbol} L1 features (10s)",
                    "bytes": 0,
                    "modified": manifest_path.stat().st_mtime,
                    "marketType": market,
                    "source": "10s L1 feature Parquet",
                    "symbol": symbol,
                    "interval": "10s",
                    "rows": 0,
                    "status": "Error",
                    "error": str(exc),
                }
            )
    return sorted(items, key=lambda item: float(item["modified"]), reverse=True)


__all__ = [
    "BUCKET_SECONDS",
    "FEATURE_COLUMNS",
    "SCHEMA_VERSION",
    "collector_writer_lock",
    "inventory_l1_features",
    "merge_rows",
    "missing_buckets",
    "read_range",
    "validate_manifest",
]
