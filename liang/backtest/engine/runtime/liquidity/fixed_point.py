"""Deterministic tick/lot conversions for event-driven matching."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN
from typing import Any


def as_decimal(value: Any) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


@dataclass(frozen=True, slots=True)
class InstrumentPrecision:
    tick_size: Decimal
    lot_size: Decimal

    @classmethod
    def from_values(cls, tick_size: Any, lot_size: Any) -> "InstrumentPrecision":
        tick = as_decimal(tick_size)
        lot = as_decimal(lot_size)
        if tick <= 0 or lot <= 0:
            raise ValueError("tick_size and lot_size must be positive")
        return cls(tick_size=tick, lot_size=lot)

    def price_to_ticks(self, value: Any) -> int:
        units = as_decimal(value) / self.tick_size
        integral = units.to_integral_value(rounding=ROUND_DOWN)
        if units != integral:
            raise ValueError(f"price {value!r} is not aligned to tick size {self.tick_size}")
        return int(integral)

    def quantity_to_lots(self, value: Any) -> int:
        units = as_decimal(value) / self.lot_size
        return max(0, int(units.to_integral_value(rounding=ROUND_DOWN)))

    def ticks_to_decimal(self, ticks: int) -> Decimal:
        return self.tick_size * int(ticks)

    def lots_to_decimal(self, lots: int) -> Decimal:
        return self.lot_size * int(lots)


__all__ = ["InstrumentPrecision", "as_decimal"]
