"""Built-in futures strategies (long/short capable).

Each implements the unified declarative interface: ``prepare(bars)`` precomputes
causal indicators, ``decide(ctx)`` returns a signed ``TargetPosition`` (positive
long, negative short, 0 flat). The futures engine reconciles the position to the
target. These exist to exercise the SHORT path end-to-end.
"""

from __future__ import annotations

from typing import Any

from .. import indicators
from ..strategy import Strategy, StrategyContext, TargetPosition, register_strategy


class FuturesMaCrossStrategy(Strategy):
    """Dual EMA crossover, long above / short below (always in the market)."""

    id = "futures-ma-cross"
    name = "Futures MA Cross"
    description = "Goes long on a bullish EMA cross and short on a bearish cross; leverage-aware."
    market = "futures"

    def prepare(self, bars: list[dict[str, Any]]) -> None:
        closes = [b["close"] for b in bars]
        p = self.params
        self.ema_fast = indicators.ema(closes, int(p["emaFast"]))
        self.ema_slow = indicators.ema(closes, int(p["emaSlow"]))

    def decide(self, ctx: StrategyContext) -> TargetPosition:
        i = ctx.index
        fast = self.ema_fast[i]
        slow = self.ema_slow[i]
        ind = {
            "emaFast": fast if fast is not None else 0.0,
            "emaSlow": slow if slow is not None else 0.0,
        }
        if fast is None or slow is None:
            return TargetPosition(target_fraction=0.0, indicators=ind)
        p = self.params
        frac = float(p.get("capitalFraction", 0.5))
        lev = float(p.get("leverage", 1.0))
        stop = p.get("stopPct")
        if fast > slow:
            return TargetPosition(target_fraction=frac, leverage=lev, reason="ema-cross-up",
                                  stop_pct=stop, indicators=ind)
        if fast < slow:
            return TargetPosition(target_fraction=-frac, leverage=lev, reason="ema-cross-down",
                                  stop_pct=stop, indicators=ind)
        return TargetPosition(target_fraction=0.0, indicators=ind)


class FuturesBreakoutLSStrategy(Strategy):
    """Donchian breakout, long on upside break / short on downside break."""

    id = "futures-breakout-ls"
    name = "Futures Breakout L/S"
    description = "Long on an upside Donchian breakout, short on a downside breakdown; flat inside the channel."
    market = "futures"

    def prepare(self, bars: list[dict[str, Any]]) -> None:
        highs = [b["high"] for b in bars]
        lows = [b["low"] for b in bars]
        p = self.params
        length = int(p["donchianLen"])
        upper = indicators.rolling_max(highs, length)
        lower = indicators.rolling_min(lows, length)
        # Compare against the PRIOR-bar channel (shift by one) — no look-ahead.
        self.channel_high = [None] + upper[:-1]
        self.channel_low = [None] + lower[:-1]

    def decide(self, ctx: StrategyContext) -> TargetPosition:
        i = ctx.index
        ch_high = self.channel_high[i]
        ch_low = self.channel_low[i]
        ind = {
            "channelHigh": ch_high if ch_high is not None else 0.0,
            "channelLow": ch_low if ch_low is not None else 0.0,
        }
        if ch_high is None or ch_low is None:
            return TargetPosition(target_fraction=0.0, indicators=ind)
        p = self.params
        frac = float(p.get("capitalFraction", 0.5))
        lev = float(p.get("leverage", 1.0))
        stop = p.get("stopPct")
        close = ctx.bar["close"]
        if close >= ch_high:
            return TargetPosition(target_fraction=frac, leverage=lev, reason="breakout-long",
                                  stop_pct=stop, trail_pct=p.get("trailPct"), indicators=ind)
        if close <= ch_low:
            return TargetPosition(target_fraction=-frac, leverage=lev, reason="breakout-short",
                                  stop_pct=stop, trail_pct=p.get("trailPct"), indicators=ind)
        return TargetPosition(target_fraction=0.0, reason="inside-channel", indicators=ind)


register_strategy(FuturesMaCrossStrategy.id, lambda p: FuturesMaCrossStrategy(p))
register_strategy(FuturesBreakoutLSStrategy.id, lambda p: FuturesBreakoutLSStrategy(p))
