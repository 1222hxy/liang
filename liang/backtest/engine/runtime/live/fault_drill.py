"""Controlled Demo transport-fault and restart readiness drill."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from datetime import datetime, timezone
from decimal import Decimal
import json
import math
import os
from pathlib import Path
import time
from typing import Any
from uuid import uuid4

from liang.exchange import MarketType, TradingMode, configured_exchange_adapter
from liang.risk import RiskScope

from .session import LiveRuntimeSession


Sleep = Callable[[float], Awaitable[None]]


class DemoInjectedHttpFault(RuntimeError):
    def __init__(self, status_code: int) -> None:
        super().__init__(f"controlled Demo HTTP {status_code} fault")
        self.status_code = status_code


class _FaultDrillStrategy:
    def on_bar(self, _ctx: Any) -> None:
        return None


class _FaultConnection:
    def __init__(self, owner: "FaultInjectingDemoAdapter", connection: Any) -> None:
        self._owner = owner
        self._connection = connection

    async def receive(self) -> Mapping[str, Any]:
        receive_task = asyncio.create_task(self._connection.receive())
        fault_task = asyncio.create_task(self._owner._disconnect_event.wait())
        done, _ = await asyncio.wait(
            {receive_task, fault_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        if fault_task in done:
            self._owner._disconnect_event.clear()
            self._owner.observed_stream_disconnects += 1
            receive_task.cancel()
            with suppress(asyncio.CancelledError):
                await receive_task
            raise ConnectionError("controlled Demo user-stream disconnect")
        fault_task.cancel()
        with suppress(asyncio.CancelledError):
            await fault_task
        return await receive_task

    async def close(self) -> None:
        await self._connection.close()


class FaultInjectingDemoAdapter:
    """Read-only adapter wrapper; injected faults never call a write method."""

    environment = TradingMode.DEMO

    def __init__(self, adapter: Any) -> None:
        _assert_demo_adapter(adapter)
        self._adapter = adapter
        self._rest_fault: str | None = None
        self._disconnect_event = asyncio.Event()
        self.observed_rest_faults: list[str] = []
        self.observed_stream_disconnects = 0
        self.write_attempts = 0

    @property
    def mode(self) -> TradingMode:
        return TradingMode.DEMO

    def __getattr__(self, name: str) -> Any:
        return getattr(self._adapter, name)

    def arm_rest_fault(self, fault: str) -> None:
        if fault not in {"network", "429", "418"}:
            raise ValueError("unsupported controlled Demo REST fault")
        if self._rest_fault is not None:
            raise RuntimeError("a controlled Demo REST fault is already armed")
        self._rest_fault = fault

    def arm_stream_disconnect(self) -> None:
        self._disconnect_event.set()

    async def mark_price(self, *, symbol: str) -> Any:
        fault = self._rest_fault
        if fault is not None:
            self._rest_fault = None
            self.observed_rest_faults.append(fault)
            if fault == "network":
                raise ConnectionError("controlled Demo network fault")
            raise DemoInjectedHttpFault(int(fault))
        return await self._adapter.mark_price(symbol=symbol)

    async def open_user_stream(self) -> _FaultConnection:
        connection = await self._adapter.open_user_stream()
        return _FaultConnection(self, connection)

    def place_order(self, *_args: Any, **_kwargs: Any) -> None:
        self.write_attempts += 1
        raise AssertionError("fault drill cannot submit orders")

    def cancel_order(self, *_args: Any, **_kwargs: Any) -> None:
        self.write_attempts += 1
        raise AssertionError("fault drill cannot cancel orders")

    def cancel_all_orders(self, *_args: Any, **_kwargs: Any) -> None:
        self.write_attempts += 1
        raise AssertionError("fault drill cannot cancel orders")


async def run_demo_fault_drill(
    *,
    symbol: str = "BTCUSDT",
    interval: str = "1m",
    output_dir: str | Path = "reports/risk/demo-fault-drill",
    recovery_timeout_seconds: float = 30.0,
    sync_timeout_seconds: float = 20.0,
    poll_seconds: float = 0.25,
    rate_limit_backoff_seconds: float = 2.0,
    adapter: Any = None,
    event_log_fsync: bool = True,
    sleep: Sleep = asyncio.sleep,
) -> dict[str, Any]:
    """Exercise fail-closed recovery without causing real exchange rate limits."""
    _validate_settings(
        recovery_timeout_seconds=recovery_timeout_seconds,
        sync_timeout_seconds=sync_timeout_seconds,
        poll_seconds=poll_seconds,
        rate_limit_backoff_seconds=rate_limit_backoff_seconds,
    )
    base_adapter = adapter or configured_exchange_adapter(
        MarketType.USDM_FUTURES,
        mode=TradingMode.DEMO,
    )
    wrapped = FaultInjectingDemoAdapter(base_adapter)
    run_id = (
        datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        + "-"
        + uuid4().hex[:8]
    )
    run_dir = Path(output_dir) / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    event_log_path = run_dir / "events.jsonl"
    checkpoint_path = run_dir / "checkpoint.json"
    summary_path = run_dir / "summary.json"
    strategy = _FaultDrillStrategy()
    started_at_ms = int(time.time() * 1000)
    drills: list[dict[str, Any]] = []
    failure_type = ""
    restart_reconciled = False
    ending_status: dict[str, Any] = {}
    session = _new_session(
        wrapped,
        symbol=symbol,
        interval=interval,
        event_log_path=event_log_path,
        event_log_fsync=event_log_fsync,
        reconnect_seconds=max(min(poll_seconds or 0.001, 1.0), 0.001),
    )

    try:
        await _sync_until_healthy(
            session,
            timeout_seconds=recovery_timeout_seconds,
            sync_timeout_seconds=sync_timeout_seconds,
            poll_seconds=poll_seconds,
            sleep=sleep,
        )
        _assert_read_only_clean(session)
        for fault in ("network", "429", "418"):
            wrapped.arm_rest_fault(fault)
            observed_type = ""
            status_code: int | None = None
            try:
                await asyncio.wait_for(
                    session.sync(),
                    timeout=sync_timeout_seconds,
                )
            except (ConnectionError, DemoInjectedHttpFault) as exc:
                observed_type = type(exc).__name__
                status_code = getattr(exc, "status_code", None)
            if not observed_type:
                raise RuntimeError("controlled Demo REST fault was not observed")
            blocked_reason = session.order_gateway.external_blocking_reason
            if not blocked_reason:
                raise RuntimeError("REST fault did not lock new risk")
            backoff = rate_limit_backoff_seconds if fault in {"429", "418"} else 0.0
            if backoff > 0:
                await sleep(backoff)
            await _sync_until_healthy(
                session,
                timeout_seconds=recovery_timeout_seconds,
                sync_timeout_seconds=sync_timeout_seconds,
                poll_seconds=poll_seconds,
                sleep=sleep,
            )
            drills.append({
                "fault": fault,
                "observedErrorType": observed_type,
                "statusCode": status_code,
                "blockingReason": blocked_reason,
                "backoffSeconds": backoff,
                "recoveredState": session.user_stream_status["state"],
            })

        generation_before = session.user_stream_status["generation"]
        wrapped.arm_stream_disconnect()
        await _wait_until_stream_blocked(
            session,
            timeout_seconds=recovery_timeout_seconds,
            poll_seconds=poll_seconds,
            sleep=sleep,
        )
        stream_block = session.order_gateway.external_blocking_reason
        await _sync_until_healthy(
            session,
            timeout_seconds=recovery_timeout_seconds,
            sync_timeout_seconds=sync_timeout_seconds,
            poll_seconds=poll_seconds,
            sleep=sleep,
        )
        generation_after = session.user_stream_status["generation"]
        if generation_after <= generation_before:
            raise RuntimeError("user stream did not establish a new generation")
        drills.append({
            "fault": "user-stream-disconnect",
            "observedErrorType": "ConnectionError",
            "statusCode": None,
            "blockingReason": stream_block,
            "backoffSeconds": 0.0,
            "recoveredState": session.user_stream_status["state"],
            "generationBefore": generation_before,
            "generationAfter": generation_after,
        })

        session.save_checkpoint(checkpoint_path, strategy)
        await session.stop_user_stream()
        restored = _new_session(
            wrapped,
            symbol=symbol,
            interval=interval,
            event_log_path=event_log_path,
            event_log_fsync=event_log_fsync,
            reconnect_seconds=max(min(poll_seconds or 0.001, 1.0), 0.001),
        )
        session = restored
        restored.load_checkpoint(checkpoint_path, strategy)
        if not restored.order_gateway.restart_reconcile_required:
            raise RuntimeError("restored session did not engage restart lock")
        await _sync_until_healthy(
            restored,
            timeout_seconds=recovery_timeout_seconds,
            sync_timeout_seconds=sync_timeout_seconds,
            poll_seconds=poll_seconds,
            sleep=sleep,
        )
        restart_reconciled = not restored.order_gateway.restart_reconcile_required
        _assert_read_only_clean(restored)
        restored.save_checkpoint(checkpoint_path, strategy)
        ending_status = restored.user_stream_status
        await restored.stop_user_stream()
    except Exception as exc:  # noqa: BLE001 - evidence records only type
        failure_type = type(exc).__name__
        ending_status = session.user_stream_status
        with suppress(Exception):
            await session.stop_user_stream()

    active_orders = session.order_gateway.open_orders()
    positions = [
        item for item in session.ctx.positions.list()
        if abs(float(item.qty)) > 1e-12
    ]
    reserved_risk = _reserved_account_risk(session)
    passed = bool(
        not failure_type
        and len(drills) == 4
        and restart_reconciled
        and wrapped.observed_rest_faults == ["network", "429", "418"]
        and wrapped.observed_stream_disconnects == 1
        and wrapped.write_attempts == 0
        and not active_orders
        and not positions
        and reserved_risk == 0
        and not session.kill_switch_active
        and ending_status.get("state") == "healthy"
    )
    ended_at_ms = int(time.time() * 1000)
    if session.event_log is not None:
        session.event_log.append(
            "drill.completed",
            {
                "drillCount": len(drills),
                "restartReconciled": restart_reconciled,
                "passed": passed,
                "failureType": failure_type,
            },
        )
    summary = {
        "schemaVersion": 1,
        "runId": run_id,
        "environment": "demo",
        "mode": "controlled-fault-drill",
        "writesEnabled": False,
        "liveEnabled": False,
        "faultsAreInjected": True,
        "symbol": str(symbol).upper(),
        "startedAtMs": started_at_ms,
        "endedAtMs": ended_at_ms,
        "elapsedSeconds": max((ended_at_ms - started_at_ms) / 1000, 0.0),
        "drills": drills,
        "failureType": failure_type,
        "restartReconciled": restart_reconciled,
        "writeAttempts": wrapped.write_attempts,
        "endingActiveOrders": len(active_orders),
        "endingPositionCount": len(positions),
        "endingReservedRiskAmount": str(reserved_risk),
        "killSwitchActive": session.kill_switch_active,
        "userStreamStatus": ending_status,
        "userStreamStopped": session.user_stream_status["state"] == "stopped",
        "eventLog": event_log_path.as_posix(),
        "eventLogWatermark": (
            None if session.event_log is None else session.event_log.watermark()
        ),
        "checkpoint": (
            checkpoint_path.as_posix() if checkpoint_path.is_file() else None
        ),
        "passed": passed,
        "summary": summary_path.as_posix(),
    }
    _atomic_write_json(summary_path, summary)
    return summary


def _new_session(
    adapter: FaultInjectingDemoAdapter,
    *,
    symbol: str,
    interval: str,
    event_log_path: Path,
    event_log_fsync: bool,
    reconnect_seconds: float,
) -> LiveRuntimeSession:
    return LiveRuntimeSession(
        symbol,
        environment="demo",
        interval=interval,
        allow_orders=False,
        reconcile_venue=True,
        adapter=adapter,
        event_log_path=event_log_path,
        event_log_fsync=event_log_fsync,
        enable_user_stream=True,
        user_stream_reconnect_seconds=reconnect_seconds,
    )


async def _sync_until_healthy(
    session: LiveRuntimeSession,
    *,
    timeout_seconds: float,
    sync_timeout_seconds: float,
    poll_seconds: float,
    sleep: Sleep,
) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        await asyncio.wait_for(session.sync(), timeout=sync_timeout_seconds)
        if session.user_stream_status["state"] == "healthy":
            return
        await sleep(poll_seconds)
    raise RuntimeError("Demo fault drill recovery timed out")


async def _wait_until_stream_blocked(
    session: LiveRuntimeSession,
    *,
    timeout_seconds: float,
    poll_seconds: float,
    sleep: Sleep,
) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if (
            session.user_stream_status["state"] != "healthy"
            and session.order_gateway.external_blocking_reason
        ):
            return
        await sleep(poll_seconds)
    raise RuntimeError("user-stream disconnect did not lock new risk")


def _assert_read_only_clean(session: LiveRuntimeSession) -> None:
    if session.allow_orders:
        raise RuntimeError("fault drill unexpectedly enabled writes")
    if session.order_gateway.open_orders():
        raise RuntimeError("fault drill requires no active orders")
    if any(abs(float(item.qty)) > 1e-12 for item in session.ctx.positions.list()):
        raise RuntimeError("fault drill requires a flat Demo account")


def _assert_demo_adapter(adapter: Any) -> None:
    mode = getattr(adapter, "mode", getattr(adapter, "environment", "demo"))
    if TradingMode.parse(mode) is not TradingMode.DEMO:
        raise ValueError("Demo fault drill requires a demo-mode adapter")


def _validate_settings(
    *,
    recovery_timeout_seconds: float,
    sync_timeout_seconds: float,
    poll_seconds: float,
    rate_limit_backoff_seconds: float,
) -> None:
    for label, value in (
        ("recovery_timeout_seconds", recovery_timeout_seconds),
        ("sync_timeout_seconds", sync_timeout_seconds),
    ):
        if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"{label} must be finite and positive")
    for label, value in (
        ("poll_seconds", poll_seconds),
        ("rate_limit_backoff_seconds", rate_limit_backoff_seconds),
    ):
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"{label} cannot be negative")


def _reserved_account_risk(session: LiveRuntimeSession) -> Decimal:
    snapshot = session.ctx.risk.snapshot()
    if snapshot is None:
        return Decimal(0)
    budget = next(
        (item for item in snapshot.budgets if item.scope is RiskScope.ACCOUNT),
        None,
    )
    return Decimal(0) if budget is None else budget.reserved_risk_amount


def _atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    payload = json.dumps(
        value,
        allow_nan=False,
        ensure_ascii=True,
        indent=2,
        sort_keys=True,
    )
    temporary = path.with_name(f"{path.name}.tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(payload)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    temporary.replace(path)


__all__ = [
    "DemoInjectedHttpFault",
    "FaultInjectingDemoAdapter",
    "run_demo_fault_drill",
]
