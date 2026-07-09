"""Built-in strategies with real technical indicators.

Each strategy precomputes indicators once (causally) and emits enter/exit intent
per bar. Entry sizing, stops, take-profits and trailing stops are declared as
fractions; the engine and portfolio enforce them on the next bar. All are
long/flat spot strategies (no shorting on spot).
"""

from __future__ import annotations

from typing import Any

from . import indicators
from .strategy import Decision, Strategy, register_strategy


class TrendFollowStrategy(Strategy):
    """EMA fast/slow crossover, gated by ADX trend strength, ATR-based stop."""

    id = "trend-follow"
    name = "Trend Follow"
    description = "EMA crossover confirmed by ADX trend strength with ATR stop and trailing exit."

    def prepare(self, bars: list[dict[str, Any]]) -> None:
        closes = [b["close"] for b in bars]
        highs = [b["high"] for b in bars]
        lows = [b["low"] for b in bars]
        p = self.params
        self.ema_fast = indicators.ema(closes, int(p["emaFast"]))
        self.ema_slow = indicators.ema(closes, int(p["emaSlow"]))
        self.adx = indicators.adx(highs, lows, closes, int(p["adxPeriod"]))
        self.atr = indicators.atr(highs, lows, closes, int(p["atrPeriod"]))
        self._closes = closes

    def decide(self, index: int, bar: dict[str, Any], in_position: bool) -> Decision:
        fast = self.ema_fast[index]
        slow = self.ema_slow[index]
        adx_v = self.adx[index]
        atr_v = self.atr[index]
        ind = {
            "emaFast": fast if fast is not None else 0.0,
            "emaSlow": slow if slow is not None else 0.0,
            "adx": adx_v if adx_v is not None else 0.0,
        }
        if fast is None or slow is None or adx_v is None or atr_v is None:
            return Decision(action="hold", indicators=ind)
        p = self.params
        if not in_position:
            trending = adx_v >= p["adxThreshold"]
            crossed_up = fast > slow * (1 + p["entryBufferPct"])
            if trending and crossed_up:
                stop_pct = min((atr_v * p["atrStopMult"]) / bar["close"], 0.5)
                return Decision(
                    action="enter",
                    target_fraction=p["capitalFraction"],
                    reason="ema-cross-adx",
                    stop_pct=stop_pct,
                    trail_pct=p.get("trailPct"),
                    take_pct=p.get("takeProfit"),
                    indicators=ind,
                )
            return Decision(action="hold", indicators=ind)
        # In position: exit when trend fades (fast crosses back below slow).
        if fast < slow:
            return Decision(action="exit", reason="trend-fade", indicators=ind)
        return Decision(action="hold", indicators=ind)


class MeanReversionStrategy(Strategy):
    """RSI oversold re-entry below the lower Bollinger band; exit at the mean."""

    id = "mean-reversion"
    name = "Mean Reversion"
    description = "Buys RSI oversold below the lower Bollinger band, exits back at the middle band."

    def prepare(self, bars: list[dict[str, Any]]) -> None:
        closes = [b["close"] for b in bars]
        highs = [b["high"] for b in bars]
        lows = [b["low"] for b in bars]
        p = self.params
        self.rsi = indicators.rsi(closes, int(p["rsiPeriod"]))
        self.mid, self.upper, self.lower = indicators.bollinger(
            closes, int(p["bbPeriod"]), float(p["bbStd"])
        )
        self.atr = indicators.atr(highs, lows, closes, int(p["atrPeriod"]))

    def decide(self, index: int, bar: dict[str, Any], in_position: bool) -> Decision:
        rsi_v = self.rsi[index]
        lower = self.lower[index]
        mid = self.mid[index]
        atr_v = self.atr[index]
        ind = {
            "rsi": rsi_v if rsi_v is not None else 0.0,
            "bbMid": mid if mid is not None else 0.0,
            "bbLower": lower if lower is not None else 0.0,
        }
        if rsi_v is None or lower is None or mid is None or atr_v is None:
            return Decision(action="hold", indicators=ind)
        p = self.params
        if not in_position:
            if rsi_v <= p["rsiOversold"] and bar["close"] <= lower:
                stop_pct = min((atr_v * p["atrStopMult"]) / bar["close"], 0.5)
                return Decision(
                    action="enter",
                    target_fraction=p["capitalFraction"],
                    reason="rsi-bb-oversold",
                    stop_pct=stop_pct,
                    indicators=ind,
                )
            return Decision(action="hold", indicators=ind)
        # Exit when price recovers to the mean or RSI is no longer oversold.
        if bar["close"] >= mid or rsi_v >= p["rsiExit"]:
            return Decision(action="exit", reason="mean-recovered", indicators=ind)
        return Decision(action="hold", indicators=ind)


class BreakoutStrategy(Strategy):
    """Donchian channel breakout with ATR trailing stop."""

    id = "breakout-swing"
    name = "Breakout Swing"
    description = "Enters on Donchian channel breakouts and rides them with an ATR trailing stop."

    def prepare(self, bars: list[dict[str, Any]]) -> None:
        closes = [b["close"] for b in bars]
        highs = [b["high"] for b in bars]
        lows = [b["low"] for b in bars]
        p = self.params
        # Prior-bar channel: shift by one so breakout compares to the PAST range.
        upper = indicators.rolling_max(highs, int(p["donchianLen"]))
        lower = indicators.rolling_min(lows, int(p["donchianLen"]))
        self.channel_high = [None] + upper[:-1]
        self.channel_low = [None] + lower[:-1]
        self.atr = indicators.atr(highs, lows, closes, int(p["atrPeriod"]))

    def decide(self, index: int, bar: dict[str, Any], in_position: bool) -> Decision:
        ch_high = self.channel_high[index]
        ch_low = self.channel_low[index]
        atr_v = self.atr[index]
        ind = {
            "channelHigh": ch_high if ch_high is not None else 0.0,
            "channelLow": ch_low if ch_low is not None else 0.0,
            "atr": atr_v if atr_v is not None else 0.0,
        }
        if ch_high is None or ch_low is None or atr_v is None:
            return Decision(action="hold", indicators=ind)
        p = self.params
        if not in_position:
            if bar["close"] >= ch_high:
                stop_pct = min((atr_v * p["atrStopMult"]) / bar["close"], 0.5)
                return Decision(
                    action="enter",
                    target_fraction=p["capitalFraction"],
                    reason="donchian-breakout",
                    stop_pct=stop_pct,
                    trail_pct=p.get("trailPct"),
                    take_pct=p.get("takeProfit"),
                    indicators=ind,
                )
            return Decision(action="hold", indicators=ind)
        if bar["close"] <= ch_low:
            return Decision(action="exit", reason="channel-breakdown", indicators=ind)
        return Decision(action="hold", indicators=ind)


class MacdMomentumStrategy(Strategy):
    """MACD histogram momentum with signal-line crossover."""

    id = "macd-momentum"
    name = "MACD Momentum"
    description = "Enters on a bullish MACD signal-line crossover, exits when momentum turns down."

    def prepare(self, bars: list[dict[str, Any]]) -> None:
        closes = [b["close"] for b in bars]
        highs = [b["high"] for b in bars]
        lows = [b["low"] for b in bars]
        p = self.params
        self.macd_line, self.signal_line, self.hist = indicators.macd(
            closes, int(p["macdFast"]), int(p["macdSlow"]), int(p["macdSignal"])
        )
        self.atr = indicators.atr(highs, lows, closes, int(p["atrPeriod"]))

    def decide(self, index: int, bar: dict[str, Any], in_position: bool) -> Decision:
        hist = self.hist[index]
        prev_hist = self.hist[index - 1] if index > 0 else None
        macd_v = self.macd_line[index]
        signal_v = self.signal_line[index]
        atr_v = self.atr[index]
        ind = {
            "macd": macd_v if macd_v is not None else 0.0,
            "macdSignal": signal_v if signal_v is not None else 0.0,
            "macdHist": hist if hist is not None else 0.0,
        }
        if hist is None or prev_hist is None or atr_v is None:
            return Decision(action="hold", indicators=ind)
        p = self.params
        if not in_position:
            # Bullish crossover: histogram turns from non-positive to positive.
            if prev_hist <= 0 < hist:
                stop_pct = min((atr_v * p["atrStopMult"]) / bar["close"], 0.5)
                return Decision(
                    action="enter",
                    target_fraction=p["capitalFraction"],
                    reason="macd-cross-up",
                    stop_pct=stop_pct,
                    take_pct=p.get("takeProfit"),
                    indicators=ind,
                )
            return Decision(action="hold", indicators=ind)
        if prev_hist >= 0 > hist:
            return Decision(action="exit", reason="macd-cross-down", indicators=ind)
        return Decision(action="hold", indicators=ind)


register_strategy(TrendFollowStrategy.id, lambda p: TrendFollowStrategy(p))
register_strategy(MeanReversionStrategy.id, lambda p: MeanReversionStrategy(p))
register_strategy(BreakoutStrategy.id, lambda p: BreakoutStrategy(p))
register_strategy(MacdMomentumStrategy.id, lambda p: MacdMomentumStrategy(p))
