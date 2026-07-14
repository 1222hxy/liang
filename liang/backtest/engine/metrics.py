"""Advanced performance metrics computed from the equity curve and trades.

Everything here is derived after the run — no market data is read. Ratios use
per-bar returns annualized by the bar interval so 1m and 1d runs are
comparable.
"""

from __future__ import annotations

import math
import sys
from typing import Any


def per_bar_returns(equity: list[dict[str, Any]]) -> list[float]:
    out: list[float] = []
    for i in range(1, len(equity)):
        prev = equity[i - 1]["value"]
        curr = equity[i]["value"]
        out.append((curr / prev - 1) if prev > 0 else 0.0)
    return out


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _std(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    mean = _mean(values)
    variance = sum((v - mean) ** 2 for v in values) / (len(values) - 1)
    return math.sqrt(variance)


def bars_per_year(interval_seconds: float) -> float:
    if interval_seconds <= 0:
        return 1.0
    return (365.0 * 24 * 3600) / interval_seconds


def sharpe_ratio(returns: list[float], periods_per_year: float) -> float:
    std = _std(returns)
    if std == 0:
        return 0.0
    return (_mean(returns) / std) * math.sqrt(periods_per_year)


def sortino_ratio(returns: list[float], periods_per_year: float) -> float:
    downside = [r for r in returns if r < 0]
    if not downside:
        return 0.0
    downside_dev = math.sqrt(sum(r ** 2 for r in downside) / len(downside))
    if downside_dev == 0:
        return 0.0
    return (_mean(returns) / downside_dev) * math.sqrt(periods_per_year)


def max_drawdown(equity: list[dict[str, Any]]) -> tuple[float, float, int]:
    """Return (max_drawdown_fraction, max_drawdown_amount, longest_duration_bars)."""
    peak = equity[0]["value"] if equity else 0.0
    max_dd = 0.0
    max_dd_amount = 0.0
    longest = 0
    current_len = 0
    for point in equity:
        value = point["value"]
        if value >= peak:
            peak = value
            current_len = 0
        else:
            current_len += 1
            longest = max(longest, current_len)
            if peak > 0:
                dd = value / peak - 1
                if dd < max_dd:
                    max_dd = dd
                    max_dd_amount = value - peak
    return abs(max_dd), abs(max_dd_amount), longest


def calmar_ratio(total_return: float, period_days: float, max_dd: float) -> float:
    if (
        math.isnan(total_return)
        or math.isnan(period_days)
        or math.isnan(max_dd)
        or max_dd <= 0
        or period_days <= 0
    ):
        return 0.0
    years = period_days / 365.0
    if years <= 0:
        return 0.0
    growth = 1.0 + total_return
    if growth <= 0:
        annualized = -1.0
    elif math.isinf(growth):
        annualized = sys.float_info.max
    else:
        exponent = math.log(growth) / years
        max_exponent = math.log(sys.float_info.max)
        annualized = (
            sys.float_info.max
            if exponent >= max_exponent
            else math.expm1(exponent)
        )
    if math.isinf(max_dd):
        return 0.0
    if abs(annualized) > sys.float_info.max * max_dd:
        return math.copysign(sys.float_info.max, annualized)
    return annualized / max_dd


def trade_stats(trades: list[dict[str, Any]]) -> dict[str, Any]:
    if not trades:
        return {
            "winRate": 0.0, "profitFactor": 0.0, "expectancy": 0.0,
            "avgWin": 0.0, "avgLoss": 0.0, "payoffRatio": 0.0,
            "avgHoldingMinutes": 0.0, "bestTrade": 0.0, "worstTrade": 0.0,
            "maxConsecutiveWins": 0, "maxConsecutiveLosses": 0,
            "avgRMultiple": 0.0,
        }
    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] < 0]
    gross_profit = sum(t["pnl"] for t in wins)
    gross_loss = abs(sum(t["pnl"] for t in losses))
    avg_win = _mean([t["pnl"] for t in wins]) if wins else 0.0
    avg_loss = _mean([t["pnl"] for t in losses]) if losses else 0.0
    win_rate = len(wins) / len(trades)
    expectancy = _mean([t["pnl"] for t in trades])
    payoff = (avg_win / abs(avg_loss)) if avg_loss != 0 else 0.0
    max_win_streak, max_loss_streak = _streaks(trades)
    return {
        "winRate": round(win_rate, 6),
        "profitFactor": round(gross_profit / gross_loss, 6) if gross_loss > 0 else 0.0,
        "expectancy": round(expectancy, 6),
        "avgWin": round(avg_win, 6),
        "avgLoss": round(avg_loss, 6),
        "payoffRatio": round(payoff, 6),
        "avgHoldingMinutes": round(_mean([t["holdingMinutes"] for t in trades]), 2),
        "bestTrade": round(max(t["pnl"] for t in trades), 6),
        "worstTrade": round(min(t["pnl"] for t in trades), 6),
        "maxConsecutiveWins": max_win_streak,
        "maxConsecutiveLosses": max_loss_streak,
        "avgRMultiple": round(_mean([t.get("rMultiple", 0.0) for t in trades]), 4),
    }


def _streaks(trades: list[dict[str, Any]]) -> tuple[int, int]:
    max_win = max_loss = cur_win = cur_loss = 0
    for trade in trades:
        if trade["pnl"] > 0:
            cur_win += 1
            cur_loss = 0
        elif trade["pnl"] < 0:
            cur_loss += 1
            cur_win = 0
        else:
            cur_win = 0
            cur_loss = 0
        max_win = max(max_win, cur_win)
        max_loss = max(max_loss, cur_loss)
    return max_win, max_loss


def average_exposure(exposure_series: list[dict[str, Any]]) -> float:
    if not exposure_series:
        return 0.0
    return round(_mean([point["value"] for point in exposure_series]), 6)


def turnover(trades: list[dict[str, Any]], initial_capital: float) -> float:
    """Total traded notional relative to initial capital (round-trips count 2x)."""
    if initial_capital <= 0:
        return 0.0
    traded = sum(
        t["entryPrice"] * t["quantity"] + t["exitPrice"] * t["quantity"] for t in trades
    )
    return round(traded / initial_capital, 6)
