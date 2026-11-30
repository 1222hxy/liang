"""Kline CSV/ZIP ingestion, dataset inventory, quality scoring, and bar loading."""

from __future__ import annotations

import csv
import io
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zipfile import ZipFile

from ..binance_data import (
    MarkPriceDataUnavailableError,
    date_range,
    fetch_leverage_brackets,
    fetch_mark_price_klines,
    utc_date,
)
from .presets import WarehouseDataUnavailableError


def _pkg():
    return sys.modules["liang.backtest.analysis"]


def list_hft_datasets(data_root: Path) -> list[dict[str, Any]]:
    from ..microstructure.hftbacktest.data import summarize_hft_npz

    root = data_root / "hft"
    root.mkdir(parents=True, exist_ok=True)
    items = []
    for path in sorted(root.glob("*.npz")):
        stat = path.stat()
        item = {
            "path": str(path.as_posix()),
            "name": path.name,
            "bytes": stat.st_size,
            "modified": stat.st_mtime,
            "exchange": "Binance",
            "marketType": "Spot",
            "source": "Local HFT",
            "datasetVersion": dataset_version(path),
        }
        try:
            summary = summarize_hft_npz(path)
            first_time = normalize_timestamp(summary["first_local_ts"]) if summary.get("first_local_ts") else None
            last_time = normalize_timestamp(summary["last_local_ts"]) if summary.get("last_local_ts") else None
            item.update(
                {
                    "rows": summary.get("rows", 0),
                    "firstTime": first_time,
                    "lastTime": last_time,
                    "minPrice": summary.get("min_price"),
                    "maxPrice": summary.get("max_price"),
                    "totalQuantity": summary.get("total_quantity"),
                    "symbol": symbol_from_dataset_name(path.name),
                    "interval": "tick",
                    "completeness": 1.0,
                    "missingBars": 0,
                    "duplicateBars": 0,
                    "ohlcAnomalies": 0,
                    "volumeAnomalies": 0,
                    "qualityScore": 100.0,
                    "status": "Ready",
                }
            )
        except Exception as exc:
            item["error"] = str(exc)
            item.update(default_quality_fields(status="Error", score=0.0))
        items.append(item)
    items.sort(key=lambda item: item["modified"], reverse=True)
    return items


def dataset_inventory(data_root: Path) -> dict[str, Any]:
    from liang.marketdata.l1 import inventory_l1_datasets
    from ..warehouse import inventory as warehouse_inventory

    def collect_raw_feeds(root: Path) -> list[dict[str, Any]]:
        root.mkdir(parents=True, exist_ok=True)
        files = []
        for path in sorted(root.rglob("*.jsonl")):
            stat = path.stat()
            item = {
                "path": str(path.as_posix()),
                "name": path.name,
                "bytes": stat.st_size,
                "modified": stat.st_mtime,
                "exchange": "Binance",
                "marketType": "Spot",
                "source": "Raw WebSocket",
                "datasetVersion": dataset_version(path),
                "symbol": symbol_from_dataset_name(path.name),
                "interval": "tick",
            }
            try:
                with path.open("r", encoding="utf-8") as handle:
                    item["lineCount"] = sum(1 for line in handle if line.strip())
                item.update(
                    {
                        "rows": item["lineCount"],
                        "completeness": 1.0 if item["lineCount"] else 0.0,
                        "missingBars": 0,
                        "duplicateBars": 0,
                        "ohlcAnomalies": 0,
                        "volumeAnomalies": 0,
                        "qualityScore": 100.0 if item["lineCount"] else 80.0,
                        "status": "Ready" if item["lineCount"] else "Incomplete",
                    }
                )
            except OSError as exc:
                item["error"] = str(exc)
                item.update(default_quality_fields(status="Error", score=0.0))
            files.append(item)
        files.sort(key=lambda item: item["modified"], reverse=True)
        return files[:20]

    return {
        # Archived HftBacktest datasets are intentionally absent from active UI/API inventory.
        "hftDatasets": [],
        "l1Datasets": inventory_l1_datasets(data_root / "l1"),
        "rawFeeds": collect_raw_feeds(data_root / "binance" / "raw"),
        "warehouseBars": warehouse_inventory(data_root / "bars"),
        "binanceKlines": list_binance_kline_zips(data_root),
        "csvKlines": list_csv_kline_files(data_root),
    }


def list_binance_kline_zips(data_root: Path) -> list[dict[str, Any]]:
    root = data_root / "binance" / "klines"
    root.mkdir(parents=True, exist_ok=True)
    items = []
    for path in sorted(root.rglob("*.zip")):
        stat = path.stat()
        symbol = path.parent.parent.name
        interval = path.parent.name
        item = {
            "path": str(path.as_posix()),
            "name": path.name,
            "bytes": stat.st_size,
            "modified": stat.st_mtime,
            "symbol": symbol,
            "interval": interval,
            "date": kline_zip_date(path.name),
            "exchange": "Binance",
            "marketType": "Spot",
            "source": "Exchange API",
            "datasetVersion": dataset_version(path),
        }
        try:
            bars = read_klines_from_zip(path, symbol=symbol, interval=interval)
            quality = kline_quality_summary(bars, interval=interval)
            item.update(
                {
                    "bars": len(bars),
                    "rows": len(bars),
                    "firstTime": bars[0]["time"] if bars else None,
                    "lastTime": bars[-1]["time"] if bars else None,
                    **quality,
                }
            )
        except Exception as exc:
            item["error"] = str(exc)
            item.update(default_quality_fields(status="Error", score=0.0))
        items.append(item)
    items.sort(key=lambda item: item["modified"], reverse=True)
    return items[:40]


def list_csv_kline_files(data_root: Path) -> list[dict[str, Any]]:
    root = data_root / "csv" / "klines"
    root.mkdir(parents=True, exist_ok=True)
    items = []
    for path in sorted(root.rglob("*.csv")):
        stat = path.stat()
        symbol = path.parent.parent.name
        interval = path.parent.name
        item = {
            "path": str(path.as_posix()),
            "name": path.name,
            "bytes": stat.st_size,
            "modified": stat.st_mtime,
            "exchange": "Custom",
            "marketType": "Spot",
            "source": "CSV",
            "datasetVersion": dataset_version(path),
            "symbol": symbol,
            "interval": interval,
        }
        try:
            bars = read_standard_kline_csv(path, symbol=symbol, interval=interval)
            item.update(
                {
                    "rows": len(bars),
                    "firstTime": bars[0]["time"] if bars else None,
                    "lastTime": bars[-1]["time"] if bars else None,
                    **kline_quality_summary(bars, interval=interval),
                }
            )
        except Exception as exc:
            item["error"] = str(exc)
            item.update(default_quality_fields(status="Error", score=0.0))
        items.append(item)
    items.sort(key=lambda item: item["modified"], reverse=True)
    return items[:40]


def import_csv_klines(
    *,
    file_name: str,
    content: str,
    symbol: str,
    interval: str,
    data_root: Path,
    exchange: str = "Custom",
    market_type: str = "Spot",
) -> dict[str, Any]:
    rows, field_mapping, preview = parse_uploaded_kline_csv(content)
    if not rows:
        raise ValueError("CSV file does not contain any K-line rows.")
    rows = sorted(rows, key=lambda item: item["time"])
    output_dir = data_root / "csv" / "klines" / symbol.upper() / interval
    output_dir.mkdir(parents=True, exist_ok=True)
    safe_name = safe_dataset_file_name(file_name, default=f"{symbol.upper()}-{interval}-upload.csv")
    if not safe_name.lower().endswith(".csv"):
        safe_name = f"{safe_name}.csv"
    output_path = output_dir / safe_name
    write_standard_kline_csv(output_path, rows, symbol=symbol.upper(), interval=interval)
    bars = read_standard_kline_csv(output_path, symbol=symbol.upper(), interval=interval)
    stat = output_path.stat()
    item = {
        "path": output_path.as_posix(),
        "name": output_path.name,
        "bytes": stat.st_size,
        "modified": stat.st_mtime,
        "exchange": exchange or "Custom",
        "marketType": market_type or "Spot",
        "source": "CSV",
        "datasetVersion": dataset_version(output_path),
        "symbol": symbol.upper(),
        "interval": interval,
        "rows": len(bars),
        "firstTime": bars[0]["time"] if bars else None,
        "lastTime": bars[-1]["time"] if bars else None,
        **kline_quality_summary(bars, interval=interval),
    }
    return {
        "dataset": item,
        "fieldMapping": field_mapping,
        "preview": preview,
        "rowCount": len(rows),
    }


def parse_uploaded_kline_csv(content: str) -> tuple[list[dict[str, Any]], dict[str, str], list[dict[str, Any]]]:
    sample = content.lstrip("\ufeff")
    reader = csv.DictReader(io.StringIO(sample))
    if not reader.fieldnames:
        raise ValueError("CSV file must include a header row.")
    field_mapping = infer_kline_field_mapping(reader.fieldnames)
    missing = [field for field in ("timestamp", "open", "high", "low", "close", "volume") if field not in field_mapping]
    if missing:
        raise ValueError(f"CSV missing required K-line fields: {', '.join(missing)}")
    rows = []
    preview = []
    for index, raw in enumerate(reader, start=2):
        if not any(str(value or "").strip() for value in raw.values()):
            continue
        try:
            item = {
                "time": parse_csv_timestamp(raw[field_mapping["timestamp"]]),
                "open": float(raw[field_mapping["open"]]),
                "high": float(raw[field_mapping["high"]]),
                "low": float(raw[field_mapping["low"]]),
                "close": float(raw[field_mapping["close"]]),
                "volume": float(raw[field_mapping["volume"]]),
            }
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid CSV value at row {index}: {exc}") from exc
        rows.append(item)
        if len(preview) < 20:
            preview.append(
                {
                    "time": iso_timestamp(item["time"]),
                    "open": item["open"],
                    "high": item["high"],
                    "low": item["low"],
                    "close": item["close"],
                    "volume": item["volume"],
                }
            )
    return rows, field_mapping, preview


def infer_kline_field_mapping(fieldnames: list[str]) -> dict[str, str]:
    aliases = {
        "timestamp": {"timestamp", "time", "date", "datetime", "open_time", "opentime", "open time"},
        "open": {"open", "o"},
        "high": {"high", "h"},
        "low": {"low", "l"},
        "close": {"close", "c"},
        "volume": {"volume", "vol", "v", "base_volume", "base volume"},
    }
    normalized = {normalize_csv_field_name(name): name for name in fieldnames}
    mapping: dict[str, str] = {}
    for standard, choices in aliases.items():
        for choice in choices:
            key = normalize_csv_field_name(choice)
            if key in normalized:
                mapping[standard] = normalized[key]
                break
    return mapping


def normalize_csv_field_name(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(value).strip().lower()).strip("_")


def parse_csv_timestamp(value: Any) -> int:
    text = str(value).strip()
    if not text:
        raise ValueError("timestamp is empty")
    try:
        return normalize_timestamp(float(text))
    except ValueError:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return int(parsed.timestamp())


def safe_dataset_file_name(value: str, *, default: str) -> str:
    name = Path(value or default).name
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip(".-")
    return safe or default


def write_standard_kline_csv(path: Path, rows: list[dict[str, Any]], *, symbol: str, interval: str) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["timestamp", "open", "high", "low", "close", "volume", "symbol", "interval"])
        writer.writeheader()
        for item in rows:
            writer.writerow(
                {
                    "timestamp": int(item["time"]),
                    "open": item["open"],
                    "high": item["high"],
                    "low": item["low"],
                    "close": item["close"],
                    "volume": item["volume"],
                    "symbol": symbol,
                    "interval": interval,
                }
            )


def read_standard_kline_csv(path: Path, *, symbol: str, interval: str) -> list[dict[str, Any]]:
    rows = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for raw in reader:
            rows.append(
                {
                    "time": normalize_timestamp(float(raw["timestamp"])),
                    "open": float(raw["open"]),
                    "high": float(raw["high"]),
                    "low": float(raw["low"]),
                    "close": float(raw["close"]),
                    "volume": float(raw["volume"]),
                    "symbol": raw.get("symbol") or symbol,
                    "interval": raw.get("interval") or interval,
                }
            )
    return rows


def kline_zip_date(name: str) -> str | None:
    stem = name.removesuffix(".zip")
    parts = stem.split("-")
    if len(parts) < 5:
        return None
    return "-".join(parts[-3:])


def dataset_version(path: Path) -> str:
    stat = path.stat()
    return f"v{int(stat.st_mtime)}-{stat.st_size}"


def symbol_from_dataset_name(name: str) -> str:
    match = re.match(r"([A-Z0-9]{3,20})", name.upper())
    return match.group(1) if match else "--"


def default_quality_fields(*, status: str, score: float) -> dict[str, Any]:
    return {
        "completeness": 0.0,
        "missingBars": 0,
        "duplicateBars": 0,
        "ohlcAnomalies": 0,
        "priceAnomalies": 0,
        "volumeAnomalies": 0,
        "qualityScore": score,
        "status": status,
    }


def kline_quality_summary(bars: list[dict[str, Any]], *, interval: str) -> dict[str, Any]:
    if not bars:
        return default_quality_fields(status="Error", score=0.0)
    seconds = interval_seconds(interval)
    times = [int(item["time"]) for item in bars]
    unique_times = set(times)
    expected = int((max(unique_times) - min(unique_times)) / seconds) + 1 if seconds > 0 else len(unique_times)
    duplicate_bars = len(times) - len(unique_times)
    missing_bars = max(0, expected - len(unique_times))
    ohlc_anomalies = 0
    price_anomalies = 0
    volume_anomalies = 0
    closes = []
    volumes = []
    for bar in bars:
        open_price = float(bar["open"])
        high = float(bar["high"])
        low = float(bar["low"])
        close = float(bar["close"])
        volume = float(bar.get("volume") or 0.0)
        closes.append(close)
        volumes.append(volume)
        if high < max(open_price, close, low) or low > min(open_price, close, high):
            ohlc_anomalies += 1
        if min(open_price, high, low, close) <= 0:
            price_anomalies += 1
        if volume < 0:
            volume_anomalies += 1
    median_close = sorted(closes)[len(closes) // 2]
    median_volume = sorted(volumes)[len(volumes) // 2]
    for close, volume in zip(closes, volumes):
        if median_close > 0 and (close > median_close * 20 or close < median_close / 20):
            price_anomalies += 1
        if median_volume > 0 and volume > median_volume * 50:
            volume_anomalies += 1
    completeness = len(unique_times) / expected if expected else 0.0
    continuity_score = 30.0 * completeness
    missing_score = 25.0 * max(0.0, 1.0 - missing_bars / max(expected, 1))
    duplicate_score = 15.0 * max(0.0, 1.0 - duplicate_bars / max(len(bars), 1))
    ohlc_score = 15.0 * max(0.0, 1.0 - ohlc_anomalies / max(len(bars), 1))
    price_score = 10.0 * max(0.0, 1.0 - price_anomalies / max(len(bars), 1))
    volume_score = 5.0 * max(0.0, 1.0 - volume_anomalies / max(len(bars), 1))
    score = round(continuity_score + missing_score + duplicate_score + ohlc_score + price_score + volume_score, 2)
    status = "Ready"
    if score < 70 or ohlc_anomalies or price_anomalies:
        status = "Error"
    elif score < 90 or missing_bars:
        status = "Incomplete"
    return {
        "completeness": round(completeness, 6),
        "missingBars": missing_bars,
        "duplicateBars": duplicate_bars,
        "ohlcAnomalies": ohlc_anomalies,
        "priceAnomalies": price_anomalies,
        "volumeAnomalies": volume_anomalies,
        "qualityScore": score,
        "status": status,
    }


def prepare_binance_klines(
    *,
    symbol: str,
    interval: str,
    start_date: str,
    end_date: str,
    data_root: Path,
) -> dict[str, Any]:
    output_dir = data_root / "binance" / "klines" / symbol.upper() / interval
    downloaded: list[dict[str, Any]] = []
    total_bars = 0
    for day in date_range(utc_date(start_date), utc_date(end_date)):
        path = _pkg().download_public_zip(
            dataset="klines",
            symbol=symbol,
            interval=interval,
            day=day,
            output_dir=output_dir,
        )
        bars = read_klines_from_zip(path, symbol=symbol, interval=interval)
        stat = path.stat()
        downloaded.append(
            {
                "path": path.as_posix(),
                "name": path.name,
                "bytes": stat.st_size,
                "modified": stat.st_mtime,
                "bars": len(bars),
                "date": f"{day:%Y-%m-%d}",
            }
        )
        total_bars += len(bars)
    return {
        "symbol": symbol.upper(),
        "interval": interval,
        "timeRange": {"start": start_date, "end": end_date},
        "files": downloaded,
        "fileCount": len(downloaded),
        "barCount": total_bars,
        "mode": "binance-download",
    }


def load_price_bars(
    *,
    symbol: str,
    interval: str,
    start_date: str,
    end_date: str,
    data_root: Path,
    use_binance_data: bool,
    use_warehouse_data: bool = False,
    warehouse_market: str = "spot",
    strict_warehouse: bool = False,
) -> tuple[list[dict[str, Any]], list[str], str, str | None]:
    fallback_reason = None
    if use_warehouse_data:
        try:
            from ..bar_collector import on_demand
            from ..warehouse import load_bars, parquet_files

            start_time = int(datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
            end_time = int(datetime.strptime(end_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()) + 86400 - 60
            collected = on_demand(
                symbol, start_time, end_time,
                root=data_root / "bars", market=warehouse_market,
            )
            if collected["missingRanges"]:
                raise WarehouseDataUnavailableError(
                    "Warehouse remains incomplete after on-demand collection.",
                    collected["missingRanges"],
                )
            bars = load_bars(
                symbol, interval, start_time, end_time,
                root=data_root / "bars", market=warehouse_market,
            )
            if not bars:
                raise ValueError("warehouse returned no complete bars")
            files = parquet_files(
                symbol, start_time, end_time,
                root=data_root / "bars", market=warehouse_market,
            )
            origin = "warehouse-fetched" if collected.get("requestedGaps") else "warehouse"
            return bars, [path.as_posix() for path in files], origin, None
        except Exception as exc:
            if strict_warehouse:
                if isinstance(exc, WarehouseDataUnavailableError):
                    raise
                raise WarehouseDataUnavailableError(
                    f"Warehouse load failed: {exc}"
                ) from exc
            fallback_reason = f"Warehouse load failed: {exc}"
    if use_binance_data or use_warehouse_data:
        try:
            zip_paths = []
            output_dir = data_root / "binance" / "klines" / symbol.upper() / interval
            for day in date_range(utc_date(start_date), utc_date(end_date)):
                zip_paths.append(
                    _pkg().download_public_zip(
                        dataset="klines",
                        symbol=symbol,
                        interval=interval,
                        day=day,
                        output_dir=output_dir,
                    )
                )
            bars = []
            for path in zip_paths:
                bars.extend(read_klines_from_zip(path, symbol=symbol, interval=interval))
            if bars:
                deduped = {item["time"]: item for item in bars}
                ordered = [deduped[key] for key in sorted(deduped)]
                return ordered, [str(path.as_posix()) for path in zip_paths], "binance-download", fallback_reason
            archive_reason = "Binance public kline download returned no bars for the requested range."
        except Exception as exc:
            archive_reason = f"Binance public kline download failed: {exc}"
        fallback_reason = "; ".join(
            item for item in [fallback_reason, archive_reason] if item
        )
    bars = build_mock_price_bars(symbol=symbol, interval=interval, start_date=start_date, end_date=end_date)
    return bars, [], "mock", fallback_reason


def read_klines_from_zip(zip_path: Path, *, symbol: str, interval: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    with ZipFile(zip_path) as archive:
        names = [name for name in archive.namelist() if name.lower().endswith(".csv")]
        if not names:
            raise ValueError(f"No CSV found in {zip_path}")
        with archive.open(names[0], "r") as handle:
            text = io.TextIOWrapper(handle, encoding="utf-8")
            reader = csv.reader(text)
            for row in reader:
                if not row:
                    continue
                open_time = int(row[0])
                items.append(
                    {
                        "time": normalize_timestamp(open_time),
                        "open": float(row[1]),
                        "high": float(row[2]),
                        "low": float(row[3]),
                        "close": float(row[4]),
                        "volume": float(row[5]),
                        "symbol": symbol,
                        "interval": interval,
                    }
                )
    return items


def build_mock_price_bars(
    *,
    symbol: str,
    interval: str,
    start_date: str,
    end_date: str,
) -> list[dict[str, Any]]:
    start = datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    end = datetime.strptime(end_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    seconds = interval_seconds(interval)
    bars: list[dict[str, Any]] = []
    base_price = 98_000.0 if symbol.upper().startswith("BTC") else 3_200.0
    current = int(start.timestamp())
    stop = int(end.timestamp()) + 86400
    step = 0
    while current <= stop:
        drift = 1 + 0.0009 * step
        wave = math.sin(step / 4.8) * 220 + math.cos(step / 2.7) * 75
        close = base_price + wave + drift * 10
        open_price = close - math.sin(step / 3.1) * 48
        high = max(open_price, close) + 32 + abs(math.cos(step / 2.1) * 22)
        low = min(open_price, close) - 28 - abs(math.sin(step / 2.9) * 18)
        bars.append(
            {
                "time": current,
                "open": round(open_price, 3),
                "high": round(high, 3),
                "low": round(low, 3),
                "close": round(close, 3),
                "volume": round(180 + abs(math.sin(step / 5.3) * 95), 3),
                "symbol": symbol,
                "interval": interval,
            }
        )
        current += seconds
        step += 1
    return bars


def _load_futures_risk_data(
    symbol: str,
    interval: str,
    bars: list[dict[str, Any]],
    data_root: Path,
) -> dict[str, Any]:
    brackets = fetch_leverage_brackets(symbol, output_dir=data_root / "brackets")
    try:
        marks = fetch_mark_price_klines(
            symbol,
            interval,
            int(bars[0]["time"]),
            int(bars[-1]["time"]),
            output_dir=data_root / "mark",
        )
        mark_metadata = {**marks["metadata"], "fallback": False}
        mark_bars = marks["bars"]
    except MarkPriceDataUnavailableError as exc:
        mark_metadata = {
            "source": "ordinary-ohlc-fallback",
            "fallback": True,
            "reason": str(exc),
        }
        mark_bars = []
    return {
        "brackets": brackets["brackets"],
        "bracketMetadata": brackets["metadata"],
        "markBars": mark_bars,
        "markMetadata": mark_metadata,
    }


def iso_date(timestamp: int) -> str:
    return datetime.fromtimestamp(normalize_timestamp(timestamp), tz=timezone.utc).strftime("%Y-%m-%d")


def iso_timestamp(timestamp: int) -> str:
    return datetime.fromtimestamp(normalize_timestamp(timestamp), tz=timezone.utc).isoformat().replace("+00:00", "Z")


def normalize_timestamp(value: int | float) -> int:
    timestamp = int(value)
    while timestamp > 10_000_000_000:
        timestamp //= 1000
    return timestamp


def interval_seconds(interval: str) -> int:
    lookup = {
        "1m": 60,
        "5m": 300,
        "15m": 900,
        "1h": 3600,
        "4h": 14400,
        "1d": 86400,
    }
    if interval not in lookup:
        raise ValueError(f"Unsupported interval: {interval}")
    return lookup[interval]
