import asyncio
import json
import time
import urllib.error
import urllib.request
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from spot_mvp.network import ensure_binance_no_proxy

BINANCE_REST_BASE_URL = "https://api.binance.com"
BINANCE_PUBLIC_DATA_BASE_URL = "https://data.binance.vision/data/spot"
BINANCE_WS_BASE_URL = "wss://stream.binance.com:9443/stream"

BINANCE_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
BINANCE_MAX_RETRY_ATTEMPTS = 3
BINANCE_RETRY_BACKOFF_SECONDS = 1.0


def _parse_retry_after_seconds(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None


def _urlopen_with_retry(request: urllib.request.Request, *, timeout: float):
    for attempt in range(BINANCE_MAX_RETRY_ATTEMPTS):
        is_last_attempt = attempt == BINANCE_MAX_RETRY_ATTEMPTS - 1
        try:
            return urllib.request.urlopen(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            if exc.code not in BINANCE_RETRYABLE_STATUS_CODES or is_last_attempt:
                raise
            delay = _parse_retry_after_seconds(exc.headers.get("Retry-After") if exc.headers else None)
            if delay is None:
                delay = BINANCE_RETRY_BACKOFF_SECONDS * (2**attempt)
        except urllib.error.URLError:
            if is_last_attempt:
                raise
            delay = BINANCE_RETRY_BACKOFF_SECONDS * (2**attempt)
        time.sleep(delay)
    raise AssertionError("unreachable")  # pragma: no cover


def utc_date(value: str) -> date:
    return datetime.strptime(value, "%Y-%m-%d").date()


def date_range(start: date, end: date) -> list[date]:
    if end < start:
        raise ValueError("--end-date must be on or after --start-date")
    days = []
    current = start
    while current <= end:
        days.append(current)
        current = date.fromordinal(current.toordinal() + 1)
    return days


def fetch_json(url: str) -> Any:
    ensure_binance_no_proxy()
    request = urllib.request.Request(url, headers={"User-Agent": "spot-mvp/0.1"})
    with _urlopen_with_retry(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_exchange_info(symbol: str, output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    symbol = symbol.upper()
    payload = fetch_json(f"{BINANCE_REST_BASE_URL}/api/v3/exchangeInfo?symbol={symbol}")
    path = output_dir / f"{symbol}-exchangeInfo.json"
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return path


def download_public_zip(
    dataset: str,
    symbol: str,
    day: date,
    output_dir: Path,
    interval: str | None = None,
) -> Path:
    symbol = symbol.upper()
    output_dir.mkdir(parents=True, exist_ok=True)

    if dataset == "klines":
        if not interval:
            raise ValueError("klines downloads require --interval")
        name = f"{symbol}-{interval}-{day:%Y-%m-%d}.zip"
        url = f"{BINANCE_PUBLIC_DATA_BASE_URL}/daily/klines/{symbol}/{interval}/{name}"
    elif dataset in {"aggTrades", "trades"}:
        name = f"{symbol}-{dataset}-{day:%Y-%m-%d}.zip"
        url = f"{BINANCE_PUBLIC_DATA_BASE_URL}/daily/{dataset}/{symbol}/{name}"
    else:
        raise ValueError("dataset must be one of: klines, aggTrades, trades")

    ensure_binance_no_proxy()
    path = output_dir / name
    request = urllib.request.Request(url, headers={"User-Agent": "spot-mvp/0.1"})
    with _urlopen_with_retry(request, timeout=60) as response:
        path.write_bytes(response.read())
    return path


def extract_zip(zip_path: Path, output_dir: Path) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as archive:
        archive.extractall(output_dir)
        return [output_dir / name for name in archive.namelist()]


async def collect_spot_feed(
    symbol: str,
    duration_seconds: int,
    output_path: Path,
    depth_limit: int = 1000,
    depth_speed_ms: int = 100,
) -> Path:
    import websockets

    if duration_seconds <= 0:
        raise ValueError("duration_seconds must be positive")
    if depth_speed_ms not in {100, 1000}:
        raise ValueError("depth_speed_ms must be 100 or 1000")

    ensure_binance_no_proxy()
    symbol = symbol.upper()
    lower_symbol = symbol.lower()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    snapshot = fetch_json(
        f"{BINANCE_REST_BASE_URL}/api/v3/depth?symbol={symbol}&limit={depth_limit}"
    )
    snapshot_event = {
        "local_ts": time.time_ns(),
        "stream": f"{lower_symbol}@depthSnapshot",
        "data": {
            "e": "depthSnapshot",
            "E": int(time.time() * 1000),
            "s": symbol,
            "lastUpdateId": snapshot.get("lastUpdateId"),
            "b": snapshot.get("bids", []),
            "a": snapshot.get("asks", []),
        },
    }

    streams = f"{lower_symbol}@depth@{depth_speed_ms}ms/{lower_symbol}@trade"
    url = f"{BINANCE_WS_BASE_URL}?streams={streams}"
    deadline = time.monotonic() + duration_seconds

    with output_path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(snapshot_event, separators=(",", ":")) + "\n")
        async with websockets.connect(url, ping_interval=20, ping_timeout=20) as ws:
            while time.monotonic() < deadline:
                timeout = max(0.1, deadline - time.monotonic())
                try:
                    message = await asyncio.wait_for(ws.recv(), timeout=timeout)
                except asyncio.TimeoutError:
                    break
                file.write(
                    json.dumps(
                        {"local_ts": time.time_ns(), "message": json.loads(message)},
                        separators=(",", ":"),
                    )
                    + "\n"
                )
    return output_path


def collect_spot_feed_sync(
    symbol: str,
    duration_seconds: int,
    output_path: Path,
    depth_limit: int = 1000,
    depth_speed_ms: int = 100,
) -> Path:
    return asyncio.run(
        collect_spot_feed(
            symbol=symbol,
            duration_seconds=duration_seconds,
            output_path=output_path,
            depth_limit=depth_limit,
            depth_speed_ms=depth_speed_ms,
        )
    )
