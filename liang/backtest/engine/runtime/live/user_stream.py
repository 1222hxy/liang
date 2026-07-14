"""Adapter-neutral user-stream supervision for demo/live runtime."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
import math
from typing import Any, Protocol

from ..checkpoint import json_clone


USER_STREAM_STATE_DISABLED = "disabled"
USER_STREAM_STATE_STOPPED = "stopped"
USER_STREAM_STATE_CONNECTING = "connecting"
USER_STREAM_STATE_RECONCILING = "reconciling"
USER_STREAM_STATE_HEALTHY = "healthy"
USER_STREAM_STATE_STALE = "stale"

_VALID_STATES = {
    USER_STREAM_STATE_DISABLED,
    USER_STREAM_STATE_STOPPED,
    USER_STREAM_STATE_CONNECTING,
    USER_STREAM_STATE_RECONCILING,
    USER_STREAM_STATE_HEALTHY,
    USER_STREAM_STATE_STALE,
}


class LiveUserStreamConnection(Protocol):
    async def receive(self) -> Mapping[str, Any]: ...

    async def close(self) -> None: ...


OpenUserStream = Callable[[], Awaitable[LiveUserStreamConnection]]
UserStreamEventSink = Callable[[dict[str, Any], int, bool], None]
UserStreamStateSink = Callable[["LiveUserStreamStatus"], None]


@dataclass(frozen=True, slots=True)
class LiveUserStreamStatus:
    state: str
    generation: int
    cursor: int
    last_event_time_ms: int | None
    last_error: str

    @property
    def healthy(self) -> bool:
        return self.state == USER_STREAM_STATE_HEALTHY

    @property
    def reconcile_required(self) -> bool:
        return self.state not in {
            USER_STREAM_STATE_DISABLED,
            USER_STREAM_STATE_HEALTHY,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "schemaVersion": 1,
            "state": self.state,
            "healthy": self.healthy,
            "reconcileRequired": self.reconcile_required,
            "generation": self.generation,
            "cursor": self.cursor,
            "lastEventTimeMs": self.last_event_time_ms,
            "lastError": self.last_error,
        }


class LiveUserStreamSupervisor:
    """Reconnect one adapter stream and expose a fail-closed health barrier."""

    def __init__(
        self,
        open_connection: OpenUserStream,
        *,
        on_event: UserStreamEventSink,
        on_state: UserStreamStateSink,
        reconnect_seconds: float = 5.0,
    ) -> None:
        if (
            isinstance(reconnect_seconds, bool)
            or not math.isfinite(reconnect_seconds)
            or reconnect_seconds <= 0
        ):
            raise ValueError("user-stream reconnect_seconds must be finite and positive")
        self._open_connection = open_connection
        self._on_event = on_event
        self._on_state = on_state
        self._reconnect_seconds = float(reconnect_seconds)
        self._state = USER_STREAM_STATE_STOPPED
        self._generation = 0
        self._cursor = 0
        self._last_event_time_ms: int | None = None
        self._last_error = ""
        self._task: asyncio.Task[None] | None = None
        self._stop_event: asyncio.Event | None = None
        self._connection: LiveUserStreamConnection | None = None

    @property
    def status(self) -> LiveUserStreamStatus:
        return LiveUserStreamStatus(
            state=self._state,
            generation=self._generation,
            cursor=self._cursor,
            last_event_time_ms=self._last_event_time_ms,
            last_error=self._last_error,
        )

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def boundary(self) -> tuple[str, int, int]:
        return (self._state, self._generation, self._cursor)

    def checkpoint_state(self) -> dict[str, Any]:
        return self.status.to_dict()

    def restore_state(self, value: Mapping[str, Any]) -> None:
        state = json_clone(dict(value), label="live user-stream checkpoint")
        expected_keys = {
            "schemaVersion",
            "state",
            "healthy",
            "reconcileRequired",
            "generation",
            "cursor",
            "lastEventTimeMs",
            "lastError",
        }
        if set(state) != expected_keys:
            raise ValueError("live user-stream checkpoint fields differ")
        if type(state.get("schemaVersion")) is not int or state["schemaVersion"] != 1:
            raise ValueError("unsupported live user-stream checkpoint version")
        previous_state = str(state.get("state") or "")
        if (
            previous_state not in _VALID_STATES
            or previous_state == USER_STREAM_STATE_DISABLED
        ):
            raise ValueError("invalid live user-stream checkpoint state")
        if type(state.get("healthy")) is not bool or state["healthy"] != (
            previous_state == USER_STREAM_STATE_HEALTHY
        ):
            raise ValueError("invalid live user-stream checkpoint health")
        if (
            type(state.get("reconcileRequired")) is not bool
            or state["reconcileRequired"]
            != (previous_state != USER_STREAM_STATE_HEALTHY)
        ):
            raise ValueError("invalid live user-stream checkpoint reconcile state")
        generation = state.get("generation")
        cursor = state.get("cursor")
        last_event_time_ms = state.get("lastEventTimeMs")
        if type(generation) is not int or generation < 0:
            raise ValueError("invalid live user-stream checkpoint generation")
        if type(cursor) is not int or cursor < 0:
            raise ValueError("invalid live user-stream checkpoint cursor")
        if last_event_time_ms is not None and (
            type(last_event_time_ms) is not int or last_event_time_ms < 0
        ):
            raise ValueError("invalid live user-stream checkpoint event time")
        self._generation = generation
        self._cursor = cursor
        self._last_event_time_ms = last_event_time_ms
        if type(state.get("lastError")) is not str:
            raise ValueError("invalid live user-stream checkpoint error")
        self._last_error = state["lastError"][:1000]
        self._state = USER_STREAM_STATE_STOPPED

    async def start(self) -> None:
        if self.running:
            return
        self._stop_event = asyncio.Event()
        self._set_state(USER_STREAM_STATE_CONNECTING, error="")
        self._task = asyncio.create_task(
            self._run(),
            name="liang-live-user-stream",
        )
        await asyncio.sleep(0)

    async def stop(self) -> None:
        task = self._task
        if task is None:
            if self._state != USER_STREAM_STATE_STOPPED:
                self._set_state(USER_STREAM_STATE_STOPPED, error="")
            return
        if self._stop_event is not None:
            self._stop_event.set()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        self._task = None
        self._stop_event = None
        self._connection = None
        self._set_state(USER_STREAM_STATE_STOPPED, error="")

    def require_reconcile(self, reason: str) -> None:
        if self._state in {
            USER_STREAM_STATE_RECONCILING,
            USER_STREAM_STATE_CONNECTING,
            USER_STREAM_STATE_STALE,
            USER_STREAM_STATE_STOPPED,
        }:
            return
        self._set_state(
            USER_STREAM_STATE_RECONCILING,
            error=str(reason or "user-stream-reconcile-required")[:1000],
        )

    def mark_reconciled(self, boundary: tuple[str, int, int]) -> bool:
        if boundary != self.boundary():
            return False
        if self._state != USER_STREAM_STATE_RECONCILING:
            return False
        self._set_state(USER_STREAM_STATE_HEALTHY, error="")
        return True

    async def _run(self) -> None:
        while self._stop_event is not None and not self._stop_event.is_set():
            connection: LiveUserStreamConnection | None = None
            try:
                connection = await self._open_connection()
                self._connection = connection
                self._generation += 1
                self._set_state(USER_STREAM_STATE_RECONCILING, error="")
                while self._stop_event is not None and not self._stop_event.is_set():
                    payload = await connection.receive()
                    normalized = json_clone(
                        dict(payload),
                        label="live user-stream event",
                    )
                    self._cursor += 1
                    event_time_ms = _event_time_ms(normalized)
                    out_of_order = bool(
                        event_time_ms is not None
                        and self._last_event_time_ms is not None
                        and event_time_ms < self._last_event_time_ms
                    )
                    self._on_event(normalized, self._cursor, out_of_order)
                    if event_time_ms is not None:
                        self._last_event_time_ms = max(
                            event_time_ms,
                            self._last_event_time_ms or 0,
                        )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - transport boundary
                if self._stop_event is not None and not self._stop_event.is_set():
                    self._set_state(
                        USER_STREAM_STATE_STALE,
                        error=type(exc).__name__,
                    )
            finally:
                self._connection = None
                if connection is not None:
                    try:
                        await connection.close()
                    except Exception as exc:  # noqa: BLE001 - best-effort close
                        if self._stop_event is not None and not self._stop_event.is_set():
                            self._set_state(
                                USER_STREAM_STATE_STALE,
                                error=f"close-{type(exc).__name__}",
                            )
            if self._stop_event is None or self._stop_event.is_set():
                break
            self._set_state(
                USER_STREAM_STATE_CONNECTING,
                error=self._last_error,
            )
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=self._reconnect_seconds,
                )
            except TimeoutError:
                pass

    def _set_state(self, state: str, *, error: str) -> None:
        if state not in _VALID_STATES:
            raise ValueError(f"invalid live user-stream state: {state}")
        changed = state != self._state or error != self._last_error
        self._state = state
        self._last_error = str(error)[:1000]
        if changed:
            self._on_state(self.status)


def disabled_user_stream_status() -> dict[str, Any]:
    return LiveUserStreamStatus(
        state=USER_STREAM_STATE_DISABLED,
        generation=0,
        cursor=0,
        last_event_time_ms=None,
        last_error="",
    ).to_dict()


def _event_time_ms(payload: Mapping[str, Any]) -> int | None:
    value = payload.get("eventTimeMs")
    if value is None:
        return None
    if type(value) is not int or value < 0:
        raise ValueError("live user-stream eventTimeMs must be a non-negative integer")
    return value


__all__ = [
    "LiveUserStreamConnection",
    "LiveUserStreamStatus",
    "LiveUserStreamSupervisor",
    "USER_STREAM_STATE_CONNECTING",
    "USER_STREAM_STATE_DISABLED",
    "USER_STREAM_STATE_HEALTHY",
    "USER_STREAM_STATE_RECONCILING",
    "USER_STREAM_STATE_STALE",
    "USER_STREAM_STATE_STOPPED",
    "disabled_user_stream_status",
]
