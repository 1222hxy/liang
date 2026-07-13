"""Shared maintenance-margin and bar-level liquidation model."""

from __future__ import annotations

import math
from typing import Any, Iterable

from ..broker import CostModel
from .position import FuturesAccount


BUILTIN_LEVERAGE_BRACKETS: dict[str, list[dict[str, float | int]]] = {
    "BTCUSDT": [
        {"bracket": 1, "initialLeverage": 125, "notionalFloor": 0.0, "notionalCap": 50_000.0, "maintMarginRatio": 0.004, "cum": 0.0},
        {"bracket": 2, "initialLeverage": 100, "notionalFloor": 50_000.0, "notionalCap": 250_000.0, "maintMarginRatio": 0.005, "cum": 50.0},
        {"bracket": 3, "initialLeverage": 50, "notionalFloor": 250_000.0, "notionalCap": 1_000_000.0, "maintMarginRatio": 0.01, "cum": 1_300.0},
        {"bracket": 4, "initialLeverage": 20, "notionalFloor": 1_000_000.0, "notionalCap": 10_000_000.0, "maintMarginRatio": 0.025, "cum": 16_300.0},
        {"bracket": 5, "initialLeverage": 10, "notionalFloor": 10_000_000.0, "notionalCap": 20_000_000.0, "maintMarginRatio": 0.05, "cum": 266_300.0},
        {"bracket": 6, "initialLeverage": 5, "notionalFloor": 20_000_000.0, "notionalCap": float("inf"), "maintMarginRatio": 0.10, "cum": 1_266_300.0},
    ],
    "ETHUSDT": [
        {"bracket": 1, "initialLeverage": 125, "notionalFloor": 0.0, "notionalCap": 10_000.0, "maintMarginRatio": 0.004, "cum": 0.0},
        {"bracket": 2, "initialLeverage": 100, "notionalFloor": 10_000.0, "notionalCap": 100_000.0, "maintMarginRatio": 0.005, "cum": 10.0},
        {"bracket": 3, "initialLeverage": 50, "notionalFloor": 100_000.0, "notionalCap": 500_000.0, "maintMarginRatio": 0.01, "cum": 510.0},
        {"bracket": 4, "initialLeverage": 20, "notionalFloor": 500_000.0, "notionalCap": 1_000_000.0, "maintMarginRatio": 0.025, "cum": 8_010.0},
        {"bracket": 5, "initialLeverage": 10, "notionalFloor": 1_000_000.0, "notionalCap": 2_000_000.0, "maintMarginRatio": 0.05, "cum": 33_010.0},
        {"bracket": 6, "initialLeverage": 5, "notionalFloor": 2_000_000.0, "notionalCap": float("inf"), "maintMarginRatio": 0.10, "cum": 133_010.0},
    ],
}


def normalize_brackets(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized = [
        {
            "bracket": int(row.get("bracket", index + 1)),
            "initialLeverage": (
                None
                if row.get("initialLeverage") is None
                else int(row["initialLeverage"])
            ),
            "notionalFloor": float(row.get("notionalFloor", 0.0)),
            "notionalCap": float(row.get("notionalCap", float("inf"))),
            "maintMarginRatio": float(row.get("maintMarginRatio", 0.0)),
            "cum": float(row.get("cum", 0.0)),
        }
        for index, row in enumerate(rows)
    ]
    if not normalized:
        raise ValueError("at least one maintenance-margin bracket is required")
    normalized.sort(key=lambda row: row["notionalFloor"])
    previous_cap: float | None = None
    for index, row in enumerate(normalized):
        floor = row["notionalFloor"]
        cap = row["notionalCap"]
        ratio = row["maintMarginRatio"]
        if not math.isfinite(floor) or floor < 0:
            raise ValueError("bracket notionalFloor must be finite and non-negative")
        if math.isnan(cap) or cap <= floor:
            raise ValueError("bracket notionalCap must be greater than notionalFloor")
        if not math.isfinite(ratio) or not 0 <= ratio < 1:
            raise ValueError("bracket maintMarginRatio must be finite and less than 1")
        if (
            row["initialLeverage"] is not None
            and row["initialLeverage"] <= 0
        ):
            raise ValueError("bracket initialLeverage must be positive")
        if not math.isfinite(row["cum"]) or row["cum"] < 0:
            raise ValueError("bracket cum must be finite and non-negative")
        if index == 0 and floor != 0:
            raise ValueError("maintenance-margin brackets must start at notional 0")
        if previous_cap is not None and not math.isclose(
            floor, previous_cap, rel_tol=0.0, abs_tol=1e-9
        ):
            raise ValueError("maintenance-margin brackets must be contiguous")
        previous_cap = cap
    return normalized


class MarkPriceSchedule:
    def __init__(self, bars: Iterable[dict[str, Any]] = ()) -> None:
        self._bars = {int(row["time"]): row for row in bars}
        self._bar_count = 0
        self._fallback_bar_count = 0

    def at(self, ordinary_bar: dict[str, Any]) -> dict[str, float]:
        self._bar_count += 1
        row = self._bars.get(int(ordinary_bar["time"]))
        if row is None:
            self._fallback_bar_count += 1
            return {
                "open": float(ordinary_bar["open"]),
                "high": float(ordinary_bar["high"]),
                "low": float(ordinary_bar["low"]),
                "close": float(ordinary_bar["close"]),
            }
        return {
            "open": float(row["open"]),
            "high": float(row["high"]),
            "low": float(row["low"]),
            "close": float(row["close"]),
        }

    def audit(self) -> dict[str, int | float]:
        ratio = (
            self._fallback_bar_count / self._bar_count
            if self._bar_count else 0.0
        )
        return {
            "barCount": self._bar_count,
            "fallbackBarCount": self._fallback_bar_count,
            "fallbackRatio": ratio,
        }

    def snapshot(self) -> dict[str, int]:
        return {
            "barCount": self._bar_count,
            "fallbackBarCount": self._fallback_bar_count,
        }

    def restore(self, snapshot: dict[str, Any]) -> None:
        bar_count = snapshot.get("barCount")
        fallback_count = snapshot.get("fallbackBarCount")
        if (
            not isinstance(bar_count, int)
            or not isinstance(fallback_count, int)
            or bar_count < 0
            or fallback_count < 0
            or fallback_count > bar_count
        ):
            raise ValueError("invalid mark-price schedule checkpoint")
        self._bar_count = bar_count
        self._fallback_bar_count = fallback_count


def liquidate_if_needed(
    account: FuturesAccount,
    mark_bar: dict[str, float],
    *,
    time: int,
    index: int,
    cost: CostModel,
    insurance_fee_rate: float,
) -> dict[str, Any] | None:
    pos = account.position
    if pos is None:
        return None
    trigger = account.liquidation_price()
    if trigger is None:
        return None
    mark_open = float(mark_bar["open"])
    if pos.sign > 0:
        if float(mark_bar["low"]) > trigger:
            return None
        execution_price = mark_open if mark_open <= trigger else trigger
    else:
        if float(mark_bar["high"]) < trigger:
            return None
        execution_price = mark_open if mark_open >= trigger else trigger
    return account.liquidate(
        execution_price,
        time=time,
        index=index,
        taker_fee_rate=cost.taker_fee,
        insurance_fee_rate=insurance_fee_rate,
    )


__all__ = [
    "BUILTIN_LEVERAGE_BRACKETS",
    "MarkPriceSchedule",
    "liquidate_if_needed",
    "normalize_brackets",
]
