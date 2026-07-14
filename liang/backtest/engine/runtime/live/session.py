"""``LiveRuntimeSession`` — drives an imperative strategy against a live/demo venue.

The live sibling of ``run_runtime_backtest``: same ``RuntimeContext`` + ``OrdersFacade``
+ view types, but instead of iterating a fixed bar array it **pulls** the latest
state from ``FuturesExchangeAdapter`` each ``sync()`` (klines + mark + funding +
account + positions + …) and hands the strategy the same ``ctx.*``.

Precision (this increment): bar-close pull remains the strategy clock; an optional
private user stream accelerates order facts and gates risk across reconnect gaps.
The session is single-symbol, MARKET/LIMIT, float money. Order submission is
dry-run unless ``allow_orders=True`` (mainnet remains gated at the adapter).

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
import os
from pathlib import Path
from threading import Lock
import time
from typing import Any, Callable

from liang.risk import ClipPolicy, ExecutionBackend, RiskMode

from ..context import OrdersFacade, RuntimeContext
from ..config import RunConfig
from ..checkpoint import json_clone
from ..dispatcher import RuntimeEventDispatcher
from ..drivers import VenueDriver
from ..artifacts import strategy_execution_identity
from ..account_kernel import AccountKernel
from ..lifecycle import StrategyLifecycle
from ..risk_gate import (
    RuntimeRiskLimits,
    build_runtime_risk_evidence,
    positive_limit,
)
from .orders import LiveOrderGateway
from .event_log import LiveEventLog, LiveEventLogError
from .providers import (
    LiveAccountProvider,
    LiveDataProvider,
    LivePositionProvider,
    position_view_from_dict,
)
from .user_stream import (
    LiveUserStreamStatus,
    LiveUserStreamSupervisor,
    USER_STREAM_STATE_CONNECTING,
    USER_STREAM_STATE_HEALTHY,
    USER_STREAM_STATE_RECONCILING,
    USER_STREAM_STATE_STALE,
    USER_STREAM_STATE_STOPPED,
    disabled_user_stream_status,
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
                 margin_mode: str = "cross",
                 position_mode: str = "one_way",
                 leverage: float = 1.0,
                 risk_max_leverage: float = 125.0,
                 risk_max_open_orders: int | None = 100,
                 risk_max_order_notional: float | None = None,
                 max_position_fraction: float = 1.0,
                 max_total_exposure: float = 1.0,
                 protection_watchdog: bool = False,
                 unknown_order_kill_threshold: int = 1,
                 strategy_id: str = "runtime-strategy",
                 risk_mode: RiskMode = RiskMode.GUARDRAIL_ONLY,
                 clip_policy: ClipPolicy = ClipPolicy.ALL_OR_NONE,
                 reconcile_venue: bool | None = None,
                 event_log_path: str | Path | None = None,
                 event_log_fsync: bool = True,
                 enable_user_stream: bool | None = None,
                 user_stream_reconnect_seconds: float = 5.0) -> None:
        self.symbol = str(symbol).upper()
        normalized_environment = str(environment).strip().lower()
        if normalized_environment not in {"demo", "live"}:
            raise ValueError("live runtime environment must be demo or live")
        self.environment = normalized_environment
        self.run_config = RunConfig(
            market="futures",
            symbols=(self.symbol,),
            primary_symbol=self.symbol,
            timeframe=interval,
            margin_mode=margin_mode,
            position_mode=position_mode,
            leverage_by_symbol={self.symbol: leverage},
            execution_mode=normalized_environment,
        )
        self._account_kernel = AccountKernel(self.run_config, 1.0)
        self._reconcile_venue = (
            bool(allow_orders)
            if reconcile_venue is None
            else bool(reconcile_venue)
        )
        if allow_orders and not self._reconcile_venue:
            raise ValueError("order-enabled live sessions require venue reconciliation")
        self._user_stream_enabled = (
            self.environment == "live" and bool(allow_orders)
            if enable_user_stream is None
            else bool(enable_user_stream)
        )
        if self._user_stream_enabled and not self._reconcile_venue:
            raise ValueError("user-stream sessions require venue reconciliation")
        if self.environment == "live" and allow_orders and event_log_path is None:
            raise ValueError("live order submission requires a durable event log path")
        self._event_log = (
            None
            if event_log_path is None
            else LiveEventLog(event_log_path, fsync=event_log_fsync)
        )
        self._session_start_lock = Lock()
        self._session_started_logged = False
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
        if self._user_stream_enabled and not callable(
            getattr(adapter, "open_user_stream", None)
        ):
            raise TypeError(
                "user-stream live sessions require adapter method: open_user_stream"
            )
        if self._reconcile_venue:
            required = [
                "position_mode",
                "open_orders",
                "order_history",
                "trades",
            ]
            if allow_orders:
                required.extend((
                    "instrument_trading_rules",
                    "place_order",
                    "cancel_order",
                    "cancel_all_orders",
                ))
            missing = [name for name in required if not callable(getattr(adapter, name, None))]
            if missing:
                raise TypeError(
                    "venue-reconciled live sessions require adapter methods: "
                    + ", ".join(missing)
                )
        self._adapter = adapter
        self._venue_trading_rules_loaded = False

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
            audit_sink=self._append_event,
        )
        self._execution_driver = VenueDriver(
            self.run_config,
            model="venue-rest-user-stream-v1",
        )
        self._gateway.bind_execution_driver(self._execution_driver)
        self._user_stream = (
            LiveUserStreamSupervisor(
                self._adapter.open_user_stream,
                on_event=self._on_user_stream_event,
                on_state=self._on_user_stream_state,
                reconnect_seconds=user_stream_reconnect_seconds,
            )
            if self._user_stream_enabled
            else None
        )
        self._refresh_user_stream_block()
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
        self._lifecycle = StrategyLifecycle(self._ctx, self._dispatcher)
        self._last_bar_time: int | None = None
        self._last_time_regression: tuple[int, int] | None = None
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
    def execution_driver(self) -> VenueDriver:
        return self._execution_driver

    def risk_evidence(self) -> dict[str, Any]:
        return build_runtime_risk_evidence(
            self._gateway._risk_controller,
            generated_at_ms=max(self._data.now, 0) * 1000,
        )

    def runtime_artifacts(self, strategy: Any) -> dict[str, Any]:
        """Return the same immutable run facts embedded by replay reports."""
        evidence = self.risk_evidence()
        return {
            "runConfig": self.run_config.to_dict(),
            "driver": self._execution_driver.descriptor(),
            "strategyIdentity": strategy_execution_identity(strategy),
            **evidence,
        }

    @property
    def allow_orders(self) -> bool:
        return not self._gateway.dry_run

    @property
    def reconcile_venue(self) -> bool:
        return self._reconcile_venue

    @property
    def event_log(self) -> LiveEventLog | None:
        return self._event_log

    @property
    def user_stream_enabled(self) -> bool:
        return self._user_stream_enabled

    @property
    def user_stream_status(self) -> dict[str, Any]:
        if self._user_stream is None:
            return disabled_user_stream_status()
        return self._user_stream.status.to_dict()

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
        self._ensure_session_started()
        return json_clone({
            "version": 2,
            "engine": "liang-runtime-live",
            "identity": {
                "symbol": self.symbol,
                "environment": self.environment,
                "allowOrders": self.allow_orders,
                "runConfig": self.run_config.to_dict(),
                "reconcileVenue": self.reconcile_venue,
                "userStreamEnabled": self.user_stream_enabled,
                "strategyIdentity": strategy_execution_identity(strategy),
            },
            "sharedKernel": {
                "accountKernel": self._account_kernel.snapshot(),
                "gateway": self._gateway.snapshot_state(),
                "strategyState": self._ctx.state.snapshot(),
                "scheduler": self._ctx.scheduler.snapshot(),
                "dispatcher": self._dispatcher.snapshot(),
                "strategyRuntime": strategy_runtime,
                "runtimeEvents": list(self.runtime_events),
                "safetyEvents": list(self.safety_events),
                "alerts": list(self.alerts),
                "alertSequence": self._alert_sequence,
            },
            "driverState": {
                "driver": dict(self._execution_driver.snapshot()),
                "userStream": self.user_stream_status,
                "eventLog": (
                    None if self._event_log is None else self._event_log.watermark()
                ),
                "lastBarTime": self._last_bar_time,
                "lastTimeRegression": (
                    None
                    if self._last_time_regression is None
                    else list(self._last_time_regression)
                ),
            },
        }, label="live runtime checkpoint")

    def restore_state(self, checkpoint: Mapping[str, Any], strategy: Any) -> None:
        state = json_clone(dict(checkpoint), label="live runtime checkpoint")
        if set(state) != {"version", "engine", "identity", "sharedKernel", "driverState"}:
            raise ValueError("live runtime checkpoint identity differs from this session")
        identity = state.get("identity")
        shared = state.get("sharedKernel")
        driver_state = state.get("driverState")
        if not all(isinstance(item, Mapping) for item in (identity, shared, driver_state)):
            raise ValueError("live runtime checkpoint sections must be objects")
        assert isinstance(identity, Mapping)
        assert isinstance(shared, Mapping)
        assert isinstance(driver_state, Mapping)
        expected_identity = {
            "symbol": self.symbol,
            "environment": self.environment,
            "allowOrders": self.allow_orders,
            "runConfig": self.run_config.to_dict(),
            "reconcileVenue": self.reconcile_venue,
            "userStreamEnabled": self.user_stream_enabled,
            "strategyIdentity": strategy_execution_identity(strategy),
        }
        if (
            state.get("version") != 2
            or state.get("engine") != "liang-runtime-live"
            or dict(identity) != expected_identity
        ):
            raise ValueError("live runtime checkpoint identity differs from this session")
        execution_driver_state = driver_state.get("driver")
        if not isinstance(execution_driver_state, Mapping):
            raise ValueError("live runtime checkpoint is missing driver state")
        event_log_watermark = driver_state.get("eventLog")
        if event_log_watermark is not None:
            if self._event_log is None:
                raise LiveEventLogError(
                    "checkpoint requires its durable live event log"
                )
            self._event_log.verify_watermark(event_log_watermark)
        if self._user_stream is not None:
            user_stream_state = driver_state.get("userStream")
            if not isinstance(user_stream_state, Mapping):
                raise ValueError("live checkpoint is missing user-stream state")
            if self._user_stream.running:
                raise RuntimeError(
                    "live user stream must be stopped before checkpoint restore"
                )
            self._user_stream.restore_state(user_stream_state)
        self._assert_strategy_allowed(strategy)
        self._ensure_session_started()
        self._lifecycle.initialize(strategy)
        self._ctx.state.restore(shared["strategyState"])
        self._ctx.scheduler.restore(shared["scheduler"])
        self._dispatcher.restore(shared["dispatcher"])
        runtime_state = shared.get("strategyRuntime") or {}
        if runtime_state:
            restore = getattr(strategy, "restore_runtime_state", None)
            if not callable(restore):
                raise ValueError("strategy runtime checkpoint cannot be restored")
            restore(dict(runtime_state))
        account_kernel = shared.get("accountKernel")
        if not isinstance(account_kernel, Mapping):
            raise ValueError("live checkpoint is missing shared account kernel state")
        self._account_kernel.restore(account_kernel)
        self._gateway.restore_state(shared["gateway"])
        self._execution_driver.restore(execution_driver_state)
        self._refresh_user_stream_block()
        self.runtime_events.clear()
        self.runtime_events.extend(shared.get("runtimeEvents") or [])
        self.safety_events.clear()
        self.safety_events.extend(shared.get("safetyEvents") or [])
        self.alerts.clear()
        self.alerts.extend(shared.get("alerts") or [])
        self._alert_sequence = int(shared.get("alertSequence", len(self.alerts)))
        last_bar = driver_state.get("lastBarTime")
        self._last_bar_time = None if last_bar is None else int(last_bar)
        regression = driver_state.get("lastTimeRegression")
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
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f"{target.name}.tmp")
        with temporary.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(target)
        self._append_event(
            "system.checkpoint_saved",
            {
                "checkpoint": target.name,
                "eventLogWatermark": (
                    None
                    if self._event_log is None
                    else self._event_log.watermark()
                ),
            },
        )
        return target

    def load_checkpoint(self, path: str | Path, strategy: Any) -> None:
        state = _load_checkpoint_json(Path(path))
        if not isinstance(state, dict):
            raise ValueError("live runtime checkpoint root must be an object")
        self.restore_state(state, strategy)

    # --- pull + drive --------------------------------------------------------
    async def sync(self) -> int | None:
        """Pull the latest venue state into the providers. Returns the current closed-bar time."""
        self._ensure_session_started()
        await self.start_user_stream()
        if self.allow_orders and not self._venue_trading_rules_loaded:
            rules = await self._adapter.instrument_trading_rules(symbol=self.symbol)
            self._gateway.update_trading_rules(rules)
            self._venue_trading_rules_loaded = True
        user_stream_boundary = (
            None
            if self._user_stream is None
            else self._user_stream.boundary()
        )
        task_labels = [
            "market.klines",
            "market.mark_price",
            "account.snapshot",
            "position.snapshot",
        ]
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
        if self.reconcile_venue:
            task_labels.extend([
                "account.position_mode",
                "order.open",
                "order.history",
                "trade.history",
            ])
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
        snapshot = await asyncio.gather(*tasks, return_exceptions=True)
        failed_components = [
            {
                "component": label,
                "errorType": type(result).__name__,
            }
            for label, result in zip(task_labels, snapshot, strict=True)
            if isinstance(result, BaseException)
        ]
        if failed_components:
            if self._user_stream is not None:
                self._user_stream.require_reconcile("venue-sync-failed")
            else:
                self._gateway.set_external_blocking_reason("venue-sync-failed")
            self._append_event(
                "venue.sync_failed",
                {"failures": failed_components},
            )
            first_failure = next(
                result
                for result in snapshot
                if isinstance(result, BaseException)
            )
            raise first_failure
        if self._user_stream is None:
            self._gateway.set_external_blocking_reason("")
        klines = list(snapshot[0])
        mark = dict(snapshot[1])
        account = dict(snapshot[2])
        positions = list(snapshot[3])
        venue_now_ms = _snapshot_time_ms(mark)

        if self.reconcile_venue:
            try:
                position_mode = dict(snapshot[4])
                expected_dual_side = self.run_config.position_mode == "hedge"
                if position_mode.get("dualSidePosition") is not expected_dual_side:
                    raise RuntimeError(
                        "venue position mode differs from immutable RunConfig"
                    )
            except Exception as exc:
                self._record_sync_apply_failure("position-mode", exc)
                raise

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
        configured_positions = []
        for row in positions:
            configured = position_view_from_dict(row)
            if configured.symbol == self.symbol:
                raw_margin_mode = str(row.get("marginType") or "").lower()
                raw_leverage = float(row.get("leverage") or 0.0)
                if raw_margin_mode not in {"cross", "isolated"}:
                    configured.margin_mode = self.run_config.margin_mode
                if raw_leverage <= 0:
                    configured.leverage = self.run_config.leverage_for(self.symbol)
            configured_positions.append(configured)
        symbol_configs = [
            item for item in configured_positions
            if item.symbol == self.symbol
        ]
        if self.allow_orders and symbol_configs:
            try:
                configured = symbol_configs[-1]
                if configured.margin_mode.lower() != self.run_config.margin_mode:
                    raise RuntimeError(
                        "venue margin mode differs from immutable RunConfig"
                    )
                if abs(
                    configured.leverage - self.run_config.leverage_for(self.symbol)
                ) > 1e-12:
                    raise RuntimeError(
                        "venue leverage differs from immutable RunConfig"
                    )
            except Exception as exc:
                self._record_sync_apply_failure("position-config", exc)
                raise
        snapshot_now = (
            int(klines[-1].get("time") or 0)
            if klines
            else venue_now_ms // 1000
        )
        reconcile_result: dict[str, int] | None = None
        if self.reconcile_venue:
            try:
                reconcile_result = self._gateway.reconcile(
                    open_orders=list(snapshot[5]),
                    order_history=list(snapshot[6]),
                    trades=list(snapshot[7]),
                    now=snapshot_now,
                )
            except Exception as exc:
                self._record_sync_apply_failure("order-reconcile", exc)
                raise
        account_view = self._account.snapshot()
        position_views = self._positions.list()
        try:
            self._account_kernel.project_venue_snapshot(
                account_view,
                configured_positions,
            )
            self._gateway.update_risk_snapshot(
                account_view,
                position_views,
                position_configs=configured_positions,
                observed_at=venue_now_ms,
            )
        except Exception as exc:
            self._record_sync_apply_failure("risk-reconcile", exc)
            raise
        self._append_event(
            "market.snapshot",
            {
                "symbol": self.symbol,
                "barTime": (None if not klines else int(klines[-1].get("time") or 0)),
                "markPrice": float(mark.get("markPrice") or 0.0),
                "fundingRate": float(mark.get("lastFundingRate") or 0.0),
            },
            event_time_ns=venue_now_ms * 1_000_000,
        )
        self._append_event(
            "account.snapshot",
            _account_event_payload(account_view),
            event_time_ns=venue_now_ms * 1_000_000,
        )
        self._append_event(
            "position.snapshot",
            {
                "positions": [
                    _position_event_payload(item) for item in position_views
                ],
            },
            event_time_ns=venue_now_ms * 1_000_000,
        )
        if reconcile_result is not None:
            self._append_event(
                "venue.reconciled",
                reconcile_result,
                event_time_ns=venue_now_ms * 1_000_000,
            )
        if (
            self._user_stream is not None
            and user_stream_boundary is not None
            and self._user_stream.mark_reconciled(user_stream_boundary)
        ):
            self._alert(
                "INFO",
                "LIVE_USER_STREAM_RECONCILED",
                "User stream is healthy after a stable REST gap reconciliation.",
                time_value=snapshot_now,
                details=self.user_stream_status,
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
        scheduler_previous = (
            self._data.now if self._last_bar_time is None else self._last_bar_time
        )
        self._lifecycle.dispatch_bar(
            strategy,
            previous_time=scheduler_previous,
            now=self._data.now,
        )
        self._append_event(
            "strategy.bar_dispatched",
            {"symbol": self.symbol, "barTime": self._data.now},
            event_time_ns=int(self._data.now) * 1_000_000_000,
        )

    def _should_dispatch_bar(self, bar_time: int) -> bool:
        if self._last_bar_time is None:
            self._last_time_regression = None
            return True
        if bar_time == self._last_bar_time:
            return False
        if bar_time < self._last_bar_time:
            regression = (bar_time, self._last_bar_time)
            if regression != self._last_time_regression:
                safety_event = {
                    "time": bar_time,
                    "event": "bar-time-regression-ignored",
                    "observedBarTime": bar_time,
                    "lastBarTime": self._last_bar_time,
                    "action": "ignored",
                }
                self.safety_events.append(safety_event)
                self._append_event(
                    "system.safety",
                    safety_event,
                    event_time_ns=bar_time * 1_000_000_000,
                )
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
            try:
                self._alert(
                    "CRITICAL",
                    "LIVE_SYNC_FAILURE",
                    "Live session synchronization failed.",
                    time_value=int(time.time()),
                    details={"errorType": type(exc).__name__},
                )
            finally:
                await self._cleanup_orders(
                    "session-sync-failure-order-cleanup",
                    exc,
                )
            raise
        if bar_time is None:
            return None
        if not self._should_dispatch_bar(bar_time):
            return bar_time
        try:
            await asyncio.to_thread(self._dispatch, strategy)
        except BaseException as exc:
            try:
                self._alert(
                    "CRITICAL",
                    "LIVE_STRATEGY_FAILURE",
                    "Strategy dispatch failed and active orders require cleanup.",
                    time_value=self._data.now or int(time.time()),
                    details={"errorType": type(exc).__name__},
                )
            finally:
                await self._cleanup_after_strategy_failure(exc)
            raise
        self._last_bar_time = bar_time
        return bar_time

    async def start_user_stream(self) -> None:
        if self._user_stream is not None:
            await self._user_stream.start()

    async def stop_user_stream(self) -> None:
        if self._user_stream is not None:
            await self._user_stream.stop()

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
            try:
                self._alert(
                    "CRITICAL",
                    "LIVE_SESSION_FAILURE",
                    "Live session stopped after an exception.",
                    time_value=self._data.now or int(time.time()),
                    details={"errorType": type(exc).__name__},
                )
            finally:
                await self._cleanup_orders("session-failure-order-cleanup", exc)
            raise
        finally:
            try:
                if not failed:
                    await self._cleanup_orders("session-stop-order-cleanup")
            finally:
                await self.stop_user_stream()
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

    def _on_user_stream_event(
        self,
        payload: dict[str, Any],
        cursor: int,
        out_of_order: bool,
    ) -> None:
        _assert_user_stream_payload_is_safe(payload)
        event_type = str(payload.get("eventType") or "").upper()
        if not event_type:
            raise ValueError("normalized user-stream event type is missing")
        event_time_ms = payload.get("eventTimeMs")
        if event_time_ms is not None and (
            type(event_time_ms) is not int or event_time_ms < 0
        ):
            raise ValueError("normalized user-stream event time is invalid")
        now = (
            event_time_ms // 1000
            if isinstance(event_time_ms, int) and event_time_ms > 0
            else int(time.time())
        )
        self._append_event(
            "venue.user_stream",
            payload,
            event_time_ns=(
                None if event_time_ms is None else event_time_ms * 1_000_000
            ),
            source_sequence=cursor,
        )

        if out_of_order and self._user_stream is not None:
            self._user_stream.require_reconcile("user-stream-time-regression")
            self._alert(
                "WARNING",
                "LIVE_USER_STREAM_TIME_REGRESSION",
                "Out-of-order user-stream event requires a REST gap reconciliation.",
                time_value=now,
                details={"cursor": cursor, "eventTimeMs": event_time_ms},
            )

        if event_type == "LISTENKEYEXPIRED":
            raise RuntimeError("exchange user-stream listen key expired")

        if event_type in {
            "ACCOUNT_UPDATE",
            "ACCOUNT_CONFIG_UPDATE",
            "MARGIN_CALL",
        } and self._user_stream is not None:
            self._user_stream.require_reconcile(
                f"user-stream-{event_type.lower()}"
            )

        if event_type == "MARGIN_CALL":
            self._gateway.engage_kill_switch("venue-margin-call")
            self._alert(
                "CRITICAL",
                "LIVE_USER_STREAM_MARGIN_CALL",
                "Venue margin call engaged the persistent kill switch.",
                time_value=now,
                details={"cursor": cursor},
            )

        order_value = payload.get("order")
        trade_value = payload.get("trade")
        order = dict(order_value) if isinstance(order_value, Mapping) else None
        trades = [dict(trade_value)] if isinstance(trade_value, Mapping) else []
        if order is None and not trades:
            return
        result = self._gateway.reconcile_user_stream_event(
            order=order,
            trades=trades,
            now=now,
        )
        self._append_event(
            "venue.user_stream_reconciled",
            result,
            event_time_ns=(
                None if event_time_ms is None else event_time_ms * 1_000_000
            ),
            source_sequence=cursor,
        )
        if result["unmatchedTrades"] > 0 and self._user_stream is not None:
            self._user_stream.require_reconcile("user-stream-unmatched-trade")
        if (
            result["unresolvedOrders"] >= self._unknown_order_kill_threshold
            and not self.kill_switch_active
        ):
            self._gateway.engage_kill_switch("unknown-order-threshold")
            self._alert(
                "CRITICAL",
                "LIVE_UNKNOWN_ORDER_THRESHOLD",
                "Unresolved user-stream orders locked new risk.",
                time_value=now,
                details=result,
            )

    def _on_user_stream_state(self, status: LiveUserStreamStatus) -> None:
        self._refresh_user_stream_block(status)
        self._append_event("venue.user_stream_state", status.to_dict())
        if status.state == USER_STREAM_STATE_RECONCILING:
            self._alert(
                "WARNING",
                "LIVE_USER_STREAM_RECONCILE_REQUIRED",
                "User stream connected or changed; REST gap reconciliation is required.",
                time_value=self._data.now or int(time.time()),
                details=status.to_dict(),
            )
        elif status.state == USER_STREAM_STATE_STALE:
            self._alert(
                "CRITICAL",
                "LIVE_USER_STREAM_STALE",
                "User stream disconnected; new risk remains locked through reconnect.",
                time_value=self._data.now or int(time.time()),
                details=status.to_dict(),
            )

    def _refresh_user_stream_block(
        self,
        status: LiveUserStreamStatus | None = None,
    ) -> None:
        if self._user_stream is None:
            self._gateway.set_external_blocking_reason("")
            return
        current = status or self._user_stream.status
        reasons = {
            USER_STREAM_STATE_STOPPED: "user-stream-stopped",
            USER_STREAM_STATE_CONNECTING: "user-stream-connecting",
            USER_STREAM_STATE_RECONCILING: "user-stream-reconcile-required",
            USER_STREAM_STATE_STALE: "user-stream-stale",
        }
        self._gateway.set_external_blocking_reason(
            "" if current.state == USER_STREAM_STATE_HEALTHY else reasons.get(
                current.state,
                "user-stream-unhealthy",
            )
        )

    def _append_event(
        self,
        event_type: str,
        payload: Mapping[str, Any],
        *,
        event_time_ns: int | None = None,
        source_sequence: int | None = None,
    ) -> None:
        if self._event_log is None:
            return
        self._ensure_session_started()
        self._event_log.append(
            event_type,
            payload,
            event_time_ns=event_time_ns,
            source_sequence=source_sequence,
        )

    def _record_sync_apply_failure(
        self,
        stage: str,
        error: Exception,
    ) -> None:
        if self._user_stream is not None:
            self._user_stream.require_reconcile("venue-sync-apply-failed")
        else:
            self._gateway.set_external_blocking_reason("venue-sync-apply-failed")
        self._append_event(
            "venue.sync_apply_failed",
            {
                "stage": stage,
                "errorType": type(error).__name__,
            },
        )

    def _ensure_session_started(self) -> None:
        if self._event_log is None or self._session_started_logged:
            return
        with self._session_start_lock:
            if self._session_started_logged:
                return
            self._event_log.append(
                "system.session_started",
                {
                    "environment": self.environment,
                    "symbol": self.symbol,
                    "allowOrders": self.allow_orders,
                    "reconcileVenue": self.reconcile_venue,
                    "userStreamEnabled": self.user_stream_enabled,
                },
            )
            self._session_started_logged = True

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
        alert = {
            "schemaVersion": 1,
            "alertId": f"live-alert-{self._alert_sequence:06d}",
            "time": int(time_value),
            "severity": str(severity).upper(),
            "code": str(code),
            "message": str(message),
            "details": dict(details or {}),
        }
        self.alerts.append(alert)
        self._append_event(
            "system.alert",
            alert,
            event_time_ns=int(time_value) * 1_000_000_000,
        )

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
            cleanup_error = type(cleanup_exc).__name__
        remaining = self._gateway.open_order_count(self.symbol)
        safety_event = {
            "time": now,
            "event": event,
            "error": "" if exc is None else type(exc).__name__,
            "canceled": canceled,
            "remainingActive": remaining,
            "cleanupError": cleanup_error,
        }
        self.safety_events.append(safety_event)
        self._append_event(
            "system.safety",
            safety_event,
            event_time_ns=now * 1_000_000_000,
        )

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


def _load_checkpoint_json(path: Path) -> Any:
    try:
        return json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_reject_duplicate_checkpoint_fields,
            parse_constant=_reject_non_finite_checkpoint_value,
        )
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid live runtime checkpoint JSON: {exc}") from exc


def _reject_duplicate_checkpoint_fields(
    pairs: list[tuple[str, Any]],
) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"duplicate live runtime checkpoint field: {key}")
        value[key] = item
    return value


def _reject_non_finite_checkpoint_value(value: str) -> None:
    raise ValueError(f"non-finite live runtime checkpoint value: {value}")


def _assert_user_stream_payload_is_safe(value: Any) -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            if str(key).lower() in {
                "apikey",
                "api_key",
                "listenkey",
                "listen_key",
                "secret",
                "signature",
            }:
                raise ValueError(
                    "normalized user-stream payload contains credential material"
                )
            _assert_user_stream_payload_is_safe(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _assert_user_stream_payload_is_safe(item)


def _account_event_payload(account: Any) -> dict[str, Any]:
    return {
        "accountType": str(account.account_type.value),
        "equity": float(account.equity),
        "walletBalance": float(account.wallet_balance),
        "availableBalance": float(account.available_balance),
        "initialMargin": float(account.initial_margin),
        "maintenanceMargin": float(account.maint_margin),
        "unrealizedPnl": float(account.unrealized_pnl),
    }


def _position_event_payload(position: Any) -> dict[str, Any]:
    return {
        "symbol": str(position.symbol),
        "kind": str(position.kind),
        "positionSide": str(position.position_side),
        "quantity": float(position.qty),
        "entryPrice": float(position.entry_price),
        "markPrice": (
            None if position.mark_price is None else float(position.mark_price)
        ),
        "notional": float(position.notional),
        "unrealizedPnl": float(position.unrealized_pnl),
        "leverage": float(position.leverage),
        "marginMode": str(position.margin_mode),
        "updatedAt": int(position.updated_at),
    }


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
