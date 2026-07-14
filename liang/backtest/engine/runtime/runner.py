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

from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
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
from .checkpoint import (
    RUNTIME_CHECKPOINT_ENGINE,
    RUNTIME_CHECKPOINT_VERSION,
    checkpoint_fingerprint,
    config_fingerprint,
    json_clone,
    normalize_checkpoint,
    restore_account,
    snapshot_account,
)
from .artifacts import strategy_execution_identity
from .context import OrdersFacade, RuntimeContext, StrategyState
from .config import RunConfig
from .dispatcher import RuntimeEventDispatcher
from .drivers import ReplayDriver
from .lifecycle import StrategyLifecycle
from .latency import BarLatencyEngine
from .matching import BarMatcher
from .orders import BacktestOrderGateway
from .providers import AccountProvider, DataProvider, PositionProvider
from .risk_gate import (
    RuntimeRiskLimits,
    build_runtime_risk_evidence,
    decimal_from_number,
    positive_limit,
    resolve_strategy_risk_settings,
)


@dataclass
class RuntimeEngineResult:
    """Futures engine result plus the order-lifecycle audit trail and fills."""

    result: FuturesEngineResult
    order_events: list[dict[str, Any]]
    order_fills: list[dict[str, Any]]
    custom_series: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    checkpoint: dict[str, Any] | None = None
    run_config: RunConfig | None = None
    driver: dict[str, Any] = field(default_factory=dict)
    strategy_identity: dict[str, Any] = field(default_factory=dict)
    risk_capability_status: str = "active"
    risk_enforcement_status: str = "unavailable"
    risk_evidence: dict[str, Any] | None = None
    risk_evidence_error: str = ""


def _runtime_risk_limits(config: FuturesEngineConfig) -> RuntimeRiskLimits:
    initial_equity = positive_limit(config.initial_capital)
    symbol_cap = min(
        positive_limit(config.risk_max_symbol_notional),
        positive_limit(
            initial_equity * decimal_from_number(config.max_position_fraction)
        ),
    )
    account_cap = min(
        positive_limit(config.risk_max_total_notional),
        positive_limit(
            initial_equity * decimal_from_number(config.max_total_exposure)
        ),
    )
    return RuntimeRiskLimits(
        max_leverage=positive_limit(config.risk_max_leverage),
        max_open_orders=(
            config.risk_max_open_orders
            if config.risk_max_open_orders is not None
            else 1_000_000
        ),
        max_order_notional=positive_limit(config.risk_max_order_notional),
        max_symbol_notional=symbol_cap,
        max_account_notional=account_cap,
        max_margin_utilization=Decimal(1),
        dynamic_account_budget=account_cap,
        dynamic_strategy_budget=account_cap,
        dynamic_symbol_budget=symbol_cap,
    )


def run_runtime_backtest(bars: list[dict[str, Any]] | dict[str, list[dict[str, Any]]],
                         strategy: Any, config: FuturesEngineConfig,
                         *, symbol: str = "",
                         on_progress: Callable[[int, int], None] | None = None,
                         checkpoint_at: int | None = None,
                         resume_from: Mapping[str, Any] | None = None) -> RuntimeEngineResult:
    """Run an imperative ``on_bar(ctx)`` strategy over the bar series.

    ``strategy`` must expose ``prepare(bars)`` and ``on_bar(ctx)`` (see
    ``strategies_runtime.py``). ``params`` is read for the strategy's own config.
    """
    if isinstance(bars, dict):
        return _run_multi_runtime_backtest(
            bars,
            strategy,
            config,
            symbol=symbol,
            on_progress=on_progress,
            checkpoint_at=checkpoint_at,
            resume_from=resume_from,
        )
    if len(bars) < 2:
        raise ValueError("Need at least 2 bars to run the engine.")
    normalized_symbol = str(symbol).upper()
    configured_symbol = normalized_symbol or str(
        bars[0].get("symbol") or "PRIMARY"
    ).upper()
    run_config = RunConfig(
        market=config.market_type,
        symbols=(configured_symbol,),
        primary_symbol=configured_symbol,
        timeframe=str(bars[0].get("interval") or "1m"),
        margin_mode=("cash" if config.market_type == "spot" else config.margin_mode),
        position_mode=config.position_mode,
        leverage_by_symbol={configured_symbol: config.leverage},
        execution_mode="bar",
    )
    strategy_identity = strategy_execution_identity(strategy)
    data_signature = checkpoint_fingerprint(bars)
    engine_signature = config_fingerprint(config)
    checkpoint_state = _load_runtime_checkpoint(
        resume_from,
        mode="single",
        symbol=normalized_symbol,
        data_signature=data_signature,
        config_signature=engine_signature,
        run_config=run_config,
        strategy_identity=strategy_identity,
        total=len(bars),
    )
    stop_index = _validate_checkpoint_at(
        checkpoint_at,
        total=len(bars),
        resumed_cursor=(
            int(checkpoint_state["cursor"])
            if checkpoint_state is not None
            else None
        ),
    )
    if checkpoint_state is not None:
        _reset_strategy_for_resume(strategy)
    strategy.prepare(bars)

    broker = Broker(config.rules, config.cost)
    account = FuturesAccount(
        initial_capital=config.initial_capital,
        symbols=(configured_symbol,),
        market_type=config.market_type,
        leverage=config.leverage,
        margin_mode=config.margin_mode,
        max_position_fraction=config.max_position_fraction,
        max_total_exposure=config.max_total_exposure,
        maintenance_brackets=(
            normalize_brackets(config.maintenance_brackets)
            if config.maintenance_brackets else []
        ),
    )
    if checkpoint_state is not None:
        restore_account(account, checkpoint_state["account"])
    matcher = BarMatcher(
        max_participation=config.max_participation,
        market_fill_policy=config.market_fill_policy,
    )
    latency = BarLatencyEngine(latency_bars=config.fill_latency_bars)
    risk_limits = _runtime_risk_limits(config)
    strategy_id, risk_mode, clip_policy = resolve_strategy_risk_settings(strategy)
    gateway = BacktestOrderGateway(
        symbol,
        account,
        config.leverage,
        broker=broker,
        matcher=matcher,
        latency=latency,
        risk_limits=risk_limits,
        allow_short=config.market_type == "futures",
        require_reference_price=True,
        strategy_id=strategy_id,
        risk_mode=risk_mode,
        clip_policy=clip_policy,
        risk_strategies=tuple(getattr(strategy, "runtime_risk_specs", ())),
    )
    execution_driver = ReplayDriver(
        run_config,
        model="bar-next-open-v1",
    )
    gateway.bind_execution_driver(execution_driver)
    if checkpoint_state is not None:
        execution_driver.restore(checkpoint_state["executionDriver"])
        gateway.restore_state(checkpoint_state["orders"])
    instrument_type = "spot" if config.market_type == "spot" else "usdm_futures"
    data = DataProvider(bars, symbol, instrument_type)
    account_prov = AccountProvider(
        account,
        config.cost,
        account_type="SPOT" if config.market_type == "spot" else "USDM_FUTURES",
    )
    pos_prov = PositionProvider(account, symbol)
    orders_facade = OrdersFacade(gateway)
    ctx = RuntimeContext(
        data=data, account=account_prov, positions=pos_prov, orders=orders_facade,
        symbol=symbol, instrument_type=instrument_type, params=getattr(strategy, "params", {}) or {},
        risk=gateway.risk_context,
        state=StrategyState(
            checkpoint_state["strategyState"]
            if checkpoint_state is not None
            else None
        ),
        candidate_symbols=(symbol,),
    )
    dispatcher = RuntimeEventDispatcher(
        gateway, ctx, report_events=ctx.runtime_events
    )
    lifecycle = StrategyLifecycle(ctx, dispatcher)

    prefix = (
        checkpoint_state.get("series") or {}
        if checkpoint_state is not None
        else {}
    )
    equity_series: list[dict[str, Any]] = list(prefix.get("equity") or [])
    drawdown_series: list[dict[str, Any]] = list(prefix.get("drawdown") or [])
    exposure_series: list[dict[str, Any]] = list(prefix.get("exposure") or [])
    leverage_series: list[dict[str, Any]] = list(prefix.get("leverage") or [])
    peak_equity = (
        float(checkpoint_state["runner"]["peakEquity"])
        if checkpoint_state is not None
        else config.initial_capital
    )
    risk_stopped = bool(
        checkpoint_state and checkpoint_state["runner"].get("riskStopped", False)
    )
    total = len(bars)
    progress_step = max(1, total // 100)          # ~100 progress ticks, not one per bar
    funding = FundingSchedule(
        config.funding_rates,
        enabled=config.funding_enabled,
        metadata=config.funding_metadata,
    )
    marks = MarkPriceSchedule(config.mark_price_bars)
    start_index = 0
    if checkpoint_state is not None:
        runner_state = checkpoint_state["runner"]
        cursor = int(checkpoint_state["cursor"])
        marks.restore(runner_state["markSchedule"])
        restored_mark = float(runner_state["lastMark"])
        restored_time = int(bars[cursor]["time"])
        data._advance(cursor, restored_mark, funding.rate_at(restored_time))
        account_prov._advance(restored_mark, gateway.reserved_margin())
        pos_prov._advance(restored_mark, restored_time)
        orders_facade._advance(restored_time, restored_mark, symbol)
        _restore_runtime_objects(
            strategy,
            ctx,
            account,
            gateway,
            dispatcher,
            lifecycle,
            checkpoint_state,
        )
        start_index = cursor + 1

    emitted_checkpoint: dict[str, Any] | None = None
    for index in range(start_index, len(bars)):
        bar = bars[index]
        close = float(bar["close"])
        volume = float(bar.get("volume", 0.0))
        time = int(bar["time"])
        previous_time = int(bars[index - 1]["time"]) if index > 0 else None
        mark_bar = marks.at(bar)
        before_open, at_open = funding.crossed(previous_time, time)

        settle_funding_points(account, before_open, mark_price=mark_bar["open"])
        opening_mark = {
            key: float(mark_bar["open"])
            for key in ("open", "high", "low", "close")
        }
        liquidation = (
            liquidate_if_needed(
                account, opening_mark, time=time, index=index, cost=config.cost,
                insurance_fee_rate=config.liquidation_insurance_fee,
            )
            if config.market_type == "futures" else None
        )
        if liquidation is not None:
            gateway.expire_all(now=time, reason="liquidation")
            gateway.markers.append(_liquidation_marker(liquidation, account.liquidation_count))

        if risk_stopped:
            gateway.expire_all(now=time, reason="max-drawdown-stop")
            if account.position is not None:
                gateway.force_close(
                    bar, broker, float(bar["open"]), "max-drawdown-stop",
                    volume, index,
                )

        # 1) Match only fills causally executable at this bar's open.
        liquidity_budget = None
        if liquidation is None:
            liquidity_budget = gateway.match(
                bar,
                broker,
                index,
                mark_bar=mark_bar,
                phase="open",
            )

        # Funding at the exact open observes the portfolio after open-phase
        # orders, but cannot charge a conditional that triggers later in-bar.
        settle_funding_points(account, at_open, mark_price=mark_bar["open"])
        range_position_ids = (
            {id(account.position)} if account.position is not None else set()
        )
        liquidation = (
            liquidate_if_needed(
                account, mark_bar, time=time, index=index, cost=config.cost,
                insurance_fee_rate=config.liquidation_insurance_fee,
            )
            if config.market_type == "futures" else None
        )
        if liquidation is not None:
            gateway.expire_all(now=time, reason="liquidation")
            gateway.markers.append(_liquidation_marker(liquidation, account.liquidation_count))

        # 2) Range liquidation has priority over orders touched later in the
        # bar. Positions first opened intrabar are therefore evaluated from the
        # next bar, instead of against an extreme that may predate their entry.
        if liquidation is None and not risk_stopped:
            gateway.match(
                bar,
                broker,
                index,
                mark_bar=mark_bar,
                phase="intrabar",
                liquidity_budget=liquidity_budget,
            )
        if (
            account.position is not None
            and id(account.position) in range_position_ids
        ):
            account.update_excursions(
                float(bar["high"]),
                float(bar["low"]),
            )

        # 3) Time-based exit (engine-initiated, before the strategy speaks).
        if account.position is not None and config.max_hold_bars is not None:
            if index - account.position.entry_index >= config.max_hold_bars:
                gateway.force_close(bar, broker, close, "time-exit", volume, index)

        # 4) Advance the read-only context to this close (mark price = close).
        data._advance(index, mark_bar["close"], funding.rate_at(time))
        account_prov._advance(mark_bar["close"], gateway.reserved_margin())
        pos_prov._advance(mark_bar["close"], time)
        orders_facade._advance(time, mark_bar["close"], symbol)

        # 5) Strategy decides on THIS close (orders queued for next open); the
        #    final bar liquidates so equity reflects a flat book.
        is_last = index == len(bars) - 1
        if is_last:
            gateway.expire_all(now=time)
            if account.position is not None:
                gateway.force_close(bar, broker, close, "end-of-range", volume, index)
            lifecycle.dispatch_callbacks()
            gateway.expire_all(now=time)
        elif not risk_stopped:
            lifecycle.dispatch_bar(
                strategy,
                previous_time=previous_time,
                now=time,
            )

        # 6) Mark-to-market on this close.
        equity = account.equity(mark_bar["close"])
        peak_equity = max(peak_equity, equity)
        equity_series.append({"time": time, "value": round(equity, 6)})
        drawdown = 0.0 if peak_equity == 0 else equity / peak_equity - 1
        drawdown_series.append({
            "time": time,
            "value": round(drawdown, 6),
            "amount": round(equity - peak_equity, 6),
        })
        exposure_series.append({"time": time, "value": round(account.exposure(mark_bar["close"]), 6)})
        leverage_used = account.leverage_used(mark_bar["close"])
        leverage_series.append({"time": time, "value": round(leverage_used, 6)})
        account.max_leverage_used = max(account.max_leverage_used, leverage_used)
        if _drawdown_stop_reached(drawdown, config.max_drawdown_stop) and not risk_stopped:
            risk_stopped = True
            gateway.expire_all(now=time, reason="max-drawdown-stop")
            ctx.runtime_events.append({
                "type": "risk-stop", "reason": "max-drawdown-stop",
                "time": time, "drawdown": round(abs(drawdown), 6),
                "limit": config.max_drawdown_stop,
            })

        if on_progress is not None and (index % progress_step == 0 or index == total - 1):
            on_progress(index + 1, total)
        if stop_index == index:
            emitted_checkpoint = _build_runtime_checkpoint(
                mode="single",
                symbol=normalized_symbol,
                cursor=index,
                total=total,
                data_signature=data_signature,
                config_signature=engine_signature,
                ctx=ctx,
                account=account,
                gateway=gateway,
                dispatcher=dispatcher,
                strategy=strategy,
                equity_series=equity_series,
                drawdown_series=drawdown_series,
                exposure_series=exposure_series,
                leverage_series=leverage_series,
                runner_state={
                    "peakEquity": peak_equity,
                    "riskStopped": risk_stopped,
                    "lastMark": float(mark_bar["close"]),
                    "markSchedule": marks.snapshot(),
                },
                run_config=run_config,
                execution_driver=execution_driver,
                strategy_identity=strategy_identity,
            )
            break

    indicator_accum = _build_indicator_series(strategy, bars)
    result = finalize_futures_result(
        account, config, equity_series, drawdown_series, exposure_series,
        leverage_series, gateway.markers, gateway.order_records, indicator_accum,
        mark_price_audit=marks.audit(),
    )
    result.events.extend(ctx.runtime_events)
    result.events.sort(key=lambda event: int(event.get("time", 0)))
    evidence = build_runtime_risk_evidence(
        gateway._risk_controller,
        generated_at_ms=(
            int(equity_series[-1]["time"]) * 1000 if equity_series else 0
        ),
    )
    return RuntimeEngineResult(
        result=result,
        order_events=[event.to_dict() for event in gateway.events],
        order_fills=[fill.to_dict() for fill in gateway.fill_records],
        custom_series=_build_custom_series(strategy),
        checkpoint=emitted_checkpoint,
        run_config=run_config,
        driver=execution_driver.descriptor(),
        strategy_identity=strategy_identity,
        risk_capability_status=evidence["riskCapabilityStatus"],
        risk_enforcement_status=evidence["riskEnforcementStatus"],
        risk_evidence=evidence["riskEvidence"],
        risk_evidence_error=evidence["riskEvidenceError"],
    )


def _liquidation_marker(event: dict[str, Any], count: int) -> dict[str, Any]:
    marker = {
        "time": int(event["time"]),
        "price": float(event["markPrice"]),
        "label": f"LQ{count}",
        "action": "liquidation",
        "side": "SELL" if float(event["positionQty"]) > 0 else "BUY",
        "direction": "LONG" if float(event["positionQty"]) > 0 else "SHORT",
    }
    if event.get("symbol"):
        marker["symbol"] = event["symbol"]
    return marker


def _load_runtime_checkpoint(
    resume_from: Mapping[str, Any] | None,
    *,
    mode: str,
    symbol: str,
    data_signature: str,
    config_signature: str,
    run_config: RunConfig,
    strategy_identity: Mapping[str, Any],
    total: int,
) -> dict[str, Any] | None:
    if resume_from is None:
        return None
    checkpoint = normalize_checkpoint(resume_from)
    identity = checkpoint["identity"]
    shared = checkpoint["sharedKernel"]
    driver = checkpoint["driverState"]
    expected = {
        "mode": mode,
        "symbol": symbol,
        "dataFingerprint": data_signature,
        "configFingerprint": config_signature,
        "runConfig": run_config.to_dict(),
        "strategyIdentity": dict(strategy_identity),
    }
    for key, value in expected.items():
        if identity.get(key) != value:
            raise ValueError(f"checkpoint {key} does not match this runtime input")
    cursor = driver.get("cursor")
    if isinstance(cursor, bool) or not isinstance(cursor, int) or not 0 <= cursor < total:
        raise ValueError("checkpoint cursor is outside the runtime timeline")
    if driver.get("totalBars") != total:
        raise ValueError("checkpoint totalBars does not match this runtime input")
    series = shared.get("reportSeries")
    if not isinstance(series, dict) or any(
        len(series.get(name) or []) != cursor + 1
        for name in ("equity", "drawdown", "exposure", "leverage")
    ):
        raise ValueError("checkpoint report series do not match its cursor")
    return {
        "cursor": cursor,
        "totalBars": driver["totalBars"],
        "strategyState": shared.get("strategyState"),
        "strategyRuntime": shared.get("strategyRuntime"),
        "account": shared.get("account"),
        "orders": shared.get("orders"),
        "scheduler": shared.get("scheduler"),
        "dispatcher": shared.get("dispatcher"),
        "runtimeEvents": shared.get("runtimeEvents"),
        "series": series,
        "runner": driver.get("runner"),
        "executionDriver": driver.get("executionDriver"),
    }


def _validate_checkpoint_at(
    checkpoint_at: int | None,
    *,
    total: int,
    resumed_cursor: int | None,
) -> int | None:
    if checkpoint_at is None:
        return None
    if isinstance(checkpoint_at, bool) or not isinstance(checkpoint_at, int):
        raise ValueError("checkpoint_at must be a zero-based integer bar index")
    if not 0 <= checkpoint_at < total:
        raise ValueError("checkpoint_at is outside the runtime timeline")
    if resumed_cursor is not None and checkpoint_at <= resumed_cursor:
        raise ValueError("checkpoint_at must be after the resumed checkpoint cursor")
    return checkpoint_at


def _drawdown_stop_reached(drawdown: float, limit: float | None) -> bool:
    if limit is None:
        return False
    threshold = float(limit)
    if not 0 < threshold <= 1:
        raise ValueError("max_drawdown_stop must be in (0, 1]")
    return drawdown <= -threshold


def _reset_strategy_for_resume(strategy: Any) -> None:
    reset = getattr(strategy, "reset_for_resume", None)
    if callable(reset):
        reset()


def _snapshot_strategy_runtime(strategy: Any) -> dict[str, Any]:
    snapshot = getattr(strategy, "checkpoint_runtime_state", None)
    if not callable(snapshot):
        return {}
    state = snapshot()
    if not isinstance(state, Mapping):
        raise ValueError("strategy runtime checkpoint hook must return an object")
    return json_clone(dict(state), label="strategy runtime checkpoint")


def _restore_strategy_runtime(
    strategy: Any,
    snapshot: Mapping[str, Any],
) -> None:
    if not snapshot:
        return
    restore = getattr(strategy, "restore_runtime_state", None)
    if not callable(restore):
        raise ValueError(
            "strategy runtime checkpoint cannot be restored by this strategy"
        )
    restore(dict(snapshot))


def _restore_runtime_objects(
    strategy: Any,
    ctx: RuntimeContext,
    account: FuturesAccount,
    gateway: BacktestOrderGateway,
    dispatcher: RuntimeEventDispatcher,
    lifecycle: StrategyLifecycle,
    checkpoint: dict[str, Any],
) -> None:
    """Re-register code-owned callbacks, then replace every data-owned cursor."""
    lifecycle.initialize(strategy)
    ctx.state.restore(checkpoint["strategyState"])
    restore_account(account, checkpoint["account"])
    gateway.restore_state(checkpoint["orders"])
    ctx.universe.restore_from_state()
    ctx.runtime_events.clear()
    ctx.runtime_events.extend(
        json_clone(
            checkpoint.get("runtimeEvents") or [],
            label="runtime event checkpoint",
        )
    )
    ctx.scheduler.restore(checkpoint["scheduler"])
    _restore_strategy_runtime(
        strategy,
        checkpoint.get("strategyRuntime") or {},
    )
    dispatcher.restore(checkpoint["dispatcher"])


def _build_runtime_checkpoint(
    *,
    mode: str,
    symbol: str,
    cursor: int,
    total: int,
    data_signature: str,
    config_signature: str,
    ctx: RuntimeContext,
    account: FuturesAccount,
    gateway: BacktestOrderGateway,
    dispatcher: RuntimeEventDispatcher,
    strategy: Any,
    equity_series: list[dict[str, Any]],
    drawdown_series: list[dict[str, Any]],
    exposure_series: list[dict[str, Any]],
    leverage_series: list[dict[str, Any]],
    runner_state: dict[str, Any],
    run_config: RunConfig,
    execution_driver: ReplayDriver,
    strategy_identity: Mapping[str, Any],
) -> dict[str, Any]:
    checkpoint = {
        "engine": RUNTIME_CHECKPOINT_ENGINE,
        "version": RUNTIME_CHECKPOINT_VERSION,
        "identity": {
            "mode": mode,
            "symbol": symbol,
            "dataFingerprint": data_signature,
            "configFingerprint": config_signature,
            "runConfig": run_config.to_dict(),
            "strategyIdentity": dict(strategy_identity),
        },
        "sharedKernel": {
            "strategyState": ctx.state.snapshot(),
            "strategyRuntime": _snapshot_strategy_runtime(strategy),
            "account": snapshot_account(account),
            "orders": gateway.snapshot_state(),
            "scheduler": ctx.scheduler.snapshot(),
            "dispatcher": dispatcher.snapshot(),
            "runtimeEvents": list(ctx.runtime_events),
            "reportSeries": {
                "equity": equity_series,
                "drawdown": drawdown_series,
                "exposure": exposure_series,
                "leverage": leverage_series,
            },
        },
        "driverState": {
            "cursor": cursor,
            "totalBars": total,
            "executionDriver": dict(execution_driver.snapshot()),
            "runner": runner_state,
        },
    }
    return json_clone(checkpoint, label="runtime checkpoint")


def _run_multi_runtime_backtest(
    bars_by_symbol: dict[str, list[dict[str, Any]]],
    strategy: Any,
    config: FuturesEngineConfig,
    *,
    symbol: str,
    on_progress: Callable[[int, int], None] | None,
    checkpoint_at: int | None,
    resume_from: Mapping[str, Any] | None,
) -> RuntimeEngineResult:
    normalized = {
        str(key).upper(): sorted(value, key=lambda row: int(row["time"]))
        for key, value in bars_by_symbol.items()
    }
    symbols = sorted(normalized)
    primary = str(symbol).upper() if symbol else (symbols[0] if symbols else "")
    if primary not in normalized:
        raise ValueError(f"primary symbol {primary!r} has no bars")
    run_config = RunConfig(
        market=config.market_type,
        symbols=tuple(symbols),
        primary_symbol=primary,
        timeframe=str(normalized[primary][0].get("interval") or "1m"),
        margin_mode=("cash" if config.market_type == "spot" else config.margin_mode),
        position_mode=config.position_mode,
        leverage_by_symbol={item: config.leverage for item in symbols},
        execution_mode="bar",
    )
    strategy_identity = strategy_execution_identity(strategy)
    instrument_type = "spot" if config.market_type == "spot" else "usdm_futures"
    data = DataProvider(normalized, primary, instrument_type)
    alignment = data.alignment
    if alignment is None or len(alignment.timeline) < 2:
        raise ValueError("Need at least 2 aligned clock points to run the engine.")
    data_signature = checkpoint_fingerprint({
        item: normalized[item] for item in sorted(normalized)
    })
    engine_signature = config_fingerprint(config)
    checkpoint_state = _load_runtime_checkpoint(
        resume_from,
        mode="multi",
        symbol=primary,
        data_signature=data_signature,
        config_signature=engine_signature,
        run_config=run_config,
        strategy_identity=strategy_identity,
        total=len(alignment.timeline),
    )
    stop_index = _validate_checkpoint_at(
        checkpoint_at,
        total=len(alignment.timeline),
        resumed_cursor=(
            int(checkpoint_state["cursor"])
            if checkpoint_state is not None
            else None
        ),
    )
    if checkpoint_state is not None:
        _reset_strategy_for_resume(strategy)
    strategy.prepare(normalized[primary])

    brokers = {
        item: Broker(config.rules_by_symbol.get(item, config.rules), config.cost)
        for item in symbols
    }
    account = FuturesAccount(
        initial_capital=config.initial_capital, market_type=config.market_type,
        symbols=tuple(symbols),
        leverage=config.leverage,
        margin_mode=config.margin_mode,
        max_position_fraction=config.max_position_fraction,
        max_total_exposure=config.max_total_exposure,
        maintenance_brackets=[], multi_symbol_mode=True,
        required_maintenance_symbols=set(symbols),
    )
    for item in symbols:
        rows = config.maintenance_brackets_by_symbol.get(item)
        if rows is None and item == primary:
            rows = config.maintenance_brackets
        if rows:
            account.set_maintenance_brackets(item, normalize_brackets(rows))
    if checkpoint_state is not None:
        restore_account(account, checkpoint_state["account"])
    strategy_id, risk_mode, clip_policy = resolve_strategy_risk_settings(strategy)
    gateway = BacktestOrderGateway(
        primary, account, config.leverage, broker=brokers,
        matcher=BarMatcher(
            max_participation=config.max_participation,
            market_fill_policy=config.market_fill_policy,
        ),
        latency=BarLatencyEngine(latency_bars=config.fill_latency_bars),
        risk_limits=_runtime_risk_limits(config),
        allow_short=config.market_type == "futures",
        require_reference_price=True,
        strategy_id=strategy_id,
        risk_mode=risk_mode,
        clip_policy=clip_policy,
        risk_strategies=tuple(getattr(strategy, "runtime_risk_specs", ())),
    )
    execution_driver = ReplayDriver(
        run_config,
        model="bar-next-open-v1",
    )
    gateway.bind_execution_driver(execution_driver)
    if checkpoint_state is not None:
        execution_driver.restore(checkpoint_state["executionDriver"])
        gateway.restore_state(checkpoint_state["orders"])
    account_prov = AccountProvider(
        account,
        config.cost,
        account_type="SPOT" if config.market_type == "spot" else "USDM_FUTURES",
    )
    pos_prov = PositionProvider(account, [primary, *symbols])
    orders_facade = OrdersFacade(gateway)
    ctx = RuntimeContext(
        data=data, account=account_prov, positions=pos_prov, orders=orders_facade,
        symbol=primary, instrument_type=instrument_type,
        params=getattr(strategy, "params", {}) or {},
        risk=gateway.risk_context,
        state=StrategyState(
            checkpoint_state["strategyState"]
            if checkpoint_state is not None
            else None
        ),
        candidate_symbols=tuple(dict.fromkeys((primary, *symbols))),
    )
    dispatcher = RuntimeEventDispatcher(
        gateway, ctx, report_events=ctx.runtime_events
    )
    lifecycle = StrategyLifecycle(ctx, dispatcher)
    funding = {
        item: FundingSchedule(
            config.funding_rates_by_symbol.get(
                item, config.funding_rates if item == primary else []
            ),
            enabled=config.funding_enabled,
            metadata=config.funding_metadata_by_symbol.get(
                item, config.funding_metadata if item == primary else {}
            ),
        ) for item in symbols
    }
    marks = {
        item: MarkPriceSchedule(config.mark_price_bars_by_symbol.get(
            item, config.mark_price_bars if item == primary else []
        )) for item in symbols
    }
    runner_checkpoint = (
        checkpoint_state.get("runner") or {}
        if checkpoint_state is not None
        else {}
    )
    last_marks: dict[str, float] = {
        str(item): float(mark)
        for item, mark in dict(runner_checkpoint.get("lastMarks") or {}).items()
    }
    last_bars: dict[str, dict[str, Any]] = {
        str(item): dict(bar)
        for item, bar in dict(runner_checkpoint.get("lastBars") or {}).items()
    }
    restored_symbol_times = dict(
        runner_checkpoint.get("previousSymbolTime") or {}
    )
    previous_symbol_time: dict[str, int | None] = {
        item: (
            None
            if restored_symbol_times.get(item) is None
            else int(restored_symbol_times[item])
        )
        for item in symbols
    }
    prefix = (
        checkpoint_state.get("series") or {}
        if checkpoint_state is not None
        else {}
    )
    equity_series: list[dict[str, Any]] = list(prefix.get("equity") or [])
    drawdown_series: list[dict[str, Any]] = list(prefix.get("drawdown") or [])
    exposure_series: list[dict[str, Any]] = list(prefix.get("exposure") or [])
    leverage_series: list[dict[str, Any]] = list(prefix.get("leverage") or [])
    peak_equity = (
        float(runner_checkpoint["peakEquity"])
        if checkpoint_state is not None
        else config.initial_capital
    )
    risk_stopped = bool(runner_checkpoint.get("riskStopped", False))
    total = len(alignment.timeline)
    progress_step = max(1, total // 100)
    start_index = 0
    if checkpoint_state is not None:
        cursor = int(checkpoint_state["cursor"])
        mark_schedules = dict(runner_checkpoint.get("markSchedules") or {})
        for item in symbols:
            marks[item].restore(mark_schedules[item])
        restored_time = int(alignment.timeline[cursor])
        data._advance(cursor, last_marks, {
            item: funding[item].rate_at(restored_time) for item in symbols
        })
        account_prov._advance(last_marks, gateway.reserved_margin())
        pos_prov._advance(last_marks, restored_time)
        orders_facade._advance(restored_time, last_marks, primary)
        _restore_runtime_objects(
            strategy,
            ctx,
            account,
            gateway,
            dispatcher,
            lifecycle,
            checkpoint_state,
        )
        start_index = cursor + 1

    emitted_checkpoint: dict[str, Any] | None = None
    for clock_index in range(start_index, total):
        time = alignment.timeline[clock_index]
        fresh: dict[str, tuple[dict[str, Any], dict[str, float]]] = {}
        for item in symbols:
            if alignment.stale[item][clock_index]:
                continue
            source_index = alignment.visible_indices[item][clock_index]
            bar = {**normalized[item][source_index], "symbol": item}
            mark_bar = marks[item].at(bar)
            fresh[item] = (bar, mark_bar)
            last_bars[item] = bar
            last_marks[item] = float(mark_bar["open"])

        crossed: dict[str, tuple[Any, Any]] = {}
        for item in symbols:
            if item not in fresh:
                continue
            _, mark_bar = fresh[item]
            crossed[item] = funding[item].crossed(previous_symbol_time[item], int(time))
            settle_funding_points(
                account, crossed[item][0], mark_price=mark_bar["open"], symbol=item
            )
        liquidated = (
            _liquidate_multi_if_needed(
                account, last_marks, gateway, time, clock_index, config,
                mark_bars={},
                source_indices={
                    item: alignment.visible_indices[item][clock_index]
                    for item in account.positions
                },
            )
            if config.market_type == "futures" else False
        )

        if risk_stopped:
            gateway.expire_all(now=int(time), reason="max-drawdown-stop")
            for item in symbols:
                if item not in fresh or account.get_position(item) is None:
                    continue
                bar = fresh[item][0]
                source_index = alignment.visible_indices[item][clock_index]
                gateway.force_close(
                    bar, brokers[item], float(bar["open"]), "max-drawdown-stop",
                    float(bar.get("volume", 0.0)), clock_index, symbol=item,
                    now=int(time), position_index=source_index,
                )

        liquidity_budgets: dict[str, Any] = {}
        if not liquidated and not risk_stopped:
            for item in symbols:
                if item not in fresh:
                    continue
                liquidity_budgets[item] = gateway.match(
                    fresh[item][0], brokers[item], clock_index,
                    position_index=alignment.visible_indices[item][clock_index],
                    mark_bar=fresh[item][1],
                    phase="open",
                )

        for item in symbols:
            if item not in fresh:
                continue
            _, mark_bar = fresh[item]
            settle_funding_points(
                account, crossed[item][1], mark_price=mark_bar["open"], symbol=item
            )
            previous_symbol_time[item] = int(time)
        range_position_ids = {
            item: id(position)
            for item, position in account.positions.items()
        }
        if config.market_type == "futures" and not liquidated:
            liquidated = _liquidate_multi_if_needed(
                account, last_marks, gateway, time, clock_index, config,
                mark_bars={item: value[1] for item, value in fresh.items()},
                source_indices={
                    item: alignment.visible_indices[item][clock_index]
                    for item in account.positions
                },
            )

        if not liquidated and not risk_stopped:
            for item in symbols:
                if item not in fresh:
                    continue
                gateway.match(
                    fresh[item][0], brokers[item], clock_index,
                    position_index=alignment.visible_indices[item][clock_index],
                    mark_bar=fresh[item][1],
                    phase="intrabar",
                    liquidity_budget=liquidity_budgets.get(item),
                )

        for item, (bar, _) in fresh.items():
            position = account.get_position(item)
            if (
                position is not None
                and id(position) == range_position_ids.get(item)
            ):
                account.update_excursions(
                    float(bar["high"]),
                    float(bar["low"]),
                    symbol=item,
                )

        for item, (_, mark_bar) in fresh.items():
            last_marks[item] = float(mark_bar["close"])

        if config.max_hold_bars is not None:
            for item in sorted(fresh):
                pos = account.get_position(item)
                source_index = alignment.visible_indices[item][clock_index]
                if pos is None or source_index - pos.entry_index < config.max_hold_bars:
                    continue
                bar = fresh[item][0]
                gateway.force_close(
                    bar, brokers[item], float(bar["close"]), "time-exit",
                    float(bar.get("volume", 0.0)), clock_index, symbol=item,
                    position_index=source_index,
                )

        data._advance(clock_index, last_marks, {
            item: funding[item].rate_at(int(time)) for item in symbols
        })
        account_prov._advance(last_marks, gateway.reserved_margin())
        pos_prov._advance(last_marks, int(time))
        orders_facade._advance(int(time), last_marks, primary)

        is_last = clock_index == total - 1
        if is_last:
            gateway.expire_all(now=int(time))
            for item in symbols:
                if account.get_position(item) is None:
                    continue
                bar = last_bars[item]
                source_index = alignment.visible_indices[item][clock_index]
                gateway.force_close(
                    bar, brokers[item], float(bar["close"]), "end-of-range",
                    float(bar.get("volume", 0.0)), clock_index, symbol=item,
                    now=int(time),
                    position_index=source_index,
                )
            lifecycle.dispatch_callbacks()
            gateway.expire_all(now=int(time))
        elif not risk_stopped:
            previous_clock = alignment.timeline[clock_index - 1] if clock_index else None
            lifecycle.dispatch_bar(
                strategy,
                previous_time=previous_clock,
                now=int(time),
            )

        equity = account.equity(last_marks)
        peak_equity = max(peak_equity, equity)
        equity_series.append({"time": int(time), "value": round(equity, 6)})
        drawdown = 0.0 if peak_equity == 0 else equity / peak_equity - 1
        drawdown_series.append({
            "time": int(time),
            "value": round(drawdown, 6),
            "amount": round(equity - peak_equity, 6),
        })
        exposure_series.append({
            "time": int(time), "value": round(account.exposure(last_marks), 6)
        })
        leverage_series.append({
            "time": int(time), "value": round(account.leverage_used(last_marks), 6)
        })
        account.max_leverage_used = max(
            account.max_leverage_used, account.leverage_used(last_marks)
        )
        if _drawdown_stop_reached(drawdown, config.max_drawdown_stop) and not risk_stopped:
            risk_stopped = True
            gateway.expire_all(now=int(time), reason="max-drawdown-stop")
            ctx.runtime_events.append({
                "type": "risk-stop", "reason": "max-drawdown-stop",
                "time": int(time), "drawdown": round(abs(drawdown), 6),
                "limit": config.max_drawdown_stop,
            })
        if on_progress is not None and (
            clock_index % progress_step == 0 or clock_index == total - 1
        ):
            on_progress(clock_index + 1, total)
        if stop_index == clock_index:
            emitted_checkpoint = _build_runtime_checkpoint(
                mode="multi",
                symbol=primary,
                cursor=clock_index,
                total=total,
                data_signature=data_signature,
                config_signature=engine_signature,
                ctx=ctx,
                account=account,
                gateway=gateway,
                dispatcher=dispatcher,
                strategy=strategy,
                equity_series=equity_series,
                drawdown_series=drawdown_series,
                exposure_series=exposure_series,
                leverage_series=leverage_series,
                runner_state={
                    "peakEquity": peak_equity,
                    "riskStopped": risk_stopped,
                    "lastMarks": dict(sorted(last_marks.items())),
                    "lastBars": {
                        item: dict(last_bars[item]) for item in sorted(last_bars)
                    },
                    "previousSymbolTime": {
                        item: previous_symbol_time[item] for item in symbols
                    },
                    "markSchedules": {
                        item: marks[item].snapshot() for item in symbols
                    },
                },
                run_config=run_config,
                execution_driver=execution_driver,
                strategy_identity=strategy_identity,
            )
            break

    audits = [marks[item].audit() for item in symbols]
    mark_count = sum(int(item["barCount"]) for item in audits)
    fallback_count = sum(int(item["fallbackBarCount"]) for item in audits)
    result = finalize_futures_result(
        account, config, equity_series, drawdown_series, exposure_series,
        leverage_series, gateway.markers, gateway.order_records,
        _build_indicator_series(strategy, normalized[primary]),
        mark_price_audit={
            "barCount": mark_count, "fallbackBarCount": fallback_count,
            "fallbackRatio": fallback_count / mark_count if mark_count else 0.0,
        },
    )
    result.events.extend(ctx.runtime_events)
    result.events.sort(
        key=lambda event: (int(event.get("time", 0)), str(event.get("symbol", "")))
    )
    evidence = build_runtime_risk_evidence(
        gateway._risk_controller,
        generated_at_ms=(
            int(equity_series[-1]["time"]) * 1000 if equity_series else 0
        ),
    )
    return RuntimeEngineResult(
        result=result,
        order_events=[event.to_dict() for event in gateway.events],
        order_fills=[fill.to_dict() for fill in gateway.fill_records],
        custom_series=_build_custom_series(strategy),
        checkpoint=emitted_checkpoint,
        run_config=run_config,
        driver=execution_driver.descriptor(),
        strategy_identity=strategy_identity,
        risk_capability_status=evidence["riskCapabilityStatus"],
        risk_enforcement_status=evidence["riskEnforcementStatus"],
        risk_evidence=evidence["riskEvidence"],
        risk_evidence_error=evidence["riskEvidenceError"],
    )


def _liquidate_multi_if_needed(
    account: FuturesAccount,
    marks: dict[str, float],
    gateway: BacktestOrderGateway,
    time: int,
    index: int,
    config: FuturesEngineConfig,
    *,
    mark_bars: dict[str, dict[str, float]] | None = None,
    source_indices: dict[str, int] | None = None,
) -> bool:
    if not account.positions or not marks:
        return False
    liquidation_marks = _multi_liquidation_marks(account, marks, mark_bars or {})
    events = account.liquidate_all(
        liquidation_marks, time=int(time), index=index,
        taker_fee_rate=config.cost.taker_fee,
        insurance_fee_rate=config.liquidation_insurance_fee,
        indices=source_indices,
    )
    if not events:
        return False
    gateway.expire_all(now=int(time), reason="liquidation")
    first_count = account.liquidation_count - len(events) + 1
    for offset, event in enumerate(events):
        gateway.markers.append(_liquidation_marker(event, first_count + offset))
    return True


def _multi_liquidation_marks(
    account: FuturesAccount,
    open_marks: dict[str, float],
    mark_bars: dict[str, dict[str, float]],
) -> dict[str, float]:
    """Return the first portfolio-wide maintenance boundary in this bar."""
    opening = {symbol: float(price) for symbol, price in open_marks.items()}
    if _portfolio_requires_liquidation(account, opening):
        return opening

    adverse = dict(opening)
    for symbol, position in sorted(account.positions.items()):
        mark_bar = mark_bars.get(symbol)
        if mark_bar is None:
            continue
        adverse[symbol] = float(
            mark_bar["low"] if position.sign > 0 else mark_bar["high"]
        )
    if not _portfolio_requires_liquidation(account, adverse):
        return opening

    low = 0.0
    high = 1.0
    for _ in range(64):
        fraction = (low + high) / 2.0
        candidate = {
            symbol: opening[symbol] + (adverse[symbol] - opening[symbol]) * fraction
            for symbol in opening
        }
        if _portfolio_requires_liquidation(account, candidate):
            high = fraction
        else:
            low = fraction
    return {
        symbol: opening[symbol] + (adverse[symbol] - opening[symbol]) * high
        for symbol in opening
    }


def _portfolio_requires_liquidation(
    account: FuturesAccount,
    marks: dict[str, float],
) -> bool:
    return account.requires_liquidation(marks)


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


def _build_custom_series(strategy: Any) -> dict[str, list[dict[str, Any]]]:
    series = getattr(strategy, "custom_series", None)
    if not callable(series):
        return {}
    return {
        str(name): [dict(point) for point in points]
        for name, points in sorted(series().items())
        if points
    }
