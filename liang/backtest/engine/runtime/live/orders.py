"""``LiveOrderGateway`` — the ``ctx.orders`` backend for live/demo trading.

Implements the same method surface ``OrdersFacade`` calls on the backtest
``BacktestOrderGateway`` (``place`` / ``cancel`` / ``open_orders`` / ``get`` /
``estimate`` / ``next_client_order_id`` …), so ``RuntimeContext`` and the script
façade are reused unchanged — only where orders go differs.

Safety (CLAUDE.md hard constraint #1 + 下单二次确认): ``place`` defaults to
**dry-run** — it builds and validates the ``/fapi/v1/order`` payload and returns a
synthetic accepted ``OrderTicket`` *without* sending anything. Only when the
gateway is constructed with ``dry_run=False`` (i.e. ``allow_orders=True`` at the
session) does it actually submit to the demo venue. Mainnet stays gated at the
adapter/environment layer and is never enabled here implicitly.
"""

from __future__ import annotations

from typing import Any

from ..contracts import OrderGatewayLike
from ..types import (
    FillView,
    OrderEstimate,
    OrderIdGenerator,
    OrderIntent,
    OrderStatus,
    OrderTicket,
    OrderView,
    normalize_order_intent,
)
from ..validation import (
    LIVE_ORDER_CAPABILITIES,
    validate_order_intent,
)


def intent_to_futures_payload(intent: OrderIntent, *, symbol_fallback: str = "") -> dict[str, Any]:
    """Map an ``OrderIntent`` to a ``/fapi/v1/order`` payload (snake_case keys).

    Honors this round's scope: MARKET / LIMIT, ``reduce_only`` / ``close_position``
    / ``position_side`` / ``time_in_force``. Raises ``ValueError`` on the same
    inconsistent combinations the HTTP layer rejects.
    """
    intent = normalize_order_intent(intent, symbol_fallback=symbol_fallback)
    symbol = intent.symbol
    expected_symbol = str(symbol_fallback or symbol).upper()
    reason = validate_order_intent(
        intent,
        symbol=expected_symbol,
        capabilities=LIVE_ORDER_CAPABILITIES,
    )
    if reason:
        raise ValueError(reason)
    otype = intent.type
    is_market = otype == "MARKET"

    payload: dict[str, Any] = {
        "symbol": symbol,
        "side": intent.side,
        "type": otype,
        "position_side": intent.position_side,
    }
    if not is_market:
        payload["price"] = intent.price
        payload["time_in_force"] = (
            "GTX" if intent.post_only else (intent.time_in_force or "GTC")
        )
    if intent.close_position:
        payload["close_position"] = "true"
    else:
        payload["quantity"] = intent.quantity
        if intent.reduce_only:
            payload["reduce_only"] = "true"
    return payload


class LiveOrderGateway(OrderGatewayLike):
    """Order submission + local lifecycle tracking against a venue adapter."""

    def __init__(self, adapter: Any, symbol: str, *, dry_run: bool = True,
                 live_confirmation: str | None = None,
                 fee_maker: float = 0.0002, fee_taker: float = 0.0004) -> None:
        self._adapter = adapter
        self._symbol = str(symbol).upper()
        self._dry_run = dry_run
        self._live_confirmation = live_confirmation
        self._fee_maker = fee_maker
        self._fee_taker = fee_taker
        self._eids = OrderIdGenerator("eng")
        self._cids = OrderIdGenerator("rt")
        self._orders: dict[str, OrderView] = {}      # keyed by client_order_id
        self.submitted: list[dict[str, Any]] = []     # audit of real submissions

    @property
    def dry_run(self) -> bool:
        return self._dry_run

    def next_client_order_id(self) -> str:
        return self._cids.next()

    def place(
        self,
        intent: OrderIntent,
        *,
        now: int,
        reference_price: float | None = None,
    ) -> OrderTicket:
        intent = normalize_order_intent(intent, symbol_fallback=self._symbol)
        cid = intent.client_order_id or self.next_client_order_id()
        eid = self._eids.next()
        try:
            payload = intent_to_futures_payload(intent, symbol_fallback=self._symbol)
        except ValueError as exc:
            view = self._record(cid, eid, intent, OrderStatus.REJECTED, now, reject_reason=str(exc))
            return self._ticket(view)

        if self._dry_run:
            view = self._record(cid, eid, intent, OrderStatus.ACCEPTED, now)
            return self._ticket(view)

        # Real (demo) submission.
        try:
            if self._live_confirmation is None:
                response = self._adapter.place_order(payload)
            else:
                response = self._adapter.place_order(
                    payload,
                    live_confirmation=self._live_confirmation,
                    reference_price=reference_price,
                )
            venue_id = _extract_order_id(response)
            view = self._record(cid, eid, intent, OrderStatus.ACCEPTED, now, venue_order_id=venue_id)
            self.submitted.append({"clientOrderId": cid, "venueOrderId": venue_id, "payload": payload})
            return self._ticket(view)
        except Exception as exc:  # noqa: BLE001 - surface any venue/transport error as a rejected ticket
            view = self._record(cid, eid, intent, OrderStatus.REJECTED, now, reject_reason=str(exc))
            return self._ticket(view)

    def cancel(self, client_order_id: str, *, now: int) -> bool:
        view = self._orders.get(client_order_id)
        if view is None or not view.status.is_active:
            return False
        if not self._dry_run and view.venue_order_id is not None:
            try:
                kwargs = {
                    "symbol": view.symbol,
                    "order_id": int(view.venue_order_id),
                }
                if self._live_confirmation is not None:
                    kwargs["live_confirmation"] = self._live_confirmation
                self._adapter.cancel_order(**kwargs)
            except Exception:  # noqa: BLE001
                return False
        view.status = OrderStatus.CANCELED
        view.updated_at = now
        return True

    def cancel_all(self, symbol: str | None = None, *, now: int) -> int:
        count = 0
        for cid, view in list(self._orders.items()):
            if not view.status.is_active:
                continue
            if symbol is not None and view.symbol != symbol:
                continue
            if self.cancel(cid, now=now):
                count += 1
        return count

    def open_orders(self, symbol: str | None = None) -> list[OrderView]:
        return [v for v in self._orders.values()
                if v.status.is_active and (symbol is None or v.symbol == symbol)]

    def open_order_count(self, symbol: str | None = None) -> int:
        return len(self.open_orders(symbol))

    def get(self, client_order_id: str) -> OrderView | None:
        return self._orders.get(client_order_id)

    def fills(self, client_order_id: str | None = None) -> list[FillView]:
        # Per-order fill reconstruction (from adapter.trades) lands with the
        # streaming/reconcile pass; not modelled in this pull-based increment.
        return []

    def estimate(self, intent: OrderIntent, reference_price: float, *, is_maker: bool = False) -> OrderEstimate:
        intent = normalize_order_intent(intent, symbol_fallback=self._symbol)
        qty = float(intent.quantity or 0.0)
        notional = reference_price * qty
        fee = notional * (self._fee_maker if is_maker else self._fee_taker)
        return OrderEstimate(
            symbol=intent.symbol or self._symbol, side=intent.side, reference_price=reference_price,
            expected_fill_price=reference_price, quantity=qty, notional=notional,
            fee=fee, slippage=0.0, is_maker=is_maker,
        )

    # --- internals -----------------------------------------------------------
    def _record(self, cid: str, eid: str, intent: OrderIntent, status: OrderStatus, now: int,
                *, venue_order_id: Any = None, reject_reason: str = "") -> OrderView:
        view = OrderView(
            client_order_id=cid,
            symbol=intent.symbol or self._symbol,
            side=intent.side,
            type=(intent.type or "MARKET"),
            status=status,
            orig_qty=float(intent.quantity or 0.0),
            price=intent.price,
            reduce_only=intent.reduce_only,
            close_position=intent.close_position,
            position_side=intent.position_side or "BOTH",
            engine_order_id=eid,
            venue_order_id=(str(venue_order_id) if venue_order_id is not None else None),
            created_at=now,
            updated_at=now,
            reject_reason=reject_reason,
            tags=list(intent.tags),
        )
        self._orders[cid] = view
        return view

    def _ticket(self, view: OrderView) -> OrderTicket:
        return OrderTicket(
            engine_order_id=view.engine_order_id, client_order_id=view.client_order_id,
            symbol=view.symbol, side=view.side, type=view.type, status=view.status,
            accepted=view.status in (OrderStatus.ACCEPTED, OrderStatus.WORKING, OrderStatus.FILLED),
            created_at=view.created_at, venue_order_id=view.venue_order_id,
            reject_reason=view.reject_reason,
        )


def _extract_order_id(response: Any) -> Any:
    """Best-effort pull of the venue orderId from an SDK place-order response."""
    data: Any = response
    getter = getattr(response, "data", None)
    if callable(getter):
        try:
            data = getter()
        except Exception:  # noqa: BLE001
            data = response
    if isinstance(data, dict):
        return data.get("orderId") or data.get("order_id")
    return getattr(data, "order_id", None) or getattr(data, "orderId", None)
