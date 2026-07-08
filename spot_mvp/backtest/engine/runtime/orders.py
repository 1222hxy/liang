"""``ctx.orders`` — imperative order gateway, lifecycle state machine, matcher.

A strategy calls ``place(OrderIntent)`` on a bar's close; the order is queued and
processed at the **next** bar's open (same causality contract as the declarative
engines: decide on t's close, execute at t+1's open). MARKET orders fill at the
open; LIMIT orders rest as ``WORKING`` and fill when a later bar's intrabar
high/low crosses the limit price. Every state change is recorded as an
``OrderEvent`` so the report carries a full audit trail.

Net-position model: the account holds one signed position and the gateway routes
each fill by side-vs-position and size — open (from flat), **add** (same side,
weighted-average entry), **reduce** (opposite side, partial, realizes PnL on the
slice), close (opposite side, full), or **flip** (opposite side through zero =
close-then-open). This is the complete single-symbol position model behind the
script-style ``order_target_*`` façade.

Fills are applied through ``FuturesAccount.open/close/add_to_position/reduce_position``
and priced through the existing ``Broker`` — this gateway never reimplements
accounting; each leg builds a fill for the delta quantity only, so fees/slippage
are charged on the traded delta and never on the resting position.
"""

from __future__ import annotations

from typing import Any

from ..broker import Broker, Side
from ..futures.position import FuturesAccount
from .types import (
    ClientOrderIdGenerator,
    OrderEvent,
    OrderIntent,
    OrderStatus,
    OrderView,
)


class _LiveOrder:
    """Mutable gateway record: the public view + the originating intent."""

    __slots__ = ("view", "intent", "pending_open")

    def __init__(self, view: OrderView, intent: OrderIntent) -> None:
        self.view = view
        self.intent = intent
        self.pending_open = True     # placed on prev close; process at next open


class BacktestOrderGateway:
    """Order book + lifecycle state machine + bar matcher for one symbol."""

    def __init__(self, symbol: str, account: FuturesAccount, leverage: float) -> None:
        self._symbol = symbol
        self._account = account
        self._leverage = leverage if leverage > 0 else 1.0
        self._ids = ClientOrderIdGenerator()
        self._orders: dict[str, _LiveOrder] = {}
        self._bar_index = 0
        self.events: list[OrderEvent] = []
        self.order_records: list[dict[str, Any]] = []
        self.markers: list[dict[str, Any]] = []

    # --- strategy-facing API --------------------------------------------
    def next_client_order_id(self) -> str:
        return self._ids.next()

    def place(self, intent: OrderIntent, *, now: int) -> OrderView:
        """Register a new order. It is matched at the next bar's open."""
        cid = intent.client_order_id or self.next_client_order_id()
        qty = self._intended_quantity(intent)
        view = OrderView(
            client_order_id=cid,
            symbol=intent.symbol or self._symbol,
            side=intent.side,
            type=intent.type,
            status=OrderStatus.DRAFT,
            orig_qty=qty,
            price=intent.price,
            reduce_only=intent.reduce_only,
            close_position=intent.close_position,
            position_side=intent.position_side,
            created_at=now,
            updated_at=now,
            tags=list(intent.tags),
        )
        live = _LiveOrder(view, intent)
        self._orders[cid] = live
        self._emit(live, "SUBMITTED", OrderStatus.SUBMITTING, now, reason="place")
        # A backtest place() is synchronously accepted (no network round-trip).
        self._transition(live, OrderStatus.ACCEPTED, "ACCEPTED", now, reason="accept")
        return live.view

    def cancel(self, client_order_id: str, *, now: int) -> bool:
        live = self._orders.get(client_order_id)
        if live is None or not live.view.status.is_active:
            return False
        self._transition(live, OrderStatus.CANCELED, "CANCELED", now, reason="user-cancel")
        return True

    def cancel_all(self, symbol: str | None = None, *, now: int) -> int:
        count = 0
        for live in list(self._orders.values()):
            if not live.view.status.is_active:
                continue
            if symbol is not None and live.view.symbol != symbol:
                continue
            self._transition(live, OrderStatus.CANCELED, "CANCELED", now, reason="cancel-all")
            count += 1
        return count

    def open_orders(self, symbol: str | None = None) -> list[OrderView]:
        return [
            live.view for live in self._orders.values()
            if live.view.status.is_active and (symbol is None or live.view.symbol == symbol)
        ]

    def open_order_count(self, symbol: str | None = None) -> int:
        return len(self.open_orders(symbol))

    def get(self, client_order_id: str) -> OrderView | None:
        live = self._orders.get(client_order_id)
        return live.view if live is not None else None

    # --- reserved margin (for ctx.account.available_balance) -------------
    def reserved_margin(self) -> float:
        """Initial margin locked by live *opening* orders (not the position)."""
        pos_sign = self._account.position.sign if self._account.position else 0
        total = 0.0
        for live in self._orders.values():
            if not live.view.status.is_active:
                continue
            if live.view.reduce_only or live.view.close_position:
                continue
            order_sign = 1 if live.view.side == "BUY" else -1
            if pos_sign != 0 and order_sign != pos_sign:
                continue  # closing/reducing order reserves no new margin
            if live.view.price:  # only resting limit orders have a known price
                remaining = live.view.orig_qty - live.view.executed_qty
                total += (live.view.price * remaining) / self._leverage
        return total

    # --- runner-facing matching -----------------------------------------
    def match(self, bar: dict[str, Any], broker: Broker, index: int) -> None:
        """Process queued opens then scan working orders against this bar."""
        self._bar_index = index
        open_price = float(bar["open"])
        high = float(bar["high"])
        low = float(bar["low"])
        volume = float(bar.get("volume", 0.0))
        now = int(bar["time"])

        # 1) Orders placed on the previous close are processed at this open.
        for live in list(self._orders.values()):
            if not live.pending_open:
                continue
            live.pending_open = False
            if live.view.status != OrderStatus.ACCEPTED:
                continue
            self._process_new(live, bar, broker, open_price, high, low, volume, now)

        # 2) Resting limit orders fill when this bar's range crosses them.
        for live in list(self._orders.values()):
            if live.view.status != OrderStatus.WORKING:
                continue
            self._scan_working(live, bar, broker, high, low, volume, now)

    def expire_all(self, *, now: int, reason: str = "end-of-range") -> None:
        """Cancel every still-active order (end of backtest range)."""
        for live in self._orders.values():
            if live.view.status.is_active:
                self._transition(live, OrderStatus.EXPIRED, "EXPIRED", now, reason=reason)

    def force_close(self, bar: dict[str, Any], broker: Broker, reference_price: float,
                    reason: str, volume: float, index: int) -> None:
        """Engine-initiated close of the open position (end-of-range / time-exit).

        Not a strategy order — recorded as a synthetic FILLED event so the audit
        trail and marker set stay complete.
        """
        pos = self._account.position
        if pos is None:
            return
        now = int(bar["time"])
        self._bar_index = index
        order_side: Side = "SELL" if pos.sign > 0 else "BUY"
        direction = pos.side
        qty = abs(pos.quantity)
        fill = broker.build_fill(side=order_side, reference_price=reference_price,
                                 requested_quantity=qty, bar_volume=volume, is_maker=False)
        cid = self.next_client_order_id()
        synthetic = OrderView(client_order_id=cid, symbol=self._symbol, side=order_side,
                              type="MARKET", status=OrderStatus.SUBMITTING, orig_qty=qty,
                              created_at=now, updated_at=now, tags=[reason])
        self._record_order(synthetic, order_side, reference_price, fill)
        if fill.rejected:
            return
        self._account.close(fill, time=now, index=index, exit_reason=reason)
        synthetic.status = OrderStatus.FILLED
        self.markers.append({"time": now, "price": fill.fill_price,
                             "label": f"X{len(self._account.trades)}",
                             "action": "exit", "side": order_side, "direction": direction})
        self.events.append(OrderEvent(
            time=now, client_order_id=cid, event_type="FILLED", status=OrderStatus.FILLED,
            symbol=self._symbol, side=order_side, order_type="MARKET",
            price=fill.fill_price, quantity=fill.quantity, reason=reason))

    # --- lifecycle for the UNKNOWN reconcile contract (adapter-facing) ---
    def mark_unknown(self, client_order_id: str, *, now: int, reason: str = "timeout") -> bool:
        """Force an in-flight order into ``UNKNOWN`` (timeout/5xx on a real venue).

        Backtests never reach this, but the transition and its reconcile path are
        defined here so the future demo adapter has exactly one contract.
        """
        live = self._orders.get(client_order_id)
        if live is None or live.view.status not in (OrderStatus.SUBMITTING, OrderStatus.ACCEPTED):
            return False
        self._transition(live, OrderStatus.UNKNOWN, "UNKNOWN", now, reason=reason)
        return True

    def reconcile(self, client_order_id: str, resolved: OrderStatus, *, now: int) -> bool:
        """Resolve an ``UNKNOWN`` order once the venue's truth is known."""
        live = self._orders.get(client_order_id)
        if live is None or live.view.status != OrderStatus.UNKNOWN:
            return False
        if resolved not in (OrderStatus.FILLED, OrderStatus.CANCELED, OrderStatus.REJECTED):
            return False
        self._transition(live, resolved, f"RECONCILED_{resolved.value}", now, reason="reconcile")
        return True

    # --- internals -------------------------------------------------------
    def _process_new(self, live: _LiveOrder, bar: dict[str, Any], broker: Broker,
                     open_price: float, high: float, low: float, volume: float, now: int) -> None:
        view = live.view
        if view.type == "MARKET":
            self._fill(live, bar, broker, open_price, volume, now, is_maker=False)
            return
        # LIMIT
        price = view.price
        if price is None or price <= 0:
            self._reject(live, now, "limit-missing-price")
            return
        crosses_now = self._crosses(view.side, price, open_price)
        if live.intent.post_only and crosses_now:
            self._reject(live, now, "post-only-would-take")
            return
        self._transition(live, OrderStatus.WORKING, "WORKING", now, reason="rest")
        # A marketable limit fills this bar; otherwise it waits.
        if crosses_now or self._crosses_intrabar(view.side, price, high, low):
            self._fill(live, bar, broker, price, volume, now, is_maker=True)
            return
        tif = (live.intent.time_in_force or "GTC").upper()
        if tif in ("IOC", "FOK"):
            self._transition(live, OrderStatus.EXPIRED, "EXPIRED", now, reason=f"{tif}-unfilled")

    def _scan_working(self, live: _LiveOrder, bar: dict[str, Any], broker: Broker,
                      high: float, low: float, volume: float, now: int) -> None:
        price = live.view.price
        if price is None:
            return
        if self._crosses_intrabar(live.view.side, price, high, low):
            self._fill(live, bar, broker, price, volume, now, is_maker=True)

    def _fill(self, live: _LiveOrder, bar: dict[str, Any], broker: Broker,
              reference_price: float, volume: float, now: int, *, is_maker: bool) -> None:
        """Translate an order into an account open/close via the broker."""
        view = live.view
        order_sign = 1 if view.side == "BUY" else -1
        pos = self._account.position
        pos_sign = pos.sign if pos else 0

        # Route by side-vs-position and size: open / add / reduce / close / flip.
        if pos_sign == 0:
            if view.reduce_only or view.close_position:
                self._reject(live, now, "reduce-only-no-position")
                return
            self._do_open(live, bar, broker, order_sign, reference_price, view.orig_qty,
                          volume, now, is_maker)
            return
        if order_sign == pos_sign:
            if view.reduce_only or view.close_position:
                self._reject(live, now, "reduce-only-wrong-side")
                return
            self._do_add(live, bar, broker, order_sign, reference_price, view.orig_qty,
                         volume, now, is_maker)
            return
        # Opposite side: reduce/close/flip. reduce_only|close_position never flip.
        pos_qty = abs(pos.quantity)
        dq = view.orig_qty
        if view.reduce_only or view.close_position:
            dq = min(dq, pos_qty)
        if dq + 1e-12 < pos_qty:
            self._do_reduce(live, bar, broker, reference_price, dq, volume, now, is_maker)
        elif dq <= pos_qty + 1e-12:
            self._do_close(live, bar, broker, reference_price, pos_qty, volume, now, is_maker)
        else:
            self._do_flip(live, bar, broker, order_sign, reference_price, pos_qty, dq,
                          volume, now, is_maker)

    def _do_open(self, live: _LiveOrder, bar: dict[str, Any], broker: Broker, side_sign: int,
                 reference_price: float, qty: float, volume: float, now: int, is_maker: bool) -> None:
        view = live.view
        order_side: Side = "BUY" if side_sign > 0 else "SELL"
        if qty <= 0:
            self._reject(live, now, "missing-quantity")
            return
        fill = broker.build_fill(side=order_side, reference_price=reference_price,
                                 requested_quantity=qty, bar_volume=volume, is_maker=is_maker)
        self._record_order(view, order_side, reference_price, fill)
        if fill.rejected:
            self._reject(live, now, fill.reject_reason or "fill-rejected")
            return
        self._account.open(fill, side_sign=side_sign, time=now, index=self._bar_index,
                           reason=(view.tags[0] if view.tags else "signal"),
                           leverage=self._leverage, mark_price=reference_price,
                           stop=None, take=None, trail=None)
        view.executed_qty = fill.quantity
        direction = "LONG" if side_sign > 0 else "SHORT"
        self.markers.append({"time": now, "price": fill.fill_price,
                             "label": f"{direction[0]}{len(self._account.trades) + 1}",
                             "action": "entry", "side": order_side, "direction": direction})
        self._transition(live, OrderStatus.FILLED, "FILLED", now, reason="fill",
                         price=fill.fill_price, qty=fill.quantity)

    def _do_close(self, live: _LiveOrder, bar: dict[str, Any], broker: Broker,
                  reference_price: float, qty: float, volume: float, now: int, is_maker: bool) -> None:
        view = live.view
        pos = self._account.position
        if pos is None:
            self._reject(live, now, "reduce-only-no-position")
            return
        order_side: Side = "SELL" if pos.sign > 0 else "BUY"
        direction = pos.side
        fill = broker.build_fill(side=order_side, reference_price=reference_price,
                                 requested_quantity=qty, bar_volume=volume, is_maker=is_maker)
        self._record_order(view, order_side, reference_price, fill)
        if fill.rejected:
            self._reject(live, now, fill.reject_reason or "fill-rejected")
            return
        trade = self._account.close(fill, time=now, index=self._bar_index,
                                    exit_reason=(view.tags[0] if view.tags else "signal"))
        view.executed_qty = fill.quantity
        if trade is not None:
            self.markers.append({"time": now, "price": fill.fill_price,
                                 "label": f"X{len(self._account.trades)}",
                                 "action": "exit", "side": order_side, "direction": direction})
        self._transition(live, OrderStatus.FILLED, "FILLED", now, reason="fill",
                         price=fill.fill_price, qty=fill.quantity)

    def _do_add(self, live: _LiveOrder, bar: dict[str, Any], broker: Broker, side_sign: int,
                reference_price: float, qty: float, volume: float, now: int, is_maker: bool) -> None:
        """Grow the position on the same side (pyramiding) via ``add_to_position``."""
        view = live.view
        order_side: Side = "BUY" if side_sign > 0 else "SELL"
        if qty <= 0:
            self._reject(live, now, "missing-quantity")
            return
        fill = broker.build_fill(side=order_side, reference_price=reference_price,
                                 requested_quantity=qty, bar_volume=volume, is_maker=is_maker)
        self._record_order(view, order_side, reference_price, fill)
        if fill.rejected:
            self._reject(live, now, fill.reject_reason or "fill-rejected")
            return
        self._account.add_to_position(fill, side_sign=side_sign, time=now, index=self._bar_index,
                                      leverage=self._leverage, mark_price=reference_price)
        view.executed_qty += fill.quantity
        direction = "LONG" if side_sign > 0 else "SHORT"
        self.markers.append({"time": now, "price": fill.fill_price,
                             "label": f"{direction[0]}+",
                             "action": "entry", "side": order_side, "direction": direction})
        self._transition(live, OrderStatus.FILLED, "FILLED", now, reason="fill",
                         price=fill.fill_price, qty=fill.quantity)

    def _do_reduce(self, live: _LiveOrder, bar: dict[str, Any], broker: Broker,
                   reference_price: float, qty: float, volume: float, now: int, is_maker: bool) -> None:
        """Partially close the position (dq < |qty|) via ``reduce_position``."""
        view = live.view
        pos = self._account.position
        if pos is None:
            self._reject(live, now, "reduce-only-no-position")
            return
        order_side: Side = "SELL" if pos.sign > 0 else "BUY"
        direction = pos.side
        fill = broker.build_fill(side=order_side, reference_price=reference_price,
                                 requested_quantity=qty, bar_volume=volume, is_maker=is_maker)
        self._record_order(view, order_side, reference_price, fill)
        if fill.rejected:
            self._reject(live, now, fill.reject_reason or "fill-rejected")
            return
        # Flooring can only shrink the fill, so it stays a partial reduce; the
        # full-close branch is a defensive guard for the boundary case.
        if fill.quantity >= abs(pos.quantity):
            trade = self._account.close(fill, time=now, index=self._bar_index,
                                        exit_reason=(view.tags[0] if view.tags else "signal"))
        else:
            trade = self._account.reduce_position(fill, time=now, index=self._bar_index,
                                                  exit_reason=(view.tags[0] if view.tags else "signal"))
        view.executed_qty += fill.quantity
        if trade is not None:
            self.markers.append({"time": now, "price": fill.fill_price,
                                 "label": f"X{len(self._account.trades)}",
                                 "action": "exit", "side": order_side, "direction": direction})
        self._transition(live, OrderStatus.FILLED, "FILLED", now, reason="fill",
                         price=fill.fill_price, qty=fill.quantity)

    def _do_flip(self, live: _LiveOrder, bar: dict[str, Any], broker: Broker, order_sign: int,
                 reference_price: float, pos_qty: float, dq: float, volume: float, now: int,
                 is_maker: bool) -> None:
        """Reverse through zero: close the whole lot, then open the remainder.

        Two independent broker fills at the same reference price (so lot/notional
        flooring is correct per leg) and two order records under one clientOrderId;
        a single ``FILLED`` event is emitted for the order.
        """
        view = live.view
        pos = self._account.position
        if pos is None:
            self._reject(live, now, "reduce-only-no-position")
            return
        close_side: Side = "SELL" if pos.sign > 0 else "BUY"
        close_direction = pos.side
        reason = view.tags[0] if view.tags else "signal"

        # Leg 1: close the existing lot in full.
        close_fill = broker.build_fill(side=close_side, reference_price=reference_price,
                                       requested_quantity=pos_qty, bar_volume=volume, is_maker=is_maker)
        self._record_order(view, close_side, reference_price, close_fill)
        if close_fill.rejected:
            self._reject(live, now, close_fill.reject_reason or "fill-rejected")
            return
        self._account.close(close_fill, time=now, index=self._bar_index, exit_reason=reason)
        self.markers.append({"time": now, "price": close_fill.fill_price,
                             "label": f"X{len(self._account.trades)}",
                             "action": "exit", "side": close_side, "direction": close_direction})
        filled_qty = close_fill.quantity

        # Leg 2: open the reversed remainder (may be rejected by min-notional/lot,
        # in which case the net effect is a full close — still a FILLED order).
        open_side: Side = "BUY" if order_sign > 0 else "SELL"
        open_fill = broker.build_fill(side=open_side, reference_price=reference_price,
                                      requested_quantity=dq - pos_qty, bar_volume=volume, is_maker=is_maker)
        self._record_order(view, open_side, reference_price, open_fill)
        last_price = close_fill.fill_price
        if not open_fill.rejected:
            self._account.open(open_fill, side_sign=order_sign, time=now, index=self._bar_index,
                               reason=reason, leverage=self._leverage, mark_price=reference_price,
                               stop=None, take=None, trail=None)
            new_dir = "LONG" if order_sign > 0 else "SHORT"
            self.markers.append({"time": now, "price": open_fill.fill_price,
                                 "label": f"{new_dir[0]}{len(self._account.trades) + 1}",
                                 "action": "entry", "side": open_side, "direction": new_dir})
            filled_qty += open_fill.quantity
            last_price = open_fill.fill_price
        view.executed_qty += filled_qty
        self._transition(live, OrderStatus.FILLED, "FILLED", now, reason="fill",
                         price=last_price, qty=filled_qty)

    def _reject(self, live: _LiveOrder, now: int, reason: str) -> None:
        self._transition(live, OrderStatus.REJECTED, "REJECTED", now, reason=reason)

    def _transition(self, live: _LiveOrder, status: OrderStatus, event_type: str, now: int,
                    *, reason: str, price: float | None = None, qty: float = 0.0) -> None:
        live.view.status = status
        live.view.updated_at = now
        if reason and status in (OrderStatus.REJECTED,):
            live.view.reject_reason = reason
        self._emit(live, event_type, status, now, reason=reason, price=price, qty=qty)

    def _emit(self, live: _LiveOrder, event_type: str, status: OrderStatus, now: int,
              *, reason: str, price: float | None = None, qty: float = 0.0) -> None:
        self.events.append(OrderEvent(
            time=now,
            client_order_id=live.view.client_order_id,
            event_type=event_type,
            status=status,
            symbol=live.view.symbol,
            side=live.view.side,
            order_type=live.view.type,
            price=price if price is not None else live.view.price,
            quantity=qty or live.view.orig_qty,
            reason=reason,
        ))

    def _record_order(self, view: OrderView, side: Side, signal_price: float, fill) -> None:
        """Emit a report-compatible order record (same shape as the engines)."""
        entry: dict[str, Any] = {
            "time": view.updated_at,
            "clientOrderId": view.client_order_id,
            "side": side,
            "orderType": view.type,
            "signalPrice": round(signal_price, 8),
            "requestedQuantity": round(fill.requested_quantity, 10),
            "quantity": round(fill.quantity, 10),
            "rejected": fill.rejected,
            "reason": fill.reject_reason or (view.tags[0] if view.tags else "signal"),
        }
        if not fill.rejected:
            entry.update({
                "expectedFillPrice": round(signal_price, 8),
                "actualFillPrice": round(fill.fill_price, 8),
                "rawNotional": round(fill.notional, 8),
                "fee": round(fill.fee, 8),
                "slippageCost": round(fill.slippage_cost, 8),
                "precisionLoss": round(fill.precision_loss, 8),
                "isMaker": fill.is_maker,
            })
        self.order_records.append(entry)

    @staticmethod
    def _crosses(side: Side, limit_price: float, open_price: float) -> bool:
        """Would a limit order be marketable at this open price?"""
        return open_price <= limit_price if side == "BUY" else open_price >= limit_price

    @staticmethod
    def _crosses_intrabar(side: Side, limit_price: float, high: float, low: float) -> bool:
        return low <= limit_price if side == "BUY" else high >= limit_price

    @staticmethod
    def _intended_quantity(intent: OrderIntent) -> float:
        if intent.quantity is not None:
            return max(float(intent.quantity), 0.0)
        return 0.0
