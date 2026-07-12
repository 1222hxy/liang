"""Frozen compatibility futures runner.

No new strategy, matching, order, or risk capability belongs here. New work
must use ``engine.runtime``. This runner remains as a regression baseline while
existing declarative strategies migrate to the standard runtime.

It keeps the same causality contract as the spot compatibility runner: a decision is
made on bar *t*'s close and executed on bar *t+1*'s open; protective stops are
evaluated against intrabar high/low. Positions are **signed** (long/short) and
declared via ``TargetPosition`` — the engine reconciles the current position to
the target each bar. Historical funding is settled when bar opens cross funding
timestamps; liquidation remains out of scope. Reuses ``broker``
(fees/slippage/quantization) and ``metrics``.
"""

from __future__ import annotations

from typing import Any, Callable

from ..broker import Broker, Side
from ..strategy import Strategy, StrategyContext, TargetPosition
from .common import FuturesEngineConfig, FuturesEngineResult, finalize_futures_result
from .funding import FundingSchedule, settle_funding_points
from .position import FuturesAccount
from .risk import MarkPriceSchedule, liquidate_if_needed, normalize_brackets

_EPS = 1e-9

LEGACY_RUNNER_FROZEN = True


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
        maintenance_brackets=(
            normalize_brackets(config.maintenance_brackets)
            if config.maintenance_brackets else []
        ),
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
    funding = FundingSchedule(
        config.funding_rates,
        enabled=config.funding_enabled,
        metadata=config.funding_metadata,
    )
    marks = MarkPriceSchedule(config.mark_price_bars)

    pending: TargetPosition | None = None

    for index, bar in enumerate(bars):
        open_price = float(bar["open"])
        high = float(bar["high"])
        low = float(bar["low"])
        close = float(bar["close"])
        volume = float(bar.get("volume", 0.0))
        time = int(bar["time"])
        previous_time = int(bars[index - 1]["time"]) if index > 0 else None
        mark_bar = marks.at(bar)
        before_open, at_open = funding.crossed(previous_time, time)

        # Funding points strictly between bar opens belong to the position
        # carried across the gap.
        settle_funding_points(account, before_open, mark_price=mark_bar["open"])

        liquidation = liquidate_if_needed(
            account, mark_bar, time=time, index=index, cost=config.cost,
            insurance_fee_rate=config.liquidation_insurance_fee,
        )
        if liquidation is not None:
            pending = None
            markers.append(_liquidation_marker(liquidation, account.liquidation_count))

        # 1) Reconcile to the target decided on the PREVIOUS close, at THIS open.
        if pending is not None:
            _reconcile(pending, account, broker, bar, index, open_price, volume, orders, markers)
            pending = None

        # Orders intended to flatten at this open execute before an exactly
        # coincident funding settlement.
        settle_funding_points(account, at_open, mark_price=mark_bar["open"])
        liquidation = liquidate_if_needed(
            account, mark_bar, time=time, index=index, cost=config.cost,
            insurance_fee_rate=config.liquidation_insurance_fee,
        )
        if liquidation is not None:
            markers.append(_liquidation_marker(liquidation, account.liquidation_count))

        # 2) Intrabar protective exits on the current signed position.  A
        # trailing level may only use excursions observed before this bar; OHLC
        # data does not reveal whether this bar's high happened before its low.
        if account.position is not None:
            exit_price, exit_reason = _check_protective_exit(account, open_price, high, low)
            if exit_price is not None:
                _close(account, broker, bar, index, exit_price, exit_reason, volume, orders, markers)
            elif account.position is not None:
                account.update_excursions(high, low)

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
            equity=account.equity(mark_bar["close"]),
            mark_price=mark_bar["close"],
            funding_rate=funding.rate_at(time),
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
        equity = account.equity(mark_bar["close"])
        peak_equity = max(peak_equity, equity)
        equity_series.append({"time": time, "value": round(equity, 6)})
        drawdown_series.append({
            "time": time,
            "value": round(0.0 if peak_equity == 0 else equity / peak_equity - 1, 6),
            "amount": round(equity - peak_equity, 6),
        })
        exposure_series.append({"time": time, "value": round(account.exposure(mark_bar["close"]), 6)})
        leverage_used = account.leverage_used(mark_bar["close"])
        leverage_series.append({"time": time, "value": round(leverage_used, 6)})
        account.max_leverage_used = max(account.max_leverage_used, leverage_used)

        if on_progress is not None and (index % progress_step == 0 or index == total - 1):
            on_progress(index + 1, total)

    return finalize_futures_result(
        account, config, equity_series, drawdown_series, exposure_series,
        leverage_series, markers, orders, indicator_accum,
        mark_price_audit=marks.audit(),
    )


def _liquidation_marker(event: dict[str, Any], count: int) -> dict[str, Any]:
    return {
        "time": int(event["time"]),
        "price": float(event["markPrice"]),
        "label": f"LQ{count}",
        "action": "liquidation",
        "side": "SELL" if float(event["positionQty"]) > 0 else "BUY",
        "direction": "LONG" if float(event["positionQty"]) > 0 else "SHORT",
    }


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
        if not _close(
            account, broker, bar, index, open_price, "reverse", volume, orders, markers
        ):
            return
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
           orders: list[dict[str, Any]], markers: list[dict[str, Any]]) -> bool:
    pos = account.position
    if pos is None:
        return True
    direction = pos.side
    # Closing a long sells; closing a short buys.
    order_side: Side = "SELL" if pos.sign > 0 else "BUY"
    qty = abs(pos.quantity)
    fill = broker.build_fill(side=order_side, reference_price=reference_price,
                             requested_quantity=qty, bar_volume=volume, is_maker=False,
                             enforce_min_notional=False)
    _record_order(orders, bar, order_side, reference_price, fill.quantity, fill,
                  rejected=fill.rejected, reason=fill.reject_reason or exit_reason)
    if fill.rejected:
        return False
    trade = account.close(fill, time=int(bar["time"]), index=index, exit_reason=exit_reason)
    if trade is not None:
        markers.append({"time": int(bar["time"]), "price": fill.fill_price,
                        "label": f"X{len(account.trades)}",
                        "action": "exit", "side": order_side, "direction": direction})
    return account.position is None


def _check_protective_exit(
    account: FuturesAccount,
    open_price: float,
    high: float,
    low: float,
) -> tuple[float | None, str]:
    pos = account.position
    if pos is None:
        return None, ""
    if pos.sign > 0:  # long
        if pos.trail_pct is not None:
            trail_level = pos.highest_price * (1 - pos.trail_pct)
            if low <= trail_level:
                return (open_price if open_price <= trail_level else trail_level), "trailing-stop"
        if pos.stop_price is not None and low <= pos.stop_price:
            return (open_price if open_price <= pos.stop_price else pos.stop_price), "stop-loss"
        if pos.take_price is not None and high >= pos.take_price:
            return (open_price if open_price >= pos.take_price else pos.take_price), "take-profit"
        return None, ""
    # short
    if pos.trail_pct is not None:
        trail_level = pos.lowest_price * (1 + pos.trail_pct)
        if high >= trail_level:
            return (open_price if open_price >= trail_level else trail_level), "trailing-stop"
    if pos.stop_price is not None and high >= pos.stop_price:
        return (open_price if open_price >= pos.stop_price else pos.stop_price), "stop-loss"
    if pos.take_price is not None and low <= pos.take_price:
        return (open_price if open_price <= pos.take_price else pos.take_price), "take-profit"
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
