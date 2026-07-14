"""Bounded Demo order soak with durable recovery evidence."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING
import json
import math
import os
from pathlib import Path
import time
from typing import Any
from uuid import uuid4

from liang.exchange import (
    MarketType,
    TradingMode,
    configured_exchange_adapter,
)
from liang.risk import RiskScope

from ..types import OrderIntent, OrderStatus
from .session import LiveRuntimeSession


DEMO_ORDER_SOAK_CONFIRMATION = "SUBMIT LIANG DEMO ORDERS"
MAX_DEMO_ORDER_NOTIONAL = Decimal("500")

Sleep = Callable[[float], Awaitable[None]]


class DemoOrderSoakError(RuntimeError):
    """Raised for a failed Demo order-soak acceptance condition."""


class _OrderSoakStrategy:
    def on_bar(self, _ctx: Any) -> None:
        return None


async def run_demo_order_soak(
    *,
    confirmation: str,
    symbol: str = "BTCUSDT",
    interval: str = "1m",
    duration_seconds: float = 300.0,
    poll_seconds: float = 1.0,
    cycle_interval_seconds: float = 60.0,
    state_timeout_seconds: float = 30.0,
    sync_timeout_seconds: float = 20.0,
    max_order_notional: float = 75.0,
    output_dir: str | Path = "reports/risk/demo-order-soak",
    adapter: Any = None,
    max_cycles: int | None = None,
    event_log_fsync: bool = True,
    sleep: Sleep = asyncio.sleep,
) -> dict[str, Any]:
    """Open and flatten bounded positions on Demo; never select Live mode."""
    _validate_settings(
        confirmation=confirmation,
        duration_seconds=duration_seconds,
        poll_seconds=poll_seconds,
        cycle_interval_seconds=cycle_interval_seconds,
        state_timeout_seconds=state_timeout_seconds,
        sync_timeout_seconds=sync_timeout_seconds,
        max_order_notional=max_order_notional,
        max_cycles=max_cycles,
    )
    resolved_adapter = adapter or configured_exchange_adapter(
        MarketType.USDM_FUTURES,
        mode=TradingMode.DEMO,
    )
    _assert_demo_adapter(resolved_adapter)
    transient_sync_failure_types: list[str] = []
    margin_mode, leverage = await _venue_run_settings(
        resolved_adapter,
        symbol=str(symbol).upper(),
        timeout_seconds=state_timeout_seconds,
        sync_timeout_seconds=sync_timeout_seconds,
        poll_seconds=poll_seconds,
        sleep=sleep,
        failure_types=transient_sync_failure_types,
    )

    started_at_ms = int(time.time() * 1000)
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
    strategy = _OrderSoakStrategy()
    session = LiveRuntimeSession(
        symbol,
        environment="demo",
        interval=interval,
        allow_orders=True,
        reconcile_venue=True,
        adapter=resolved_adapter,
        margin_mode=margin_mode,
        leverage=leverage,
        event_log_path=event_log_path,
        event_log_fsync=event_log_fsync,
        enable_user_stream=True,
        risk_max_order_notional=max_order_notional,
        max_position_fraction=0.25,
        max_total_exposure=0.25,
    )

    cycles = 0
    submitted_orders = 0
    opening_notional = Decimal(0)
    order_quantity = Decimal(0)
    failure_type = ""
    cleanup = _empty_cleanup_result()
    may_have_submitted = False
    ending_stream_status = session.user_stream_status
    deadline = time.monotonic() + float(duration_seconds)

    try:
        await _sync_until_healthy(
            session,
            timeout_seconds=state_timeout_seconds,
            sync_timeout_seconds=sync_timeout_seconds,
            poll_seconds=poll_seconds,
            sleep=sleep,
            failure_types=transient_sync_failure_types,
        )
        _assert_clean_start(session)
        mark_price = _reference_price(session)
        order_quantity, opening_notional = _bounded_order_quantity(
            session,
            mark_price=mark_price,
            max_order_notional=Decimal(str(max_order_notional)),
        )
        next_cycle_at = time.monotonic()
        while time.monotonic() < deadline and (
            max_cycles is None or cycles < max_cycles
        ):
            await _idle_until(
                session,
                target_time=min(next_cycle_at, deadline),
                deadline=deadline,
                sync_timeout_seconds=sync_timeout_seconds,
                poll_seconds=poll_seconds,
                sleep=sleep,
                failure_types=transient_sync_failure_types,
            )
            if time.monotonic() >= deadline:
                break
            _assert_flat_and_idle(session)
            cycle = cycles + 1
            prefix = f"lr8-{run_id[-8:]}-{cycle:03d}"
            if session.event_log is not None:
                session.event_log.append(
                    "soak.order_cycle_started",
                    {
                        "cycle": cycle,
                        "quantity": str(order_quantity),
                        "plannedNotional": str(opening_notional),
                    },
                )
            may_have_submitted = True
            opening = session.order_gateway.place(
                OrderIntent(
                    symbol=str(symbol).upper(),
                    side="BUY",
                    type="MARKET",
                    quantity=float(order_quantity),
                    client_order_id=f"{prefix}-o",
                    tags=["r8-demo-order-soak", "open"],
                ),
                now=_runtime_now(session),
                reference_price=mark_price,
            )
            submitted_orders += 1
            _require_submitted(opening, label="opening")
            await _wait_for_position(
                session,
                minimum_quantity=float(order_quantity) * 0.99,
                timeout_seconds=state_timeout_seconds,
                sync_timeout_seconds=sync_timeout_seconds,
                poll_seconds=poll_seconds,
                sleep=sleep,
                failure_types=transient_sync_failure_types,
            )
            current_quantity = _symbol_position_quantity(session)
            close_side = "SELL" if current_quantity > 0 else "BUY"
            closing = session.order_gateway.place(
                OrderIntent(
                    symbol=str(symbol).upper(),
                    side=close_side,
                    type="MARKET",
                    close_position=True,
                    position_side="BOTH",
                    client_order_id=f"{prefix}-c",
                    tags=["r8-demo-order-soak", "close"],
                ),
                now=_runtime_now(session),
                reference_price=_reference_price(session),
            )
            submitted_orders += 1
            _require_submitted(closing, label="closing")
            await _wait_until_flat(
                session,
                timeout_seconds=state_timeout_seconds,
                sync_timeout_seconds=sync_timeout_seconds,
                poll_seconds=poll_seconds,
                sleep=sleep,
                failure_types=transient_sync_failure_types,
            )
            may_have_submitted = False
            cycles = cycle
            session.save_checkpoint(checkpoint_path, strategy)
            if session.event_log is not None:
                session.event_log.append(
                    "soak.order_cycle_completed",
                    {
                        "cycle": cycle,
                        "openingClientOrderId": opening.client_order_id,
                        "closingClientOrderId": closing.client_order_id,
                    },
                )
            next_cycle_at = time.monotonic() + float(cycle_interval_seconds)
        if cycles == 0:
            raise DemoOrderSoakError("order soak completed no cycles")
        await _sync_until_healthy(
            session,
            timeout_seconds=state_timeout_seconds,
            sync_timeout_seconds=sync_timeout_seconds,
            poll_seconds=poll_seconds,
            sleep=sleep,
            failure_types=transient_sync_failure_types,
        )
        _assert_flat_and_idle(session)
    except Exception as exc:  # noqa: BLE001 - evidence records only the type
        failure_type = type(exc).__name__
        cleanup = await _cleanup_owned_exposure(
            session,
            enabled=may_have_submitted,
            timeout_seconds=state_timeout_seconds,
            sync_timeout_seconds=sync_timeout_seconds,
            poll_seconds=poll_seconds,
            sleep=sleep,
            failure_types=transient_sync_failure_types,
            adapter=resolved_adapter,
        )
    finally:
        ending_stream_status = session.user_stream_status
        await session.stop_user_stream()

    active_orders = session.order_gateway.open_orders()
    unknown_orders = [
        item for item in active_orders if item.status is OrderStatus.UNKNOWN
    ]
    positions = _nonzero_positions(session)
    ending_position_count = (
        int(cleanup["remainingPositionCount"])
        if cleanup["attempted"]
        else len(positions)
    )
    reserved_risk = _reserved_account_risk(session)
    passed = bool(
        not failure_type
        and cycles > 0
        and not active_orders
        and not unknown_orders
        and ending_position_count == 0
        and reserved_risk == 0
        and not session.kill_switch_active
        and ending_stream_status["state"] == "healthy"
    )
    ended_at_ms = int(time.time() * 1000)
    if session.event_log is not None:
        session.event_log.append(
            "soak.order_completed",
            {
                "cycles": cycles,
                "submittedOrders": submitted_orders,
                "passed": passed,
                "failureType": failure_type,
            },
        )
    summary = {
        "schemaVersion": 1,
        "runId": run_id,
        "environment": "demo",
        "mode": "bounded-order-soak",
        "writesEnabled": True,
        "liveEnabled": False,
        "symbol": str(symbol).upper(),
        "marginMode": margin_mode,
        "leverage": leverage,
        "startedAtMs": started_at_ms,
        "endedAtMs": ended_at_ms,
        "elapsedSeconds": max((ended_at_ms - started_at_ms) / 1000, 0.0),
        "requestedDurationSeconds": float(duration_seconds),
        "cycles": cycles,
        "submittedOrders": submitted_orders,
        "transientSyncFailures": len(transient_sync_failure_types),
        "transientSyncFailureTypes": sorted(set(transient_sync_failure_types)),
        "quantity": str(order_quantity),
        "plannedOpeningNotional": str(opening_notional),
        "maxOrderNotional": str(Decimal(str(max_order_notional))),
        "failureType": failure_type,
        "cleanup": cleanup,
        "endingActiveOrders": len(active_orders),
        "endingUnknownOrders": len(unknown_orders),
        "endingPositionCount": ending_position_count,
        "endingReservedRiskAmount": str(reserved_risk),
        "killSwitchActive": session.kill_switch_active,
        "userStreamStatus": ending_stream_status,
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


def _validate_settings(
    *,
    confirmation: str,
    duration_seconds: float,
    poll_seconds: float,
    cycle_interval_seconds: float,
    state_timeout_seconds: float,
    sync_timeout_seconds: float,
    max_order_notional: float,
    max_cycles: int | None,
) -> None:
    if confirmation != DEMO_ORDER_SOAK_CONFIRMATION:
        raise ValueError("invalid Demo order-soak confirmation")
    for label, value in (
        ("duration_seconds", duration_seconds),
        ("state_timeout_seconds", state_timeout_seconds),
        ("sync_timeout_seconds", sync_timeout_seconds),
        ("max_order_notional", max_order_notional),
    ):
        if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"{label} must be finite and positive")
    if not math.isfinite(poll_seconds) or poll_seconds < 0:
        raise ValueError("poll_seconds cannot be negative")
    if not math.isfinite(cycle_interval_seconds) or cycle_interval_seconds < 0:
        raise ValueError("cycle_interval_seconds cannot be negative")
    if cycle_interval_seconds == 0 and max_cycles is None:
        raise ValueError("zero cycle interval requires max_cycles")
    if max_cycles is not None and (
        isinstance(max_cycles, bool) or max_cycles <= 0
    ):
        raise ValueError("max_cycles must be positive when provided")
    if Decimal(str(max_order_notional)) > MAX_DEMO_ORDER_NOTIONAL:
        raise ValueError("max_order_notional exceeds the Demo soak hard limit")


def _assert_demo_adapter(adapter: Any) -> None:
    if adapter is None:
        return
    mode = getattr(adapter, "mode", getattr(adapter, "environment", "demo"))
    if TradingMode.parse(mode) is not TradingMode.DEMO:
        raise ValueError("Demo order soak requires a demo-mode adapter")


async def _venue_run_settings(
    adapter: Any,
    *,
    symbol: str,
    timeout_seconds: float,
    sync_timeout_seconds: float,
    poll_seconds: float,
    sleep: Sleep,
    failure_types: list[str],
) -> tuple[str, float]:
    read_configuration = getattr(adapter, "position_configuration", None)
    if not callable(read_configuration):
        return "cross", 1.0
    deadline = time.monotonic() + timeout_seconds
    while True:
        try:
            configuration = await asyncio.wait_for(
                asyncio.to_thread(read_configuration, symbol=symbol),
                timeout=sync_timeout_seconds,
            )
            break
        except Exception as exc:  # noqa: BLE001 - bounded read-only retry
            failure_types.append(type(exc).__name__)
            if time.monotonic() >= deadline:
                raise DemoOrderSoakError(
                    "venue position configuration is unavailable"
                ) from None
            await sleep(poll_seconds)
    margin_mode = str(configuration.get("marginType", "")).strip().lower()
    leverage = float(configuration.get("leverage", 0))
    if margin_mode not in {"cross", "isolated"}:
        raise DemoOrderSoakError("venue margin configuration is unavailable")
    if not math.isfinite(leverage) or not 1 <= leverage <= 125:
        raise DemoOrderSoakError("venue leverage configuration is unavailable")
    return margin_mode, leverage


async def _sync_until_healthy(
    session: LiveRuntimeSession,
    *,
    timeout_seconds: float,
    sync_timeout_seconds: float,
    poll_seconds: float,
    sleep: Sleep,
    failure_types: list[str],
) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        synced = await _sync_once(
            session,
            sync_timeout_seconds=sync_timeout_seconds,
            failure_types=failure_types,
        )
        if synced and session.user_stream_status["state"] == "healthy":
            return
        await sleep(poll_seconds)
    raise DemoOrderSoakError("user stream did not become healthy")


async def _idle_until(
    session: LiveRuntimeSession,
    *,
    target_time: float,
    deadline: float,
    sync_timeout_seconds: float,
    poll_seconds: float,
    sleep: Sleep,
    failure_types: list[str],
) -> None:
    while time.monotonic() < deadline:
        if (
            time.monotonic() >= target_time
            and session.user_stream_status["state"] == "healthy"
        ):
            return
        remaining = target_time - time.monotonic()
        await sleep(poll_seconds if remaining <= 0 else min(poll_seconds, remaining))
        synced = await _sync_once(
            session,
            sync_timeout_seconds=sync_timeout_seconds,
            failure_types=failure_types,
        )
        if synced and session.user_stream_status["state"] == "healthy":
            _assert_flat_and_idle(session)


async def _wait_for_position(
    session: LiveRuntimeSession,
    *,
    minimum_quantity: float,
    timeout_seconds: float,
    sync_timeout_seconds: float,
    poll_seconds: float,
    sleep: Sleep,
    failure_types: list[str],
) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        await sleep(poll_seconds)
        synced = await _sync_once(
            session,
            sync_timeout_seconds=sync_timeout_seconds,
            failure_types=failure_types,
        )
        if synced and abs(_symbol_position_quantity(session)) >= minimum_quantity:
            return
    raise DemoOrderSoakError("opening order did not produce the expected position")


async def _wait_until_flat(
    session: LiveRuntimeSession,
    *,
    timeout_seconds: float,
    sync_timeout_seconds: float,
    poll_seconds: float,
    sleep: Sleep,
    failure_types: list[str],
) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        await sleep(poll_seconds)
        synced = await _sync_once(
            session,
            sync_timeout_seconds=sync_timeout_seconds,
            failure_types=failure_types,
        )
        if synced and not _nonzero_positions(session) and not session.order_gateway.open_orders():
            if session.user_stream_status["state"] == "healthy":
                return
    raise DemoOrderSoakError("closing order did not restore a flat account")


def _assert_clean_start(session: LiveRuntimeSession) -> None:
    if session.order_gateway.open_orders():
        raise DemoOrderSoakError("Demo account must have no active orders")
    if _nonzero_positions(session):
        raise DemoOrderSoakError("Demo account must be flat before order soak")


def _assert_flat_and_idle(session: LiveRuntimeSession) -> None:
    if _nonzero_positions(session):
        raise DemoOrderSoakError("Demo account is not flat")
    if session.order_gateway.open_orders():
        raise DemoOrderSoakError("Demo account has active orders")
    if session.user_stream_status["state"] != "healthy":
        raise DemoOrderSoakError("Demo user stream is not healthy")


def _bounded_order_quantity(
    session: LiveRuntimeSession,
    *,
    mark_price: float,
    max_order_notional: Decimal,
) -> tuple[Decimal, Decimal]:
    rules = session.order_gateway.trading_rules
    if rules is None:
        raise DemoOrderSoakError("venue trading rules are unavailable")
    price = Decimal(str(mark_price))
    target_notional = max(
        rules.minimum_notional_amount * Decimal("1.10"),
        rules.minimum_quantity * price * rules.contract_multiplier,
    )
    quantity = (
        target_notional
        / (price * rules.contract_multiplier)
        / rules.quantity_step
    ).to_integral_value(rounding=ROUND_CEILING) * rules.quantity_step
    notional = quantity * price * rules.contract_multiplier
    if notional > max_order_notional:
        raise DemoOrderSoakError(
            "venue minimum notional exceeds the configured Demo soak limit"
        )
    return quantity, notional


def _require_submitted(ticket: Any, *, label: str) -> None:
    if not ticket.accepted or ticket.status is OrderStatus.REJECTED:
        raise DemoOrderSoakError(f"{label} order was rejected")


def _reference_price(session: LiveRuntimeSession) -> float:
    value = float(session.ctx.data.mark_price())
    if not math.isfinite(value) or value <= 0:
        raise DemoOrderSoakError("Demo mark price is unavailable")
    return value


def _runtime_now(session: LiveRuntimeSession) -> int:
    return int(session.ctx.data.now or time.time())


def _nonzero_positions(session: LiveRuntimeSession) -> list[Any]:
    return [
        item for item in session.ctx.positions.list()
        if abs(float(item.qty)) > 1e-12
    ]


def _symbol_position_quantity(session: LiveRuntimeSession) -> float:
    return sum(
        float(item.qty)
        for item in _nonzero_positions(session)
        if str(item.symbol).upper() == session.symbol
    )


def _reserved_account_risk(session: LiveRuntimeSession) -> Decimal:
    snapshot = session.ctx.risk.snapshot()
    if snapshot is None:
        return Decimal(0)
    budget = next(
        (item for item in snapshot.budgets if item.scope is RiskScope.ACCOUNT),
        None,
    )
    return Decimal(0) if budget is None else budget.reserved_risk_amount


async def _cleanup_owned_exposure(
    session: LiveRuntimeSession,
    *,
    enabled: bool,
    timeout_seconds: float,
    sync_timeout_seconds: float,
    poll_seconds: float,
    sleep: Sleep,
    failure_types: list[str],
    adapter: Any,
) -> dict[str, Any]:
    result = _empty_cleanup_result()
    if not enabled:
        return result
    result["attempted"] = True
    try:
        result["canceledOrders"] = session.order_gateway.emergency_cancel_all(
            session.symbol,
            now=_runtime_now(session),
        )
    except Exception as exc:  # noqa: BLE001 - record only type
        result["errorTypes"].append(type(exc).__name__)
    remaining_positions: list[dict[str, Any]] = []
    try:
        remaining_positions = await _read_adapter_positions(
            adapter,
            symbol=session.symbol,
            timeout_seconds=timeout_seconds,
            sync_timeout_seconds=sync_timeout_seconds,
            poll_seconds=poll_seconds,
            sleep=sleep,
            failure_types=failure_types,
        )
        for position in remaining_positions:
            quantity = float(position.get("positionAmt", 0))
            if abs(quantity) <= 1e-12:
                continue
            result["closeAttempted"] = True
            payload = {
                "symbol": session.symbol,
                "side": "SELL" if quantity > 0 else "BUY",
                "type": "MARKET",
                "position_side": str(position.get("positionSide", "BOTH")),
                "quantity": abs(quantity),
                "reduce_only": "true",
                "new_client_order_id": f"lr8-cleanup-{uuid4().hex[:12]}",
            }
            try:
                await asyncio.to_thread(adapter.place_order, payload)
            except Exception as exc:  # noqa: BLE001 - verify authority after ambiguity
                result["errorTypes"].append(type(exc).__name__)
        remaining_positions = await _read_adapter_positions(
            adapter,
            symbol=session.symbol,
            timeout_seconds=timeout_seconds,
            sync_timeout_seconds=sync_timeout_seconds,
            poll_seconds=poll_seconds,
            sleep=sleep,
            failure_types=failure_types,
            require_flat=True,
        )
    except Exception as exc:  # noqa: BLE001 - record only type
        result["errorTypes"].append(type(exc).__name__)
    result["remainingPositionCount"] = len(remaining_positions)
    try:
        active_orders = await asyncio.wait_for(
            asyncio.to_thread(adapter.open_orders, symbol=session.symbol),
            timeout=sync_timeout_seconds,
        )
        result["remainingActiveOrders"] = len(active_orders)
    except Exception as exc:  # noqa: BLE001 - record only type
        result["errorTypes"].append(type(exc).__name__)
        result["remainingActiveOrders"] = -1
    result["succeeded"] = bool(
        not remaining_positions
        and result["remainingActiveOrders"] == 0
    )
    return result


async def _read_adapter_positions(
    adapter: Any,
    *,
    symbol: str,
    timeout_seconds: float,
    sync_timeout_seconds: float,
    poll_seconds: float,
    sleep: Sleep,
    failure_types: list[str],
    require_flat: bool = False,
) -> list[dict[str, Any]]:
    deadline = time.monotonic() + timeout_seconds
    last_positions: list[dict[str, Any]] = []
    while time.monotonic() < deadline:
        try:
            rows = await asyncio.wait_for(
                asyncio.to_thread(adapter.positions),
                timeout=sync_timeout_seconds,
            )
        except Exception as exc:  # noqa: BLE001 - bounded emergency retry
            failure_types.append(type(exc).__name__)
            await sleep(poll_seconds)
            continue
        last_positions = [
            dict(item)
            for item in rows
            if str(item.get("symbol", "")).upper() == symbol
            and abs(float(item.get("positionAmt", 0))) > 1e-12
        ]
        if not require_flat or not last_positions:
            return last_positions
        await sleep(poll_seconds)
    if require_flat:
        return last_positions
    raise DemoOrderSoakError("authoritative Demo positions are unavailable")


async def _sync_once(
    session: LiveRuntimeSession,
    *,
    sync_timeout_seconds: float,
    failure_types: list[str],
) -> bool:
    try:
        await asyncio.wait_for(session.sync(), timeout=sync_timeout_seconds)
    except Exception as exc:  # noqa: BLE001 - retry and retain only the type
        failure_types.append(type(exc).__name__)
        return False
    return True


def _empty_cleanup_result() -> dict[str, Any]:
    return {
        "attempted": False,
        "canceledOrders": 0,
        "closeAttempted": False,
        "succeeded": True,
        "remainingPositionCount": 0,
        "remainingActiveOrders": 0,
        "errorTypes": [],
    }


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
    "DEMO_ORDER_SOAK_CONFIRMATION",
    "DemoOrderSoakError",
    "run_demo_order_soak",
]
