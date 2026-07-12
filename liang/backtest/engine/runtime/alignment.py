"""Deterministic causal alignment for multi-symbol bar series."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from typing import Any, Mapping


@dataclass(frozen=True)
class StaleInterval:
    symbol: str
    start_time: int
    end_time: int


@dataclass(frozen=True)
class AlignedBars:
    timeline: tuple[int, ...]
    visible_indices: dict[str, tuple[int, ...]]
    stale: dict[str, tuple[bool, ...]]
    stale_intervals: tuple[StaleInterval, ...]


def align_bars(bars_by_symbol: Mapping[str, list[dict[str, Any]]]) -> AlignedBars:
    """Align bars to the sorted union of opens without exposing a future bar.

    ``visible_indices[symbol][clock_index]`` is the last source index whose open
    is at or before the clock point, or ``-1`` when the symbol has not started.
    A point is stale unless the symbol has a bar at that exact clock timestamp.
    """
    normalized: dict[str, list[dict[str, Any]]] = {}
    base_intervals: set[str] = set()
    for raw_symbol, rows in bars_by_symbol.items():
        symbol = str(raw_symbol).strip().upper()
        if not symbol:
            raise ValueError("bar symbol cannot be empty")
        if symbol in normalized:
            raise ValueError(f"duplicate bar symbol after normalization: {symbol}")
        ordered = sorted(rows, key=lambda row: int(row["time"]))
        times = [int(row["time"]) for row in ordered]
        if len(times) != len(set(times)):
            raise ValueError(f"duplicate bar timestamp for {symbol}")
        symbol_intervals = {
            str(row.get("interval") or "").strip().lower()
            for row in ordered
            if str(row.get("interval") or "").strip()
        }
        if len(symbol_intervals) > 1:
            raise ValueError(f"bars for {symbol} contain multiple base intervals")
        base_intervals.update(symbol_intervals)
        normalized[symbol] = ordered
    if len(base_intervals) > 1:
        values = ", ".join(sorted(base_intervals))
        raise ValueError(
            f"multi-symbol bars must use one base interval; received {values}"
        )

    timeline = tuple(sorted({
        int(row["time"])
        for rows in normalized.values()
        for row in rows
    }))
    visible: dict[str, tuple[int, ...]] = {}
    stale: dict[str, tuple[bool, ...]] = {}
    intervals: list[StaleInterval] = []
    for symbol in sorted(normalized):
        times = [int(row["time"]) for row in normalized[symbol]]
        exact = set(times)
        indices = tuple(bisect_right(times, clock) - 1 for clock in timeline)
        flags = tuple(clock not in exact for clock in timeline)
        visible[symbol] = indices
        stale[symbol] = flags
        start: int | None = None
        end = 0
        for clock, is_stale in zip(timeline, flags):
            if is_stale and start is None:
                start = clock
            if is_stale:
                end = clock
            elif start is not None:
                intervals.append(StaleInterval(symbol, start, end))
                start = None
        if start is not None:
            intervals.append(StaleInterval(symbol, start, end))

    return AlignedBars(
        timeline=timeline,
        visible_indices=visible,
        stale=stale,
        stale_intervals=tuple(intervals),
    )


__all__ = ["AlignedBars", "StaleInterval", "align_bars"]
