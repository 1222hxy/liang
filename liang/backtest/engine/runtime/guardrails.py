"""Safety boundary around pluggable runtime policies.

The runtime intentionally accepts swappable matcher and latency implementations.
This module keeps those plugins from leaking bad values or exceptions into the
gateway's lifecycle/accounting code.
"""

from __future__ import annotations

import math
from typing import Any

from .latency import LatencyEngine
from .matching import BarMatcher, MatchDecision, MatchOutcome, MatchingStrategy
from .types import OrderIntent, OrderView


def causal_earliest_match_index(
    latency: LatencyEngine,
    *,
    submitted_bar_index: int,
    intent: OrderIntent,
) -> int:
    """Return a latency result clamped to the next-bar causality baseline."""
    baseline = submitted_bar_index + 1
    try:
        raw_index = latency.earliest_match_index(
            submitted_bar_index=submitted_bar_index,
            intent=intent,
        )
        earliest = int(raw_index)
    except Exception:
        return baseline
    return max(baseline, earliest)


def safe_match_decision(
    matcher: MatchingStrategy,
    *,
    view: OrderView,
    intent: OrderIntent,
    bar: dict[str, Any],
    bar_index: int,
    mark_bar: dict[str, Any] | None = None,
) -> MatchDecision:
    """Run a matcher and convert invalid plugin output into a reject decision."""
    try:
        if isinstance(matcher, BarMatcher):
            decision = matcher.evaluate(
                view,
                intent,
                bar,
                bar_index,
                mark_bar=mark_bar,
            )
        else:
            decision = matcher.evaluate(view, intent, bar, bar_index)
    except Exception as exc:  # defensive boundary for custom matchers
        return MatchDecision(MatchOutcome.REJECT, reject_reason=f"matcher-error:{type(exc).__name__}")

    if not isinstance(decision, MatchDecision):
        return MatchDecision(MatchOutcome.REJECT, reject_reason="matcher-invalid-decision")

    try:
        outcome = MatchOutcome(decision.outcome)
    except ValueError:
        return MatchDecision(MatchOutcome.REJECT, reject_reason="matcher-invalid-outcome")

    if outcome == MatchOutcome.FILL:
        if not _is_positive_finite(decision.fill_price):
            return MatchDecision(MatchOutcome.REJECT, reject_reason="matcher-invalid-fill-price")
        if decision.fill_quantity is not None and not _is_positive_finite(decision.fill_quantity):
            return MatchDecision(MatchOutcome.REJECT, reject_reason="matcher-invalid-fill-quantity")
        if decision.fill_phase not in {None, "open", "intrabar"}:
            return MatchDecision(MatchOutcome.REJECT, reject_reason="matcher-invalid-fill-phase")
    if (
        decision.trailing_watermark is not None
        and not _is_positive_finite(decision.trailing_watermark)
    ):
        return MatchDecision(
            MatchOutcome.REJECT,
            reject_reason="matcher-invalid-trailing-watermark",
        )

    return MatchDecision(
        outcome=outcome,
        fill_price=decision.fill_price,
        fill_quantity=decision.fill_quantity,
        is_maker=decision.is_maker,
        fill_phase=decision.fill_phase,
        triggered=decision.triggered,
        trailing_activated=decision.trailing_activated,
        trailing_watermark=decision.trailing_watermark,
        reject_reason=decision.reject_reason,
    )


def _is_positive_finite(value: float | None) -> bool:
    if value is None:
        return False
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return False
    return math.isfinite(numeric) and numeric > 0.0


__all__ = ["causal_earliest_match_index", "safe_match_decision"]
