"""``LiveRuntimeSession`` — drives an imperative strategy against a live/demo venue.

The live sibling of ``run_runtime_backtest``: same ``RuntimeContext`` + ``OrdersFacade``
+ view types, but instead of iterating a fixed bar array it **pulls** the latest
state from ``FuturesExchangeAdapter`` each ``sync()`` (klines + mark + funding +
account + positions + …) and hands the strategy the same ``ctx.*``.

Precision (this increment): bar-close **pull** model (no WS tick stream), single
symbol, MARKET/LIMIT, float money. Order submission is dry-run unless
``allow_orders=True`` (demo only; mainnet gated at the adapter).

Migration-ready driver: ``run`` is cancellable/stepwise — it checks ``should_stop``
each iteration and honors ``max_steps``, never a buried ``while True``. A future
FastAPI always-on service just wraps this session in a managed task and passes its
own ``should_stop``; the session needs no change.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from decimal import Decimal
import json
from pathlib import Path
import time
from typing import Any, Callable

from liang.risk import ClipPolicy, ExecutionBackend, RiskMode

from ..context import OrdersFacade, RuntimeContext
from ..checkpoint import json_clone
from ..dispatcher import RuntimeEventDispatcher
from ..risk_gate import RuntimeRiskLimits, positive_limit
from .orders import LiveOrderGateway
from .providers import (
    LiveAccountProvider,
    LiveDataProvider,
    LivePositionProvider,
    position_view_from_dict,
)


LIVE_KILL_SWITCH_RESET_CONFIRMATION = "RESET LIANG LIVE KILL SWITCH"


class LiveRuntimeSession:
    """A single-symbol live/demo run: assemble ``ctx``, ``sync()`` it, ``step()`` a strategy."""

    def __init__(self, symbol: str, *, environment: str = "demo", interval: str = "1m",
                 allow_orders: bool = False, adapter: Any = None,
                 live_confirmation: str | None = None,
                 fee_maker: float = 0.0002, fee_taker: float = 0.0004,
                 klines_limit: int = 500, drop_unclosed: bool = True,
                 params: dict[str, Any] | None = None,
                 risk_max_leverage: float = 125.0,
                 risk_max_open_orders: int | None = 100,
                 risk_max_order_notional: float | None = None,
                 max_position_fraction: float = 1.0,
                 max_total_exposure: float = 1.0,
                 protection_watchdog: bool = False,
                 unknown_order_kill_threshold: int = 1,
                 strategy_id: str = "runtime-strategy",
                 risk_mode: RiskMode = RiskMode.GUARDRAIL_ONLY,
                 clip_policy: ClipPolicy = ClipPolicy.ALL_OR_NONE) -> None:
        self.symbol = str(symbol).upper()
        normalized_environment = str(environment).strip().lower()
        if normalized_environment not in {"demo", "live"}:
            raise ValueError("live runtime environment must be demo or live")
        self.environment = normalized_environment
        self._interval = interval
        self._klines_limit = klines_limit
        self._drop_unclosed = drop_unclosed
        if (
            isinstance(unknown_order_kill_threshold, bool)
            or not isinstance(unknown_order_kill_threshold, int)
            or unknown_order_kill_threshold <= 0
        ):
            raise ValueError("unknown_order_kill_threshold must be a positive integer")
        self._protection_watchdog = bool(protection_watchdog)
        self._unknown_order_kill_threshold = unknown_order_kill_threshold
        if adapter is None:
            # Lazy import keeps the SDK/adapter out of the module load path for
            # callers that only touch providers/orders (and offline tests).
            from liang.exchange import MarketType, configured_exchange_adapter
            adapter = configured_exchange_adapter(
                MarketType.USDM_FUTURES,
                mode=self.environment,
            )
        if allow_orders:
            required = (
                "place_order",
                "cancel_order",
                "cancel_all_orders",
                "position_mode",
                "open_orders",
                "order_history",
                "trades",
            )
            missing = [name for name in required if not callable(getattr(adapter, name, None))]
            if missing:
                raise TypeError(
                    "order-enabled live sessions require venue reconciliation methods: "
                    + ", ".join(missing)
                )
        self._adapter = adapter

        self._data = LiveDataProvider(self.symbol)
        self._account = LiveAccountProvider(fee_maker=fee_maker, fee_taker=fee_taker)
        self._positions = LivePositionProvider(self.symbol)
        risk_limits = RuntimeRiskLimits(
            max_leverage=positive_limit(risk_max_leverage),
            max_open_orders=(
                risk_max_open_orders
                if risk_max_open_orders is not None
                else 1_000_000
            ),
            max_order_notional=positive_limit(risk_max_order_notional),
            max_symbol_notional=positive_limit(None),
            max_account_notional=positive_limit(None),
            max_margin_utilization=Decimal(1),
            dynamic_account_budget=positive_limit(None),
            dynamic_strategy_budget=positive_limit(None),
            dynamic_symbol_budget=positive_limit(None),
        )
        self._gateway = LiveOrderGateway(
            adapter,
            self.symbol,
            dry_run=not allow_orders,
            live_confirmation=live_confirmation,
            fee_maker=fee_maker,
            fee_taker=fee_taker,
            risk_limits=risk_limits,
            require_snapshot=allow_orders,
            require_reference_price=allow_orders,
            max_position_fraction=max_position_fraction,
            max_total_exposure=max_total_exposure,
            backend=(
                ExecutionBackend.LIVE
                if self.environment == "live"
                else ExecutionBackend.DEMO
            ),
            strategy_id=strategy_id,
            risk_mode=risk_mode,
            clip_policy=clip_policy,
        )
        self._orders_facade = OrdersFacade(self._gateway)
        self._ctx = RuntimeContext(
            data=self._data, account=self._account, positions=self._positions,
            orders=self._orders_facade, symbol=self.symbol, instrument_type="usdm_futures",
            params=params or {},
            risk=self._gateway.risk_context,
            candidate_symbols=(self.symbol,),
        )
        self._dispatcher = RuntimeEventDispatcher(
            self._gateway,
            self._ctx,
            report_events=self._ctx.runtime_events,
        )
        self._last_bar_time: int | None = None
        self._last_time_regression: tuple[int, int] | None = None
        self._initialized_strategies: set[int] = set()
        self.safety_events: list[dict[str, Any]] = []
        self.alerts: list[dict[str, Any]] = []
        self._alert_sequence = 0
        self.runtime_events = self._ctx.runtime_events

    # --- accessors -----------------------------------------------------------
    @property
    def ctx(self) -> RuntimeContext:
        return self._ctx

    @property
    def order_gateway(self) -> LiveOrderGateway:
        return self._gateway

    @property
    def allow_orders(self) -> bool:
        return not self._gateway.dry_run

    @property
    def kill_switch_active(self) -> bool:
        return self._gateway.kill_switch_active

    def checkpoint_state(self, strategy: Any) -> dict[str, Any]:
        strategy_runtime: dict[str, Any] = {}
        snapshot = getattr(strategy, "checkpoint_runtime_state", None)
        if callable(snapshot):
            value = snapshot()
            if not isinstance(value, Mapping):
                raise ValueError("strategy runtime checkpoint hook must return an object")
            strategy_runtime = dict(value)
        return json_clone({
            "version": 1,
            "engine": "liang-runtime-live",
            "symbol": self.symbol,
            "environment": self.environment,
            "allowOrders": self.allow_orders,
            "lastBarTime": self._last_bar_time,
            "lastTimeRegression": (
                None
                if self._last_time_regression is None
                else list(self._last_time_regression)
            ),
            "gateway": self._gateway.snapshot_state(),
            "strategyState": self._ctx.state.snapshot(),
            "scheduler": self._ctx.scheduler.snapshot(),
            "dispatcher": self._dispatcher.snapshot(),
            "strategyRuntime": strategy_runtime,
            "runtimeEvents": list(self.runtime_events),
            "safetyEvents": list(self.safety_events),
            "alerts": list(self.alerts),
            "alertSequence": self._alert_sequence,
        }, label="live runtime checkpoint")

    def restore_state(self, checkpoint: Mapping[str, Any], strategy: Any) -> None:
        state = json_clone(dict(checkpoint), label="live runtime checkpoint")
        identity = (
            state.get("version"),
            state.get("engine"),
            state.get("symbol"),
            state.get("environment"),
            state.get("allowOrders"),
        )
        expected = (
            1,
            "liang-runtime-live",
            self.symbol,
            self.environment,
            self.allow_orders,
        )
        if identity != expected:
            raise ValueError("live runtime checkpoint identity differs from this session")
        self._assert_strategy_allowed(strategy)
        initialize = getattr(strategy, "initialize_context", None)
        if not callable(initialize):
            initialize = getattr(strategy, "initialize", None)
        if callable(initialize):
            initialize(self._ctx)
        self._initialized_strategies.add(id(strategy))
        self._ctx.state.restore(state["strategyState"])
        self._ctx.scheduler.restore(state["scheduler"])
        self._dispatcher.restore(state["dispatcher"])
        runtime_state = state.get("strategyRuntime") or {}
        if runtime_state:
            restore = getattr(strategy, "restore_runtime_state", None)
            if not callable(restore):
                raise ValueError("strategy runtime checkpoint cannot be restored")
            restore(dict(runtime_state))
        self._gateway.restore_state(state["gateway"])
        self.runtime_events.clear()
        self.runtime_events.extend(state.get("runtimeEvents") or [])
        self.safety_events.clear()
        self.safety_events.extend(state.get("safetyEvents") or [])
        self.alerts.clear()
        self.alerts.extend(state.get("alerts") or [])
        self._alert_sequence = int(state.get("alertSequence", len(self.alerts)))
        last_bar = state.get("lastBarTime")
        self._last_bar_time = None if last_bar is None else int(last_bar)
        regression = state.get("lastTimeRegression")
        self._last_time_regression = (
            None
            if regression is None
            else (int(regression[0]), int(regression[1]))
        )
        self._alert(
            "WARNING",
            "LIVE_RESTART_RECONCILE_REQUIRED",
            "Checkpoint restored; new risk is locked until venue reconciliation.",
            time_value=self._last_bar_time or int(time.time()),
        )

    def save_checkpoint(self, path: str | Path, strategy: Any) -> Path:
        target = Path(path)
        payload = json.dumps(
            self.checkpoint_state(strategy),
            allow_nan=False,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        temporary = target.with_name(f"{target.name}.tmp")
        temporary.write_text(payload, encoding="utf-8")
        temporary.replace(target)
        return target

    def load_checkpoint(self, path: str | Path, strategy: Any) -> None:
        state = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(state, dict):
            raise ValueError("live runtime checkpoint root must be an object")
        self.restore_state(state, strategy)

    # --- pull + drive --------------------------------------------------------
    async def sync(self) -> int | None:
        """Pull the latest venue state into the providers. Returns the current closed-bar time."""
        tasks = [
            self._adapter.klines(
                symbol=self.symbol,
                interval=self._interval,
                limit=self._klines_limit,
            ),
            self._adapter.mark_price(symbol=self.symbol),
            asyncio.to_thread(self._adapter.account),
            asyncio.to_thread(self._adapter.positions),
        ]
        if self.allow_orders:
            tasks.extend([
                asyncio.to_thread(self._adapter.position_mode),
                asyncio.to_thread(self._adapter.open_orders),
                asyncio.to_thread(
                    self._adapter.order_history,
                    symbol=self.symbol,
                    limit=100,
                ),
                asyncio.to_thread(
                    self._adapter.trades,
                    symbol=self.symbol,
                    limit=100,
                ),
            ])
        snapshot = await asyncio.gather(*tasks)
        klines = list(snapshot[0])
        mark = dict(snapshot[1])
        account = dict(snapshot[2])
        positions = list(snapshot[3])
        venue_now_ms = _snapshot_time_ms(mark)

        if self.allow_orders:
            position_mode = dict(snapshot[4])
            if position_mode.get("dualSidePosition") is not False:
                raise RuntimeError(
                    "order-enabled live sessions require one-way position mode; "
                    "hedge or unknown position mode is unsupported"
                )

        if self._drop_unclosed and klines:
            klines = [
                bar
                for index, bar in enumerate(klines)
                if _bar_is_closed(
                    bar,
                    venue_now_ms,
                    is_last=index == len(klines) - 1,
                )
            ]

        self._data.refresh(klines, mark.get("markPrice", 0.0), mark.get("lastFundingRate", 0.0))
        self._account.refresh(account)
        self._positions.refresh(positions)
        snapshot_now = (
            int(klines[-1].get("time") or 0)
            if klines
            else venue_now_ms // 1000
        )
        reconcile_result: dict[str, int] | None = None
        if self.allow_orders:
            reconcile_result = self._gateway.reconcile(
                open_orders=list(snapshot[5]),
                order_history=list(snapshot[6]),
                trades=list(snapshot[7]),
                now=snapshot_now,
            )
        self._gateway.update_risk_snapshot(
            self._account.snapshot(),
            self._positions.list(),
            position_configs=[position_view_from_dict(item) for item in positions],
            observed_at=venue_now_ms,
        )
        if self._gateway.restart_reconcile_required:
            self._gateway.mark_restart_reconciled()
            self._alert(
                "INFO",
                "LIVE_RESTART_RECONCILED",
                "Venue reconciliation completed after checkpoint restore.",
                time_value=snapshot_now,
            )
        if (
            reconcile_result is not None
            and reconcile_result["unresolvedOrders"] >= self._unknown_order_kill_threshold
            and not self.kill_switch_active
        ):
            self._gateway.engage_kill_switch("unknown-order-threshold")
            self._alert(
                "CRITICAL",
                "LIVE_UNKNOWN_ORDER_THRESHOLD",
                "Unresolved venue orders locked new risk.",
                time_value=snapshot_now,
                details=reconcile_result,
            )
        self._check_protection_watchdog(snapshot_now)
        if not klines:
            return None
        close = self._data.value("close") or float(mark.get("markPrice") or 0.0)
        self._orders_facade._advance(self._data.now, close)
        return self._data.now

    def _dispatch(self, strategy: Any) -> None:
        self._assert_strategy_allowed(strategy)
        # Re-prepare each bar so precompute strategies see the fresh window;
        # ``ScriptStrategy.prepare`` just stores bars, so this is cheap for scripts.
        prepare = getattr(strategy, "prepare", None)
        if callable(prepare):
            prepare(self._data.bars())
        strategy_key = id(strategy)
        if strategy_key not in self._initialized_strategies:
            initialize = getattr(strategy, "initialize_context", None)
            if not callable(initialize):
                initialize = getattr(strategy, "initialize", None)
            if callable(initialize):
                initialize(self._ctx)
            self._initialized_strategies.add(strategy_key)
        self._dispatcher.dispatch_once()
        scheduler_previous = (
            self._data.now if self._last_bar_time is None else self._last_bar_time
        )
        self._ctx.scheduler.advance(scheduler_previous, self._data.now, self._ctx)
        strategy.on_bar(self._ctx)

    def _should_dispatch_bar(self, bar_time: int) -> bool:
        if self._last_bar_time is None:
            self._last_time_regression = None
            return True
        if bar_time == self._last_bar_time:
            return False
        if bar_time < self._last_bar_time:
            regression = (bar_time, self._last_bar_time)
            if regression != self._last_time_regression:
                self.safety_events.append({
                    "time": bar_time,
                    "event": "bar-time-regression-ignored",
                    "observedBarTime": bar_time,
                    "lastBarTime": self._last_bar_time,
                    "action": "ignored",
                })
                self._alert(
                    "WARNING",
                    "LIVE_BAR_TIME_REGRESSION",
                    "Regressed venue bar time was ignored.",
                    time_value=bar_time,
                    details={"lastBarTime": self._last_bar_time},
                )
                self._last_time_regression = regression
            return False
        self._last_time_regression = None
        return True

    async def step(self, strategy: Any) -> int | None:
        """``sync()`` then run the strategy once on the current bar. Returns the bar time."""
        self._assert_strategy_allowed(strategy)
        try:
            bar_time = await self.sync()
        except BaseException as exc:
            self._alert(
                "CRITICAL",
                "LIVE_SYNC_FAILURE",
                "Live session synchronization failed.",
                time_value=int(time.time()),
                details={"error": f"{type(exc).__name__}: {exc}"},
            )
            await self._cleanup_orders("session-sync-failure-order-cleanup", exc)
            raise
        if bar_time is None:
            return None
        if not self._should_dispatch_bar(bar_time):
            return bar_time
        try:
            await asyncio.to_thread(self._dispatch, strategy)
        except BaseException as exc:
            self._alert(
                "CRITICAL",
                "LIVE_STRATEGY_FAILURE",
                "Strategy dispatch failed and active orders require cleanup.",
                time_value=self._data.now or int(time.time()),
                details={"error": f"{type(exc).__name__}: {exc}"},
            )
            await self._cleanup_after_strategy_failure(exc)
            raise
        self._last_bar_time = bar_time
        return bar_time

    async def run(self, strategy: Any, *, poll_seconds: float = 5.0, max_steps: int | None = None,
                  should_stop: Callable[[], bool] | None = None) -> int:
        """Poll and dispatch the strategy once per new closed bar. Returns steps taken.

        Cancellable/stepwise: checks ``should_stop`` each iteration and honors
        ``max_steps``. A future FastAPI service wraps this in a managed task and
        passes its own ``should_stop`` — no change to the session needed.
        """
        self._assert_strategy_allowed(strategy)
        steps = 0
        failed = False
        try:
            while True:
                if should_stop is not None and should_stop():
                    break
                if max_steps is not None and steps >= max_steps:
                    break
                bar_time = await self.sync()
                if bar_time is not None and self._should_dispatch_bar(bar_time):
                    await asyncio.to_thread(self._dispatch, strategy)
                    self._last_bar_time = bar_time
                    steps += 1
                if should_stop is not None and should_stop():
                    break
                if max_steps is not None and steps >= max_steps:
                    break
                await asyncio.sleep(poll_seconds)
        except BaseException as exc:
            failed = True
            self._alert(
                "CRITICAL",
                "LIVE_SESSION_FAILURE",
                "Live session stopped after an exception.",
                time_value=self._data.now or int(time.time()),
                details={"error": f"{type(exc).__name__}: {exc}"},
            )
            await self._cleanup_orders("session-failure-order-cleanup", exc)
            raise
        finally:
            if not failed:
                await self._cleanup_orders("session-stop-order-cleanup")
        return steps

    async def engage_kill_switch(
        self,
        reason: str,
        *,
        cancel_orders: bool = True,
    ) -> None:
        """Persistently lock new risk and optionally cancel venue orders."""
        self._gateway.engage_kill_switch(reason)
        now = self._data.now or int(time.time())
        self._alert(
            "CRITICAL",
            "LIVE_KILL_SWITCH_ENGAGED",
            "Live kill switch engaged; new risk is blocked.",
            time_value=now,
            details={"reason": str(reason), "cancelOrders": cancel_orders},
        )
        if cancel_orders:
            await self._cleanup_orders("kill-switch-order-cleanup")

    def reset_kill_switch(self, confirmation: str) -> None:
        if confirmation != LIVE_KILL_SWITCH_RESET_CONFIRMATION:
            raise ValueError("invalid live kill switch reset confirmation")
        self._gateway.reset_kill_switch()
        self._alert(
            "WARNING",
            "LIVE_KILL_SWITCH_RESET",
            "Live kill switch was reset by explicit operator confirmation.",
            time_value=self._data.now or int(time.time()),
        )

    def _check_protection_watchdog(self, now: int) -> None:
        if not self._protection_watchdog or self.kill_switch_active:
            return
        exposed = {
            str(position.symbol).upper()
            for position in self._positions.list()
            if abs(float(position.qty)) > 1e-12
        }
        protected = {
            str(order.symbol).upper()
            for order in self._gateway.open_orders()
            if order.reduce_only or order.close_position
        }
        missing = sorted(exposed - protected)
        if not missing:
            return
        self._gateway.engage_kill_switch("protection-watchdog")
        self._alert(
            "CRITICAL",
            "LIVE_PROTECTION_MISSING",
            "Open position has no active reducing protection order.",
            time_value=now,
            details={"symbols": missing},
        )

    def _alert(
        self,
        severity: str,
        code: str,
        message: str,
        *,
        time_value: int,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        self._alert_sequence += 1
        self.alerts.append({
            "schemaVersion": 1,
            "alertId": f"live-alert-{self._alert_sequence:06d}",
            "time": int(time_value),
            "severity": str(severity).upper(),
            "code": str(code),
            "message": str(message),
            "details": dict(details or {}),
        })

    async def _cleanup_after_strategy_failure(self, exc: BaseException) -> None:
        await self._cleanup_orders("strategy-failure-order-cleanup", exc)

    async def _cleanup_orders(
        self,
        event: str,
        exc: BaseException | None = None,
    ) -> None:
        if not self.allow_orders or self._gateway.open_order_count(self.symbol) == 0:
            return
        now = self._data.now or int(time.time())
        canceled = 0
        cleanup_error = ""
        try:
            canceled = await asyncio.to_thread(
                self._gateway.emergency_cancel_all,
                self.symbol,
                now=now,
            )
        except BaseException as cleanup_exc:  # noqa: BLE001 - preserve original strategy error
            cleanup_error = str(cleanup_exc)
        remaining = self._gateway.open_order_count(self.symbol)
        self.safety_events.append({
            "time": now,
            "event": event,
            "error": "" if exc is None else f"{type(exc).__name__}: {exc}",
            "canceled": canceled,
            "remainingActive": remaining,
            "cleanupError": cleanup_error,
        })

    def _assert_strategy_allowed(self, strategy: Any) -> None:
        from ..facade.strategy import ScriptStrategy

        is_script = isinstance(strategy, ScriptStrategy) or bool(
            getattr(strategy, "is_script_facade", False)
        )
        if self.allow_orders and is_script:
            raise RuntimeError(
                "script façade strategies are disabled when venue order submission is enabled"
            )


def _snapshot_time_ms(mark: dict[str, Any]) -> int:
    value = mark.get("time")
    try:
        parsed = int(value)
        if parsed > 0:
            return parsed * 1000 if parsed < 10_000_000_000 else parsed
    except (TypeError, ValueError):
        pass
    return int(time.time() * 1000)


def _bar_is_closed(
    bar: dict[str, Any],
    venue_now_ms: int,
    *,
    is_last: bool,
) -> bool:
    close_time = bar.get("closeTime")
    try:
        return int(close_time) <= venue_now_ms
    except (TypeError, ValueError):
        return not is_last
