"""Deterministic order/fill callback dispatcher over gateway audit lists."""

from __future__ import annotations

from dataclasses import replace
import traceback
from typing import Any

from .types import FillView, OrderEvent, OrderView, snapshot_order_view


class RuntimeEventDispatcher:
    """Consume each gateway event once and invoke registered callbacks once."""

    def __init__(
        self,
        gateway: Any,
        ctx: Any,
        *,
        report_events: list[dict[str, Any]] | None = None,
    ) -> None:
        self._gateway = gateway
        self._ctx = ctx
        self._order_cursor = 0
        self._fill_cursor = 0
        self._sequence = 0
        self.report_events = report_events if report_events is not None else []

    def dispatch_once(self) -> None:
        order_events = getattr(self._gateway, "events", ())
        fills = getattr(self._gateway, "fill_records", None)
        if fills is None:
            fills = self._gateway.fills()
        new_orders = list(order_events[self._order_cursor :])
        new_fills = list(fills[self._fill_cursor :])
        self._order_cursor = len(order_events)
        self._fill_cursor = len(fills)

        if not self._ctx.has_callbacks:
            return

        pending: list[tuple[int, str, int, str, OrderView | FillView]] = []
        for event in new_orders:
            self._sequence += 1
            pending.append((
                int(event.time),
                str(event.engine_order_id),
                self._sequence,
                "order_update",
                self._order_view(event),
            ))
        for fill in new_fills:
            self._sequence += 1
            pending.append((
                int(fill.time),
                str(fill.engine_order_id),
                self._sequence,
                "fill",
                fill,
            ))

        for _time, _engine_id, _sequence, event_name, payload in sorted(
            pending,
            key=lambda item: (item[0], item[1], item[2]),
        ):
            for callback in self._ctx.callbacks(event_name):
                try:
                    callback(self._ctx, self._callback_payload(payload))
                except Exception as exc:  # noqa: BLE001 - callback isolation is the contract
                    self.report_events.append({
                        "eventType": "CALLBACK_ERROR",
                        "time": int(getattr(payload, "time", self._ctx.now)),
                        "callbackEvent": event_name,
                        "engineOrderId": getattr(payload, "engine_order_id", ""),
                        "clientOrderId": getattr(payload, "client_order_id", ""),
                        "callback": getattr(callback, "__name__", type(callback).__name__),
                        "errorType": type(exc).__name__,
                        "error": str(exc),
                        "traceback": traceback.format_exc(),
                    })

    def snapshot(self) -> dict[str, int]:
        return {
            "version": 1,
            "orderCursor": self._order_cursor,
            "fillCursor": self._fill_cursor,
            "sequence": self._sequence,
        }

    def restore(self, snapshot: dict[str, Any]) -> None:
        if snapshot.get("version") != 1:
            raise ValueError("unsupported dispatcher checkpoint version")
        order_cursor = snapshot.get("orderCursor")
        fill_cursor = snapshot.get("fillCursor")
        sequence = snapshot.get("sequence")
        if not all(
            not isinstance(value, bool) and isinstance(value, int) and value >= 0
            for value in (order_cursor, fill_cursor, sequence)
        ):
            raise ValueError("invalid dispatcher checkpoint cursor")
        if order_cursor > len(getattr(self._gateway, "events", ())):
            raise ValueError("dispatcher order cursor exceeds restored event log")
        fills = getattr(self._gateway, "fill_records", ())
        if fill_cursor > len(fills):
            raise ValueError("dispatcher fill cursor exceeds restored fill log")
        self._order_cursor = order_cursor
        self._fill_cursor = fill_cursor
        self._sequence = sequence

    @staticmethod
    def _callback_payload(payload: OrderView | FillView) -> OrderView | FillView:
        if isinstance(payload, OrderView):
            return snapshot_order_view(payload)
        return replace(payload)

    def _order_view(self, event: OrderEvent) -> OrderView:
        if event.order_view is not None:
            return snapshot_order_view(event.order_view)
        return OrderView(
            client_order_id=event.client_order_id,
            engine_order_id=event.engine_order_id,
            symbol=event.symbol,
            side=event.side,
            type=event.order_type,
            status=event.status,
            orig_qty=event.quantity,
            executed_qty=event.quantity if event.status.value == "FILLED" else 0.0,
            price=event.price,
            created_at=event.time,
            updated_at=event.time,
            reject_reason=event.reason if event.status.value == "REJECTED" else "",
        )


__all__ = ["RuntimeEventDispatcher"]
