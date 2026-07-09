"""``ctx.orders`` — imperative order gateway, lifecycle state machine, matcher.

A strategy calls ``place(OrderIntent)`` on a bar's close; the order is queued and
processed at the **next** bar's open (same causality contract as the declarative
engines: decide on t's close, execute at t+1's open). A pluggable matcher decides
whether MARKET, LIMIT, and conditional orders fill, rest, expire, or reject.
Every state change is recorded as an ``OrderEvent`` so the report carries a full
audit trail.

Net-position execution lives in ``runtime.execution``: the account holds one
signed position, and fills are routed by side-vs-position and size — open, add,
reduce, close, or flip. The gateway only coordinates that execution and records
order lifecycle transitions for the script-style ``order_target_*`` façade.
"""

from __future__ import annotations

from typing import Any

from ..broker import Broker, Side
from ..futures.position import FuturesAccount
from .execution import BacktestExecutionEngine
from .guardrails import causal_earliest_match_index, safe_match_decision
from .latency import BarLatencyEngine, LatencyEngine
from .matching import (
    BarMatcher,
    MatchOutcome,
    MatchingStrategy,
)
from .risk import BacktestRiskEngine, RiskDecision, RiskEngine
from .types import (
    FillView,
    OrderEstimate,
    OrderEvent,
    OrderIdGenerator,
    OrderIntent,
    OrderStatus,
    OrderTicket,
    OrderView,
)


class _LiveOrder:
    """Mutable gateway record: the public view + the originating intent."""

    __slots__ = ("view", "intent", "earliest_match_index")

    def __init__(self, view: OrderView, intent: OrderIntent) -> None:
        self.view = view
        self.intent = intent
        self.earliest_match_index = 0  # first bar eligible for matching (latency)


class BacktestOrderGateway:
    """Order book + lifecycle state machine + bar matcher for one symbol."""

    def __init__(self, symbol: str, account: FuturesAccount, leverage: float,
                 *, broker: Broker | None = None,
                 matcher: MatchingStrategy | None = None,
                 latency: LatencyEngine | None = None,
                 risk: RiskEngine | None = None) -> None:
        self._symbol = symbol
        self._account = account
        self._leverage = leverage if leverage > 0 else 1.0
        self._broker = broker                          # stored so estimate() can dry-run
        self._matcher = matcher if matcher is not None else BarMatcher()
        self._latency = latency if latency is not None else BarLatencyEngine()
        self._risk = risk if risk is not None else BacktestRiskEngine()
        self._eids = OrderIdGenerator("eng")           # engine ids (internal primary key)
        self._cids = OrderIdGenerator("rt")            # client-order-ids (sent to a venue)
        self._fids = OrderIdGenerator("fill")          # fill ids
        self._execution = BacktestExecutionEngine(self._symbol, self._account,
                                                  self._leverage, self._fids)
        self._orders: dict[str, _LiveOrder] = {}       # keyed by engine_order_id
        self._cid_index: dict[str, str] = {}           # client_order_id -> engine_order_id
        self._bar_index = 0
        self.events: list[OrderEvent] = []
        self.order_records = self._execution.order_records
        self.fill_records = self._execution.fill_records
        self.markers = self._execution.markers

    # --- strategy-facing API --------------------------------------------
    def next_client_order_id(self) -> str:
        return self._cids.next()

    def place(
        self,
        intent: OrderIntent,
        *,
        now: int,
        reference_price: float | None = None,
    ) -> OrderTicket:
        """Register a new order and return a tracking ticket (not a fill).

        The order is matched at the next bar's open; its final state is read back
        via ``get(client_order_id)`` / the event stream, never inferred from the
        ticket. All three ids are assigned here (venue id stays ``None`` in a
        backtest).
        """
        eid = self._eids.next()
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
            engine_order_id=eid,
            created_at=now,
            updated_at=now,
            tags=list(intent.tags),
        )
        live = _LiveOrder(view, intent)
        self._orders[eid] = live
        self._cid_index[cid] = eid
        self._emit(live, "SUBMITTED", OrderStatus.SUBMITTING, now, reason="place")
        decision = self._risk_decision(intent, reference_price)
        if not decision.accepted:
            self._reject(live, now, decision.reason)
            return self._ticket(live)
        live.earliest_match_index = causal_earliest_match_index(
            self._latency,
            submitted_bar_index=self._bar_index,
            intent=intent,
        )
        # A backtest place() is synchronously accepted (no network round-trip).
        self._transition(live, OrderStatus.ACCEPTED, "ACCEPTED", now, reason="accept")
        return self._ticket(live)

    def _risk_decision(
        self,
        intent: OrderIntent,
        reference_price: float | None,
    ) -> RiskDecision:
        try:
            decision = self._risk.evaluate(
                intent,
                symbol=self._symbol,
                account=self._account,
                open_order_count=max(0, self.open_order_count(self._symbol) - 1),
                reference_price=reference_price,
            )
        except Exception as exc:
            return RiskDecision(False, f"risk-engine-error:{type(exc).__name__}")
        if not isinstance(decision, RiskDecision):
            return RiskDecision(False, "risk-engine-invalid-decision")
        if decision.accepted:
            return RiskDecision(True)
        return RiskDecision(False, decision.reason or "risk-rejected")

    def _ticket(self, live: _LiveOrder) -> OrderTicket:
        v = live.view
        return OrderTicket(
            engine_order_id=v.engine_order_id, client_order_id=v.client_order_id,
            symbol=v.symbol, side=v.side, type=v.type, status=v.status,
            accepted=v.status in (OrderStatus.ACCEPTED, OrderStatus.WORKING, OrderStatus.FILLED),
            created_at=v.created_at, venue_order_id=v.venue_order_id,
            reject_reason=v.reject_reason,
        )

    def _live_by_cid(self, client_order_id: str) -> _LiveOrder | None:
        eid = self._cid_index.get(client_order_id)
        return self._orders.get(eid) if eid is not None else None

    def cancel(self, client_order_id: str, *, now: int) -> bool:
        live = self._live_by_cid(client_order_id)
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
        live = self._live_by_cid(client_order_id)
        return live.view if live is not None else None

    def get_by_engine_id(self, engine_order_id: str) -> OrderView | None:
        live = self._orders.get(engine_order_id)
        return live.view if live is not None else None

    def fills(self, client_order_id: str | None = None) -> list[FillView]:
        """Every fill (optionally filtered to one order's client id)."""
        if client_order_id is None:
            return list(self.fill_records)
        return [f for f in self.fill_records if f.client_order_id == client_order_id]

    def estimate(self, intent: OrderIntent, reference_price: float,
                 *, is_maker: bool = False) -> OrderEstimate:
        """Dry-run an order at ``reference_price`` — no state change, no fill booked."""
        if self._broker is None:
            raise RuntimeError("estimate() requires a broker; construct the gateway with broker=")
        side: Side = intent.side
        qty = self._intended_quantity(intent)
        fill = self._broker.build_fill(side=side, reference_price=reference_price,
                                       requested_quantity=qty, bar_volume=0.0, is_maker=is_maker)
        return OrderEstimate(
            symbol=intent.symbol or self._symbol, side=side, reference_price=reference_price,
            expected_fill_price=fill.fill_price, quantity=fill.quantity, notional=fill.notional,
            fee=fill.fee, slippage=fill.slippage_cost, is_maker=is_maker,
            rejected=fill.rejected, reject_reason=fill.reject_reason,
        )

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
        """Evaluate every active order against this bar via the matching strategy."""
        self._bar_index = index
        now = int(bar["time"])
        volume = float(bar.get("volume", 0.0))
        # Two passes preserve the legacy causality: new (ACCEPTED) orders fill
        # at the open before resting (WORKING / PARTIALLY_FILLED) orders are
        # scanned against the intrabar range.
        accepted: list[_LiveOrder] = []
        resting: list[_LiveOrder] = []
        for live in list(self._orders.values()):
            if not live.view.status.is_active:
                continue
            if live.view.status == OrderStatus.ACCEPTED:
                accepted.append(live)
            else:
                resting.append(live)
        for live in accepted + resting:
            if not live.view.status.is_active:
                continue  # a prior fill in this loop may have closed/canceled it
            if index < live.earliest_match_index:
                continue
            decision = safe_match_decision(
                self._matcher,
                view=live.view,
                intent=live.intent,
                bar=bar,
                bar_index=index,
            )
            outcome = decision.outcome
            if outcome == MatchOutcome.SKIP:
                continue
            if outcome == MatchOutcome.REST:
                if live.view.status == OrderStatus.ACCEPTED:
                    self._transition(live, OrderStatus.WORKING, "WORKING", now, reason="rest")
                continue
            if outcome == MatchOutcome.FILL:
                self._fill(live, bar, broker, decision.fill_price, volume, now,
                           is_maker=decision.is_maker, fill_quantity=decision.fill_quantity)
                continue
            if outcome == MatchOutcome.REJECT:
                self._reject(live, now, decision.reject_reason)
                continue
            if outcome == MatchOutcome.EXPIRE:
                self._transition(live, OrderStatus.EXPIRED, "EXPIRED", now,
                                 reason=decision.reject_reason)
                continue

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
        qty = abs(pos.quantity)
        cid = self.next_client_order_id()
        eid = self._eids.next()
        synthetic = OrderView(client_order_id=cid, symbol=self._symbol, side=order_side,
                              type="MARKET", status=OrderStatus.SUBMITTING, orig_qty=qty,
                              engine_order_id=eid, created_at=now, updated_at=now, tags=[reason])
        outcome = self._execution.force_close(
            synthetic,
            broker,
            reference_price=reference_price,
            volume=volume,
            now=now,
            index=index,
            reason=reason,
        )
        if outcome.status != OrderStatus.FILLED:
            return
        synthetic.status = OrderStatus.FILLED
        self.events.append(OrderEvent(
            time=now, client_order_id=cid, engine_order_id=eid, event_type="FILLED",
            status=OrderStatus.FILLED, symbol=self._symbol, side=order_side, order_type="MARKET",
            price=outcome.price, quantity=outcome.quantity, reason=reason))

    # --- lifecycle for the UNKNOWN reconcile contract (adapter-facing) ---
    def mark_unknown(self, client_order_id: str, *, now: int, reason: str = "timeout") -> bool:
        """Force an in-flight order into ``UNKNOWN`` (timeout/5xx on a real venue).

        Backtests never reach this, but the transition and its reconcile path are
        defined here so the future demo adapter has exactly one contract.
        """
        live = self._live_by_cid(client_order_id)
        if live is None or live.view.status not in (OrderStatus.SUBMITTING, OrderStatus.ACCEPTED):
            return False
        self._transition(live, OrderStatus.UNKNOWN, "UNKNOWN", now, reason=reason)
        return True

    def reconcile(self, client_order_id: str, resolved: OrderStatus, *, now: int) -> bool:
        """Resolve an ``UNKNOWN`` order once the venue's truth is known."""
        live = self._live_by_cid(client_order_id)
        if live is None or live.view.status != OrderStatus.UNKNOWN:
            return False
        if resolved not in (OrderStatus.FILLED, OrderStatus.CANCELED, OrderStatus.REJECTED):
            return False
        self._transition(live, resolved, f"RECONCILED_{resolved.value}", now, reason="reconcile")
        return True

    # --- internals -------------------------------------------------------
    def _fill(self, live: _LiveOrder, bar: dict[str, Any], broker: Broker,
              reference_price: float, volume: float, now: int, *,
              is_maker: bool, fill_quantity: float | None = None) -> None:
        """Apply a matcher fill decision through the execution engine.

        ``fill_quantity`` is the per-bar fill cap from the matcher (``None`` =
        fill everything that remains). The gateway always clamps to the order's
        remaining quantity, so custom matchers cannot accidentally overfill a
        previously partial order.
        """
        del bar
        view = live.view
        remaining = max(view.orig_qty - view.executed_qty, 0.0)
        trade_qty = remaining if fill_quantity is None else min(max(fill_quantity, 0.0), remaining)
        if trade_qty <= 0:
            return

        outcome = self._execution.execute(
            view,
            broker,
            reference_price=reference_price,
            quantity=trade_qty,
            volume=volume,
            now=now,
            index=self._bar_index,
            is_maker=is_maker,
        )
        if outcome.status == OrderStatus.REJECTED:
            self._reject(live, now, outcome.reason)
            return
        self._transition(live, OrderStatus.FILLED, "FILLED", now, reason=outcome.reason,
                         price=outcome.price, qty=outcome.quantity)
        self._finalize_fill(live, now)

    def _finalize_fill(self, live: _LiveOrder, now: int) -> None:
        """After an execution leg, keep fillable remainder active as PARTIALLY_FILLED."""
        view = live.view
        if view.status != OrderStatus.FILLED:
            return
        has_remainder = view.orig_qty - view.executed_qty > 1e-12
        if has_remainder and self._can_continue_filling(view):
            self._transition(live, OrderStatus.PARTIALLY_FILLED, "PARTIAL_FILL", now,
                             reason="partial-fill")
            if (live.intent.time_in_force or "GTC").upper() == "IOC":
                self._transition(live, OrderStatus.EXPIRED, "EXPIRED", now,
                                 reason="IOC-remainder-expired")

    def _can_continue_filling(self, view: OrderView) -> bool:
        """A remaining reduce-only order is done once there is no opposite position."""
        if not (view.reduce_only or view.close_position):
            return True
        pos = self._account.position
        if pos is None:
            return False
        order_sign = 1 if view.side == "BUY" else -1
        return pos.sign == -order_sign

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
            engine_order_id=live.view.engine_order_id,
            event_type=event_type,
            status=status,
            symbol=live.view.symbol,
            side=live.view.side,
            order_type=live.view.type,
            price=price if price is not None else live.view.price,
            quantity=qty or live.view.orig_qty,
            reason=reason,
        ))

    @staticmethod
    def _intended_quantity(intent: OrderIntent) -> float:
        if intent.quantity is not None:
            return max(float(intent.quantity), 0.0)
        return 0.0
