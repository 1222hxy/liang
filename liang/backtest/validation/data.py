"""Shared bar-input helpers for single- and multi-symbol validation.

Validation experiments operate on a clock, not on an arbitrary symbol's row
offset.  A plain list keeps the historical behavior exactly.  A multi-symbol
mapping uses the sorted union timeline produced by :func:`align_bars`, so a
fold or start-date shift always applies the same clock range to every symbol.
"""

from __future__ import annotations

from typing import Any, TypeAlias

from ..engine.runtime.alignment import align_bars

Bar = dict[str, Any]
BarsBySymbol = dict[str, list[Bar]]
BarsInput: TypeAlias = list[Bar] | BarsBySymbol


def normalize_bars_input(bars: BarsInput) -> BarsInput:
    """Normalize mapping keys/order and collapse a one-symbol mapping.

    Collapsing ``{"BTCUSDT": rows}`` to ``rows`` is deliberate: it guarantees
    that callers using the additive dict input get the byte-for-byte same
    validation result as the long-standing list input.
    """
    if not isinstance(bars, dict):
        return bars

    normalized: BarsBySymbol = {}
    for raw_symbol, rows in bars.items():
        symbol = str(raw_symbol).strip().upper()
        if not symbol:
            raise ValueError("bar symbol cannot be empty")
        if symbol in normalized:
            raise ValueError(f"duplicate bar symbol after normalization: {symbol}")
        normalized[symbol] = sorted(rows, key=lambda row: int(row["time"]))

    if len(normalized) == 1:
        return next(iter(normalized.values()))
    return {symbol: normalized[symbol] for symbol in sorted(normalized)}


def clock_timeline(bars: BarsInput) -> tuple[int, ...]:
    """Return the validation clock for ``bars``.

    Lists intentionally retain their positional order for legacy parity.
    Multi-symbol mappings use the causal union clock shared with the runtime.
    """
    if isinstance(bars, dict):
        return align_bars(bars).timeline
    return tuple(int(row["time"]) for row in bars)


def clock_length(bars: BarsInput) -> int:
    return len(clock_timeline(bars))


def slice_on_clock(
    bars: BarsInput,
    start: int,
    end: int,
    *,
    timeline: tuple[int, ...] | None = None,
) -> BarsInput:
    """Slice ``[start, end)`` on the common clock, synchronously by symbol."""
    timeline = clock_timeline(bars) if timeline is None else timeline
    if start < 0 or end < start or end > len(timeline):
        raise IndexError(
            f"clock slice [{start}, {end}) is outside timeline length {len(timeline)}"
        )
    if not isinstance(bars, dict):
        return bars[start:end]
    if start == end:
        return {symbol: [] for symbol in bars}

    start_time = timeline[start]
    end_time = timeline[end - 1]
    return {
        symbol: [
            row
            for row in rows
            if start_time <= int(row["time"]) <= end_time
        ]
        for symbol, rows in bars.items()
    }


__all__ = [
    "Bar",
    "BarsBySymbol",
    "BarsInput",
    "clock_length",
    "clock_timeline",
    "normalize_bars_input",
    "slice_on_clock",
]
