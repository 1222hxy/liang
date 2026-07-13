"""Shared semantic validation for ``OrderIntent``.

Backends may expose different execution capabilities, but basic command
meaning (side, quantity, price, TIF, position side, and conflict rules) must not
be reimplemented independently.  Each gateway supplies a small capability set
and keeps only venue/model-specific checks locally.
"""

from __future__ import annotations

from dataclasses import dataclass
import math

from .types import OrderIntent


CONDITIONAL_ORDER_TYPES = frozenset({
    "STOP",
    "STOP_MARKET",
    "TAKE_PROFIT",
    "TAKE_PROFIT_MARKET",
})
LIMIT_PRICE_ORDER_TYPES = frozenset({"LIMIT", "STOP", "TAKE_PROFIT"})
MARKET_EXECUTION_ORDER_TYPES = frozenset({
    "MARKET",
    "STOP_MARKET",
    "TAKE_PROFIT_MARKET",
    "TRAILING_STOP_MARKET",
})
RUNTIME_ORDER_TYPES = frozenset({
    "MARKET",
    "LIMIT",
    *CONDITIONAL_ORDER_TYPES,
})
BAR_ORDER_TYPES = frozenset({
    *RUNTIME_ORDER_TYPES,
    "TRAILING_STOP_MARKET",
})
RUNTIME_TIME_IN_FORCE = frozenset({"GTC", "IOC", "FOK", "GTX"})
RUNTIME_WORKING_TYPES = frozenset({"LAST_PRICE", "MARK_PRICE"})
RUNTIME_POSITION_SIDES = frozenset({"BOTH", "LONG", "SHORT"})
RUNTIME_MARGIN_MODES = frozenset({"isolated", "cross"})


@dataclass(frozen=True)
class OrderValidationCapabilities:
    """The intentional differences that remain after common validation."""

    order_types: frozenset[str] = RUNTIME_ORDER_TYPES
    time_in_force: frozenset[str] = RUNTIME_TIME_IN_FORCE
    working_types: frozenset[str] = RUNTIME_WORKING_TYPES
    position_sides: frozenset[str] = RUNTIME_POSITION_SIDES
    margin_modes: frozenset[str] = RUNTIME_MARGIN_MODES
    allow_quote_order_qty: bool = False
    allow_close_position_without_quantity: bool = False


BAR_ORDER_CAPABILITIES = OrderValidationCapabilities(order_types=BAR_ORDER_TYPES)
L1_ORDER_CAPABILITIES = OrderValidationCapabilities()
LIVE_ORDER_CAPABILITIES = OrderValidationCapabilities(
    order_types=frozenset({"MARKET", "LIMIT"}),
    allow_close_position_without_quantity=True,
)


def validate_order_intent(
    intent: OrderIntent,
    *,
    symbol: str,
    capabilities: OrderValidationCapabilities,
) -> str:
    """Return a stable rejection reason, or ``""`` when common checks pass."""
    expected_symbol = str(symbol).upper()
    intent_symbol = str(intent.symbol).upper()
    side = str(intent.side).upper()
    order_type = str(intent.type or "MARKET").upper()
    tif = (
        str(intent.time_in_force).upper()
        if intent.time_in_force is not None
        else None
    )
    working_type = str(intent.working_type or "LAST_PRICE").upper()
    position_side = str(intent.position_side or "BOTH").upper()
    margin_mode = (
        str(intent.margin_mode).lower()
        if intent.margin_mode is not None
        else None
    )
    post_only = bool(intent.post_only or tif == "GTX")

    if not expected_symbol or intent_symbol != expected_symbol:
        return "symbol-mismatch"
    if side not in {"BUY", "SELL"}:
        return "unsupported-side"
    if order_type not in capabilities.order_types:
        return "unsupported-type"

    if intent.quote_order_qty is not None and not capabilities.allow_quote_order_qty:
        return "quote-order-quantity-not-supported"
    if intent.quantity is None:
        if not (
            intent.close_position
            and capabilities.allow_close_position_without_quantity
        ):
            return "invalid-quantity"
    elif not is_positive_finite(intent.quantity):
        return "invalid-quantity"

    if order_type in LIMIT_PRICE_ORDER_TYPES and not is_positive_finite(intent.price):
        return "invalid-price"
    if intent.price is not None and not is_positive_finite(intent.price):
        return "invalid-price"

    if order_type in CONDITIONAL_ORDER_TYPES and not is_positive_finite(intent.trigger_price):
        return "invalid-trigger-price"
    if intent.trigger_price is not None and not is_positive_finite(intent.trigger_price):
        return "invalid-trigger-price"

    if order_type == "TRAILING_STOP_MARKET":
        if not is_positive_finite(intent.callback_rate):
            return "invalid-callback-rate"
        callback_rate = float(intent.callback_rate)
        if callback_rate < 0.1 or callback_rate > 10.0:
            return "invalid-callback-rate"
        if (
            intent.activation_price is not None
            and not is_positive_finite(intent.activation_price)
        ):
            return "invalid-activation-price"
    else:
        if intent.callback_rate is not None:
            return "callback-rate-requires-trailing-stop"
        if intent.activation_price is not None:
            return "activation-price-requires-trailing-stop"

    if tif is not None:
        if tif not in capabilities.time_in_force:
            return "unsupported-time-in-force"
        if order_type in MARKET_EXECUTION_ORDER_TYPES:
            return "market-time-in-force"

    if working_type not in capabilities.working_types:
        return "unsupported-working-type"
    if post_only and order_type not in LIMIT_PRICE_ORDER_TYPES:
        return "post-only-requires-limit"
    if post_only and tif in {"IOC", "FOK"}:
        return "post-only-immediate-tif"
    if intent.close_position and intent.reduce_only:
        return "close-position-reduce-only-conflict"

    if position_side not in capabilities.position_sides:
        return "unsupported-position-side"
    if (
        margin_mode is not None
        and margin_mode not in capabilities.margin_modes
    ):
        return "unsupported-margin-mode"
    if intent.leverage is not None and not is_positive_finite(intent.leverage):
        return "invalid-leverage"
    return ""


def is_positive_finite(value: float | None) -> bool:
    if value is None:
        return False
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return False
    return math.isfinite(numeric) and numeric > 0.0


def notional_reference_price(
    intent: OrderIntent,
    reference_price: float | None,
) -> float | None:
    candidates = tuple(
        float(candidate)
        for candidate in (
            intent.price,
            reference_price,
            intent.trigger_price,
            intent.activation_price,
        )
        if is_positive_finite(candidate)
    )
    if not candidates:
        return None

    order_type = str(intent.type or "MARKET").upper()
    side = str(intent.side).upper()
    # A BUY limit is an actual upper bound on execution price. SELL limits and
    # market-style conditionals have no equivalent upper bound on notional, so
    # use the largest currently known price/trigger instead of a favorable limit.
    if order_type in LIMIT_PRICE_ORDER_TYPES and side == "BUY":
        return float(intent.price)
    return max(candidates)


__all__ = [
    "BAR_ORDER_CAPABILITIES",
    "BAR_ORDER_TYPES",
    "CONDITIONAL_ORDER_TYPES",
    "L1_ORDER_CAPABILITIES",
    "LIMIT_PRICE_ORDER_TYPES",
    "LIVE_ORDER_CAPABILITIES",
    "MARKET_EXECUTION_ORDER_TYPES",
    "OrderValidationCapabilities",
    "RUNTIME_ORDER_TYPES",
    "RUNTIME_TIME_IN_FORCE",
    "is_positive_finite",
    "notional_reference_price",
    "validate_order_intent",
]
