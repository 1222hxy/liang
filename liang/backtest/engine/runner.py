"""Frozen compatibility spot backtest runner.

No new strategy, matching, order, or risk capability belongs here. New work
must use ``engine.runtime``. This runner remains as a regression baseline while
existing declarative spot strategies migrate to the standard runtime.

Causality contract (the fix for the old toy simulator):
  * A strategy decision is made from bar t's CLOSE (indicators use only 0..t).
  * That decision is executed at bar t+1's OPEN (the next tradable price).
  * Protective stops / take-profits are evaluated against bar t+1's intrabar
    HIGH/LOW, not just its close, so risk limits actually bind.
No branch in this loop ever reads a bar at index > the one being processed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from .broker import Broker, CostModel, ExchangeRules, Side
from .metrics import (
    average_exposure,
    bars_per_year,
    calmar_ratio,
    max_drawdown,
    per_bar_returns,
    sharpe_ratio,
    sortino_ratio,
    trade_stats,
    turnover,
)
from .portfolio import Portfolio
from .strategy import Decision, Strategy


LEGACY_RUNNER_FROZEN = True


@dataclass
class EngineConfig:
    initial_capital: float = 10_000.0
    interval_seconds: float = 3600.0
    rules: ExchangeRules = field(default_factory=ExchangeRules)
    cost: CostModel = field(default_factory=CostModel)
    max_position_fraction: float = 1.0
    max_total_exposure: float = 1.0
    allow_pyramiding: bool = False
    max_hold_bars: int | None = None
    max_drawdown_stop: float | None = None


@dataclass
class EngineResult:
    final_capital: float
    equity_series: list[dict[str, Any]]
    drawdown_series: list[dict[str, Any]]
    exposure_series: list[dict[str, Any]]
    markers: list[dict[str, Any]]
    trades: list[dict[str, Any]]
    orders: list[dict[str, Any]]
    indicator_series: dict[str, list[dict[str, Any]]]
    total_fees: float
    total_slippage: float
    total_precision_loss: float
    metrics: dict[str, Any]


def run_backtest(bars: list[dict[str, Any]], strategy: Strategy, config: EngineConfig,
                 on_progress: Callable[[int, int], None] | None = None) -> EngineResult:
    if len(bars) < 2:
        raise ValueError("Need at least 2 bars to run the engine.")
    strategy.prepare(bars)
    broker = Broker(config.rules, config.cost)
    portfolio = Portfolio(
        initial_capital=config.initial_capital,
        max_position_fraction=config.max_position_fraction,
        max_total_exposure=config.max_total_exposure,
        allow_pyramiding=config.allow_pyramiding,
    )

    equity_series: list[dict[str, Any]] = []
    drawdown_series: list[dict[str, Any]] = []
    exposure_series: list[dict[str, Any]] = []
    markers: list[dict[str, Any]] = []
    orders: list[dict[str, Any]] = []
    indicator_accum: dict[str, list[dict[str, Any]]] = {}
    peak_equity = config.initial_capital
    risk_stopped = False
    if config.max_drawdown_stop is not None:
        threshold = float(config.max_drawdown_stop)
        if not 0 < threshold <= 1:
            raise ValueError("max_drawdown_stop must be in (0, 1]")

    pending: Decision | None = None       # decision from previous bar, to execute at this open
    total = len(bars)
    progress_step = max(1, total // 100)

    for index, bar in enumerate(bars):
        open_price = float(bar["open"])
        high = float(bar["high"])
        low = float(bar["low"])
        close = float(bar["close"])
        volume = float(bar.get("volume", 0.0))
        time = int(bar["time"])

        # 1) Execute the decision made on the PREVIOUS bar close, at THIS open.
        if risk_stopped:
            pending = None
            if portfolio.lot is not None:
                _sell_all(
                    portfolio, broker, bar, index, open_price,
                    "max-drawdown-stop", volume, orders, markers, open_price,
                )
        elif pending is not None:
            _execute(pending, portfolio, broker, bar, index, open_price, volume, orders, markers)
            pending = None

        # 2) Intrabar risk exits (stop / take-profit / trailing) on this bar.
        portfolio.update_excursions(high, low)
        if portfolio.lot is not None:
            exit_price, exit_reason = _check_protective_exit(portfolio, high, low, close)
            if exit_price is not None:
                _sell_all(portfolio, broker, bar, index, exit_price, exit_reason, volume, orders, markers, close)

        # 3) Time-based exit.
        if portfolio.lot is not None and config.max_hold_bars is not None:
            if index - portfolio.lot.entry_index >= config.max_hold_bars:
                _sell_all(portfolio, broker, bar, index, close, "time-exit", volume, orders, markers, close)

        # 4) Strategy decision on THIS close -> queued for next open.
        decision = strategy.decide(index, bar, in_position=portfolio.lot is not None)
        if decision.indicators:
            for key, value in decision.indicators.items():
                indicator_accum.setdefault(key, []).append({"time": time, "value": round(value, 8)})
        is_last = index == len(bars) - 1
        if is_last and portfolio.lot is not None:
            # Liquidate at the final close so equity reflects a flat book.
            _sell_all(portfolio, broker, bar, index, close, "end-of-range", volume, orders, markers, close)
        elif not is_last and not risk_stopped and decision.action in ("enter", "exit"):
            if decision.action == "enter" and portfolio.lot is not None and not config.allow_pyramiding:
                pending = None
            else:
                pending = decision

        # 5) Mark-to-market on this close.
        equity = portfolio.equity(close)
        peak_equity = max(peak_equity, equity)
        equity_series.append({"time": time, "value": round(equity, 6)})
        drawdown = 0.0 if peak_equity == 0 else equity / peak_equity - 1
        drawdown_series.append({
            "time": time,
            "value": round(drawdown, 6),
            "amount": round(equity - peak_equity, 6),
        })
        if (
            config.max_drawdown_stop is not None
            and drawdown <= -float(config.max_drawdown_stop)
        ):
            risk_stopped = True
            pending = None
        exposure_series.append({"time": time, "value": round(portfolio.exposure(close), 6)})

        if on_progress is not None and (index % progress_step == 0 or index == total - 1):
            on_progress(index + 1, total)

    return _finalize(bars, portfolio, config, equity_series, drawdown_series,
                     exposure_series, markers, orders, indicator_accum)


def _execute(decision: Decision, portfolio: Portfolio, broker: Broker, bar: dict[str, Any],
             index: int, open_price: float, volume: float, orders: list[dict[str, Any]],
             markers: list[dict[str, Any]]) -> None:
    if decision.action == "enter":
        qty = portfolio.affordable_quantity(open_price, decision.target_fraction, open_price)
        if qty <= 0:
            _record_order(orders, bar, "BUY", open_price, 0.0, None, rejected=True,
                          reason="no-capital")
            return
        fill = broker.build_affordable_buy(
            reference_price=open_price,
            requested_quantity=qty,
            bar_volume=volume,
            quote_budget=portfolio.cash,
            is_maker=False,
        )
        _record_order(orders, bar, "BUY", open_price, fill.quantity, fill,
                      rejected=fill.rejected, reason=fill.reject_reason or decision.reason)
        if fill.rejected:
            return
        stop = open_price * (1 - decision.stop_pct) if decision.stop_pct else None
        take = open_price * (1 + decision.take_pct) if decision.take_pct else None
        trail = decision.trail_pct
        portfolio.apply_buy(fill, time=int(bar["time"]), index=index,
                            reason=decision.reason, stop=stop, take=take, trail=trail)
        markers.append({"time": int(bar["time"]), "price": fill.fill_price,
                        "label": f"B{len(portfolio.trades) + 1}", "action": "entry", "side": "BUY"})
    elif decision.action == "exit" and portfolio.lot is not None:
        _sell_all(portfolio, broker, bar, index, open_price, decision.reason, volume, orders, markers, open_price)


def _sell_all(portfolio: Portfolio, broker: Broker, bar: dict[str, Any], index: int,
              reference_price: float, exit_reason: str, volume: float, orders: list[dict[str, Any]],
              markers: list[dict[str, Any]], mark_price: float) -> None:
    if portfolio.lot is None:
        return
    qty = portfolio.lot.quantity
    fill = broker.build_fill(side="SELL", reference_price=reference_price,
                             requested_quantity=qty, bar_volume=volume, is_maker=False)
    _record_order(orders, bar, "SELL", reference_price, fill.quantity, fill,
                  rejected=fill.rejected, reason=fill.reject_reason or exit_reason)
    if fill.rejected:
        return
    trade = portfolio.apply_sell(fill, time=int(bar["time"]), index=index,
                                 exit_reason=exit_reason, mark_price=mark_price)
    if trade is not None:
        markers.append({"time": int(bar["time"]), "price": fill.fill_price,
                        "label": f"S{len(portfolio.trades)}", "action": "exit", "side": "SELL"})


def _check_protective_exit(portfolio: Portfolio, high: float, low: float,
                           close: float) -> tuple[float | None, str]:
    lot = portfolio.lot
    if lot is None:
        return None, ""
    # Trailing stop rides the highest price seen so far.
    if lot.trail_price is not None:
        trail_level = lot.highest_price * (1 - lot.trail_price)
        if low <= trail_level:
            return min(trail_level, high), "trailing-stop"
    if lot.stop_price is not None and low <= lot.stop_price:
        # Fill at the stop unless the bar gapped through it (then at open-ish low).
        return min(lot.stop_price, high), "stop-loss"
    if lot.take_price is not None and high >= lot.take_price:
        return max(lot.take_price, low), "take-profit"
    return None, ""


def _record_order(orders: list[dict[str, Any]], bar: dict[str, Any], side: Side,
                  signal_price: float, quantity: float, fill, *, rejected: bool,
                  reason: str) -> None:
    entry = {
        "time": int(bar["time"]),
        "side": side,
        "orderType": "MARKET",
        "signalPrice": round(signal_price, 8),
        "requestedQuantity": round(fill.requested_quantity, 10) if fill else round(quantity, 10),
        "quantity": round(quantity, 10),
        "rejected": rejected,
        "reason": reason,
    }
    if fill is not None and not rejected:
        entry.update({
            "expectedFillPrice": round(signal_price, 8),
            "actualFillPrice": round(fill.fill_price, 8),
            "rawNotional": round(fill.notional, 8),
            "fee": round(fill.fee, 8),
            "slippageCost": round(fill.slippage_cost, 8),
            "precisionLoss": round(fill.precision_loss, 8),
            "isMaker": fill.is_maker,
        })
    orders.append(entry)


def _finalize(bars, portfolio, config, equity_series, drawdown_series, exposure_series,
              markers, orders, indicator_accum) -> EngineResult:
    initial = config.initial_capital
    final = equity_series[-1]["value"] if equity_series else initial
    returns = per_bar_returns(equity_series)
    ppy = bars_per_year(config.interval_seconds)
    max_dd, max_dd_amount, dd_duration = max_drawdown(equity_series)
    period_days = max(
        (equity_series[-1]["time"] - equity_series[0]["time"]) / 86400, 1 / 24
    ) if len(equity_series) >= 2 else 1 / 24
    total_return = (final / initial - 1) if initial else 0.0
    stats = trade_stats(portfolio.trades)

    metrics = {
        "sharpeRatio": round(sharpe_ratio(returns, ppy), 6),
        "sortinoRatio": round(sortino_ratio(returns, ppy), 6),
        "calmarRatio": round(calmar_ratio(total_return, period_days, max_dd), 6),
        "maxDrawdown": round(max_dd, 6),
        "maxDrawdownAmount": round(max_dd_amount, 6),
        "maxDrawdownDurationBars": dd_duration,
        "exposure": average_exposure(exposure_series),
        "turnover": turnover(portfolio.trades, initial),
        "totalReturn": round(total_return, 6),
        **stats,
    }

    indicator_series = {name: points for name, points in indicator_accum.items()}

    return EngineResult(
        final_capital=round(final, 6),
        equity_series=equity_series,
        drawdown_series=drawdown_series,
        exposure_series=exposure_series,
        markers=markers,
        trades=portfolio.trades,
        orders=orders,
        indicator_series=indicator_series,
        total_fees=round(portfolio.total_fees, 6),
        total_slippage=round(portfolio.total_slippage, 6),
        total_precision_loss=round(portfolio.total_precision_loss, 6),
        metrics=metrics,
    )
