"""Pre-order risk checks for the imperative runtime.

The risk engine runs after an order receives local ids and a SUBMITTED event,
but before it is accepted, assigned latency, or exposed to the matcher. It is a
small protocol on purpose: backtests use the deterministic implementation here,
while demo/live adapters can provide stricter venue-aware policies later.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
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
        marks: Mapping[str, float] | None,
        pending_position_deltas: Mapping[str, float],
        active_symbols: Collection[str] | None = None,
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
        marks: Mapping[str, float] | None = None,
        pending_position_deltas: Mapping[str, float] | None = None,
        active_symbols: Collection[str] | None = None,
    ) -> RiskDecision:
        reason = validate_order_intent(
            intent,
            symbol=symbol,
            capabilities=BAR_ORDER_CAPABILITIES,
        )
        if reason:
            return RiskDecision(False, reason)

        normalized_symbol = str(symbol).upper()
        normalized_active = (
            None
            if active_symbols is None
            else {str(item).upper() for item in active_symbols}
        )
        if (
            normalized_active is not None
            and normalized_symbol not in normalized_active
            and not _only_reduces_existing_exposure(
                intent,
                account=account,
                symbol=normalized_symbol,
                pending_position_deltas=pending_position_deltas or {},
            )
        ):
            return RiskDecision(False, "symbol-not-active")

        leverage = account.leverage if intent.leverage is None else intent.leverage
        if not is_positive_finite(leverage):
            return RiskDecision(False, "invalid-leverage")
        if leverage > self.max_leverage:
            return RiskDecision(False, "max-leverage-exceeded")

        if self.max_open_orders is not None and open_order_count >= self.max_open_orders:
            return RiskDecision(False, "max-open-orders-exceeded")

        runtime_valued = reference_price is not None
        if runtime_valued and not is_positive_finite(reference_price):
            return RiskDecision(False, "reference-price-unavailable")
        price = notional_reference_price(intent, reference_price)
        if price is None:
            # Direct gateway unit/integration harnesses may intentionally omit a
            # market snapshot. Runtime adapters always pass an explicit value.
            return RiskDecision(True)
        notional = float(intent.quantity) * price
        if not math.isfinite(notional):
            return RiskDecision(False, "invalid-order-notional")
        if self.max_order_notional is not None:
            if notional > self.max_order_notional:
                return RiskDecision(False, "max-order-notional-exceeded")

        if intent.reduce_only or intent.close_position:
            return RiskDecision(True)

        current_marks = {
            str(item).upper(): float(mark)
            for item, mark in (marks or {}).items()
        }
        if normalized_symbol not in current_marks:
            current_marks[normalized_symbol] = float(reference_price or price)

        baseline_quantities = _position_quantities(account, normalized_symbol)
        for item, delta in (pending_position_deltas or {}).items():
            key = str(item).upper()
            baseline_quantities[key] = baseline_quantities.get(key, 0.0) + float(delta)
        final_quantities = dict(baseline_quantities)
        signed_order_quantity = float(intent.quantity) * (
            1.0 if intent.side == "BUY" else -1.0
        )
        final_quantities[normalized_symbol] = (
            final_quantities.get(normalized_symbol, 0.0) + signed_order_quantity
        )

        valued_symbols = {
            item
            for item, quantity in baseline_quantities.items()
            if abs(quantity) > 1e-12
        } | {
            item
            for item, quantity in final_quantities.items()
            if abs(quantity) > 1e-12
        }
        if any(
            item not in current_marks or not is_positive_finite(current_marks[item])
            for item in valued_symbols
        ):
            return RiskDecision(False, "mark-price-unavailable")

        baseline_symbol_notional = (
            abs(baseline_quantities.get(normalized_symbol, 0.0))
            * current_marks[normalized_symbol]
        )
        final_symbol_notional = (
            abs(final_quantities.get(normalized_symbol, 0.0))
            * current_marks[normalized_symbol]
        )
        baseline_total_notional = _gross_notional(
            baseline_quantities, current_marks
        )
        final_total_notional = _gross_notional(final_quantities, current_marks)
        tolerance = 1e-12

        if (
            self.max_symbol_notional is not None
            and final_symbol_notional > baseline_symbol_notional + tolerance
            and final_symbol_notional > self.max_symbol_notional + tolerance
        ):
            return RiskDecision(False, "max-symbol-notional-exceeded")
        if (
            self.max_total_notional is not None
            and final_total_notional > baseline_total_notional + tolerance
            and final_total_notional > self.max_total_notional + tolerance
        ):
            return RiskDecision(False, "max-total-notional-exceeded")

        has_mark_snapshot = runtime_valued or marks is not None
        if (
            has_mark_snapshot
            and final_total_notional > baseline_total_notional + tolerance
        ):
            try:
                equity = account.equity(current_marks)
            except (KeyError, TypeError, ValueError):
                return RiskDecision(False, "mark-price-unavailable")
            exposure_limit = (
                max(float(equity), 0.0)
                * max(float(account.max_total_exposure), 0.0)
            )
            if final_total_notional > exposure_limit + tolerance:
                return RiskDecision(False, "max-total-exposure-exceeded")

        return RiskDecision(True)


def _position_quantities(
    account: FuturesAccount,
    symbol: str,
) -> dict[str, float]:
    if account.multi_symbol_mode:
        return {
            str(item).upper(): float(position.quantity)
            for item, position in account.positions.items()
        }
    position = account.position
    return {symbol: float(position.quantity)} if position is not None else {}


def _gross_notional(
    quantities: Mapping[str, float],
    marks: Mapping[str, float],
) -> float:
    return sum(
        abs(float(quantity)) * float(marks[symbol])
        for symbol, quantity in quantities.items()
        if abs(float(quantity)) > 1e-12
    )


def _only_reduces_existing_exposure(
    intent: OrderIntent,
    *,
    account: FuturesAccount,
    symbol: str,
    pending_position_deltas: Mapping[str, float],
) -> bool:
    """True when the order moves toward zero without crossing through it."""
    if intent.reduce_only or intent.close_position:
        return True
    quantities = _position_quantities(account, symbol)
    baseline = quantities.get(symbol, 0.0)
    baseline += sum(
        float(delta)
        for item, delta in pending_position_deltas.items()
        if str(item).upper() == symbol
    )
    quantity = float(intent.quantity or 0.0)
    delta = quantity if intent.side == "BUY" else -quantity
    tolerance = 1e-12
    return (
        abs(baseline) > tolerance
        and baseline * delta < 0
        and abs(delta) <= abs(baseline) + tolerance
    )


__all__ = ["BacktestRiskEngine", "RiskDecision", "RiskEngine"]
