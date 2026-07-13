"""Pre-order risk checks for the imperative runtime.

The risk engine runs after an order receives local ids and a SUBMITTED event,
but before it is accepted, assigned latency, or exposed to the matcher. It is a
small protocol on purpose: backtests use the deterministic implementation here,
while demo/live adapters can provide stricter venue-aware policies later.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
import math
from typing import Protocol

from ..futures.position import FuturesAccount
from .types import AccountView, OrderIntent, OrderView, PositionView
from .validation import (
    BAR_ORDER_CAPABILITIES,
    LIVE_ORDER_CAPABILITIES,
    is_positive_finite,
    notional_reference_price,
    validate_order_intent,
)


@dataclass(frozen=True)
class RiskDecision:
    accepted: bool
    reason: str = ""
    approved_quantity: float | None = None
    canonical_decision: object | None = None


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
        pending_position_deltas: Mapping[str, Sequence[float]],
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
    allow_short: bool = True

    def evaluate(
        self,
        intent: OrderIntent,
        *,
        symbol: str,
        account: FuturesAccount,
        open_order_count: int,
        reference_price: float | None,
        marks: Mapping[str, float] | None = None,
        pending_position_deltas: Mapping[str, Sequence[float]] | None = None,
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

        if intent.reduce_only or intent.close_position:
            return RiskDecision(True)

        position_quantities = _position_quantities(account, normalized_symbol)
        pending = {
            str(item).upper(): tuple(float(delta) for delta in deltas)
            for item, deltas in (pending_position_deltas or {}).items()
        }
        if not self.allow_short and intent.side == "SELL":
            available = float(position_quantities.get(normalized_symbol, 0.0))
            available += sum(
                min(float(delta), 0.0)
                for delta in pending.get(normalized_symbol, ())
            )
            if float(intent.quantity) > available + 1e-12:
                return RiskDecision(False, "spot-short-not-allowed")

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

        current_marks = {
            str(item).upper(): float(mark)
            for item, mark in (marks or {}).items()
        }
        current_marks[normalized_symbol] = max(
            current_marks.get(normalized_symbol, 0.0),
            float(reference_price or 0.0),
            float(price),
        )

        signed_order_quantity = float(intent.quantity) * (
            1.0 if intent.side == "BUY" else -1.0
        )

        valued_symbols = set(position_quantities) | set(pending) | {normalized_symbol}
        if any(
            item not in current_marks or not is_positive_finite(current_marks[item])
            for item in valued_symbols
        ):
            return RiskDecision(False, "mark-price-unavailable")

        baseline_notionals = _worst_case_notionals(
            position_quantities, pending, current_marks
        )
        candidate_pending = dict(pending)
        candidate_pending[normalized_symbol] = (
            *candidate_pending.get(normalized_symbol, ()),
            signed_order_quantity,
        )
        final_notionals = _worst_case_notionals(
            position_quantities, candidate_pending, current_marks
        )
        baseline_symbol_notional = baseline_notionals.get(normalized_symbol, 0.0)
        final_symbol_notional = final_notionals.get(normalized_symbol, 0.0)
        baseline_total_notional = sum(baseline_notionals.values())
        final_total_notional = sum(final_notionals.values())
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
        symbol_risk_increased = (
            final_symbol_notional > baseline_symbol_notional + tolerance
        )
        total_risk_increased = (
            final_total_notional > baseline_total_notional + tolerance
        )
        if symbol_risk_increased:
            brackets = account.maintenance_brackets_for(normalized_symbol)
            if (
                account.multi_symbol_mode
                and account.maintenance_model_enabled
                and not brackets
            ):
                return RiskDecision(False, "maintenance-brackets-unavailable")
            maximum_leverage = account.max_initial_leverage(
                final_symbol_notional,
                normalized_symbol,
            )
            if (
                maximum_leverage is not None
                and float(leverage) > maximum_leverage + tolerance
            ):
                return RiskDecision(False, "leverage-bracket-exceeded")
        if has_mark_snapshot and (symbol_risk_increased or total_risk_increased):
            try:
                equity = account.equity(current_marks)
            except (KeyError, TypeError, ValueError):
                return RiskDecision(False, "mark-price-unavailable")
            symbol_limit = (
                max(float(equity), 0.0)
                * max(float(account.max_position_fraction), 0.0)
            )
            if (
                symbol_risk_increased
                and final_symbol_notional > symbol_limit + tolerance
            ):
                return RiskDecision(False, "max-position-fraction-exceeded")
            exposure_limit = (
                max(float(equity), 0.0)
                * max(float(account.max_total_exposure), 0.0)
            )
            if total_risk_increased and final_total_notional > exposure_limit + tolerance:
                return RiskDecision(False, "max-total-exposure-exceeded")
            if not account.is_spot:
                required_initial_margin = 0.0
                for item, item_notional in final_notionals.items():
                    item_leverage = (
                        float(leverage)
                        if item == normalized_symbol
                        else float(account.leverage_for(item))
                    )
                    if not is_positive_finite(item_leverage):
                        return RiskDecision(False, "invalid-leverage")
                    required_initial_margin += item_notional / item_leverage
                if required_initial_margin > max(float(equity), 0.0) + tolerance:
                    return RiskDecision(False, "insufficient-initial-margin")

        return RiskDecision(True)


@dataclass(frozen=True)
class LiveRiskEngine:
    """Snapshot-based pre-trade risk used by demo/live order gateways."""

    max_leverage: float = 125.0
    max_open_orders: int | None = 100
    max_order_notional: float | None = None
    max_position_fraction: float | None = None
    max_total_exposure: float | None = None
    require_snapshot: bool = False

    def evaluate(
        self,
        intent: OrderIntent,
        *,
        symbol: str,
        account: AccountView | None,
        positions: Sequence[PositionView],
        open_orders: Sequence[OrderView],
        reference_price: float | None,
        configured_leverage: float,
    ) -> RiskDecision:
        reason = validate_order_intent(
            intent,
            symbol=symbol,
            capabilities=LIVE_ORDER_CAPABILITIES,
        )
        if reason:
            return RiskDecision(False, reason)
        if intent.reduce_only or intent.close_position:
            return RiskDecision(True)
        if self.require_snapshot and account is None:
            return RiskDecision(False, "risk-snapshot-unavailable")
        if not is_positive_finite(configured_leverage):
            return RiskDecision(False, "invalid-leverage")
        if configured_leverage > self.max_leverage:
            return RiskDecision(False, "max-leverage-exceeded")
        if (
            intent.leverage is not None
            and abs(float(intent.leverage) - configured_leverage) > 1e-12
        ):
            return RiskDecision(False, "leverage-mismatch")
        if self.max_open_orders is not None and len(open_orders) >= self.max_open_orders:
            return RiskDecision(False, "max-open-orders-exceeded")

        if (
            self.max_order_notional is None
            and self.max_position_fraction is None
            and self.max_total_exposure is None
        ):
            return RiskDecision(True)

        price = notional_reference_price(intent, reference_price)
        if price is None:
            return RiskDecision(False, "reference-price-unavailable")
        quantity = float(intent.quantity or 0.0)
        order_notional = quantity * price
        if not math.isfinite(order_notional):
            return RiskDecision(False, "invalid-order-notional")
        if (
            self.max_order_notional is not None
            and order_notional > self.max_order_notional
        ):
            return RiskDecision(False, "max-order-notional-exceeded")

        if self.max_position_fraction is None and self.max_total_exposure is None:
            return RiskDecision(True)
        if account is None or not is_positive_finite(account.equity):
            return RiskDecision(False, "risk-snapshot-unavailable")

        quantities = {
            str(position.symbol).upper(): float(position.qty)
            for position in positions
        }
        marks = {
            str(position.symbol).upper(): float(position.mark_price)
            for position in positions
            if is_positive_finite(position.mark_price)
        }
        normalized_symbol = str(symbol).upper()
        marks[normalized_symbol] = max(
            marks.get(normalized_symbol, 0.0),
            float(reference_price or 0.0),
            float(price),
        )
        pending: dict[str, list[float]] = {}
        for order in open_orders:
            if order.reduce_only or order.close_position:
                continue
            remaining = max(float(order.orig_qty) - float(order.executed_qty), 0.0)
            delta = remaining if order.side == "BUY" else -remaining
            pending.setdefault(str(order.symbol).upper(), []).append(delta)
        candidate_delta = quantity if intent.side == "BUY" else -quantity
        pending.setdefault(normalized_symbol, []).append(candidate_delta)
        if any(item not in marks for item in set(quantities) | set(pending)):
            return RiskDecision(False, "mark-price-unavailable")
        notionals = _worst_case_notionals(quantities, pending, marks)
        tolerance = 1e-12
        if (
            self.max_position_fraction is not None
            and notionals.get(normalized_symbol, 0.0)
            > float(account.equity) * self.max_position_fraction + tolerance
        ):
            return RiskDecision(False, "max-position-fraction-exceeded")
        if (
            self.max_total_exposure is not None
            and sum(notionals.values())
            > float(account.equity) * self.max_total_exposure + tolerance
        ):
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


def _worst_case_notionals(
    quantities: Mapping[str, float],
    pending_position_deltas: Mapping[str, Sequence[float]],
    marks: Mapping[str, float],
) -> dict[str, float]:
    """Maximum notional reachable when each pending order may fill independently."""
    result: dict[str, float] = {}
    for symbol in set(quantities) | set(pending_position_deltas):
        current = float(quantities.get(symbol, 0.0))
        deltas = pending_position_deltas.get(symbol, ())
        lower = current + sum(min(float(delta), 0.0) for delta in deltas)
        upper = current + sum(max(float(delta), 0.0) for delta in deltas)
        result[symbol] = max(abs(lower), abs(upper)) * float(marks[symbol])
    return result


def _only_reduces_existing_exposure(
    intent: OrderIntent,
    *,
    account: FuturesAccount,
    symbol: str,
    pending_position_deltas: Mapping[str, Sequence[float]],
) -> bool:
    """True when the order moves toward zero without crossing through it."""
    if intent.reduce_only or intent.close_position:
        return True
    quantities = _position_quantities(account, symbol)
    baseline = quantities.get(symbol, 0.0)
    baseline += sum(
        float(delta)
        for item, deltas in pending_position_deltas.items()
        if str(item).upper() == symbol
        for delta in deltas
    )
    quantity = float(intent.quantity or 0.0)
    delta = quantity if intent.side == "BUY" else -quantity
    tolerance = 1e-12
    return (
        abs(baseline) > tolerance
        and baseline * delta < 0
        and abs(delta) <= abs(baseline) + tolerance
    )


__all__ = ["BacktestRiskEngine", "LiveRiskEngine", "RiskDecision", "RiskEngine"]
