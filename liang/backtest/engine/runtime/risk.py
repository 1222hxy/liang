"""Pre-order risk checks for the imperative runtime.

The risk engine runs after an order receives local ids and a SUBMITTED event,
but before it is accepted, assigned latency, or exposed to the matcher. It is a
small protocol on purpose: backtests use the deterministic implementation here,
while demo/live adapters can provide stricter venue-aware policies later.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import ClassVar, Protocol

from ..futures.position import FuturesAccount
from .types import OrderIntent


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

    _ORDER_TYPES: ClassVar[frozenset[str]] = frozenset({
        "MARKET",
        "LIMIT",
        "STOP",
        "STOP_MARKET",
        "TAKE_PROFIT",
        "TAKE_PROFIT_MARKET",
    })
    _LIMIT_TYPES: ClassVar[frozenset[str]] = frozenset({"LIMIT", "STOP", "TAKE_PROFIT"})
    _TRIGGER_TYPES: ClassVar[frozenset[str]] = frozenset({
        "STOP",
        "STOP_MARKET",
        "TAKE_PROFIT",
        "TAKE_PROFIT_MARKET",
    })
    _TIME_IN_FORCE: ClassVar[frozenset[str]] = frozenset({"GTC", "IOC", "FOK"})

    def evaluate(
        self,
        intent: OrderIntent,
        *,
        symbol: str,
        account: FuturesAccount,
        open_order_count: int,
        reference_price: float | None,
    ) -> RiskDecision:
        if not symbol or intent.symbol != symbol:
            return RiskDecision(False, "symbol-mismatch")

        side = str(intent.side).upper()
        if side not in {"BUY", "SELL"}:
            return RiskDecision(False, "unsupported-side")

        order_type = str(intent.type).upper()
        if order_type not in self._ORDER_TYPES:
            return RiskDecision(False, "unsupported-type")

        if not _positive_finite(intent.quantity):
            return RiskDecision(False, "invalid-quantity")

        if order_type in self._LIMIT_TYPES and not _positive_finite(intent.price):
            return RiskDecision(False, "invalid-price")
        if intent.price is not None and not _positive_finite(intent.price):
            return RiskDecision(False, "invalid-price")

        if order_type in self._TRIGGER_TYPES and not _positive_finite(intent.trigger_price):
            return RiskDecision(False, "invalid-trigger-price")
        if intent.trigger_price is not None and not _positive_finite(intent.trigger_price):
            return RiskDecision(False, "invalid-trigger-price")

        tif = (intent.time_in_force or "GTC").upper()
        if tif not in self._TIME_IN_FORCE:
            return RiskDecision(False, "unsupported-time-in-force")
        if order_type == "MARKET" and intent.time_in_force is not None:
            return RiskDecision(False, "market-time-in-force")

        if intent.post_only and order_type not in self._LIMIT_TYPES:
            return RiskDecision(False, "post-only-requires-limit")
        if intent.post_only and tif in {"IOC", "FOK"}:
            return RiskDecision(False, "post-only-immediate-tif")
        if intent.close_position and intent.reduce_only:
            return RiskDecision(False, "close-position-reduce-only-conflict")

        if intent.position_side not in {"BOTH", "LONG", "SHORT"}:
            return RiskDecision(False, "unsupported-position-side")
        if intent.margin_mode is not None and intent.margin_mode.lower() not in {"isolated", "cross"}:
            return RiskDecision(False, "unsupported-margin-mode")

        leverage = account.leverage if intent.leverage is None else intent.leverage
        if not _positive_finite(leverage):
            return RiskDecision(False, "invalid-leverage")
        if leverage > self.max_leverage:
            return RiskDecision(False, "max-leverage-exceeded")

        if self.max_open_orders is not None and open_order_count >= self.max_open_orders:
            return RiskDecision(False, "max-open-orders-exceeded")

        if self.max_order_notional is not None:
            price = _notional_price(intent, reference_price)
            if price is not None:
                notional = float(intent.quantity) * price
                if not math.isfinite(notional) or notional > self.max_order_notional:
                    return RiskDecision(False, "max-order-notional-exceeded")

        return RiskDecision(True)


def _notional_price(intent: OrderIntent, reference_price: float | None) -> float | None:
    for candidate in (intent.price, reference_price, intent.trigger_price):
        if _positive_finite(candidate):
            return float(candidate)
    return None


def _positive_finite(value: float | None) -> bool:
    if value is None:
        return False
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return False
    return math.isfinite(numeric) and numeric > 0.0


__all__ = ["BacktestRiskEngine", "RiskDecision", "RiskEngine"]
