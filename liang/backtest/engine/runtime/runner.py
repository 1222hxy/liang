"""Imperative-runtime bar backtest loop (``ctx.orders.place`` strategies).

A **sibling** of the declarative futures runner (``engine/futures/runner.py``):
same causal contract (decide on t's close → execute at t+1's open), same reuse of
``Broker`` / ``FuturesAccount`` / shared result finalization — so the report
metrics are computed identically. The difference is *how the strategy speaks*:
instead of returning a ``TargetPosition``, it calls ``ctx.orders.place(...)`` and
the ``BacktestOrderGateway`` matches those orders through a real lifecycle state
machine. The declarative runner is left completely untouched (zero regression).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from ..broker import Broker
from ..futures.common import (
    FuturesEngineConfig,
    FuturesEngineResult,
    finalize_futures_result,
)
from ..futures.funding import FundingSchedule, settle_funding_points
from ..futures.position import FuturesAccount
from ..futures.risk import MarkPriceSchedule, liquidate_if_needed, normalize_brackets
from .context import OrdersFacade, RuntimeContext
from .dispatcher import RuntimeEventDispatcher
from .latency import BarLatencyEngine
from .matching import BarMatcher
from .orders import BacktestOrderGateway
from .providers import AccountProvider, DataProvider, PositionProvider
from .risk import BacktestRiskEngine


@dataclass
class RuntimeEngineResult:
    """Futures engine result plus the order-lifecycle audit trail and fills."""

    result: FuturesEngineResult
    order_events: list[dict[str, Any]]
    order_fills: list[dict[str, Any]]


def run_runtime_backtest(bars: list[dict[str, Any]], strategy: Any, config: FuturesEngineConfig,
                         *, symbol: str = "",
                         on_progress: Callable[[int, int], None] | None = None) -> RuntimeEngineResult:
    """Run an imperative ``on_bar(ctx)`` strategy over the bar series.

    ``strategy`` must expose ``prepare(bars)`` and ``on_bar(ctx)`` (see
    ``strategies_runtime.py``). ``params`` is read for the strategy's own config.
    """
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
    matcher = BarMatcher(
        max_participation=config.max_participation,
        market_fill_policy=config.market_fill_policy,
    )
    latency = BarLatencyEngine(latency_bars=config.fill_latency_bars)
    risk = BacktestRiskEngine(
        max_leverage=config.risk_max_leverage,
        max_open_orders=config.risk_max_open_orders,
        max_order_notional=config.risk_max_order_notional,
    )
    gateway = BacktestOrderGateway(symbol, account, config.leverage, broker=broker,
                                   matcher=matcher, latency=latency, risk=risk)
    data = DataProvider(bars, symbol, "usdm_futures")
    account_prov = AccountProvider(account, config.cost)
    pos_prov = PositionProvider(account, symbol)
    orders_facade = OrdersFacade(gateway)
    ctx = RuntimeContext(
        data=data, account=account_prov, positions=pos_prov, orders=orders_facade,
        symbol=symbol, instrument_type="usdm_futures", params=getattr(strategy, "params", {}) or {},
    )
    dispatcher = RuntimeEventDispatcher(gateway, ctx)

    equity_series: list[dict[str, Any]] = []
    drawdown_series: list[dict[str, Any]] = []
    exposure_series: list[dict[str, Any]] = []
    leverage_series: list[dict[str, Any]] = []
    peak_equity = config.initial_capital
    total = len(bars)
    progress_step = max(1, total // 100)          # ~100 progress ticks, not one per bar
    funding = FundingSchedule(
        config.funding_rates,
        enabled=config.funding_enabled,
        metadata=config.funding_metadata,
    )
    marks = MarkPriceSchedule(config.mark_price_bars)
    initialized = False

    for index, bar in enumerate(bars):
        open_price = float(bar["open"])
        close = float(bar["close"])
        volume = float(bar.get("volume", 0.0))
        time = int(bar["time"])
        previous_time = int(bars[index - 1]["time"]) if index > 0 else None
        mark_bar = marks.at(bar)
        before_open, at_open = funding.crossed(previous_time, time)

        settle_funding_points(account, before_open, mark_price=mark_bar["open"])
        liquidation = liquidate_if_needed(
            account, mark_bar, time=time, index=index, cost=config.cost,
            insurance_fee_rate=config.liquidation_insurance_fee,
        )
        if liquidation is not None:
            gateway.expire_all(now=time, reason="liquidation")
            gateway.markers.append(_liquidation_marker(liquidation, account.liquidation_count))

        # 1) Match orders queued on the PREVIOUS close, at THIS bar's open/range.
        if liquidation is None:
            gateway.match(bar, broker, index)
        settle_funding_points(account, at_open, mark_price=mark_bar["open"])
        liquidation = liquidate_if_needed(
            account, mark_bar, time=time, index=index, cost=config.cost,
            insurance_fee_rate=config.liquidation_insurance_fee,
        )
        if liquidation is not None:
            gateway.expire_all(now=time, reason="liquidation")
            gateway.markers.append(_liquidation_marker(liquidation, account.liquidation_count))

        # 2) Time-based exit (engine-initiated, before the strategy speaks).
        if account.position is not None and config.max_hold_bars is not None:
            if index - account.position.entry_index >= config.max_hold_bars:
                gateway.force_close(bar, broker, close, "time-exit", volume, index)

        # 3) Advance the read-only context to this close (mark price = close).
        data._advance(index, mark_bar["close"], funding.rate_at(time))
        account_prov._advance(mark_bar["close"], gateway.reserved_margin())
        pos_prov._advance(mark_bar["close"], time)
        orders_facade._advance(time, mark_bar["close"])

        # 4) Strategy decides on THIS close (orders queued for next open); the
        #    final bar liquidates so equity reflects a flat book.
        is_last = index == len(bars) - 1
        if is_last:
            gateway.expire_all(now=time)
            if account.position is not None:
                gateway.force_close(bar, broker, close, "end-of-range", volume, index)
            dispatcher.dispatch_once()
            gateway.expire_all(now=time)
        else:
            if not initialized:
                initialize = getattr(strategy, "initialize_context", None)
                if not callable(initialize):
                    initialize = getattr(strategy, "initialize", None)
                if callable(initialize):
                    initialize(ctx)
                initialized = True
            dispatcher.dispatch_once()
            ctx.scheduler.advance(previous_time, time, ctx)
            strategy.on_bar(ctx)

        # 5) Mark-to-market on this close.
        equity = account.equity(mark_bar["close"])
        peak_equity = max(peak_equity, equity)
        equity_series.append({"time": time, "value": round(equity, 6)})
        drawdown_series.append({
            "time": time,
            "value": round(0.0 if peak_equity == 0 else equity / peak_equity - 1, 6),
            "amount": round(equity - peak_equity, 6),
        })
        exposure_series.append({"time": time, "value": round(account.exposure(mark_bar["close"]), 6)})
        leverage_series.append({"time": time, "value": round(account.leverage_used(mark_bar["close"]), 6)})

        if on_progress is not None and (index % progress_step == 0 or index == total - 1):
            on_progress(index + 1, total)

    indicator_accum = _build_indicator_series(strategy, bars)
    result = finalize_futures_result(
        account, config, equity_series, drawdown_series, exposure_series,
        leverage_series, gateway.markers, gateway.order_records, indicator_accum,
        mark_price_audit=marks.audit(),
    )
    result.events.extend(dispatcher.report_events)
    result.events.sort(key=lambda event: int(event.get("time", 0)))
    return RuntimeEngineResult(
        result=result,
        order_events=[event.to_dict() for event in gateway.events],
        order_fills=[fill.to_dict() for fill in gateway.fill_records],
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


def _build_indicator_series(strategy: Any, bars: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Adapt ``strategy.indicator_series()`` (bar-aligned) to report points."""
    series = getattr(strategy, "indicator_series", None)
    if series is None:
        return {}
    accum: dict[str, list[dict[str, Any]]] = {}
    for name, values in series().items():
        points: list[dict[str, Any]] = []
        for bar, value in zip(bars, values):
            if value is not None:
                points.append({"time": int(bar["time"]), "value": round(float(value), 8)})
        if points:
            accum[name] = points
    return accum
