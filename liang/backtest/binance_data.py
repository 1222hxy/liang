import asyncio
import csv
import io
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path
from threading import Thread
from typing import Any, Awaitable, Callable, Iterable, Protocol, TypeVar

from liang.futures_adapter import FuturesExchangeAdapter
from liang.futures_gateway import (
    BinanceFuturesPublicRestGateway,
    futures_public_rest_gateway,
)
from liang.network import ensure_binance_no_proxy
from .engine.futures.risk import BUILTIN_LEVERAGE_BRACKETS, normalize_brackets

BINANCE_REST_BASE_URL = "https://api.binance.com"
BINANCE_FUTURES_REST_BASE_URL = "https://fapi.binance.com"
BINANCE_PUBLIC_DATA_BASE_URL = "https://data.binance.vision/data/spot"
BINANCE_FUTURES_PUBLIC_DATA_BASE_URL = "https://data.binance.vision/data/futures/um"
BINANCE_WS_BASE_URL = "wss://stream.binance.com:9443/stream"

BINANCE_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
BINANCE_MAX_RETRY_ATTEMPTS = 3
BINANCE_RETRY_BACKOFF_SECONDS = 1.0
FUNDING_DEFAULT_INTERVAL_HOURS = 8
FUNDING_PAGE_LIMIT = 1000
MARK_KLINE_PAGE_LIMIT = 1500
SPOT_KLINE_PAGE_LIMIT = 1000
FUTURES_KLINE_PAGE_LIMIT = 1500
FUTURES_RULES_CACHE_TTL_SECONDS = 24 * 60 * 60

_T = TypeVar("_T")


class FundingDataUnavailableError(RuntimeError):
    """Historical funding data is unavailable or does not cover the request."""


class MarkPriceDataUnavailableError(RuntimeError):
    """Historical mark-price bars are unavailable or incomplete."""


class WarehouseCoverageError(RuntimeError):
    """One or more requested warehouse ranges remain incomplete."""

    def __init__(self, symbol: str, missing_ranges: list[list[int]]):
        super().__init__(f"Warehouse remains incomplete for {symbol}: {missing_ranges}")
        self.missing_ranges = missing_ranges


class PublicKlineAdapter(Protocol):
    """Swappable boundary for public historical OHLCV pages."""

    def fetch_page(
        self,
        *,
        symbol: str,
        interval: str,
        start_time: int,
        end_time: int,
        limit: int,
        market: str,
    ) -> list[Any]: ...


class BinancePublicKlineAdapter:
    def fetch_page(
        self,
        *,
        symbol: str,
        interval: str,
        start_time: int,
        end_time: int,
        limit: int,
        market: str,
    ) -> list[Any]:
        if market == "spot":
            base_url, path = BINANCE_REST_BASE_URL, "/api/v3/klines"
        elif market == "futures":
            base_url, path = BINANCE_FUTURES_REST_BASE_URL, "/fapi/v1/klines"
        else:
            raise ValueError("market must be 'spot' or 'futures'")
        query = urllib.parse.urlencode({
            "symbol": symbol,
            "interval": interval,
            "startTime": start_time,
            "endTime": end_time,
            "limit": limit,
        })
        payload = fetch_json(f"{base_url}{path}?{query}")
        if not isinstance(payload, list):
            raise ValueError("public K-line response must be a list")
        return payload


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
    request = urllib.request.Request(url, headers={"User-Agent": "liang/0.1"})
    with _urlopen_with_retry(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_exchange_info(symbol: str, output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    symbol = symbol.upper()
    payload = fetch_json(f"{BINANCE_REST_BASE_URL}/api/v3/exchangeInfo?symbol={symbol}")
    path = output_dir / f"{symbol}-exchangeInfo.json"
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return path


def _funding_time_ms(value: int | float | str | date | datetime) -> int:
    if isinstance(value, bool):
        raise TypeError("funding time must not be a boolean")
    if isinstance(value, (int, float)):
        numeric = int(value)
        return numeric if abs(numeric) >= 10_000_000_000 else numeric * 1000
    if isinstance(value, str):
        text = value.strip()
        if text.lstrip("-").isdigit():
            return _funding_time_ms(int(text))
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    elif isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    else:
        raise TypeError(f"unsupported funding time value: {type(value).__name__}")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp() * 1000)


def _run_async(factory: Callable[[], Awaitable[_T]]) -> _T:
    """Run a small async gateway call from synchronous data-loading code."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(factory())

    result: list[_T] = []
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            result.append(asyncio.run(factory()))
        except BaseException as exc:  # noqa: BLE001 - re-raised in caller thread
            errors.append(exc)

    thread = Thread(target=worker, daemon=True)
    thread.start()
    thread.join()
    if errors:
        raise errors[0]
    return result[0]


def _merge_coverage_ranges(ranges: list[list[int]]) -> list[list[int]]:
    normalized = sorted(
        ([int(item[0]), int(item[1])] for item in ranges if len(item) == 2),
        key=lambda item: item[0],
    )
    merged: list[list[int]] = []
    for start, end in normalized:
        if end < start:
            raise ValueError(f"invalid coverage range [{start}, {end}]")
        if merged and start <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def _uncovered_ranges(
    ranges: list[list[int]],
    start: int,
    end: int,
) -> list[list[int]]:
    missing: list[list[int]] = []
    cursor = start
    for covered_start, covered_end in _merge_coverage_ranges(ranges):
        if covered_end < cursor:
            continue
        if covered_start > end:
            break
        if covered_start > cursor:
            missing.append([cursor, min(end, covered_start - 1)])
        cursor = max(cursor, covered_end + 1)
        if cursor > end:
            break
    if cursor <= end:
        missing.append([cursor, end])
    return missing


def _coverage_bounds(metadata: dict[str, Any], ranges: list[list[int]]) -> None:
    metadata["coverageRanges"] = ranges
    metadata["coverageStartTime"] = ranges[0][0] if ranges else None
    metadata["coverageEndTime"] = ranges[-1][1] if ranges else None


def _cluster_timestamp_ranges(
    timestamps: list[int],
    *,
    maximum_step: int,
    legacy_start: int | None = None,
    legacy_end: int | None = None,
) -> list[list[int]]:
    """Conservatively recover disjoint coverage from legacy single-range caches."""
    if not timestamps:
        return []
    clusters: list[list[int]] = [[timestamps[0], timestamps[0]]]
    for timestamp in timestamps[1:]:
        if timestamp - clusters[-1][1] <= maximum_step:
            clusters[-1][1] = timestamp
        else:
            clusters.append([timestamp, timestamp])
    if legacy_start is not None and timestamps[0] - legacy_start <= maximum_step:
        clusters[0][0] = legacy_start
    if legacy_end is not None and legacy_end - timestamps[-1] <= maximum_step:
        clusters[-1][1] = legacy_end
    return _merge_coverage_ranges(clusters)


def _funding_mark_price(value: Any) -> float | None:
    return None if value in (None, "") else float(value)


def _empty_funding_cache(symbol: str) -> dict[str, Any]:
    return {
        "metadata": {
            "symbol": symbol,
            "settlementIntervalHours": FUNDING_DEFAULT_INTERVAL_HOURS,
            "coverageStartTime": None,
            "coverageEndTime": None,
            "coverageRanges": [],
            "updatedAt": None,
            "source": "binance-usdm-public-rest",
        },
        "rates": [],
    }


def _read_funding_cache(path: Path, symbol: str) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        metadata = payload["metadata"]
        rates = payload["rates"]
        if not isinstance(metadata, dict) or not isinstance(rates, list):
            raise TypeError("metadata/rates have invalid types")
        if str(metadata.get("symbol", "")).upper() != symbol:
            raise ValueError("symbol does not match cache filename")
        normalized = []
        for row in rates:
            normalized.append({
                "fundingTime": int(row["fundingTime"]),
                "fundingRate": float(row["fundingRate"]),
                "markPrice": _funding_mark_price(row.get("markPrice")),
            })
        payload["rates"] = sorted(normalized, key=lambda item: item["fundingTime"])
        raw_ranges = metadata.get("coverageRanges")
        if raw_ranges is None:
            interval_ms = int(metadata.get(
                "settlementIntervalHours", FUNDING_DEFAULT_INTERVAL_HOURS
            )) * 60 * 60 * 1000
            ranges = _cluster_timestamp_ranges(
                [row["fundingTime"] for row in payload["rates"]],
                maximum_step=interval_ms,
                legacy_start=(
                    int(metadata["coverageStartTime"])
                    if metadata.get("coverageStartTime") is not None else None
                ),
                legacy_end=(
                    int(metadata["coverageEndTime"])
                    if metadata.get("coverageEndTime") is not None else None
                ),
            )
        elif not isinstance(raw_ranges, list):
            raise TypeError("coverageRanges must be a list")
        else:
            ranges = _merge_coverage_ranges(raw_ranges)
        _coverage_bounds(metadata, ranges)
        return payload
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        raise FundingDataUnavailableError(f"Invalid funding cache {path}: {exc}") from exc


def _write_funding_cache(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_suffix(f"{path.suffix}.tmp")
    temp_path.write_text(
        json.dumps(payload, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    temp_path.replace(path)


def _funding_interval_hours(info: list[Any], symbol: str) -> int:
    for row in info:
        if isinstance(row, dict) and str(row.get("symbol", "")).upper() == symbol:
            try:
                hours = int(row.get("fundingIntervalHours", FUNDING_DEFAULT_INTERVAL_HOURS))
            except (TypeError, ValueError):
                break
            return hours if hours > 0 else FUNDING_DEFAULT_INTERVAL_HOURS
    return FUNDING_DEFAULT_INTERVAL_HOURS


def _normalize_funding_rows(rows: list[Any]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        normalized.append({
            "fundingTime": int(row["fundingTime"]),
            "fundingRate": float(row["fundingRate"]),
            "markPrice": _funding_mark_price(row.get("markPrice")),
        })
    return sorted(normalized, key=lambda item: item["fundingTime"])


def _validate_funding_range(
    rows: list[dict[str, Any]],
    start: int,
    end: int,
    interval_hours: int,
) -> None:
    interval_ms = int(interval_hours) * 60 * 60 * 1000
    tolerance_ms = 60_000
    times = sorted({int(row["fundingTime"]) for row in rows})
    if not times:
        raise FundingDataUnavailableError("funding range is empty")
    if times[0] - start > interval_ms + tolerance_ms:
        raise FundingDataUnavailableError(
            f"Funding data does not cover requested start {start}."
        )
    if end - times[-1] > interval_ms + tolerance_ms:
        raise FundingDataUnavailableError(
            f"Funding data does not cover requested end {end}."
        )
    for previous, current in zip(times, times[1:]):
        if current - previous > interval_ms + tolerance_ms:
            raise FundingDataUnavailableError(
                f"Funding settlement gap from {previous} to {current}."
            )


def fetch_funding_rates(
    symbol: str,
    start: int | float | str | date | datetime,
    end: int | float | str | date | datetime,
    *,
    output_dir: Path = Path("data/funding"),
    gateway: BinanceFuturesPublicRestGateway | None = None,
) -> dict[str, Any]:
    """Fetch and cache Binance USD-M funding history for ``[start, end]``.

    Existing caches are extended at the tail only. A network failure is allowed
    only when the cache already covers the complete requested interval.
    """
    normalized_symbol = symbol.upper()
    start_ms = _funding_time_ms(start)
    end_ms = _funding_time_ms(end)
    if end_ms < start_ms:
        raise ValueError("funding end must be on or after start")

    cache_path = output_dir / f"{normalized_symbol}.json"
    cached = _read_funding_cache(cache_path, normalized_symbol)
    payload = cached or _empty_funding_cache(normalized_symbol)
    metadata = payload["metadata"]
    coverage_ranges = _merge_coverage_ranges(metadata.get("coverageRanges", []))
    missing_ranges = _uncovered_ranges(coverage_ranges, start_ms, end_ms)
    if not missing_ranges:
        return {
            "metadata": dict(metadata),
            "rates": [
                row for row in payload["rates"]
                if start_ms <= int(row["fundingTime"]) <= end_ms
            ],
            "cachePath": str(cache_path.as_posix()),
        }

    public = gateway or futures_public_rest_gateway()
    try:
        if cached is None:
            info = _run_async(lambda: public.funding_info())
            metadata["settlementIntervalHours"] = _funding_interval_hours(
                info, normalized_symbol
            )

        fetched: list[dict[str, Any]] = []
        completed_ranges: list[list[int]] = []
        for missing_start, missing_end in missing_ranges:
            range_rows: list[dict[str, Any]] = []
            cursor = missing_start
            while cursor <= missing_end:
                page = _normalize_funding_rows(_run_async(
                    lambda cursor=cursor, missing_end=missing_end: public.funding_rate(
                        symbol=normalized_symbol,
                        limit=FUNDING_PAGE_LIMIT,
                        start_time=cursor,
                        end_time=missing_end,
                    )
                ))
                page = [
                    row for row in page
                    if cursor <= int(row["fundingTime"]) <= missing_end
                ]
                if not page:
                    break
                range_rows.extend(page)
                last_time = int(page[-1]["fundingTime"])
                if len(page) < FUNDING_PAGE_LIMIT or last_time >= missing_end:
                    break
                if last_time < cursor:
                    raise FundingDataUnavailableError(
                        "Binance funding pagination did not advance."
                    )
                cursor = last_time + 1
            if not range_rows:
                raise FundingDataUnavailableError(
                    f"No funding rates returned for {normalized_symbol} "
                    f"from {missing_start} to {missing_end}."
                )
            _validate_funding_range(
                range_rows,
                missing_start,
                missing_end,
                int(metadata.get(
                    "settlementIntervalHours", FUNDING_DEFAULT_INTERVAL_HOURS
                )),
            )
            fetched.extend(range_rows)
            completed_ranges.append([missing_start, missing_end])

        merged = {
            int(row["fundingTime"]): row
            for row in [*payload["rates"], *fetched]
        }
        payload["rates"] = [merged[key] for key in sorted(merged)]
        coverage_ranges = _merge_coverage_ranges([
            *coverage_ranges, *completed_ranges,
        ])
        _coverage_bounds(metadata, coverage_ranges)
        metadata["updatedAt"] = int(time.time())
        _write_funding_cache(cache_path, payload)
    except FundingDataUnavailableError:
        raise
    except Exception as exc:
        raise FundingDataUnavailableError(
            f"Unable to load funding data for {normalized_symbol} "
            f"from {start_ms} to {end_ms}; no complete cache is available: {exc}"
        ) from exc

    return {
        "metadata": dict(metadata),
        "rates": [
            row for row in payload["rates"]
            if start_ms <= int(row["fundingTime"]) <= end_ms
        ],
        "cachePath": str(cache_path.as_posix()),
    }


def _normalize_mark_kline_rows(rows: list[Any]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) < 7:
            continue
        normalized.append({
            "time": int(row[0]) // 1000,
            "open": float(row[1]),
            "high": float(row[2]),
            "low": float(row[3]),
            "close": float(row[4]),
            "closeTime": int(row[6]) // 1000,
        })
    return sorted(normalized, key=lambda item: item["time"])


def _mark_interval_ms(interval: str) -> int:
    if len(interval) < 2 or not interval[:-1].isdigit():
        raise ValueError(f"unsupported mark-price interval: {interval}")
    unit_ms = {
        "m": 60_000,
        "h": 60 * 60_000,
        "d": 24 * 60 * 60_000,
        "w": 7 * 24 * 60 * 60_000,
    }
    try:
        return int(interval[:-1]) * unit_ms[interval[-1]]
    except KeyError as exc:
        raise ValueError(f"unsupported mark-price interval: {interval}") from exc


def _normalize_public_kline_rows(rows: list[Any], symbol: str) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) < 10:
            continue
        timestamp = int(row[0]) // 1000
        normalized.append({
            "time": timestamp,
            "open": float(row[1]),
            "high": float(row[2]),
            "low": float(row[3]),
            "close": float(row[4]),
            "volume": float(row[5]),
            "quoteVolume": float(row[7]),
            "trades": int(row[8]),
            "takerBuyVolume": float(row[9]),
            "symbol": symbol,
            "interval": "1m",
        })
    return sorted(normalized, key=lambda item: int(item["time"]))


def _minute_gaps(times: set[int], start: int, end: int) -> list[list[int]]:
    gaps: list[list[int]] = []
    gap_start: int | None = None
    for timestamp in range(start, end + 1, 60):
        if timestamp not in times and gap_start is None:
            gap_start = timestamp
        elif timestamp in times and gap_start is not None:
            gaps.append([gap_start, timestamp - 60])
            gap_start = None
    if gap_start is not None:
        gaps.append([gap_start, end])
    return gaps


def fetch_klines(
    symbol: str,
    interval: str,
    start: int | float | str | date | datetime,
    end: int | float | str | date | datetime,
    *,
    market: str = "spot",
    adapter: PublicKlineAdapter | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    """Fetch public K-lines through a swappable adapter and report all gaps."""
    if interval != "1m":
        raise ValueError("bar warehouse collection requires interval='1m'")
    normalized_symbol = str(symbol).strip().upper()
    normalized_market = str(market).strip().lower()
    if normalized_market not in {"spot", "futures"}:
        raise ValueError("market must be 'spot' or 'futures'")
    start_seconds = ((_funding_time_ms(start) + 59_999) // 60_000) * 60
    end_seconds = (_funding_time_ms(end) // 60_000) * 60
    if end_seconds < start_seconds:
        return {"rows": [], "missingRanges": [], "market": normalized_market}
    boundary = adapter or BinancePublicKlineAdapter()
    limit = (
        SPOT_KLINE_PAGE_LIMIT
        if normalized_market == "spot"
        else FUTURES_KLINE_PAGE_LIMIT
    )
    cursor = start_seconds * 1000
    end_ms = end_seconds * 1000
    total = (end_seconds - start_seconds) // 60 + 1
    by_time: dict[int, dict[str, Any]] = {}
    while cursor <= end_ms:
        raw = boundary.fetch_page(
            symbol=normalized_symbol,
            interval=interval,
            start_time=cursor,
            end_time=end_ms,
            limit=limit,
            market=normalized_market,
        )
        page = [
            row for row in _normalize_public_kline_rows(raw, normalized_symbol)
            if cursor // 1000 <= int(row["time"]) <= end_seconds
        ]
        if not page:
            break
        for row in page:
            by_time[int(row["time"])] = row
        last_time = int(page[-1]["time"])
        if last_time * 1000 < cursor:
            raise RuntimeError("public K-line pagination did not advance")
        if on_progress is not None:
            on_progress(min(total, (last_time - start_seconds) // 60 + 1), total)
        cursor = (last_time + 60) * 1000
    rows = [by_time[key] for key in sorted(by_time)]
    return {
        "rows": rows,
        "missingRanges": _minute_gaps(set(by_time), start_seconds, end_seconds),
        "market": normalized_market,
    }


def _validate_mark_range(
    rows: list[dict[str, Any]],
    start: int,
    end: int,
    interval: str,
) -> None:
    interval_ms = _mark_interval_ms(interval)
    expected_first = ((start + interval_ms - 1) // interval_ms) * interval_ms
    expected_last = (end // interval_ms) * interval_ms
    times = sorted({int(row["time"]) * 1000 for row in rows})
    expected_count = (
        ((expected_last - expected_first) // interval_ms) + 1
        if expected_first <= expected_last else 0
    )
    if (
        len(times) != expected_count
        or (times and (times[0] != expected_first or times[-1] != expected_last))
        or any(current - previous != interval_ms for previous, current in zip(times, times[1:]))
    ):
        raise MarkPriceDataUnavailableError(
            f"Mark-price bars are not continuous from {start} to {end}."
        )


def fetch_mark_price_klines(
    symbol: str,
    interval: str,
    start: int | float | str | date | datetime,
    end: int | float | str | date | datetime,
    *,
    output_dir: Path = Path("data/mark"),
    gateway: BinanceFuturesPublicRestGateway | None = None,
) -> dict[str, Any]:
    """Fetch and tail-cache USD-M historical mark-price bars."""
    normalized_symbol = symbol.upper()
    start_ms = _funding_time_ms(start)
    end_ms = _funding_time_ms(end)
    if end_ms < start_ms:
        raise ValueError("mark-price end must be on or after start")
    cache_path = output_dir / f"{normalized_symbol}-{interval}.json"
    payload: dict[str, Any] = {
        "metadata": {
            "symbol": normalized_symbol,
            "interval": interval,
            "coverageStartTime": None,
            "coverageEndTime": None,
            "coverageRanges": [],
            "updatedAt": None,
            "source": "binance-usdm-public-rest",
        },
        "bars": [],
    }
    if cache_path.exists():
        try:
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
            if str(payload["metadata"].get("symbol", "")).upper() != normalized_symbol:
                raise ValueError("symbol does not match cache filename")
            if payload["metadata"].get("interval") != interval:
                raise ValueError("interval does not match cache filename")
            payload["bars"] = sorted(payload["bars"], key=lambda row: int(row["time"]))
            raw_ranges = payload["metadata"].get("coverageRanges")
            if raw_ranges is None:
                interval_ms = _mark_interval_ms(interval)
                ranges = _cluster_timestamp_ranges(
                    [int(row["time"]) * 1000 for row in payload["bars"]],
                    maximum_step=interval_ms,
                    legacy_start=(
                        int(payload["metadata"]["coverageStartTime"])
                        if payload["metadata"].get("coverageStartTime") is not None
                        else None
                    ),
                    legacy_end=(
                        int(payload["metadata"]["coverageEndTime"])
                        if payload["metadata"].get("coverageEndTime") is not None
                        else None
                    ),
                )
            elif not isinstance(raw_ranges, list):
                raise TypeError("coverageRanges must be a list")
            else:
                ranges = _merge_coverage_ranges(raw_ranges)
            _coverage_bounds(payload["metadata"], ranges)
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            raise MarkPriceDataUnavailableError(f"Invalid mark-price cache {cache_path}: {exc}") from exc
    metadata = payload["metadata"]
    coverage_ranges = _merge_coverage_ranges(metadata.get("coverageRanges", []))
    missing_ranges = _uncovered_ranges(coverage_ranges, start_ms, end_ms)
    if missing_ranges:
        public = gateway or futures_public_rest_gateway()
        fetched: list[dict[str, Any]] = []
        completed_ranges: list[list[int]] = []
        try:
            for missing_start, missing_end in missing_ranges:
                range_rows: list[dict[str, Any]] = []
                cursor = missing_start
                while cursor <= missing_end:
                    page = _normalize_mark_kline_rows(_run_async(
                        lambda cursor=cursor, missing_end=missing_end: public.mark_price_klines(
                            symbol=normalized_symbol,
                            interval=interval,
                            limit=MARK_KLINE_PAGE_LIMIT,
                            start_time=cursor,
                            end_time=missing_end,
                        )
                    ))
                    page = [
                        row for row in page
                        if cursor <= int(row["time"]) * 1000 <= missing_end
                    ]
                    if not page:
                        break
                    range_rows.extend(page)
                    last_open_ms = int(page[-1]["time"]) * 1000
                    if len(page) < MARK_KLINE_PAGE_LIMIT or last_open_ms >= missing_end:
                        break
                    if last_open_ms < cursor:
                        raise MarkPriceDataUnavailableError(
                            "Mark-price pagination did not advance."
                        )
                    cursor = last_open_ms + 1
                if not range_rows:
                    raise MarkPriceDataUnavailableError(
                        f"No mark-price bars returned for {normalized_symbol} {interval} "
                        f"from {missing_start} to {missing_end}."
                    )
                _validate_mark_range(
                    range_rows, missing_start, missing_end, interval
                )
                fetched.extend(range_rows)
                completed_ranges.append([missing_start, missing_end])
            merged = {int(row["time"]): row for row in [*payload["bars"], *fetched]}
            payload["bars"] = [merged[key] for key in sorted(merged)]
            coverage_ranges = _merge_coverage_ranges([
                *coverage_ranges, *completed_ranges,
            ])
            _coverage_bounds(metadata, coverage_ranges)
            metadata["updatedAt"] = int(time.time())
            _write_funding_cache(cache_path, payload)
        except MarkPriceDataUnavailableError:
            raise
        except Exception as exc:
            raise MarkPriceDataUnavailableError(
                f"Unable to load mark-price bars for {normalized_symbol} {interval}: {exc}"
            ) from exc
    return {
        "metadata": dict(metadata),
        "bars": [
            row for row in payload["bars"]
            if start_ms <= int(row["time"]) * 1000 <= end_ms
        ],
        "cachePath": str(cache_path.as_posix()),
    }


def fetch_leverage_brackets(
    symbol: str,
    *,
    output_dir: Path = Path("data/brackets"),
    adapter: Any | None = None,
) -> dict[str, Any]:
    """Load a signed demo bracket snapshot, with explicit BTC/ETH fallback."""
    normalized_symbol = symbol.upper()
    cache_path = output_dir / f"{normalized_symbol}.json"
    if cache_path.exists():
        try:
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
            payload["brackets"] = normalize_brackets(payload["brackets"])
            return {**payload, "cachePath": str(cache_path.as_posix())}
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            raise ValueError(f"Invalid leverage-bracket cache {cache_path}: {exc}") from exc
    source = "venue-snapshot"
    try:
        boundary = adapter or FuturesExchangeAdapter(environment="demo")
        rows = boundary.leverage_brackets(symbol=normalized_symbol)
        brackets = normalize_brackets(rows[0]["brackets"] if rows else [])
    except Exception as exc:
        builtin = BUILTIN_LEVERAGE_BRACKETS.get(normalized_symbol)
        if builtin is None:
            raise RuntimeError(
                f"Unable to load leverage brackets for {normalized_symbol}; no built-in fallback: {exc}"
            ) from exc
        source = "builtin"
        brackets = normalize_brackets(builtin)
    serializable = [
        {**row, "notionalCap": min(float(row["notionalCap"]), 1e30)}
        for row in brackets
    ]
    payload = {
        "metadata": {
            "symbol": normalized_symbol,
            "source": source,
            "updatedAt": int(time.time()),
        },
        "brackets": serializable,
    }
    _write_funding_cache(cache_path, payload)
    return {**payload, "cachePath": str(cache_path.as_posix())}


def fetch_futures_exchange_rules(
    symbol: str,
    *,
    output_dir: Path = Path("data/rules"),
    gateway: BinanceFuturesPublicRestGateway | None = None,
    cache_ttl_seconds: float = FUTURES_RULES_CACHE_TTL_SECONDS,
) -> dict[str, Any]:
    """Fetch and cache public USD-M price, quantity, and notional filters."""
    normalized_symbol = str(symbol).strip().upper()
    cache_path = output_dir / f"{normalized_symbol}.json"
    now = int(time.time())
    if cache_path.exists():
        try:
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
            if (
                not isinstance(payload, dict)
                or not isinstance(payload.get("metadata"), dict)
            ):
                raise TypeError("cache payload/metadata have invalid types")
            if str(payload.get("symbol", "")).upper() != normalized_symbol:
                raise ValueError("symbol does not match cache filename")
            updated_at = int(payload["metadata"]["updatedAt"])
            age = now - updated_at
            if 0 <= age <= max(float(cache_ttl_seconds), 0.0):
                return {
                    **payload,
                    "tickSize": float(payload["tickSize"]),
                    "stepSize": float(payload["stepSize"]),
                    "minNotional": float(payload["minNotional"]),
                    "cachePath": str(cache_path.as_posix()),
                }
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
            # A malformed cache is recoverable: fetch a fresh snapshot below
            # and atomically replace the bad file.
            pass

    boundary = gateway or futures_public_rest_gateway()
    exchange_info = _run_async(
        lambda: boundary.exchange_info(symbol=normalized_symbol)
    )
    rows = exchange_info.get("symbols") if isinstance(exchange_info, dict) else None
    if not isinstance(rows, list):
        raise ValueError("USD-M exchangeInfo payload has no symbols")
    instrument = next(
        (
            row for row in rows
            if isinstance(row, dict)
            and str(row.get("symbol", "")).upper() == normalized_symbol
        ),
        None,
    )
    if instrument is None:
        raise ValueError(f"USD-M exchangeInfo has no symbol {normalized_symbol}")
    filters = {
        str(row.get("filterType")): row
        for row in instrument.get("filters", [])
        if isinstance(row, dict)
    }
    price_filter = filters.get("PRICE_FILTER") or {}
    lot_filter = filters.get("LOT_SIZE") or {}
    notional_filter = filters.get("MIN_NOTIONAL") or filters.get("NOTIONAL") or {}
    min_notional = notional_filter.get("minNotional")
    if min_notional is None:
        min_notional = notional_filter.get("notional")
    try:
        payload = {
            "symbol": normalized_symbol,
            "tickSize": float(price_filter["tickSize"]),
            "stepSize": float(lot_filter["stepSize"]),
            "minNotional": float(min_notional),
            "metadata": {
                "source": "binance-usdm-public-rest",
                "updatedAt": now,
            },
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            f"USD-M exchangeInfo filters are incomplete for {normalized_symbol}"
        ) from exc
    _write_funding_cache(cache_path, payload)
    return {**payload, "cachePath": str(cache_path.as_posix())}


def load_multi_symbol_market_data(
    symbols: Iterable[str],
    *,
    interval: str,
    start: int | float | str | date | datetime,
    end: int | float | str | date | datetime,
    output_dir: Path = Path("data"),
    include_funding: bool = True,
    include_mark_prices: bool = True,
    include_brackets: bool = True,
    include_rules: bool = True,
    use_warehouse: bool = False,
    warehouse_market: str = "spot",
) -> dict[str, dict[str, Any]]:
    """Load existing USD-M datasets once per symbol in dictionary order."""
    start_date = datetime.fromtimestamp(
        _funding_time_ms(start) / 1000, tz=timezone.utc
    ).date()
    end_date = datetime.fromtimestamp(
        _funding_time_ms(end) / 1000, tz=timezone.utc
    ).date()
    normalized = sorted({str(symbol).strip().upper() for symbol in symbols})
    if not normalized or any(not symbol for symbol in normalized):
        raise ValueError("symbols must contain at least one non-empty symbol")
    result: dict[str, dict[str, Any]] = {}
    for symbol in normalized:
        if use_warehouse:
            from .bar_collector import on_demand
            from .warehouse import load_bars, parquet_files

            start_time = int(datetime.combine(start_date, datetime.min.time(), tzinfo=timezone.utc).timestamp())
            end_time = int(datetime.combine(end_date, datetime.max.time(), tzinfo=timezone.utc).timestamp()) // 60 * 60
            collected = on_demand(
                symbol, start_time, end_time,
                root=output_dir / "bars", market=warehouse_market,
            )
            if collected["missingRanges"]:
                raise WarehouseCoverageError(symbol, collected["missingRanges"])
            bars = load_bars(
                symbol, interval, start_time, end_time,
                root=output_dir / "bars", market=warehouse_market,
            )
            paths = parquet_files(
                symbol, start_time, end_time,
                root=output_dir / "bars", market=warehouse_market,
            )
        else:
            kline_dir = output_dir / "binance" / "klines" / symbol / interval
            paths = [
                download_public_zip(
                    dataset="klines", symbol=symbol, interval=interval,
                    day=day, output_dir=kline_dir,
                )
                for day in date_range(start_date, end_date)
            ]
            bars_by_time: dict[int, dict[str, Any]] = {}
            for path in paths:
                for bar in _read_kline_zip(path, symbol=symbol, interval=interval):
                    bars_by_time[int(bar["time"])] = bar
            bars = [bars_by_time[key] for key in sorted(bars_by_time)]
        if not bars:
            raise ValueError(f"No price bars found for {symbol} {interval}")
        data_start = int(bars[0]["time"])
        data_end = int(bars[-1]["time"])
        item: dict[str, Any] = {
            "bars": bars,
            "klineFiles": [str(path.as_posix()) for path in paths],
            "warehouseFetched": bool(
                use_warehouse and collected.get("requestedGaps")
            ),
        }
        if include_funding:
            item["funding"] = fetch_funding_rates(
                symbol, data_start - 8 * 3600, data_end,
                output_dir=output_dir / "funding",
            )
        if include_mark_prices:
            item["markPrices"] = fetch_mark_price_klines(
                symbol, interval, data_start, data_end,
                output_dir=output_dir / "mark",
            )
        if include_brackets:
            item["brackets"] = fetch_leverage_brackets(
                symbol, output_dir=output_dir / "brackets"
            )
        if include_rules:
            item["rules"] = fetch_futures_exchange_rules(
                symbol, output_dir=output_dir / "rules"
            )
        result[symbol] = item
    return result


def _read_kline_zip(path: Path, *, symbol: str, interval: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with zipfile.ZipFile(path) as archive:
        names = sorted(name for name in archive.namelist() if name.lower().endswith(".csv"))
        if not names:
            raise ValueError(f"No CSV found in {path}")
        with archive.open(names[0], "r") as handle:
            reader = csv.reader(io.TextIOWrapper(handle, encoding="utf-8"))
            for raw in reader:
                if not raw or not raw[0].lstrip("-").isdigit():
                    continue
                timestamp = int(raw[0])
                while timestamp > 10_000_000_000:
                    timestamp //= 1000
                rows.append({
                    "time": timestamp, "open": float(raw[1]),
                    "high": float(raw[2]), "low": float(raw[3]),
                    "close": float(raw[4]), "volume": float(raw[5]),
                    "quoteVolume": float(raw[7]) if len(raw) > 7 else 0.0,
                    "trades": int(raw[8]) if len(raw) > 8 else 0,
                    "takerBuyVolume": float(raw[9]) if len(raw) > 9 else 0.0,
                    "symbol": symbol, "interval": interval,
                })
    return rows


def download_public_zip(
    dataset: str,
    symbol: str,
    day: date,
    output_dir: Path,
    interval: str | None = None,
    market: str = "spot",
) -> Path:
    symbol = symbol.upper()
    output_dir.mkdir(parents=True, exist_ok=True)

    normalized_market = str(market).strip().lower()
    if normalized_market not in {"spot", "futures"}:
        raise ValueError("market must be 'spot' or 'futures'")
    base_url = (
        BINANCE_PUBLIC_DATA_BASE_URL
        if normalized_market == "spot"
        else BINANCE_FUTURES_PUBLIC_DATA_BASE_URL
    )
    if dataset == "klines":
        if not interval:
            raise ValueError("klines downloads require --interval")
        name = f"{symbol}-{interval}-{day:%Y-%m-%d}.zip"
        url = f"{base_url}/daily/klines/{symbol}/{interval}/{name}"
    elif dataset in {"aggTrades", "trades"}:
        name = f"{symbol}-{dataset}-{day:%Y-%m-%d}.zip"
        url = f"{base_url}/daily/{dataset}/{symbol}/{name}"
    else:
        raise ValueError("dataset must be one of: klines, aggTrades, trades")

    ensure_binance_no_proxy()
    path = output_dir / name
    if path.is_file() and path.stat().st_size:
        return path
    request = urllib.request.Request(url, headers={"User-Agent": "liang/0.1"})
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
