"""Pluggable matching strategy — how a resting/queued order meets a bar.

The gateway owns order *state* (the lifecycle state machine, the account legs,
the audit trail); the matcher owns the *decision* of whether an order fills
this bar, at what price, and how much. Splitting them keeps the gateway a thin
state driver and lets a future tick/REST reconcile matcher swap in for the live
adapter without the gateway changing.

``BarMatcher`` is the default bar-level price/quantity matcher. It adds two
things the old code lacked:
  * conditional orders (STOP_MARKET / TAKE_PROFIT_MARKET / STOP / TAKE_PROFIT),
  * mark-price trailing stops with deterministic prior-watermark semantics,
  * participation-limited partial fills (PARTIALLY_FILLED over several bars).

Order latency is handled by ``runtime.latency`` before the gateway calls the
matcher, so matching policies stay focused on execution semantics.

Trigger direction is inferred from order type + side, not an extra field. A
STOP fires when price runs *against* the side (a SELL stop fires on a dip below
the trigger); a TAKE_PROFIT fires when price runs *with* the side (a SELL TP
fires on a rally above the trigger). This matches Binance futures semantics, so
the same ``OrderIntent`` reaches a live adapter unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Protocol

from .types import OrderIntent, OrderStatus, OrderView


MARKET_FILL_POLICIES = frozenset({"bar_participation", "unlimited_fast"})


class MatchOutcome(str, Enum):
    """What the matcher decided for one order against one bar."""

    SKIP = "SKIP"            # not triggered / no matcher action this bar
    REST = "REST"            # stay/transition to WORKING; no fill this bar
    FILL = "FILL"            # fill (fully or partially) at fill_price
    REJECT = "REJECT"        # hard reject (post-only-would-take, bad limit, ...)
    EXPIRE = "EXPIRE"        # IOC remainder or unfilled FOK - terminal EXPIRED


@dataclass
class MatchDecision:
    """The matcher's verdict for one order on one bar.

    ``fill_quantity`` is ``None`` for a full fill of whatever remains; a positive
    float for a partial fill this bar. ``is_maker`` is a hint the gateway passes
    to the broker (resting limits maker, triggered/market orders taker).
    """

    outcome: MatchOutcome
    fill_price: float | None = None
    fill_quantity: float | None = None
    is_maker: bool = False
    triggered: bool = False
    trailing_activated: bool | None = None
    trailing_watermark: float | None = None
    reject_reason: str = ""
    fill_phase: str | None = None


@dataclass
class BarLiquidityBudget:
    """Shared executable quantity for every order competing in one bar."""

    total: float
    remaining: float

    @classmethod
    def from_volume(cls, volume: float, participation: float) -> "BarLiquidityBudget":
        total = max(float(volume), 0.0) * min(max(float(participation), 0.0), 1.0)
        return cls(total=total, remaining=total)

    def consume(self, requested: float) -> float:
        quantity = min(max(float(requested), 0.0), self.remaining)
        self.remaining = max(self.remaining - quantity, 0.0)
        return quantity

    def refund(self, quantity: float) -> None:
        self.remaining = min(
            self.total,
            self.remaining + max(float(quantity), 0.0),
        )


class MatchingStrategy(Protocol):
    """Decide how one order meets one bar - the swappable matching policy.

    The gateway calls this once per eligible active order per bar. It is
    stateless w.r.t. the account (it never mutates anything); it only reads the
    order's current ``view``/``intent`` and the bar.
    """

    def evaluate(
        self,
        view: OrderView,
        intent: OrderIntent,
        bar: dict[str, Any],
        bar_index: int,
    ) -> MatchDecision: ...


_LIMIT_TYPES = frozenset({"LIMIT"})
_STOP_MARKET_TYPES = frozenset({"STOP_MARKET", "TAKE_PROFIT_MARKET"})
_STOP_LIMIT_TYPES = frozenset({"STOP", "TAKE_PROFIT"})
_TRAILING_MARKET_TYPES = frozenset({"TRAILING_STOP_MARKET"})


def _triggered(otype: str, side: str, trigger: float | None, high: float, low: float) -> bool:
    """Did this bar's range hit the trigger, in the direction the type implies?

    STOP fires adverse (SELL stop on a dip, BUY stop on a rally); TAKE_PROFIT
    fires favourable (SELL TP on a rally, BUY TP on a dip). A ``None`` trigger
    never fires (the gateway rejects trigger-less conditionals up front).
    """
    if trigger is None:
        return False
    if otype in ("STOP", "STOP_MARKET"):
        return (low <= trigger) if side == "SELL" else (high >= trigger)
    # TAKE_PROFIT / TAKE_PROFIT_MARKET
    return (high >= trigger) if side == "SELL" else (low <= trigger)


def _crosses(side: str, limit_price: float, ref: float) -> bool:
    """Would a buy limit fill at or below ref (sell at or above)?"""
    return ref <= limit_price if side == "BUY" else ref >= limit_price


def _crosses_intrabar(side: str, limit_price: float, high: float, low: float) -> bool:
    return low <= limit_price if side == "BUY" else high >= limit_price


def _conditional_market_fill_price(
    otype: str,
    side: str,
    trigger: float,
    open_price: float,
) -> float:
    """Use the open when a conditional market order gaps through its trigger."""
    if _triggered(otype, side, trigger, open_price, open_price):
        return open_price
    return trigger


@dataclass
class BarMatcher:
    """Default matching policy: bar-by-bar, with conditional and partial fills.

    ``max_participation`` caps each bar's fill to ``participation * bar_volume``
    so a large resting limit bleeds into the book over several bars instead of
    filling in one clip. ``1.0`` (default) means full fills - identical to the
    pre-matcher engine, so every existing backtest is byte-for-byte unchanged.
    Limit orders also compute their own per-order participation cap here. The
    gateway's shared bar budget applies to every executable order, including
    market and trailing orders, unless ``market_fill_policy=unlimited_fast``.
    """

    max_participation: float = 1.0
    market_fill_policy: str = "bar_participation"

    def __post_init__(self) -> None:
        if self.market_fill_policy not in MARKET_FILL_POLICIES:
            expected = ", ".join(sorted(MARKET_FILL_POLICIES))
            raise ValueError(f"market_fill_policy must be one of: {expected}")

    def new_budget(self, bar: dict[str, Any]) -> BarLiquidityBudget:
        return BarLiquidityBudget.from_volume(
            float(bar.get("volume", 0.0)),
            self.max_participation,
        )

    def bypasses_budget(self, view: OrderView) -> bool:
        return (
            self.market_fill_policy == "unlimited_fast"
            and (
                (view.type or "MARKET")
                in _STOP_MARKET_TYPES | _TRAILING_MARKET_TYPES | {"MARKET"}
            )
        )

    def evaluate(
        self,
        view: OrderView,
        intent: OrderIntent,
        bar: dict[str, Any],
        bar_index: int,
        *,
        mark_bar: dict[str, Any] | None = None,
    ) -> MatchDecision:
        del bar_index

        otype = view.type or "MARKET"
        high = float(bar["high"])
        low = float(bar["low"])
        open_price = float(bar["open"])
        volume = float(bar.get("volume", 0.0))

        if otype == "MARKET":
            return MatchDecision(
                MatchOutcome.FILL,
                fill_price=open_price,
                is_maker=False,
                fill_phase="open",
            )

        if otype in _LIMIT_TYPES:
            return self._eval_limit(view, intent, open_price, high, low, volume)

        if otype in _STOP_MARKET_TYPES:
            # Market-variant conditionals never rest: trigger then fill fully.
            if _triggered(otype, view.side, intent.trigger_price, high, low):
                trigger = float(intent.trigger_price)
                gap_triggered = _triggered(
                    otype,
                    view.side,
                    intent.trigger_price,
                    open_price,
                    open_price,
                )
                return MatchDecision(
                    MatchOutcome.FILL,
                    fill_price=_conditional_market_fill_price(
                        otype,
                        view.side,
                        trigger,
                        open_price,
                    ),
                    is_maker=False,
                    fill_phase="open" if gap_triggered else "intrabar",
                )
            return MatchDecision(MatchOutcome.SKIP)

        if otype in _TRAILING_MARKET_TYPES:
            return self._eval_trailing_market(
                view,
                intent,
                open_price,
                mark_bar or bar,
            )

        if otype in _STOP_LIMIT_TYPES:
            return self._eval_conditional_limit(view, intent, otype, open_price, high, low, volume)

        return MatchDecision(MatchOutcome.REJECT, reject_reason=f"unsupported-type:{otype}")

    def _eval_trailing_market(
        self,
        view: OrderView,
        intent: OrderIntent,
        execution_open: float,
        mark_bar: dict[str, Any],
    ) -> MatchDecision:
        """Evaluate Binance-style callback percentages against mark OHLC.

        Bar OHLC does not reveal whether its high or low happened first.  To
        avoid using an unknowable favourable path, a bar may trigger only from
        the watermark known *before* that bar.  A non-triggering bar updates
        the watermark for the following bar.  Activation inside a bar likewise
        starts tracking without allowing a same-bar reversal trigger.
        """
        if view.triggered:
            # A participation-limited market order may have a remainder.  Once
            # triggered, that remainder stays marketable on subsequent bars.
            return MatchDecision(
                MatchOutcome.FILL,
                fill_price=execution_open,
                is_maker=False,
                fill_phase="open",
                triggered=True,
                trailing_activated=True,
                trailing_watermark=view.trailing_watermark,
            )

        callback_rate = float(intent.callback_rate or 0.0) / 100.0
        if callback_rate <= 0.0:
            return MatchDecision(
                MatchOutcome.REJECT,
                reject_reason="invalid-callback-rate",
            )

        mark_open = float(mark_bar["open"])
        mark_high = float(mark_bar["high"])
        mark_low = float(mark_bar["low"])
        side = view.side

        if not view.trailing_activated or view.trailing_watermark is None:
            activation = intent.activation_price
            if activation is not None:
                activation = float(activation)
                reached = (
                    mark_high >= activation
                    if side == "SELL"
                    else mark_low <= activation
                )
                if not reached:
                    return MatchDecision(MatchOutcome.SKIP)
            # The activation bar cannot reverse-trigger, but its favourable
            # extreme is certainly reached at or after activation and is the
            # correct starting watermark for the following bar.
            watermark = mark_high if side == "SELL" else mark_low
            return MatchDecision(
                MatchOutcome.REST,
                trailing_activated=True,
                trailing_watermark=watermark,
            )

        watermark = float(view.trailing_watermark)
        if side == "SELL":
            trigger_price = watermark * (1.0 - callback_rate)
            gap_triggered = mark_open <= trigger_price
            range_triggered = mark_low <= trigger_price
            next_watermark = max(watermark, mark_high)
        else:
            trigger_price = watermark * (1.0 + callback_rate)
            gap_triggered = mark_open >= trigger_price
            range_triggered = mark_high >= trigger_price
            next_watermark = min(watermark, mark_low)

        if gap_triggered or range_triggered:
            return MatchDecision(
                MatchOutcome.FILL,
                fill_price=execution_open if gap_triggered else trigger_price,
                is_maker=False,
                fill_phase="open" if gap_triggered else "intrabar",
                triggered=True,
                trailing_activated=True,
                trailing_watermark=watermark,
            )
        return MatchDecision(
            MatchOutcome.REST,
            trailing_activated=True,
            trailing_watermark=next_watermark,
        )

    def _eval_limit(
        self,
        view: OrderView,
        intent: OrderIntent,
        open_price: float,
        high: float,
        low: float,
        volume: float,
    ) -> MatchDecision:
        price = view.price
        if price is None or price <= 0:
            return MatchDecision(MatchOutcome.REJECT, reject_reason="limit-missing-price")
        marketable = _crosses(view.side, price, open_price)
        # post_only rejects only on the entry bar (ACCEPTED), never on a resting
        # order that happens to gap through its price.
        if view.status == OrderStatus.ACCEPTED and intent.post_only and marketable:
            return MatchDecision(MatchOutcome.REJECT, reject_reason="post-only-would-take")
        crossed = marketable or _crosses_intrabar(view.side, price, high, low)
        if not crossed:
            if view.status == OrderStatus.ACCEPTED:
                tif = (intent.time_in_force or "GTC").upper()
                if tif in ("IOC", "FOK"):
                    return MatchDecision(MatchOutcome.EXPIRE, reject_reason=f"{tif}-unfilled")
            return MatchDecision(MatchOutcome.REST)
        # A newly accepted limit that crosses the bar open removes liquidity.
        # Once the order has rested, a later touch/gap remains a maker fill.
        is_taker = view.status == OrderStatus.ACCEPTED and marketable
        reference_price = open_price if is_taker else price
        return self._limited_fill(
            view,
            intent,
            reference_price,
            volume,
            is_maker=not is_taker,
            fill_phase="open" if marketable else "intrabar",
        )

    def _eval_conditional_limit(
        self,
        view: OrderView,
        intent: OrderIntent,
        otype: str,
        open_price: float,
        high: float,
        low: float,
        volume: float,
    ) -> MatchDecision:
        price = view.price
        if price is None or price <= 0:
            return MatchDecision(MatchOutcome.REJECT, reject_reason="conditional-limit-missing-price")
        # Trigger state is independent of lifecycle state: a partially filled
        # conditional remains triggered while its remainder rests.
        if view.triggered:
            return self._eval_limit(view, intent, open_price, high, low, volume)
        # Waiting on the trigger.
        if not _triggered(otype, view.side, intent.trigger_price, high, low):
            return MatchDecision(MatchOutcome.SKIP)
        # Triggered this bar: see if the limit is already marketable/crossed.
        trigger = float(intent.trigger_price)
        activation_price = _conditional_market_fill_price(
            otype,
            view.side,
            trigger,
            open_price,
        )
        marketable = _crosses(view.side, price, activation_price)
        if intent.post_only and marketable:
            return MatchDecision(
                MatchOutcome.REJECT,
                triggered=True,
                reject_reason="post-only-would-take",
            )
        if marketable or _crosses_intrabar(view.side, price, high, low):
            gap_triggered = _triggered(
                otype,
                view.side,
                intent.trigger_price,
                open_price,
                open_price,
            )
            decision = self._limited_fill(
                view,
                intent,
                activation_price if marketable else price,
                volume,
                is_maker=not marketable,
                fill_phase=(
                    "open" if gap_triggered and marketable else "intrabar"
                ),
            )
            decision.triggered = True
            return decision
        tif = (intent.time_in_force or "GTC").upper()
        if tif in ("IOC", "FOK"):
            return MatchDecision(
                MatchOutcome.EXPIRE,
                triggered=True,
                reject_reason=f"{tif}-unfilled",
            )
        return MatchDecision(MatchOutcome.REST, triggered=True)

    def _limited_fill(
        self,
        view: OrderView,
        intent: OrderIntent,
        price: float,
        volume: float,
        *,
        is_maker: bool = True,
        fill_phase: str,
    ) -> MatchDecision:
        remaining = max(view.orig_qty - view.executed_qty, 0.0)
        qty = self._partial_qty(view, volume)
        tif = (intent.time_in_force or "GTC").upper()
        if tif == "FOK" and qty is not None and qty + 1e-12 < remaining:
            return MatchDecision(MatchOutcome.EXPIRE, reject_reason="FOK-unfilled")
        if qty == 0.0:
            if view.status == OrderStatus.ACCEPTED and tif in ("IOC", "FOK"):
                return MatchDecision(MatchOutcome.EXPIRE, reject_reason=f"{tif}-unfilled")
            return MatchDecision(MatchOutcome.REST)
        return MatchDecision(
            MatchOutcome.FILL,
            fill_price=price,
            fill_quantity=qty,
            is_maker=is_maker,
            fill_phase=fill_phase,
        )

    def _partial_qty(self, view: OrderView, volume: float) -> float | None:
        """Per-bar fill cap; ``None`` means fill everything that remains."""
        if self.max_participation >= 1.0:
            return None
        remaining = max(view.orig_qty - view.executed_qty, 0.0)
        if remaining <= 0:
            return None
        cap = self.max_participation * volume
        if cap <= 0:
            return 0.0
        return min(remaining, cap)


__all__ = [
    "BarLiquidityBudget",
    "BarMatcher",
    "MARKET_FILL_POLICIES",
    "MatchDecision",
    "MatchOutcome",
    "MatchingStrategy",
]
