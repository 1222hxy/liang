from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN
from typing import Any


@dataclass(frozen=True)
class SymbolRules:
    symbol: str
    tick_size: Decimal
    step_size: Decimal
    min_notional: Decimal

    @classmethod
    def from_exchange_info(cls, payload: dict[str, Any]) -> "SymbolRules":
        symbols = payload.get("symbols") or []
        if not symbols:
            raise ValueError("exchangeInfo payload has no symbols")
        symbol = symbols[0]
        filters = {item["filterType"]: item for item in symbol.get("filters", [])}

        price_filter = filters.get("PRICE_FILTER")
        lot_size = filters.get("LOT_SIZE")
        notional = filters.get("MIN_NOTIONAL") or filters.get("NOTIONAL")
        if not price_filter or not lot_size or not notional:
            raise ValueError("exchangeInfo is missing PRICE_FILTER, LOT_SIZE, or notional filter")

        min_notional = notional.get("minNotional") or notional.get("notional")
        return cls(
            symbol=symbol["symbol"],
            tick_size=Decimal(price_filter["tickSize"]),
            step_size=Decimal(lot_size["stepSize"]),
            min_notional=Decimal(min_notional),
        )

    def quantize_price(self, price: float | Decimal) -> Decimal:
        return _floor_to_step(Decimal(str(price)), self.tick_size)

    def quantize_quantity(self, quantity: float | Decimal) -> Decimal:
        return _floor_to_step(Decimal(str(quantity)), self.step_size)

    def validate_notional(self, price: float | Decimal, quantity: float | Decimal) -> bool:
        return Decimal(str(price)) * Decimal(str(quantity)) >= self.min_notional


def _floor_to_step(value: Decimal, step: Decimal) -> Decimal:
    if step <= 0:
        raise ValueError("step must be positive")
    units = (value / step).to_integral_value(rounding=ROUND_DOWN)
    return units * step
