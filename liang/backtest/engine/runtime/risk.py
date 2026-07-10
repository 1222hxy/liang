"""Pre-order risk checks for the imperative runtime.

The risk engine runs after an order receives local ids and a SUBMITTED event,
but before it is accepted, assigned latency, or exposed to the matcher. It is a
small protocol on purpose: backtests use the deterministic implementation here,
while demo/live adapters can provide stricter venue-aware policies later.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Protocol

from ..futures.position import FuturesAccount
from .types import OrderIntent
from .validation import (
    BAR_ORDER_CAPABILITIES,
    is_positive_finite,
    notional_reference_price,
    validate_order_intent,
)


@dataclass(frozen=True)
class RiskDecision:
    accepted: bool
    reason: str = ""


class RiskEngine(Protocol):
    def evaluate(
        self,
        intent: OrderIntent,
        *,
        symbol: str,
        account: FuturesAccount,
        open_order_count: int,
        reference_price: float | None,
    ) -> RiskDecision: ...


@dataclass(frozen=True)
class BacktestRiskEngine:
    """Deterministic static checks applied before an order is accepted."""

    max_leverage: float = 125.0
    max_open_orders: int | None = None
    max_order_notional: float | None = None
    max_symbol_notional: float | None = None
    max_total_notional: float | None = None

    def evaluate(
        self,
        intent: OrderIntent,
        *,
        symbol: str,
        account: FuturesAccount,
        open_order_count: int,
        reference_price: float | None,
    ) -> RiskDecision:
        reason = validate_order_intent(
            intent,
            symbol=symbol,
            capabilities=BAR_ORDER_CAPABILITIES,
        )
        if reason:
            return RiskDecision(False, reason)

        leverage = account.leverage if intent.leverage is None else intent.leverage
        if not is_positive_finite(leverage):
            return RiskDecision(False, "invalid-leverage")
        if leverage > self.max_leverage:
            return RiskDecision(False, "max-leverage-exceeded")

        if self.max_open_orders is not None and open_order_count >= self.max_open_orders:
            return RiskDecision(False, "max-open-orders-exceeded")

        price = notional_reference_price(intent, reference_price)
        if price is not None:
            notional = float(intent.quantity) * price
            if self.max_order_notional is not None:
                if not math.isfinite(notional) or notional > self.max_order_notional:
                    return RiskDecision(False, "max-order-notional-exceeded")
            position = account.get_position(symbol)
            symbol_notional = (
                abs(position.quantity) * price if position is not None else 0.0
            ) + notional
            if (
                self.max_symbol_notional is not None
                and symbol_notional > self.max_symbol_notional
            ):
                return RiskDecision(False, "max-symbol-notional-exceeded")
            total_notional = sum(
                abs(item.quantity) * item.entry_price
                for item in account.positions.values()
            ) + notional
            if (
                self.max_total_notional is not None
                and total_notional > self.max_total_notional
            ):
                return RiskDecision(False, "max-total-notional-exceeded")

        return RiskDecision(True)


__all__ = ["BacktestRiskEngine", "RiskDecision", "RiskEngine"]
