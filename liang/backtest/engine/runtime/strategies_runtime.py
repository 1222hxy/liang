"""Example imperative-runtime strategies (drive trading via ``ctx.orders``).

Unlike declarative strategies (which return a ``TargetPosition``), these are
handed a ``RuntimeContext`` and act on it: read the funding pool with
``ctx.account.available_balance``, avoid duplicate submissions with
``ctx.orders.open_order_count()``, and open/close via ``ctx.orders.place(...)``.
This is the reference for how a user writes a strategy against the ctx.* SDK.
"""

from __future__ import annotations

from typing import Any

from .. import indicators
from ..strategy import Strategy, register_strategy
from .context import RuntimeContext
from .types import OrderIntent


class RuntimeStrategy(Strategy):
    """Base for imperative strategies: implement ``on_bar(ctx)`` instead of ``decide``."""

    market = "futures"

    def on_bar(self, ctx: RuntimeContext) -> None:  # pragma: no cover - interface
        raise NotImplementedError


class RuntimeEmaCrossStrategy(RuntimeStrategy):
    """Dual-EMA cross, long above / short below, traded with market orders.

    Demonstrates the full ctx.* loop: it sizes from the account, refuses to stack
    orders while one is live, and flips sides by closing first (single-lot).
    """

    id = "runtime-ema-cross"
    name = "Runtime EMA Cross (ctx.orders)"
    description = "Imperative ctx.orders demo: long/short EMA cross sized from ctx.account, market fills."
    market = "futures"

    def prepare(self, bars: list[dict[str, Any]]) -> None:
        closes = [float(b["close"]) for b in bars]
        p = self.params
        self.ema_fast = indicators.ema(closes, int(p.get("emaFast", 12)))
        self.ema_slow = indicators.ema(closes, int(p.get("emaSlow", 26)))

    def on_bar(self, ctx: RuntimeContext) -> None:
        i = ctx.index
        fast = self.ema_fast[i]
        slow = self.ema_slow[i]
        if fast is None or slow is None:
            return
        # One live order at a time — the point of ctx.orders.open_order_count().
        if ctx.orders.open_order_count() > 0:
            return

        price = ctx.data.value("close") or 0.0
        if price <= 0:
            return
        frac = float(self.params.get("capitalFraction", 0.5))
        leverage = float(self.params.get("leverage", 1.0)) or 1.0
        notional = frac * ctx.account.equity
        # Can we afford the initial margin? This is the ctx.account gate.
        if ctx.account.available_balance < notional / leverage:
            return
        qty = notional / price
        if qty <= 0:
            return

        pos = ctx.positions.get(ctx.symbol)
        want_long = fast > slow
        want_short = fast < slow

        if want_long:
            if pos is None:
                ctx.orders.place(OrderIntent(symbol=ctx.symbol, side="BUY", type="MARKET",
                                             quantity=qty, tags=["ema-cross-up"]))
            elif pos.position_side == "SHORT":
                ctx.orders.place(OrderIntent(symbol=ctx.symbol, side="BUY", close_position=True,
                                             type="MARKET", quantity=abs(pos.qty), tags=["flip-to-long"]))
        elif want_short:
            if pos is None:
                ctx.orders.place(OrderIntent(symbol=ctx.symbol, side="SELL", type="MARKET",
                                             quantity=qty, tags=["ema-cross-down"]))
            elif pos.position_side == "LONG":
                ctx.orders.place(OrderIntent(symbol=ctx.symbol, side="SELL", close_position=True,
                                             type="MARKET", quantity=abs(pos.qty), tags=["flip-to-short"]))

    def indicator_series(self) -> dict[str, list[float | None]]:
        return {"emaFast": self.ema_fast, "emaSlow": self.ema_slow}


register_strategy(RuntimeEmaCrossStrategy.id, lambda p: RuntimeEmaCrossStrategy(p))
