"""Causal upward OHLCV aggregation for the strategy data provider."""

from __future__ import annotations

import re
from typing import Any, Iterable


_TIMEFRAME = re.compile(r"^(\d+)([mhd])$")


def timeframe_seconds(value: str) -> int:
    match = _TIMEFRAME.fullmatch(str(value).strip().lower())
    if match is None:
        raise ValueError(f"Unsupported timeframe: {value!r}")
    amount = int(match.group(1))
    if amount <= 0:
        raise ValueError("timeframe amount must be positive")
    unit = {"m": 60, "h": 3600, "d": 86400}[match.group(2)]
    return amount * unit


def resample_complete_bars(
    bars: Iterable[dict[str, Any]],
    *,
    base_timeframe: str,
    target_timeframe: str,
) -> list[dict[str, Any]]:
    """Aggregate only buckets containing every expected base bar."""
    base_seconds = timeframe_seconds(base_timeframe)
    target_seconds = timeframe_seconds(target_timeframe)
    if target_seconds < base_seconds or target_seconds % base_seconds != 0:
        raise ValueError(
            f"target timeframe {target_timeframe!r} must be an integer multiple "
            f"of base timeframe {base_timeframe!r}"
        )
    source = list(bars)
    if target_seconds == base_seconds:
        return list(source)
    expected = target_seconds // base_seconds
    buckets: dict[int, list[dict[str, Any]]] = {}
    for bar in source:
        timestamp = int(bar["time"])
        bucket_start = timestamp - timestamp % target_seconds
        buckets.setdefault(bucket_start, []).append(bar)
    result: list[dict[str, Any]] = []
    for bucket_start in sorted(buckets):
        rows = sorted(buckets[bucket_start], key=lambda row: int(row["time"]))
        expected_times = [bucket_start + offset * base_seconds for offset in range(expected)]
        if [int(row["time"]) for row in rows] != expected_times:
            continue
        result.append({
            "time": bucket_start,
            "open": float(rows[0]["open"]),
            "high": max(float(row["high"]) for row in rows),
            "low": min(float(row["low"]) for row in rows),
            "close": float(rows[-1]["close"]),
            "volume": sum(float(row.get("volume", 0.0)) for row in rows),
            "interval": target_timeframe,
        })
    return result


__all__ = ["resample_complete_bars", "timeframe_seconds"]
