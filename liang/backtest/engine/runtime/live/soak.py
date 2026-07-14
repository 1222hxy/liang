"""Read-only Demo soak runner for live-runtime readiness evidence."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import json
import math
import os
from pathlib import Path
import time
from typing import Any, Awaitable, Callable
from uuid import uuid4

from liang.risk import RiskScope

from .session import LiveRuntimeSession


Sleep = Callable[[float], Awaitable[None]]


class _SoakStrategy:
    def on_bar(self, _ctx: Any) -> None:
        return None


async def run_demo_soak(
    *,
    symbol: str = "BTCUSDT",
    interval: str = "1m",
    duration_seconds: float = 300.0,
    poll_seconds: float = 5.0,
    output_dir: str | Path = "reports/risk/demo-soak",
    checkpoint_every_cycles: int = 12,
    sync_timeout_seconds: float = 20.0,
    adapter: Any = None,
    resume_run_dir: str | Path | None = None,
    max_cycles: int | None = None,
    event_log_fsync: bool = True,
    enable_user_stream: bool = False,
    sleep: Sleep = asyncio.sleep,
) -> dict[str, Any]:
    """Run account/order reconciliation against Demo without write capability."""
    if not math.isfinite(duration_seconds) or duration_seconds <= 0:
        raise ValueError("duration_seconds must be positive")
    if not math.isfinite(poll_seconds) or poll_seconds < 0:
        raise ValueError("poll_seconds cannot be negative")
    if checkpoint_every_cycles <= 0:
        raise ValueError("checkpoint_every_cycles must be positive")
    if not math.isfinite(sync_timeout_seconds) or sync_timeout_seconds <= 0:
        raise ValueError("sync_timeout_seconds must be positive")
    if max_cycles is not None and max_cycles <= 0:
        raise ValueError("max_cycles must be positive when provided")

    started_at_ms = int(time.time() * 1000)
    segment_id = (
        datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        + "-"
        + uuid4().hex[:8]
    )
    resumed = resume_run_dir is not None
    if resumed:
        run_dir = Path(resume_run_dir)
        if not run_dir.is_dir():
            raise ValueError("resume_run_dir must be an existing soak run directory")
        run_id = run_dir.name
    else:
        run_id = segment_id
        run_dir = Path(output_dir) / run_id
        run_dir.mkdir(parents=True, exist_ok=False)
    event_log_path = run_dir / "events.jsonl"
    checkpoint_path = run_dir / "checkpoint.json"
    summary_path = run_dir / f"summary-{segment_id}.json"
    latest_summary_path = run_dir / "summary.json"
    if resumed and (
        not checkpoint_path.is_file() or not event_log_path.is_file()
    ):
        raise ValueError(
            "resume_run_dir must contain checkpoint.json and events.jsonl"
        )
    strategy = _SoakStrategy()
    session = LiveRuntimeSession(
        symbol,
        environment="demo",
        interval=interval,
        allow_orders=False,
        reconcile_venue=True,
        adapter=adapter,
        protection_watchdog=True,
        event_log_path=event_log_path,
        event_log_fsync=event_log_fsync,
        enable_user_stream=enable_user_stream,
    )
    if resumed:
        session.load_checkpoint(checkpoint_path, strategy)
        if session.event_log is not None:
            session.event_log.append(
                "soak.resumed",
                {"runId": run_id, "segmentId": segment_id},
            )

    deadline = time.monotonic() + float(duration_seconds)
    cycles = 0
    successes = 0
    failures = 0
    consecutive_failures = 0
    max_consecutive_failures = 0
    last_error = ""
    first_bar_time: int | None = None
    last_bar_time: int | None = None
    peak_active_orders = 0
    peak_unknown_orders = 0
    peak_reserved_risk = Decimal(0)

    while time.monotonic() < deadline and (
        max_cycles is None or cycles < max_cycles
    ):
        cycles += 1
        try:
            bar_time = await asyncio.wait_for(
                session.sync(),
                timeout=float(sync_timeout_seconds),
            )
        except Exception as exc:  # noqa: BLE001 - soak records transient venue failures
            failures += 1
            consecutive_failures += 1
            max_consecutive_failures = max(
                max_consecutive_failures,
                consecutive_failures,
            )
            last_error = type(exc).__name__
            if session.event_log is not None:
                session.event_log.append(
                    "soak.sync_failed",
                    {"cycle": cycles, "errorType": last_error},
                )
        else:
            successes += 1
            consecutive_failures = 0
            if bar_time is not None:
                first_bar_time = bar_time if first_bar_time is None else first_bar_time
                last_bar_time = bar_time
            active_orders = session.order_gateway.open_orders()
            unknown_orders = [
                item for item in active_orders if item.status.value == "UNKNOWN"
            ]
            peak_active_orders = max(peak_active_orders, len(active_orders))
            peak_unknown_orders = max(peak_unknown_orders, len(unknown_orders))
            account_budget = _account_budget(session)
            if account_budget is not None:
                peak_reserved_risk = max(
                    peak_reserved_risk,
                    account_budget.reserved_risk_amount,
                )
            if successes == 1 or successes % checkpoint_every_cycles == 0:
                session.save_checkpoint(checkpoint_path, strategy)
        if max_cycles is not None and cycles >= max_cycles:
            break
        remaining = deadline - time.monotonic()
        if remaining > 0 and poll_seconds > 0:
            await sleep(min(float(poll_seconds), remaining))

    if successes > 0:
        session.save_checkpoint(checkpoint_path, strategy)

    ended_at_ms = int(time.time() * 1000)
    active_orders = session.order_gateway.open_orders()
    ending_unknown_orders = sum(
        item.status.value == "UNKNOWN" for item in active_orders
    )
    positions = session.ctx.positions.list()
    account_budget = _account_budget(session)
    ending_reserved_risk = (
        Decimal(0)
        if account_budget is None
        else account_budget.reserved_risk_amount
    )
    budget_leak_suspected = bool(
        ending_reserved_risk > 0
        and not active_orders
        and not any(abs(float(item.qty)) > 1e-12 for item in positions)
    )
    ending_user_stream_status = session.user_stream_status
    passed = bool(
        successes > 0
        and failures == 0
        and not session.kill_switch_active
        and ending_unknown_orders == 0
        and not budget_leak_suspected
        and (
            not enable_user_stream
            or ending_user_stream_status["state"] == "healthy"
        )
    )
    await session.stop_user_stream()
    if session.event_log is not None:
        session.event_log.append(
            "soak.completed",
            {
                "cycles": cycles,
                "successes": successes,
                "failures": failures,
                "passed": passed,
            },
        )
    summary = {
        "schemaVersion": 1,
        "runId": run_id,
        "segmentId": segment_id,
        "resumed": resumed,
        "environment": "demo",
        "mode": "read-only-reconcile",
        "writesEnabled": False,
        "userStreamEnabled": bool(enable_user_stream),
        "userStreamStatus": ending_user_stream_status,
        "symbol": str(symbol).upper(),
        "interval": str(interval),
        "startedAtMs": started_at_ms,
        "endedAtMs": ended_at_ms,
        "elapsedSeconds": max((ended_at_ms - started_at_ms) / 1000, 0.0),
        "requestedDurationSeconds": float(duration_seconds),
        "pollSeconds": float(poll_seconds),
        "syncTimeoutSeconds": float(sync_timeout_seconds),
        "cycles": cycles,
        "successfulCycles": successes,
        "failedCycles": failures,
        "maxConsecutiveFailures": max_consecutive_failures,
        "lastError": last_error,
        "firstBarTime": first_bar_time,
        "lastBarTime": last_bar_time,
        "peakActiveOrders": peak_active_orders,
        "peakUnknownOrders": peak_unknown_orders,
        "endingActiveOrders": len(active_orders),
        "endingUnknownOrders": ending_unknown_orders,
        "endingPositionCount": len(positions),
        "peakReservedRiskAmount": str(peak_reserved_risk),
        "endingReservedRiskAmount": str(ending_reserved_risk),
        "budgetLeakSuspected": budget_leak_suspected,
        "killSwitchActive": session.kill_switch_active,
        "alertCodes": [item["code"] for item in session.alerts],
        "eventLog": event_log_path.as_posix(),
        "eventLogWatermark": (
            None
            if session.event_log is None
            else session.event_log.watermark()
        ),
        "checkpoint": (
            checkpoint_path.as_posix() if checkpoint_path.exists() else None
        ),
        "passed": passed,
        "summary": summary_path.as_posix(),
    }
    _atomic_write_json(summary_path, summary)
    _atomic_write_json(latest_summary_path, summary)
    return summary


def _account_budget(session: LiveRuntimeSession) -> Any | None:
    snapshot = session.ctx.risk.snapshot()
    if snapshot is None:
        return None
    return next(
        (item for item in snapshot.budgets if item.scope is RiskScope.ACCOUNT),
        None,
    )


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


__all__ = ["run_demo_soak"]
