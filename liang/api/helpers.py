"""Shared API constants, path guards, parsers, and fund-pool utilities."""

from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from fastapi import HTTPException

from ..exchange import MarketType, configured_exchange_adapter
from .schemas import FundPoolItem

BINANCE_PUBLIC_REST_BASE_URLS = (
    "https://data-api.binance.vision",
    "https://api.binance.com",
)
BINANCE_PUBLIC_WS_BASE_URLS = (
    "wss://data-stream.binance.vision/stream",
    "wss://stream.binance.com:443/stream",
    "wss://stream.binance.com:9443/stream",
)
MARKET_INTERVALS = {"1m", "5m", "15m", "1h", "4h", "1d"}
MARKET_DEPTH_LEVELS = {5, 10, 20}
MARKET_BASE_PRIORITY = [
    "BTC",
    "ETH",
    "BNB",
    "SOL",
    "XRP",
    "DOGE",
    "ADA",
    "TRX",
    "LINK",
    "AVAX",
    "DOT",
    "LTC",
    "BCH",
]
SYMBOL_RE = re.compile(r"^[A-Z0-9]{3,20}$")
ASSET_RE = re.compile(r"^[A-Z0-9]{1,20}$")
BACKTEST_TASK_TERMINAL_STATUSES = {"completed", "failed", "cancelled"}
BACKTEST_TASK_TTL_SECONDS = 3600
BACKTEST_TASK_MAX_COUNT = 200
PLAYGROUND_DEFAULTS_PROFILE = "playground-v1"
PLAYGROUND_DEFAULTS = {
    "spot": {
        "makerFeeRate": 0.001,
        "takerFeeRate": 0.001,
        "slippageRate": 0.0005,
        "maxDrawdownStopPercent": 0.25,
    },
    "futures": {
        "makerFeeRate": 0.0002,
        "takerFeeRate": 0.0004,
        "slippageRate": 0.0005,
        "maxDrawdownStopPercent": 0.25,
        "marginMode": "cross",
    },
}


def _api():
    return sys.modules["liang.api"]


def _spot_adapter():
    return configured_exchange_adapter(MarketType.SPOT)


def _futures_adapter():
    return configured_exchange_adapter(MarketType.USDM_FUTURES)


def _date_only(value: Any) -> str:
    text = str(value or "")
    return text[:10]


def _utc_date_range_ns(start_date: str, end_date: str) -> tuple[int, int]:
    start = datetime.strptime(start_date[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    end = datetime.strptime(end_date[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    if end < start:
        raise ValueError("end date must not be before start date")
    return (
        int(start.timestamp() * 1_000_000_000),
        int((end + timedelta(days=1)).timestamp() * 1_000_000_000) - 1,
    )


def _iso_utc(timestamp: int) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(timestamp))


def _resolve_data_path(value: str) -> Path:
    path = _resolve_client_path(value, _api().DATA_ROOT)
    data_root = _api().DATA_ROOT.resolve()
    if not _is_relative_to(path, data_root):
        raise HTTPException(status_code=400, detail="Data path must be under data/.")
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"Data file not found: {value}")
    return path


def _resolve_output_path(value: str) -> Path:
    path = _resolve_client_path(value, _api().REPORTS_ROOT)
    reports_root = _api().REPORTS_ROOT.resolve()
    if not _is_relative_to(path, reports_root):
        raise HTTPException(status_code=400, detail="Output path must be under reports/.")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _resolve_report_or_data(value: str) -> Path:
    path = _resolve_client_path(value, _api().REPORTS_ROOT)
    if not path.exists() and not _is_relative_to(path, _api().REPORTS_ROOT.resolve()):
        path = _resolve_client_path(value, _api().DATA_ROOT)
    roots = [_api().REPORTS_ROOT.resolve(), (_api().DATA_ROOT / "hft").resolve()]
    if not any(_is_relative_to(path, root) for root in roots):
        raise HTTPException(
            status_code=400,
            detail="Report path must be under reports/ or data/hft/.",
        )
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"Report file not found: {value}")
    return path


def _resolve_reports_child_path(path: Path) -> Path:
    resolved = path.resolve()
    reports_root = _api().REPORTS_ROOT.resolve()
    if not _is_relative_to(resolved, reports_root):
        raise HTTPException(status_code=400, detail="Output path must be under reports/.")
    resolved.parent.mkdir(parents=True, exist_ok=True)
    return resolved


def _resolve_analysis_report_path(value: str) -> Path:
    path = _resolve_client_path(value, _api().ANALYSIS_REPORTS_ROOT)
    reports_root = _api().ANALYSIS_REPORTS_ROOT.resolve()
    if not _is_relative_to(path, reports_root):
        raise HTTPException(status_code=400, detail="Analysis report path must be under reports/backtests/.")
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"Analysis report file not found: {value}")
    return path


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _resolve_client_path(value: str, root: Path) -> Path:
    raw = Path(value)
    if raw.is_absolute():
        return raw.resolve()

    root = root.resolve()
    candidates = []
    parts = raw.parts
    if parts:
        first = parts[0].lower()
        if first == root.name.lower():
            candidates.append(root.parent / raw)
        if root.parent.name and first == root.parent.name.lower():
            candidates.append(root.parent.parent / raw)
    candidates.append(_api().APP_ROOT / raw)

    for candidate in candidates:
        resolved = candidate.resolve()
        if _is_relative_to(resolved, root):
            return resolved
    return candidates[0].resolve()


def _relative_path(path: Path) -> str:
    resolved = path.resolve()
    roots = [
        (_api().DATA_ROOT.resolve(), "data"),
        (_api().REPORTS_ROOT.resolve(), "reports"),
        (_api().APP_ROOT.resolve(), ""),
    ]
    for root, prefix in roots:
        if _is_relative_to(resolved, root):
            relative = resolved.relative_to(root).as_posix()
            return f"{prefix}/{relative}".strip("/")
    return resolved.as_posix()


def _path_for_client(path: Path, preferred_root: Path) -> str:
    resolved = path.resolve()
    app_root = _api().APP_ROOT.resolve()
    if _is_relative_to(resolved, app_root):
        return resolved.relative_to(app_root).as_posix()
    root = preferred_root.resolve()
    if _is_relative_to(resolved, root):
        return resolved.relative_to(root.parent).as_posix()
    return resolved.as_posix()


def _client_dataset_inventory(inventory: dict[str, Any]) -> dict[str, Any]:
    def convert(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{**item, "path": _path_for_client(Path(item["path"]), _api().DATA_ROOT)} for item in items]

    return {
        "hftDatasets": convert(inventory.get("hftDatasets", [])),
        "l1Datasets": convert(inventory.get("l1Datasets", [])),
        "rawFeeds": convert(inventory.get("rawFeeds", [])),
        "warehouseBars": convert(inventory.get("warehouseBars", [])),
        "binanceKlines": convert(inventory.get("binanceKlines", [])),
        "csvKlines": convert(inventory.get("csvKlines", [])),
    }


async def _collector_request(
    method: str,
    path: str,
    *,
    json_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    base_url = os.getenv("LIANG_COLLECTOR_URL", "http://127.0.0.1:8010").rstrip("/")
    if not re.fullmatch(r"https?://(127\.0\.0\.1|localhost|\[::1\])(?::\d+)?", base_url):
        raise HTTPException(status_code=500, detail="Collector URL must use a loopback host.")
    try:
        async with httpx.AsyncClient(base_url=base_url, timeout=5.0, proxy=None) as client:
            response = await client.request(method, path, json=json_payload)
            response.raise_for_status()
            payload = response.json()
    except httpx.RequestError as exc:
        raise HTTPException(status_code=503, detail=f"L1 collector is unavailable: {exc}") from exc
    except (httpx.HTTPStatusError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=f"L1 collector request failed: {exc}") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=502, detail="L1 collector returned an invalid response.")
    return payload


def _guess_report_kind(path: Path) -> str:
    name = path.name.lower()
    if "bbo" in name:
        return "bbo"
    if "feed" in name:
        return "hft-data"
    return "strategy"


def _fund_pool_path() -> Path:
    return _api().DATA_ROOT / "fund_pool.json"


def _load_fund_pool() -> dict[str, Any]:
    path = _fund_pool_path()
    if not path.exists():
        return {
            "items": [
                {
                    "id": "trading",
                    "name": "交易资金池",
                    "asset": "USDT",
                    "available": 0,
                    "reserved": 0,
                    "targetPercent": 60,
                    "note": "Demo trading budget",
                },
                {
                    "id": "reserve",
                    "name": "风险预留",
                    "asset": "USDT",
                    "available": 0,
                    "reserved": 0,
                    "targetPercent": 40,
                    "note": "Do not allocate to orders",
                },
            ]
        }
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"Fund pool file is invalid JSON: {exc}")
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise HTTPException(status_code=400, detail="Fund pool file must contain an items list.")
    return payload


def _fund_pool_response(items: list[dict[str, Any]]) -> dict[str, Any]:
    totals: dict[str, dict[str, float]] = {}
    for item in items:
        asset = str(item.get("asset", "USDT")).upper()
        bucket = totals.setdefault(asset, {"available": 0.0, "reserved": 0.0, "total": 0.0})
        available = float(item.get("available", 0) or 0)
        reserved = float(item.get("reserved", 0) or 0)
        bucket["available"] += available
        bucket["reserved"] += reserved
        bucket["total"] += available + reserved
    return {"items": items, "totals": totals, "path": _relative_path(_fund_pool_path())}


def _normalize_fund_pool_item(item: FundPoolItem) -> dict[str, Any]:
    if item.available < 0 or item.reserved < 0:
        raise HTTPException(status_code=400, detail="Fund pool amounts must be non-negative.")
    if item.target_percent is not None and not 0 <= item.target_percent <= 100:
        raise HTTPException(status_code=400, detail="Target percent must be between 0 and 100.")
    name = item.name.strip()
    asset = item.asset.strip().upper()
    if not name:
        raise HTTPException(status_code=400, detail="Fund pool name is required.")
    _market_asset(asset)
    return {
        "id": item.id.strip() or str(int(time.time() * 1000)),
        "name": name,
        "asset": asset,
        "available": float(item.available),
        "reserved": float(item.reserved),
        "targetPercent": item.target_percent,
        "note": item.note.strip(),
    }


def _market_symbol(value: str) -> str:
    symbol = value.strip().upper()
    if not SYMBOL_RE.fullmatch(symbol):
        raise ValueError("Symbol must be 3-20 uppercase letters or digits.")
    return symbol


def _market_interval(value: str) -> str:
    if value not in MARKET_INTERVALS:
        raise ValueError(f"Interval must be one of: {', '.join(sorted(MARKET_INTERVALS))}.")
    return value


def _market_asset(value: str) -> str:
    asset = value.strip().upper()
    if not ASSET_RE.fullmatch(asset):
        raise ValueError("Asset must be 1-20 uppercase letters or digits.")
    return asset


def _market_depth(value: int) -> int:
    if value not in MARKET_DEPTH_LEVELS:
        raise ValueError("Depth must be one of: 5, 10, 20.")
    return value


def _market_depth_limit(value: int) -> int:
    allowed = {5, 10, 20, 50, 100, 500, 1000}
    if value not in allowed:
        raise ValueError("Depth limit must be one of: 5, 10, 20, 50, 100, 500, 1000.")
    return value


def _price_qty(item: list[Any] | tuple[Any, ...]) -> dict[str, float]:
    return {"price": _float(item[0]), "quantity": _float(item[1])}


def _float(value: Any) -> float:
    return float(value)


def _optional_float(value: Any) -> float | None:
    if value in {None, ""}:
        return None
    return float(value)


def _first_present(data: dict[str, Any], keys: list[str]) -> Any:
    for key in keys:
        value = data.get(key)
        if value not in {None, "", 0, "0", -1, "-1"}:
            return value
    return None


def _joined_present(data: dict[str, Any], keys: list[str]) -> str | None:
    values = [str(data[key]) for key in keys if data.get(key) not in {None, "", 0, "0", -1, "-1"}]
    if not values:
        return None
    return " / ".join(values)


def _http_error(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))
