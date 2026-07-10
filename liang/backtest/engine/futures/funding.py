"""Shared historical-funding schedule and settlement helpers."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from typing import Any, Iterable

from .position import FuturesAccount


@dataclass(frozen=True, slots=True)
class FundingPoint:
    time: int
    rate: float
    mark_price: float | None = None


def _seconds(value: Any) -> int:
    timestamp = int(value)
    return timestamp // 1000 if abs(timestamp) >= 10_000_000_000 else timestamp


class FundingSchedule:
    """Normalized, ordered funding points shared by both bar runners."""

    def __init__(
        self,
        rates: Iterable[dict[str, Any]] = (),
        *,
        enabled: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self.enabled = bool(enabled)
        self.metadata = dict(metadata or {})
        merged: dict[int, FundingPoint] = {}
        for row in rates:
            point = FundingPoint(
                time=_seconds(row["fundingTime"]),
                rate=float(row["fundingRate"]),
                mark_price=(
                    float(row["markPrice"])
                    if row.get("markPrice") not in (None, "")
                    else None
                ),
            )
            merged[point.time] = point
        self.points = tuple(merged[key] for key in sorted(merged))
        self._times = tuple(point.time for point in self.points)
        if self.enabled and not self.points and not self.metadata:
            raise ValueError(
                "Funding is enabled but no historical rates or coverage metadata were supplied."
            )

    def rate_at(self, time: int) -> float:
        """Latest settled rate visible at ``time``; never exposes a future rate."""
        if not self.enabled or not self.points:
            return 0.0
        index = bisect_right(self._times, int(time)) - 1
        return self.points[index].rate if index >= 0 else 0.0

    def crossed(
        self,
        previous_open: int | None,
        current_open: int,
    ) -> tuple[tuple[FundingPoint, ...], tuple[FundingPoint, ...]]:
        """Return points before this open and exactly at this open separately."""
        if not self.enabled or previous_open is None:
            return (), ()
        left = bisect_right(self._times, int(previous_open))
        right = bisect_right(self._times, int(current_open))
        crossed = self.points[left:right]
        before = tuple(point for point in crossed if point.time < current_open)
        at_open = tuple(point for point in crossed if point.time == current_open)
        return before, at_open


def settle_funding_points(
    account: FuturesAccount,
    points: Iterable[FundingPoint],
    *,
    mark_price: float,
    symbol: str | None = None,
) -> list[dict[str, Any]]:
    """Settle each crossed point using its historical mark when available."""
    events: list[dict[str, Any]] = []
    for point in points:
        event = account.settle_funding(
            rate=point.rate,
            mark_price=point.mark_price if point.mark_price is not None else mark_price,
            time=point.time,
            symbol=symbol,
        )
        if event is not None:
            events.append(event)
    return events


__all__ = ["FundingPoint", "FundingSchedule", "settle_funding_points"]
