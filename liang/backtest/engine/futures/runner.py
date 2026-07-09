"""Bar-level futures backtest loop (signed positions, leverage, isolated margin).

Same causality contract as the spot engine (``engine/runner.py``): a decision is
made on bar *t*'s close and executed on bar *t+1*'s open; protective stops are
evaluated against intrabar high/low. Positions are **signed** (long/short) and
declared via ``TargetPosition`` — the engine reconciles the current position to
the target each bar. This increment models isolated margin **without funding or
liquidation** (those steps are intentionally skipped in the loop; the hooks are
reserved). Reuses ``broker`` (fees/slippage/quantization) and ``metrics``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from ..broker import Broker, CostModel, ExchangeRules, Side
from ..metrics import (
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
from ..strategy import Strategy, StrategyContext, TargetPosition
from .position import FuturesAccount

_EPS = 1e-9


@dataclass
class FuturesEngineConfig:
    initial_capital: float = 10_000.0
    interval_seconds: float = 3600.0
    rules: ExchangeRules = field(default_factory=ExchangeRules)
    cost: CostModel = field(default_factory=CostModel)
    leverage: float = 1.0
    margin_mode: str = "isolated"
    max_position_fraction: float = 1.0
    max_total_exposure: float = 1.0
    max_hold_bars: int | None = None
    fill_latency_bars: int = 0              # bar-counted execution delay (runtime engine)
    max_participation: float = 1.0          # per-bar fill cap as fraction of bar volume
    risk_max_leverage: float = 125.0
    risk_max_open_orders: int | None = None
    risk_max_order_notional: float | None = None


@dataclass
class FuturesEngineResult:
    final_capital: float
    equity_series: list[dict[str, Any]]
    drawdown_series: list[dict[str, Any]]
    exposure_series: list[dict[str, Any]]
    leverage_series: list[dict[str, Any]]
    markers: list[dict[str, Any]]
    trades: list[dict[str, Any]]
    orders: list[dict[str, Any]]
    indicator_series: dict[str, list[dict[str, Any]]]
    total_fees: float
    total_slippage: float
    total_precision_loss: float
    metrics: dict[str, Any]
    futures: dict[str, Any]


def run_futures_backtest(bars: list[dict[str, Any]], strategy: Strategy,
                         config: FuturesEngineConfig,
                         on_progress: Callable[[int, int], None] | None = None) -> FuturesEngineResult:
    if len(bars) < 2:
        raise ValueError("Need at least 2 bars to run the engine.")
    strategy.prepare(bars)
    broker = Broker(config.rules, config.cost)
    account = FuturesAccount(
        initial_capital=config.initial_capital,
        leverage=config.leverage,
        margin_mode=config.margin_mode,
        max_position_fraction=config.max_position_fraction,
        max_total_exposure=config.max_total_exposure,
    )

    equity_series: list[dict[str, Any]] = []
    drawdown_series: list[dict[str, Any]] = []
    exposure_series: list[dict[str, Any]] = []
    leverage_series: list[dict[str, Any]] = []
    markers: list[dict[str, Any]] = []
    orders: list[dict[str, Any]] = []
    indicator_accum: dict[str, list[dict[str, Any]]] = {}
    peak_equity = config.initial_capital
    total = len(bars)
    progress_step = max(1, total // 100)

    pending: TargetPosition | None = None

    for index, bar in enumerate(bars):
        open_price = float(bar["open"])
        high = float(bar["high"])
        low = float(bar["low"])
        close = float(bar["close"])
        volume = float(bar.get("volume", 0.0))
        time = int(bar["time"])

        # 1) Reconcile to the target decided on the PREVIOUS close, at THIS open.
        if pending is not None:
            _reconcile(pending, account, broker, bar, index, open_price, volume, orders, markers)
            pending = None

        # 2) Intrabar protective exits on the current signed position.
        account.update_excursions(high, low)
        if account.position is not None:
            exit_price, exit_reason = _check_protective_exit(account, high, low)
            if exit_price is not None:
                _close(account, broker, bar, index, exit_price, exit_reason, volume, orders, markers)

        # 3) Time-based exit.
        if account.position is not None and config.max_hold_bars is not None:
            if index - account.position.entry_index >= config.max_hold_bars:
                _close(account, broker, bar, index, close, "time-exit", volume, orders, markers)

        # 4) Strategy decision on THIS close -> queued for next open.
        ctx = StrategyContext(
            index=index,
            bar=bar,
            bars=bars,
            position=account.position_quantity,
            equity=account.equity(close),
            mark_price=close,
            funding_rate=0.0,
            params=strategy.params,
        )
        target = strategy.decide(ctx)
        if target.indicators:
            for key, value in target.indicators.items():
                indicator_accum.setdefault(key, []).append({"time": time, "value": round(value, 8)})
        is_last = index == len(bars) - 1
        if is_last and account.position is not None:
            _close(account, broker, bar, index, close, "end-of-range", volume, orders, markers)
        elif not is_last:
            pending = target

        # 5) Mark-to-market on this close (mark price = close this increment).
        equity = account.equity(close)
        peak_equity = max(peak_equity, equity)
        equity_series.append({"time": time, "value": round(equity, 6)})
        drawdown_series.append({
            "time": time,
            "value": round(0.0 if peak_equity == 0 else equity / peak_equity - 1, 6),
            "amount": round(equity - peak_equity, 6),
        })
        exposure_series.append({"time": time, "value": round(account.exposure(close), 6)})
        leverage_series.append({"time": time, "value": round(account.leverage_used(close), 6)})

        if on_progress is not None and (index % progress_step == 0 or index == total - 1):
            on_progress(index + 1, total)

    return _finalize(account, config, equity_series, drawdown_series, exposure_series,
                     leverage_series, markers, orders, indicator_accum)


def _reconcile(target: TargetPosition, account: FuturesAccount, broker: Broker,
               bar: dict[str, Any], index: int, open_price: float, volume: float,
               orders: list[dict[str, Any]], markers: list[dict[str, Any]]) -> None:
    """Move the current position toward the declared target at this bar's open.

    Single-lot model (no pyramiding/resize this increment): a same-side nonzero
    target while already in position is a no-op; a zero target closes; an
    opposite-sign target reverses (close then open, two legs at the same price).
    """
    desired_sign = 0
    if target.target_fraction > _EPS:
        desired_sign = 1
    elif target.target_fraction < -_EPS:
        desired_sign = -1

    current = account.position
    if desired_sign == 0:
        if current is not None:
            _close(account, broker, bar, index, open_price, target.reason or "target-flat",
                   volume, orders, markers)
        return
    if current is not None and current.sign == desired_sign:
        return  # already holding the desired side
    if current is not None:  # opposite sign -> reverse
        _close(account, broker, bar, index, open_price, "reverse", volume, orders, markers)
    _open(target, desired_sign, account, broker, bar, index, open_price, volume, orders, markers)


def _open(target: TargetPosition, side_sign: int, account: FuturesAccount, broker: Broker,
          bar: dict[str, Any], index: int, open_price: float, volume: float,
          orders: list[dict[str, Any]], markers: list[dict[str, Any]]) -> None:
    signed_qty = account.target_quantity(open_price, target.target_fraction, open_price)
    qty = abs(signed_qty)
    order_side: Side = "BUY" if side_sign > 0 else "SELL"
    if qty <= 0:
        _record_order(orders, bar, order_side, open_price, 0.0, None, rejected=True,
                      reason="no-capital")
        return
    fill = broker.build_fill(side=order_side, reference_price=open_price,
                             requested_quantity=qty, bar_volume=volume, is_maker=False)
    _record_order(orders, bar, order_side, open_price, fill.quantity, fill,
                  rejected=fill.rejected, reason=fill.reject_reason or target.reason)
    if fill.rejected:
        return
    entry = fill.fill_price
    if side_sign > 0:
        stop = entry * (1 - target.stop_pct) if target.stop_pct else None
        take = entry * (1 + target.take_pct) if target.take_pct else None
    else:
        stop = entry * (1 + target.stop_pct) if target.stop_pct else None
        take = entry * (1 - target.take_pct) if target.take_pct else None
    account.open(fill, side_sign=side_sign, time=int(bar["time"]), index=index,
                 reason=target.reason, leverage=account.leverage, mark_price=open_price,
                 stop=stop, take=take, trail=target.trail_pct)
    direction = "LONG" if side_sign > 0 else "SHORT"
    markers.append({"time": int(bar["time"]), "price": fill.fill_price,
                    "label": f"{direction[0]}{len(account.trades) + 1}",
                    "action": "entry", "side": order_side, "direction": direction})


def _close(account: FuturesAccount, broker: Broker, bar: dict[str, Any], index: int,
           reference_price: float, exit_reason: str, volume: float,
           orders: list[dict[str, Any]], markers: list[dict[str, Any]]) -> None:
    pos = account.position
    if pos is None:
        return
    direction = pos.side
    # Closing a long sells; closing a short buys.
    order_side: Side = "SELL" if pos.sign > 0 else "BUY"
    qty = abs(pos.quantity)
    fill = broker.build_fill(side=order_side, reference_price=reference_price,
                             requested_quantity=qty, bar_volume=volume, is_maker=False)
    _record_order(orders, bar, order_side, reference_price, fill.quantity, fill,
                  rejected=fill.rejected, reason=fill.reject_reason or exit_reason)
    if fill.rejected:
        return
    trade = account.close(fill, time=int(bar["time"]), index=index, exit_reason=exit_reason)
    if trade is not None:
        markers.append({"time": int(bar["time"]), "price": fill.fill_price,
                        "label": f"X{len(account.trades)}",
                        "action": "exit", "side": order_side, "direction": direction})


def _check_protective_exit(account: FuturesAccount, high: float, low: float) -> tuple[float | None, str]:
    pos = account.position
    if pos is None:
        return None, ""
    if pos.sign > 0:  # long
        if pos.trail_pct is not None:
            trail_level = pos.highest_price * (1 - pos.trail_pct)
            if low <= trail_level:
                return min(trail_level, high), "trailing-stop"
        if pos.stop_price is not None and low <= pos.stop_price:
            return min(pos.stop_price, high), "stop-loss"
        if pos.take_price is not None and high >= pos.take_price:
            return max(pos.take_price, low), "take-profit"
        return None, ""
    # short
    if pos.trail_pct is not None:
        trail_level = pos.lowest_price * (1 + pos.trail_pct)
        if high >= trail_level:
            return max(trail_level, low), "trailing-stop"
    if pos.stop_price is not None and high >= pos.stop_price:
        return max(pos.stop_price, low), "stop-loss"
    if pos.take_price is not None and low <= pos.take_price:
        return min(pos.take_price, high), "take-profit"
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


def _finalize(account, config, equity_series, drawdown_series, exposure_series,
              leverage_series, markers, orders, indicator_accum) -> FuturesEngineResult:
    initial = config.initial_capital
    final = equity_series[-1]["value"] if equity_series else initial
    returns = per_bar_returns(equity_series)
    ppy = bars_per_year(config.interval_seconds)
    max_dd, max_dd_amount, dd_duration = max_drawdown(equity_series)
    period_days = max(
        (equity_series[-1]["time"] - equity_series[0]["time"]) / 86400, 1 / 24
    ) if len(equity_series) >= 2 else 1 / 24
    total_return = (final / initial - 1) if initial else 0.0
    stats = trade_stats(account.trades)

    long_trades = sum(1 for t in account.trades if t["direction"] == "LONG")
    short_trades = sum(1 for t in account.trades if t["direction"] == "SHORT")

    metrics = {
        "sharpeRatio": round(sharpe_ratio(returns, ppy), 6),
        "sortinoRatio": round(sortino_ratio(returns, ppy), 6),
        "calmarRatio": round(calmar_ratio(total_return, period_days, max_dd), 6),
        "maxDrawdown": round(max_dd, 6),
        "maxDrawdownAmount": round(max_dd_amount, 6),
        "maxDrawdownDurationBars": dd_duration,
        "exposure": average_exposure(exposure_series),
        "turnover": turnover(account.trades, initial),
        "totalReturn": round(total_return, 6),
        **stats,
    }

    futures = {
        "market": "futures",
        "leverage": round(config.leverage, 4),
        "marginMode": config.margin_mode,
        "longTrades": long_trades,
        "shortTrades": short_trades,
        "totalFunding": round(account.total_funding, 8),
        "liquidationCount": account.liquidation_count,
        "maxLeverageUsed": round(account.max_leverage_used, 6),
    }

    return FuturesEngineResult(
        final_capital=round(final, 6),
        equity_series=equity_series,
        drawdown_series=drawdown_series,
        exposure_series=exposure_series,
        leverage_series=leverage_series,
        markers=markers,
        trades=account.trades,
        orders=orders,
        indicator_series={name: points for name, points in indicator_accum.items()},
        total_fees=round(account.total_fees, 6),
        total_slippage=round(account.total_slippage, 6),
        total_precision_loss=round(account.total_precision_loss, 6),
        metrics=metrics,
        futures=futures,
    )
