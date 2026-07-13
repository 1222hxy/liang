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

from dataclasses import replace
from decimal import Decimal
from typing import Any

from liang.risk import (
    ClipPolicy,
    ExecutionBackend,
    InstrumentTradingRules,
    OrderLifecycleStatus,
    OrderSide,
    PositionSide,
    RiskMode,
)

from ..contracts import OrderGatewayLike
from ..risk import LiveRiskEngine, RiskDecision
from ..risk_gate import (
    RuntimeRiskAccountFacts,
    RuntimeRiskFacts,
    RuntimeRiskGateController,
    RuntimeRiskLimits,
    RuntimeRiskPositionFacts,
    decimal_from_number,
    positive_limit,
)
from ..types import (
    AccountView,
    FillView,
    OrderEstimate,
    OrderEvent,
    OrderIdGenerator,
    OrderIntent,
    OrderStatus,
    OrderTicket,
    OrderView,
    PositionConfigView,
    PositionView,
    normalize_order_intent,
    order_ticket_accepted,
    snapshot_order_view,
)
from ..validation import (
    LIVE_ORDER_CAPABILITIES,
    is_positive_finite,
    notional_reference_price,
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
    if intent.client_order_id:
        payload["new_client_order_id"] = intent.client_order_id
    return payload


class LiveOrderGateway(OrderGatewayLike):
    """Order submission + local lifecycle tracking against a venue adapter."""

    def __init__(self, adapter: Any, symbol: str, *, dry_run: bool = True,
                 live_confirmation: str | None = None,
                 fee_maker: float = 0.0002, fee_taker: float = 0.0004,
                 risk: LiveRiskEngine | None = None,
                 risk_controller: RuntimeRiskGateController | None = None,
                 backend: ExecutionBackend = ExecutionBackend.DEMO,
                 strategy_id: str = "runtime-strategy",
                 risk_mode: RiskMode = RiskMode.GUARDRAIL_ONLY,
                 clip_policy: ClipPolicy = ClipPolicy.ALL_OR_NONE) -> None:
        # A dry-run gateway has no write capability in its reachable object
        # graph. This matters for same-process script strategies: Python
        # reflection cannot be made into a security sandbox, so hiding a bound
        # method alone is not a sufficient dry-run boundary.
        self._adapter = None if dry_run else adapter
        self._symbol = str(symbol).upper()
        self._dry_run = dry_run
        self._live_confirmation = live_confirmation
        self._fee_maker = fee_maker
        self._fee_taker = fee_taker
        configured_risk = risk if risk is not None else LiveRiskEngine()
        self._supplemental_risk = (
            None if isinstance(configured_risk, LiveRiskEngine) else configured_risk
        )
        self._static_risk = (
            configured_risk
            if isinstance(configured_risk, LiveRiskEngine)
            else LiveRiskEngine()
        )
        canonical_limits = clip_policy is ClipPolicy.AUTO
        self._risk_controller = risk_controller or RuntimeRiskGateController(
            backend=backend,
            symbols=(self._symbol,),
            strategy_id=strategy_id,
            risk_mode=risk_mode,
            clip_policy=clip_policy,
            limits=RuntimeRiskLimits(
                max_leverage=(
                    positive_limit(self._static_risk.max_leverage)
                    if canonical_limits
                    else Decimal("1000000")
                ),
                max_open_orders=(
                    self._static_risk.max_open_orders
                    if canonical_limits and self._static_risk.max_open_orders is not None
                    else 1_000_000
                ),
                max_order_notional=(
                    positive_limit(self._static_risk.max_order_notional)
                    if canonical_limits
                    else positive_limit(None)
                ),
                max_symbol_notional=positive_limit(None),
                max_account_notional=positive_limit(None),
                dynamic_account_budget=positive_limit(None),
                dynamic_strategy_budget=positive_limit(None),
                dynamic_symbol_budget=positive_limit(None),
            ),
        )
        self._compatibility_constraints_only = not canonical_limits
        self.risk_context = self._risk_controller.context
        self._risk_account: AccountView | None = None
        self._risk_positions: list[PositionView] = []
        self._risk_snapshot_quantities: dict[str, float] = {}
        self._unabsorbed_execution_endpoints: dict[str, float] = {}
        self._eids = OrderIdGenerator("eng")
        self._cids = OrderIdGenerator("rt")
        self._fids = OrderIdGenerator("fill-live")
        self._orders: dict[str, OrderView] = {}      # keyed by client_order_id
        self._venue_to_client: dict[str, str] = {}
        self._venue_update_times: dict[str, int] = {}
        self._fills: list[FillView] = []
        self.fill_records = self._fills
        self._fills_by_client_id: dict[str, list[FillView]] = {}
        self._seen_trade_keys: set[str] = set()
        self._reported_anomalies: set[tuple[str, str]] = set()
        self.events: list[OrderEvent] = []
        self.submitted: list[dict[str, Any]] = []     # audit of real submissions
        self._leverage_by_symbol: dict[str, float] = {}
        self._margin_mode_by_symbol: dict[str, str] = {}
        self._config_updated_at: dict[str, int] = {}

    @property
    def dry_run(self) -> bool:
        return self._dry_run

    def next_client_order_id(self) -> str:
        return self._cids.next()

    def update_risk_snapshot(
        self,
        account: AccountView,
        positions: list[PositionView],
        position_configs: list[PositionView] | None = None,
        *,
        observed_at: int | None = None,
    ) -> None:
        """Install the latest atomic venue snapshot used by pre-trade risk."""
        self._risk_account = account
        self._risk_positions = list(positions)
        configs = position_configs if position_configs is not None else positions
        snapshot_quantities: dict[str, float] = {}
        for position in configs:
            symbol = str(position.symbol).upper()
            snapshot_quantities[symbol] = (
                snapshot_quantities.get(symbol, 0.0) + float(position.qty)
            )
            if position.symbol == self._symbol and position.leverage > 0:
                self._leverage_by_symbol[self._symbol] = float(position.leverage)
                self._margin_mode_by_symbol[self._symbol] = str(position.margin_mode)
                self._config_updated_at[self._symbol] = int(position.updated_at)
        for symbol, expected in list(
            self._unabsorbed_execution_endpoints.items()
        ):
            observed = snapshot_quantities.get(symbol, 0.0)
            tolerance = max(1e-12, abs(expected) * 1e-9)
            if abs(observed - expected) <= tolerance:
                self._unabsorbed_execution_endpoints.pop(symbol, None)
        self._risk_snapshot_quantities = snapshot_quantities
        snapshot_time = max(
            (item.updated_at for item in configs),
            default=(0 if observed_at is None else int(observed_at)),
        )
        if observed_at is not None:
            snapshot_time = max(snapshot_time, int(observed_at))
        self._risk_controller.reconcile_positions(
            self._runtime_risk_facts(now=snapshot_time),
            complete=True,
            reconciliation_id=f"live-position:{snapshot_time}",
        )

    def position_config(self, symbol: str) -> PositionConfigView:
        target = str(symbol).upper()
        return PositionConfigView(
            symbol=target,
            leverage=self._leverage_by_symbol.get(target, 1.0),
            margin_mode=self._margin_mode_by_symbol.get(target, "cross"),
            updated_at=self._config_updated_at.get(target, 0),
        )

    def set_leverage(
        self,
        symbol: str,
        leverage: float,
        *,
        now: int,
    ) -> PositionConfigView:
        target = str(symbol).strip().upper()
        value = float(leverage)
        if not value.is_integer() or not 1 <= value <= 125:
            raise ValueError("leverage must be a whole number between 1 and 125")
        if target != self._symbol:
            raise ValueError(f"symbol is outside the live session universe: {target}")
        if not self._dry_run:
            changer = getattr(self._adapter, "change_leverage", None)
            if not callable(changer):
                raise NotImplementedError(
                    "the configured exchange adapter cannot change leverage"
                )
            response = changer(
                symbol=target,
                leverage=int(value),
                live_confirmation=self._live_confirmation,
            )
            value = _dict_float(_response_data(response), "leverage") or value
        self._leverage_by_symbol[target] = value
        self._config_updated_at[target] = int(now)
        return self.position_config(target)

    def place(
        self,
        intent: OrderIntent,
        *,
        now: int,
        reference_price: float | None = None,
    ) -> OrderTicket:
        intent = normalize_order_intent(intent, symbol_fallback=self._symbol)
        cid = intent.client_order_id or self.next_client_order_id()
        intent = replace(intent, client_order_id=cid)
        eid = self._eids.next()
        duplicate = cid in self._orders
        if duplicate:
            view = self._record(
                cid,
                eid,
                intent,
                OrderStatus.REJECTED,
                now,
                reject_reason="duplicate-client-order-id",
                store=False,
            )
            self._emit(view, "REJECTED", now, "duplicate-client-order-id")
            return self._ticket(view)
        try:
            payload = intent_to_futures_payload(intent, symbol_fallback=self._symbol)
        except ValueError as exc:
            view = self._record(cid, eid, intent, OrderStatus.REJECTED, now, reject_reason=str(exc))
            self._emit(view, "REJECTED", now, str(exc))
            return self._ticket(view)

        try:
            position_config = self.position_config(self._symbol)
            if (
                intent.margin_mode is not None
                and str(intent.margin_mode).lower() != position_config.margin_mode.lower()
            ):
                blocking_reason = "margin-mode-mismatch"
            elif (
                self._symbol in self._unabsorbed_execution_endpoints
                and not (intent.reduce_only or intent.close_position)
            ):
                blocking_reason = "position-snapshot-stale-after-fill"
            else:
                engine_constraint = self._static_risk.evaluate(
                    intent,
                    symbol=self._symbol,
                    account=self._risk_account,
                    positions=self._risk_positions,
                    open_orders=self.open_orders(),
                    reference_price=reference_price,
                    configured_leverage=position_config.leverage,
                )
                blocking_reason = (
                    engine_constraint.reason or "risk-rejected"
                    if not engine_constraint.accepted
                    else ""
                )
            gate_price = notional_reference_price(intent, reference_price)
            if gate_price is None or not is_positive_finite(gate_price):
                gate_price = 1.0
            runtime_facts = self._runtime_risk_facts(now=now)
            if self._compatibility_constraints_only:
                runtime_facts = replace(
                    runtime_facts,
                    account=replace(
                        runtime_facts.account,
                        equity=positive_limit(None),
                        wallet_balance=positive_limit(None),
                        available_balance=positive_limit(None),
                        initial_margin=Decimal(0),
                        maintenance_margin=Decimal(0),
                    ),
                    positions=(
                        runtime_facts.positions
                        if intent.reduce_only or intent.close_position
                        else ()
                    ),
                )
            authorization = self._risk_controller.authorize(
                engine_order_id=eid,
                client_order_id=cid,
                symbol=self._symbol,
                side=OrderSide(intent.side),
                position_side=PositionSide(intent.position_side),
                quantity=decimal_from_number(intent.quantity),
                reference_price=decimal_from_number(gate_price),
                leverage=(
                    Decimal("1000000")
                    if self._compatibility_constraints_only
                    else decimal_from_number(position_config.leverage)
                ),
                reduce_only=bool(intent.reduce_only or intent.close_position),
                liquidity_quantity_limit=decimal_from_number(intent.quantity),
                trading_rules=self._risk_trading_rules(),
                facts=runtime_facts,
                audit_reason=(intent.tags[0] if intent.tags else "runtime-order"),
                blocking_reason=blocking_reason,
            )
            decision = RiskDecision(
                authorization.accepted,
                authorization.reason,
                approved_quantity=float(authorization.approved_quantity),
                canonical_decision=authorization.decision,
            )
            if decision.accepted and self._supplemental_risk is not None:
                supplemental = self._supplemental_risk.evaluate(
                    intent,
                    symbol=self._symbol,
                    account=self._risk_account,
                    positions=self._risk_positions,
                    open_orders=self.open_orders(),
                    reference_price=reference_price,
                    configured_leverage=position_config.leverage,
                )
                if not isinstance(supplemental, RiskDecision):
                    decision = RiskDecision(False, "risk-engine-invalid-decision")
                elif not supplemental.accepted:
                    decision = supplemental
        except Exception as exc:  # defensive boundary for custom policies
            decision = RiskDecision(False, f"risk-engine-error:{type(exc).__name__}")
        if not isinstance(decision, RiskDecision):
            decision = RiskDecision(False, "risk-engine-invalid-decision")
        if not decision.accepted:
            view = self._record(
                cid,
                eid,
                intent,
                OrderStatus.REJECTED,
                now,
                reject_reason=decision.reason or "risk-rejected",
            )
            self._emit(view, "REJECTED", now, view.reject_reason)
            return self._ticket(view)

        if decision.approved_quantity is not None:
            approved_quantity = max(float(decision.approved_quantity), 0.0)
            if approved_quantity < float(intent.quantity or 0.0) - 1e-12:
                intent = replace(intent, quantity=approved_quantity)
                payload = intent_to_futures_payload(intent, symbol_fallback=self._symbol)

        if self._dry_run:
            view = self._record(cid, eid, intent, OrderStatus.ACCEPTED, now)
            self._emit(view, "ACCEPTED", now, "dry-run")
            return self._ticket(view)

        self._emit(
            self._record(cid, eid, intent, OrderStatus.SUBMITTING, now),
            "SUBMITTED",
            now,
            "venue-submit",
        )
        view = self._orders[cid]
        audit = {
            "clientOrderId": cid,
            "venueOrderId": None,
            "payload": dict(payload),
            "status": OrderStatus.SUBMITTING.value,
            "error": "",
        }
        self.submitted.append(audit)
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
            if venue_id is None:
                view.status = OrderStatus.UNKNOWN
                view.reject_reason = "missing-venue-order-id"
            else:
                view.venue_order_id = str(venue_id)
                self._venue_to_client[str(venue_id)] = cid
                response_data = _response_data(response)
                response_status = _map_venue_status(_extract_status(response))
                view.status = response_status or OrderStatus.ACCEPTED
                quantity_anomaly = self._apply_response_quantities(
                    view,
                    response_data,
                    filled=response_status is OrderStatus.FILLED,
                )
                self._remember_venue_update_time(view, response_data)
                view.reject_reason = ""
            view.updated_at = now
            audit["venueOrderId"] = venue_id
            audit["status"] = view.status.value
            self._emit(
                view,
                view.status.value,
                now,
                view.reject_reason or "venue-ack",
            )
            if venue_id is not None and quantity_anomaly:
                self._emit_quantity_anomaly(view, now)
            return self._ticket(view)
        except Exception as exc:  # noqa: BLE001 - submission may have reached the venue
            view.status = OrderStatus.UNKNOWN
            view.updated_at = now
            view.reject_reason = f"submission-result-unknown:{exc}"
            audit["status"] = OrderStatus.UNKNOWN.value
            audit["error"] = str(exc)
            self._emit(view, "UNKNOWN", now, view.reject_reason)
            return self._ticket(view)

    def cancel(self, client_order_id: str, *, now: int) -> bool:
        view = self._orders.get(client_order_id)
        if view is None or not view.status.is_active:
            return False
        if self._dry_run:
            view.status = OrderStatus.CANCELED
            view.updated_at = now
            self._emit(view, "CANCELED", now, "dry-run-cancel")
            return True
        if view.venue_order_id is None:
            view.status = OrderStatus.UNKNOWN
            view.updated_at = now
            view.reject_reason = "cancel-blocked-missing-venue-order-id"
            self._emit(view, "CANCEL_FAILED", now, view.reject_reason)
            return False
        try:
            order_id = int(view.venue_order_id)
        except (TypeError, ValueError):
            view.status = OrderStatus.UNKNOWN
            view.updated_at = now
            view.reject_reason = "cancel-blocked-invalid-venue-order-id"
            self._emit(view, "CANCEL_FAILED", now, view.reject_reason)
            return False
        try:
            kwargs = {
                "symbol": view.symbol,
                "order_id": order_id,
            }
            if self._live_confirmation is not None:
                kwargs["live_confirmation"] = self._live_confirmation
            response = self._adapter.cancel_order(**kwargs)
            status = _map_venue_status(_extract_status(response))
            if status is None:
                view.status = OrderStatus.UNKNOWN
                view.updated_at = now
                view.reject_reason = "cancel-response-missing-status"
                self._emit(view, "CANCEL_FAILED", now, view.reject_reason)
                return False
            response_data = _response_data(response)
            quantity_anomaly = self._apply_response_quantities(
                view,
                response_data,
                filled=status is OrderStatus.FILLED,
            )
            self._remember_venue_update_time(view, response_data)
            view.status = status
            view.updated_at = now
            view.reject_reason = ""
            self._emit(view, status.value, now, "venue-cancel-response")
            if quantity_anomaly:
                self._emit_quantity_anomaly(view, now)
            return status is OrderStatus.CANCELED
        except Exception as exc:  # noqa: BLE001 - cancellation outcome is unknown
            view.status = OrderStatus.UNKNOWN
            view.updated_at = now
            view.reject_reason = f"cancel-result-unknown:{exc}"
            self._emit(view, "CANCEL_FAILED", now, view.reject_reason)
            return False

    def cancel_all(self, symbol: str | None = None, *, now: int) -> int:
        target = str(symbol).upper() if symbol is not None else None
        count = 0
        for cid, view in list(self._orders.items()):
            if not view.status.is_active:
                continue
            if target is not None and view.symbol != target:
                continue
            if self.cancel(cid, now=now):
                count += 1
        return count

    def emergency_cancel_all(self, symbol: str | None = None, *, now: int) -> int:
        """Cancel the whole venue symbol after a strategy/session failure.

        A venue-wide endpoint is used when available so locally UNKNOWN orders
        and orders whose acknowledgement lost the venue id are not skipped.
        """
        target = str(symbol or self._symbol).upper()
        if self._dry_run:
            return self.cancel_all(target, now=now)
        cancel_all = getattr(self._adapter, "cancel_all_orders", None)
        if not callable(cancel_all):
            return self.cancel_all(target, now=now)

        active = [
            view
            for view in self._orders.values()
            if view.status.is_active and view.symbol == target
        ]
        try:
            kwargs: dict[str, Any] = {"symbol": target}
            if self._live_confirmation is not None:
                kwargs["live_confirmation"] = self._live_confirmation
            response = cancel_all(**kwargs)
            if not _bulk_cancel_succeeded(response):
                raise RuntimeError("venue cancel-all response did not acknowledge success")
        except Exception as exc:  # noqa: BLE001 - caller records the cleanup failure
            for view in active:
                view.status = OrderStatus.UNKNOWN
                view.updated_at = now
                view.reject_reason = f"emergency-cancel-result-unknown:{exc}"
                self._emit(view, "CANCEL_FAILED", now, view.reject_reason)
            raise

        for view in active:
            view.status = OrderStatus.CANCELED
            view.updated_at = now
            view.reject_reason = ""
            self._emit(view, "CANCELED", now, "venue-cancel-all-ack")
        return len(active)

    def open_orders(self, symbol: str | None = None) -> list[OrderView]:
        return [v for v in self._orders.values()
                if v.status.is_active and (symbol is None or v.symbol == symbol)]

    def open_order_count(self, symbol: str | None = None) -> int:
        return len(self.open_orders(symbol))

    def get(self, client_order_id: str) -> OrderView | None:
        return self._orders.get(client_order_id)

    def fills(self, client_order_id: str | None = None) -> list[FillView]:
        if client_order_id is None:
            return list(self._fills)
        return list(self._fills_by_client_id.get(client_order_id, ()))

    def reconcile(
        self,
        *,
        open_orders: list[dict[str, Any]],
        order_history: list[dict[str, Any]],
        trades: list[dict[str, Any]],
        now: int,
    ) -> dict[str, int]:
        """Apply one atomic venue snapshot to local order and fill state."""
        rows_by_venue: dict[str, dict[str, Any]] = {}
        rows_by_client: dict[str, dict[str, Any]] = {}
        for row in [*open_orders, *order_history]:
            venue_id = _dict_value(row, "orderId", "order_id")
            client_id = _dict_value(row, "clientOrderId", "client_order_id")
            if venue_id is not None:
                key = str(venue_id)
                current = rows_by_venue.get(key)
                if current is None or _row_time(row) >= _row_time(current):
                    rows_by_venue[key] = row
            if client_id not in {None, ""}:
                key = str(client_id)
                current = rows_by_client.get(key)
                if current is None or _row_time(row) >= _row_time(current):
                    rows_by_client[key] = row

        for row in open_orders:
            venue_id = _dict_value(row, "orderId", "order_id")
            client_id = _dict_value(row, "clientOrderId", "client_order_id")
            known_by_venue = (
                self._venue_to_client.get(str(venue_id))
                if venue_id is not None
                else None
            )
            if known_by_venue is not None:
                continue
            if client_id not in {None, ""} and str(client_id) in self._orders:
                continue
            self._adopt_venue_open_order(row, now)

        updated = 0
        unresolved = 0
        for view in self._orders.values():
            row = None
            if view.venue_order_id is not None:
                row = rows_by_venue.get(view.venue_order_id)
            if row is None:
                row = rows_by_client.get(view.client_order_id)
            if row is not None:
                if self._apply_venue_order(view, row, now):
                    updated += 1
                continue
            if view.status.is_active and view.status is not OrderStatus.UNKNOWN:
                view.status = OrderStatus.UNKNOWN
                view.updated_at = now
                view.reject_reason = "venue-order-not-found-during-reconcile"
                self._emit(view, "UNKNOWN", now, view.reject_reason)
                unresolved += 1
            elif view.status is OrderStatus.UNKNOWN:
                unresolved += 1
        new_fills = self._reconcile_fills(trades, now)
        return {
            "updatedOrders": updated,
            "newFills": new_fills,
            "unresolvedOrders": unresolved,
        }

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
    def _adopt_venue_open_order(self, row: dict[str, Any], now: int) -> None:
        venue_id = _dict_value(row, "orderId", "order_id")
        raw_client_id = _dict_value(row, "clientOrderId", "client_order_id")
        client_id = str(raw_client_id or f"venue-{venue_id}")
        if client_id in self._orders:
            client_id = f"venue-{venue_id}"
        mapped = _map_venue_status(_dict_value(row, "status"))
        status = mapped if mapped is not None else OrderStatus.UNKNOWN
        intent = OrderIntent(
            symbol=str(_dict_value(row, "symbol") or self._symbol).upper(),
            side=str(_dict_value(row, "side") or "BUY").upper(),
            type=str(_dict_value(row, "type") or "LIMIT").upper(),
            quantity=_dict_float(row, "quantity", "origQty") or 0.0,
            price=_dict_float(row, "price"),
            trigger_price=_dict_float(row, "stopPrice", "stop_price"),
            reduce_only=_as_bool(_dict_value(row, "reduceOnly", "reduce_only")),
            close_position=_as_bool(
                _dict_value(row, "closePosition", "close_position")
            ),
            position_side=str(
                _dict_value(row, "positionSide", "position_side") or "BOTH"
            ).upper(),
            client_order_id=client_id,
        )
        view = self._record(
            client_id,
            self._eids.next(),
            intent,
            status,
            now,
            venue_order_id=venue_id,
        )
        self._apply_response_quantities(
            view,
            row,
            filled=status is OrderStatus.FILLED,
        )
        self._remember_venue_update_time(view, row)
        self._emit(view, f"RECONCILED_{status.value}", now, "venue-order-adopted")

    def _record(self, cid: str, eid: str, intent: OrderIntent, status: OrderStatus, now: int,
                *, venue_order_id: Any = None, reject_reason: str = "",
                store: bool = True) -> OrderView:
        view = OrderView(
            client_order_id=cid,
            symbol=intent.symbol or self._symbol,
            side=intent.side,
            type=(intent.type or "MARKET"),
            status=status,
            orig_qty=float(intent.quantity or 0.0),
            price=intent.price,
            activation_price=intent.activation_price,
            callback_rate=intent.callback_rate,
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
        if store:
            self._orders[cid] = view
            if venue_order_id is not None:
                self._venue_to_client[str(venue_order_id)] = cid
        return view

    def _emit(self, view: OrderView, event_type: str, now: int, reason: str) -> None:
        self.events.append(OrderEvent(
            time=now,
            client_order_id=view.client_order_id,
            engine_order_id=view.engine_order_id,
            event_type=event_type,
            status=view.status,
            symbol=view.symbol,
            side=view.side,
            order_type=view.type,
            price=view.price,
            quantity=view.executed_qty or view.orig_qty,
            reason=reason,
            order_view=snapshot_order_view(view),
        ))
        self._record_risk_state(view, now, reconciliation_id="live-runtime")

    def _record_risk_state(
        self,
        view: OrderView,
        now: int,
        *,
        reconciliation_id: str,
    ) -> None:
        status = OrderLifecycleStatus(view.status.value)
        filled = decimal_from_number(view.executed_qty)
        if view.status is OrderStatus.FILLED and view.executed_qty < view.orig_qty - 1e-12:
            status = OrderLifecycleStatus.PARTIALLY_FILLED
        self._risk_controller.record_order_state(
            engine_order_id=view.engine_order_id,
            status=status,
            cumulative_filled_quantity=filled,
            occurred_at_ms=_risk_time_ms(now),
            venue_order_id=view.venue_order_id,
            reconciliation_id=reconciliation_id,
        )

    def _runtime_risk_facts(self, *, now: int) -> RuntimeRiskFacts:
        now_ms = _risk_time_ms(now)
        latest_snapshot = self._risk_controller.latest_snapshot
        if latest_snapshot is not None:
            now_ms = max(now_ms, latest_snapshot.generated_at_ms)
        account = self._risk_account
        if account is None:
            account_facts = RuntimeRiskAccountFacts(
                equity=positive_limit(None),
                wallet_balance=positive_limit(None),
                available_balance=positive_limit(None),
                initial_margin=Decimal(0),
                maintenance_margin=Decimal(0),
                updated_at_ms=now_ms,
                reconciled=not self._static_risk.require_snapshot,
            )
        else:
            account_facts = RuntimeRiskAccountFacts(
                equity=decimal_from_number(account.equity),
                wallet_balance=decimal_from_number(account.wallet_balance),
                available_balance=decimal_from_number(account.available_balance),
                initial_margin=decimal_from_number(max(account.initial_margin, 0.0)),
                maintenance_margin=decimal_from_number(max(account.maint_margin, 0.0)),
                updated_at_ms=now_ms,
                reconciled=True,
            )
        positions = tuple(
            RuntimeRiskPositionFacts(
                symbol=str(item.symbol).upper(),
                quantity=decimal_from_number(item.qty),
                mark_price=positive_limit(
                    item.mark_price,
                    fallback=positive_limit(
                        item.entry_price,
                        fallback=Decimal("0.00000001"),
                    ),
                ),
                updated_at_ms=_risk_time_ms(item.updated_at or now),
            )
            for item in self._risk_positions
        )
        return RuntimeRiskFacts(
            account=account_facts,
            positions=positions,
            event_time_ms=now_ms,
        )

    @staticmethod
    def _risk_trading_rules() -> InstrumentTradingRules:
        step = Decimal("0.00000001")
        return InstrumentTradingRules(
            contract_multiplier=Decimal(1),
            quantity_step=step,
            minimum_quantity=step,
            minimum_notional_amount=Decimal("0.00000001"),
        )

    def _apply_response_quantities(
        self,
        view: OrderView,
        data: dict[str, Any],
        *,
        filled: bool = False,
    ) -> bool:
        orig = _dict_float(data, "quantity", "origQty", "orig_qty")
        executed = _dict_float(
            data,
            "executedQuantity",
            "executedQty",
            "executed_qty",
        )
        if orig is not None and orig > 0:
            view.orig_qty = orig
        if executed is None:
            executed = view.orig_qty if filled else view.executed_qty
        return self._apply_executed_quantity(view, executed)

    def _apply_executed_quantity(
        self,
        view: OrderView,
        candidate: float,
    ) -> bool:
        previous = view.executed_qty
        candidate = max(view.executed_qty, float(candidate), 0.0)
        anomaly = False
        if view.orig_qty > 0:
            tolerance = max(1e-12, abs(view.orig_qty) * 1e-9)
            anomaly = candidate > view.orig_qty + tolerance
            candidate = min(candidate, view.orig_qty)
        view.executed_qty = candidate
        executed_delta = candidate - previous
        if executed_delta > 1e-12:
            self._record_execution_delta(view, executed_delta)
        return anomaly

    def _record_execution_delta(
        self,
        view: OrderView,
        quantity: float,
    ) -> None:
        symbol = str(view.symbol).upper()
        endpoint = self._unabsorbed_execution_endpoints.get(
            symbol,
            self._risk_snapshot_quantities.get(symbol, 0.0),
        )
        signed = float(quantity) if view.side == "BUY" else -float(quantity)
        self._unabsorbed_execution_endpoints[symbol] = endpoint + signed

    def _emit_quantity_anomaly(self, view: OrderView, now: int) -> None:
        reason = "venue-executed-qty-exceeds-orig"
        key = (view.client_order_id, reason)
        if key in self._reported_anomalies:
            return
        self._reported_anomalies.add(key)
        self._emit(view, "RECONCILE_ANOMALY", now, reason)

    def _remember_venue_update_time(
        self,
        view: OrderView,
        data: dict[str, Any],
    ) -> None:
        update_time = _row_time(data)
        if update_time <= 0:
            return
        self._venue_update_times[view.client_order_id] = max(
            update_time,
            self._venue_update_times.get(view.client_order_id, 0),
        )

    def _apply_venue_order(
        self,
        view: OrderView,
        row: dict[str, Any],
        now: int,
    ) -> bool:
        row_time = _row_time(row)
        last_row_time = self._venue_update_times.get(view.client_order_id, 0)
        if row_time > 0 and last_row_time > 0 and row_time < last_row_time:
            return False

        old_status = view.status
        old_executed = view.executed_qty
        venue_id = _dict_value(row, "orderId", "order_id")
        if venue_id is not None:
            view.venue_order_id = str(venue_id)
            self._venue_to_client[str(venue_id)] = view.client_order_id
        mapped = _map_venue_status(_dict_value(row, "status"))
        quantity_anomaly = self._apply_response_quantities(
            view,
            row,
            filled=mapped is OrderStatus.FILLED,
        )
        if mapped is not None and _status_can_advance(view.status, mapped):
            view.status = mapped
            view.reject_reason = ""
        elif mapped is None and not view.status.is_terminal:
            view.status = OrderStatus.UNKNOWN
            view.reject_reason = "venue-returned-unknown-order-status"
        self._remember_venue_update_time(view, row)
        view.updated_at = now
        changed = view.status is not old_status or view.executed_qty != old_executed
        if changed:
            self._emit(view, view.status.value, now, "venue-reconcile")
        if quantity_anomaly:
            self._emit_quantity_anomaly(view, now)
        return changed

    def _reconcile_fills(self, trades: list[dict[str, Any]], now: int) -> int:
        added = 0
        for trade in trades:
            venue_id = _dict_value(trade, "orderId", "order_id")
            if venue_id is None:
                continue
            client_id = self._venue_to_client.get(str(venue_id))
            if client_id is None:
                continue
            view = self._orders.get(client_id)
            if view is None:
                continue
            key = _trade_key(trade, str(venue_id))
            if key in self._seen_trade_keys:
                continue
            quantity = _dict_float(trade, "quantity", "qty") or 0.0
            price = _dict_float(trade, "price") or 0.0
            if quantity <= 0 or price <= 0:
                continue
            self._seen_trade_keys.add(key)
            fee = _dict_float(trade, "commission", "fee") or 0.0
            quote = _dict_float(trade, "quoteQuantity", "quoteQty")
            trade_time = _dict_value(trade, "time")
            try:
                fill_time = int(trade_time)
                if fill_time > 10_000_000_000:
                    fill_time //= 1000
            except (TypeError, ValueError):
                fill_time = now
            fill = FillView(
                fill_id=self._fids.next(),
                engine_order_id=view.engine_order_id,
                client_order_id=view.client_order_id,
                symbol=str(_dict_value(trade, "symbol") or view.symbol),
                side=str(_dict_value(trade, "side") or view.side).upper(),
                price=price,
                quantity=quantity,
                fee=fee,
                slippage=0.0,
                precision_loss=0.0,
                notional=(quote if quote is not None else price * quantity),
                is_maker=_as_bool(_dict_value(trade, "maker")),
                time=fill_time,
                role="venue",
            )
            self._fills.append(fill)
            self._fills_by_client_id.setdefault(client_id, []).append(fill)
            known_quantity = sum(
                item.quantity
                for item in self._fills_by_client_id.get(client_id, ())
            )
            quantity_anomaly = self._apply_executed_quantity(
                view,
                known_quantity,
            )
            view.updated_at = now
            self._record_risk_state(view, now, reconciliation_id="venue-trade")
            added += 1
            if quantity_anomaly:
                self._emit_quantity_anomaly(view, now)
            if view.orig_qty > 0 and view.executed_qty >= view.orig_qty:
                if view.status is not OrderStatus.FILLED:
                    view.status = OrderStatus.FILLED
                    view.reject_reason = ""
                    self._emit(view, "FILLED", now, "venue-trades-reconcile")
            elif view.executed_qty > 0 and not view.status.is_terminal:
                if view.status is not OrderStatus.PARTIALLY_FILLED:
                    view.status = OrderStatus.PARTIALLY_FILLED
                    self._emit(
                        view,
                        "PARTIALLY_FILLED",
                        now,
                        "venue-trades-reconcile",
                    )
        return added

    def _ticket(self, view: OrderView) -> OrderTicket:
        return OrderTicket(
            engine_order_id=view.engine_order_id, client_order_id=view.client_order_id,
            symbol=view.symbol, side=view.side, type=view.type, status=view.status,
            accepted=order_ticket_accepted(view.status),
            created_at=view.created_at, venue_order_id=view.venue_order_id,
            reject_reason=view.reject_reason,
        )


def _extract_order_id(response: Any) -> Any:
    """Best-effort pull of the venue orderId from an SDK place-order response."""
    data = _response_data(response)
    value = _dict_value(data, "orderId", "order_id")
    if value is not None:
        return value
    for source in (response,):
        for name in ("order_id", "orderId"):
            value = getattr(source, name, None)
            if value is not None:
                return value
    return None


def _extract_status(response: Any) -> Any:
    data = _response_data(response)
    value = _dict_value(data, "status")
    if value is not None:
        return value
    for name in ("status", "order_status"):
        value = getattr(response, name, None)
        if value is not None:
            return value
    return None


def _response_data(response: Any) -> dict[str, Any]:
    data: Any = response
    getter = getattr(response, "data", None)
    if callable(getter):
        try:
            data = getter()
        except Exception:  # noqa: BLE001
            data = response
    if isinstance(data, dict):
        return data
    for method_name in ("model_dump", "to_dict"):
        method = getattr(data, method_name, None)
        if not callable(method):
            continue
        try:
            converted = method()
        except Exception:  # noqa: BLE001
            continue
        if isinstance(converted, dict):
            return converted

    aliases = {
        "orderId": ("orderId", "order_id"),
        "clientOrderId": ("clientOrderId", "client_order_id"),
        "status": ("status", "order_status"),
        "quantity": ("quantity", "origQty", "orig_qty"),
        "executedQuantity": (
            "executedQuantity",
            "executedQty",
            "executed_qty",
        ),
    }
    converted: dict[str, Any] = {}
    for key, names in aliases.items():
        for name in names:
            try:
                value = getattr(data, name)
            except (AttributeError, TypeError):
                continue
            except Exception:  # noqa: BLE001
                continue
            if value is not None:
                converted[key] = value
                break
    return converted


def _dict_value(data: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in data and data[key] is not None:
            return data[key]
    return None


def _dict_float(data: dict[str, Any], *keys: str) -> float | None:
    value = _dict_value(data, *keys)
    if value in {None, ""}:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y"}
    return bool(value)


def _map_venue_status(value: Any) -> OrderStatus | None:
    if value in {None, ""}:
        return None
    normalized = str(value).upper()
    return {
        "PENDING_NEW": OrderStatus.SUBMITTING,
        "NEW": OrderStatus.WORKING,
        "PARTIALLY_FILLED": OrderStatus.PARTIALLY_FILLED,
        "FILLED": OrderStatus.FILLED,
        "CANCELED": OrderStatus.CANCELED,
        "CANCELLED": OrderStatus.CANCELED,
        "REJECTED": OrderStatus.REJECTED,
        "EXPIRED": OrderStatus.EXPIRED,
        "EXPIRED_IN_MATCH": OrderStatus.EXPIRED,
    }.get(normalized)


def _bulk_cancel_succeeded(response: Any) -> bool:
    if response is True:
        return True
    if response is None or response is False:
        return False

    data = _response_data(response)
    code = _dict_value(data, "code")
    if code is not None:
        try:
            return int(code) in {0, 200}
        except (TypeError, ValueError):
            return False

    success = _dict_value(data, "success", "ok")
    if success is not None:
        return _as_bool(success)

    payload_status = _dict_value(
        data,
        "statusCode",
        "status_code",
        "httpStatus",
        "http_status",
    )
    if payload_status is not None:
        try:
            return 200 <= int(payload_status) < 300
        except (TypeError, ValueError):
            return False

    for name in ("status", "status_code"):
        status = getattr(response, name, None)
        if status is None:
            continue
        try:
            return 200 <= int(status) < 300
        except (TypeError, ValueError):
            return False

    response_ok = getattr(response, "ok", None)
    if response_ok is not None:
        return response_ok is True
    return False


def _status_can_advance(current: OrderStatus, incoming: OrderStatus) -> bool:
    """Keep venue reconciliation monotonic even when history snapshots lag."""
    if current is OrderStatus.FILLED:
        return incoming is OrderStatus.FILLED
    if current.is_terminal:
        return incoming is OrderStatus.FILLED
    if incoming.is_terminal:
        return True
    if current is OrderStatus.UNKNOWN:
        return True

    active_rank = {
        OrderStatus.DRAFT: 0,
        OrderStatus.SUBMITTING: 1,
        OrderStatus.ACCEPTED: 2,
        OrderStatus.WORKING: 3,
        OrderStatus.PARTIALLY_FILLED: 4,
    }
    return active_rank.get(incoming, -1) >= active_rank.get(current, -1)


def _row_time(row: dict[str, Any]) -> int:
    value = _dict_value(row, "updateTime", "time", "date")
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _risk_time_ms(value: int) -> int:
    parsed = max(int(value), 0)
    return parsed * 1000 if parsed < 10_000_000_000 else parsed


def _trade_key(trade: dict[str, Any], venue_id: str) -> str:
    trade_id = _dict_value(trade, "id", "tradeId", "trade_id")
    if trade_id is not None:
        return f"{venue_id}:{trade_id}"
    return ":".join([
        venue_id,
        str(_dict_value(trade, "time") or ""),
        str(_dict_value(trade, "price") or ""),
        str(_dict_value(trade, "quantity", "qty") or ""),
        str(_dict_value(trade, "commission", "fee") or ""),
    ])
