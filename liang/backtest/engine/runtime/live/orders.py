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

from collections.abc import Mapping
from dataclasses import asdict, replace
from decimal import Decimal
from typing import Any, Callable

from liang.risk import (
    ClipPolicy,
    ExecutionBackend,
    InstrumentTradingRules,
    OrderLifecycleStatus,
    OrderSide,
    PositionSide,
    RiskMode,
    contract_to_dict,
)

from ..contracts import OrderGatewayLike
from ..drivers import (
    ExecutionDriver,
    GateApprovalConsumer,
    GateApprovalIdentity,
    OrderCommand,
)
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


_DRY_RUN_TRADING_RULES = InstrumentTradingRules(
    contract_multiplier=Decimal(1),
    quantity_step=Decimal("0.00000001"),
    minimum_quantity=Decimal("0.00000001"),
    minimum_notional_amount=Decimal("0.00000001"),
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
        payload["quantity"] = intent.quantity
        payload["reduce_only"] = "true"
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
                 trading_rules: InstrumentTradingRules | None = None,
                 risk_controller: RuntimeRiskGateController | None = None,
                 risk_limits: RuntimeRiskLimits | None = None,
                 require_snapshot: bool = False,
                 require_reference_price: bool = False,
                 max_position_fraction: float | None = None,
                 max_total_exposure: float | None = None,
                 backend: ExecutionBackend = ExecutionBackend.DEMO,
                 strategy_id: str = "runtime-strategy",
                 risk_mode: RiskMode = RiskMode.GUARDRAIL_ONLY,
                 clip_policy: ClipPolicy = ClipPolicy.ALL_OR_NONE,
                 audit_sink: Callable[..., None] | None = None) -> None:
        # A dry-run gateway has no write capability in its reachable object
        # graph. This matters for same-process script strategies: Python
        # reflection cannot be made into a security sandbox, so hiding a bound
        # method alone is not a sufficient dry-run boundary.
        self._adapter = None if dry_run else adapter
        self._symbol = str(symbol).upper()
        self._backend = backend
        self._dry_run = dry_run
        self._live_confirmation = live_confirmation
        self._fee_maker = fee_maker
        self._fee_taker = fee_taker
        cached_rules = getattr(adapter, "cached_instrument_trading_rules", None)
        if trading_rules is not None:
            self._trading_rules = trading_rules
        elif dry_run:
            self._trading_rules = _DRY_RUN_TRADING_RULES
        elif callable(cached_rules):
            self._trading_rules = cached_rules(symbol=self._symbol)
        else:
            self._trading_rules = None
        self._require_snapshot = bool(require_snapshot)
        self._require_reference_price = bool(require_reference_price)
        self._max_position_fraction = max_position_fraction
        self._max_total_exposure = max_total_exposure
        self._audit_sink = audit_sink
        self._kill_switch_active = False
        self._kill_switch_reason = ""
        self._restart_reconcile_required = False
        self._external_blocking_reason = ""
        self._risk_controller = risk_controller or RuntimeRiskGateController(
            backend=backend,
            symbols=(self._symbol,),
            strategy_id=strategy_id,
            risk_mode=risk_mode,
            clip_policy=clip_policy,
            limits=risk_limits or RuntimeRiskLimits(),
        )
        self.risk_context = self._risk_controller.context
        self._risk_account: AccountView | None = None
        self._risk_positions: list[PositionView] = []
        self._risk_snapshot_observed_at_ms: int | None = None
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
        self._canonical_sequence = 0
        self._approval_consumer = GateApprovalConsumer()
        self._execution_driver: ExecutionDriver | None = None
        self.commands: list[OrderCommand] = []
        self._reported_anomalies: set[tuple[str, str]] = set()
        self.events: list[OrderEvent] = []
        self.submitted: list[dict[str, Any]] = []     # audit of real submissions
        self._leverage_by_symbol: dict[str, float] = {}
        self._margin_mode_by_symbol: dict[str, str] = {}
        self._config_updated_at: dict[str, int] = {}
        self.risk_context.bind_preview(self._preview_risk)

    def bind_execution_driver(self, driver: ExecutionDriver) -> None:
        if self.commands:
            raise RuntimeError("execution driver must be bound before order submission")
        if self._execution_driver is not None and self._execution_driver is not driver:
            raise RuntimeError("order gateway execution driver is already bound")
        self._execution_driver = driver

    def _submit_command(self, command: OrderCommand) -> None:
        if self._execution_driver is None:
            self._approval_consumer.consume(command)
            return
        self._execution_driver.submit(command)

    def _record_execution_event(self, event: OrderEvent | FillView) -> None:
        if self._execution_driver is None:
            return
        decoded = self._execution_driver.advance(event)
        if decoded != (event,):
            raise RuntimeError("execution driver did not accept a new canonical event")

    @property
    def dry_run(self) -> bool:
        return self._dry_run

    @property
    def kill_switch_active(self) -> bool:
        return self._kill_switch_active

    @property
    def restart_reconcile_required(self) -> bool:
        return self._restart_reconcile_required

    @property
    def external_blocking_reason(self) -> str:
        return self._external_blocking_reason

    def set_external_blocking_reason(self, reason: str | None) -> None:
        self._external_blocking_reason = str(reason or "").strip()

    def engage_kill_switch(self, reason: str) -> None:
        self._kill_switch_active = True
        self._kill_switch_reason = str(reason or "operator-kill-switch")

    def reset_kill_switch(self) -> None:
        if self._restart_reconcile_required:
            raise RuntimeError("kill switch cannot reset before restart reconciliation")
        self._kill_switch_active = False
        self._kill_switch_reason = ""

    def mark_restart_reconciled(self) -> None:
        self._restart_reconcile_required = False

    def next_client_order_id(self) -> str:
        return self._cids.next()

    @property
    def has_trading_rules(self) -> bool:
        return self._trading_rules is not None

    @property
    def trading_rules(self) -> InstrumentTradingRules | None:
        return self._trading_rules

    def update_trading_rules(self, rules: InstrumentTradingRules) -> None:
        if not isinstance(rules, InstrumentTradingRules):
            raise TypeError("trading rules must be InstrumentTradingRules")
        self._trading_rules = rules

    def _preview_risk(self, value: Any):
        intent = normalize_order_intent(value, symbol_fallback=self._symbol)
        reference_hint = next(
            (
                item.mark_price or item.entry_price
                for item in self._risk_positions
                if str(item.symbol).upper() == self._symbol
            ),
            None,
        )
        reference = notional_reference_price(intent, reference_hint)
        if not is_positive_finite(reference):
            reference = 1.0
        quantity = decimal_from_number(intent.quantity)
        now_ms = (
            self._risk_controller.latest_snapshot.generated_at_ms
            if self._risk_controller.latest_snapshot is not None
            else (self._risk_snapshot_observed_at_ms or 0)
        )
        return self._risk_controller.preview(
            engine_order_id="runtime-preview-live",
            symbol=self._symbol,
            side=OrderSide(intent.side),
            position_side=PositionSide(intent.position_side),
            quantity=quantity,
            reference_price=decimal_from_number(reference),
            leverage=decimal_from_number(self.position_config(self._symbol).leverage),
            reduce_only=bool(intent.reduce_only or intent.close_position),
            liquidity_quantity_limit=quantity,
            trading_rules=self._risk_trading_rules(),
            facts=self._runtime_risk_facts(now=now_ms),
        )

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
        self._risk_snapshot_observed_at_ms = _risk_time_ms(snapshot_time)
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
            intent = self._resolve_close_quantity(intent)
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
                blocking_reason = self._live_blocking_reason(
                    intent,
                    reference_price=reference_price,
                    configured_leverage=position_config.leverage,
                )
            gate_price = notional_reference_price(intent, reference_price)
            if gate_price is None or not is_positive_finite(gate_price):
                gate_price = 1.0
            runtime_facts = self._runtime_risk_facts(now=now)
            authorization = self._risk_controller.authorize(
                engine_order_id=eid,
                client_order_id=cid,
                symbol=self._symbol,
                side=OrderSide(intent.side),
                position_side=PositionSide(intent.position_side),
                quantity=decimal_from_number(intent.quantity),
                reference_price=decimal_from_number(gate_price),
                leverage=decimal_from_number(position_config.leverage),
                reduce_only=bool(intent.reduce_only or intent.close_position),
                liquidity_quantity_limit=decimal_from_number(intent.quantity),
                trading_rules=self._risk_trading_rules(),
                facts=runtime_facts,
                audit_reason=(intent.tags[0] if intent.tags else "runtime-order"),
                blocking_reason=blocking_reason,
            )
        except Exception as exc:  # defensive boundary around risk facts and Gate
            authorization = None
            rejection_reason = f"risk-engine-error:{type(exc).__name__}"
        else:
            rejection_reason = authorization.reason
        if authorization is not None and authorization.placement is not None:
            self._audit(
                "risk.decision",
                {
                    "accepted": authorization.accepted,
                    "reason": authorization.reason,
                    "decision": contract_to_dict(
                        authorization.placement.decision
                    ),
                },
                now=now,
            )
        if authorization is None or not authorization.accepted:
            view = self._record(
                cid,
                eid,
                intent,
                OrderStatus.REJECTED,
                now,
                reject_reason=rejection_reason or "risk-rejected",
            )
            self._emit(view, "REJECTED", now, view.reject_reason)
            return self._ticket(view)

        if authorization.approved_quantity is not None:
            approved_quantity = max(float(authorization.approved_quantity), 0.0)
            if approved_quantity < float(intent.quantity or 0.0) - 1e-12:
                intent = replace(intent, quantity=approved_quantity)
                payload = intent_to_futures_payload(intent, symbol_fallback=self._symbol)

        command = OrderCommand(
            command_id=f"venue-command-{len(self.commands) + 1}",
            engine_order_id=eid,
            client_order_id=cid,
            intent=intent,
            approval=GateApprovalIdentity.from_authorization(authorization),
            submitted_at=now,
            sequence=len(self.commands) + 1,
        )
        self._submit_command(command)
        self.commands.append(command)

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
            submit_kwargs: dict[str, Any] = {}
            if self._live_confirmation is not None:
                submit_kwargs.update(
                    live_confirmation=self._live_confirmation,
                    reference_price=reference_price,
                )
            if self._backend is ExecutionBackend.LIVE:
                submit_kwargs["risk_approval"] = authorization
            response = self._adapter.place_order(payload, **submit_kwargs)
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
            error_type = type(exc).__name__
            view.reject_reason = f"submission-result-unknown:{error_type}"
            audit["status"] = OrderStatus.UNKNOWN.value
            audit["error"] = error_type
            self._emit(view, "UNKNOWN", now, view.reject_reason)
            return self._ticket(view)

    def _resolve_close_quantity(self, intent: OrderIntent) -> OrderIntent:
        if not intent.close_position or intent.quantity is not None:
            return intent
        quantity = 0.0
        target_side = str(intent.position_side or "BOTH").upper()
        for position in self._risk_positions:
            if str(position.symbol).upper() != self._symbol:
                continue
            position_side = str(position.position_side or "BOTH").upper()
            if target_side != "BOTH" and position_side != target_side:
                continue
            position_quantity = float(position.qty)
            if intent.side == "SELL" and position_quantity > 0:
                quantity += position_quantity
            elif intent.side == "BUY" and position_quantity < 0:
                quantity += abs(position_quantity)
        if quantity <= 0:
            raise ValueError("no-position-to-close")
        return replace(intent, quantity=quantity)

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
            view.reject_reason = f"cancel-result-unknown:{type(exc).__name__}"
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
                view.reject_reason = (
                    "emergency-cancel-result-unknown:"
                    f"{type(exc).__name__}"
                )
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

    def snapshot_state(self) -> dict[str, Any]:
        """Return strict-JSON-compatible live order and reconciliation state."""
        return {
            "version": 1,
            "symbol": self._symbol,
            "backend": self._backend.value,
            "dryRun": self._dry_run,
            "idCounters": {
                "engine": self._eids.snapshot(),
                "client": self._cids.snapshot(),
                "fill": self._fids.snapshot(),
            },
            "orders": [_snapshot_order_view(view) for view in self._orders.values()],
            "events": [_snapshot_order_event(event) for event in self.events],
            "fills": [asdict(fill) for fill in self._fills],
            "submitted": [dict(item) for item in self.submitted],
            "venueToClient": dict(sorted(self._venue_to_client.items())),
            "venueUpdateTimes": dict(sorted(self._venue_update_times.items())),
            "seenTradeKeys": sorted(self._seen_trade_keys),
            "reportedAnomalies": [list(item) for item in sorted(self._reported_anomalies)],
            "canonicalSequence": self._canonical_sequence,
            "commands": [_snapshot_order_command(item) for item in self.commands],
            "approvalConsumer": self._approval_consumer.snapshot(),
            "leverageBySymbol": dict(sorted(self._leverage_by_symbol.items())),
            "marginModeBySymbol": dict(sorted(self._margin_mode_by_symbol.items())),
            "configUpdatedAt": dict(sorted(self._config_updated_at.items())),
            "riskSnapshotQuantities": dict(sorted(self._risk_snapshot_quantities.items())),
            "unabsorbedExecutionEndpoints": dict(
                sorted(self._unabsorbed_execution_endpoints.items())
            ),
            "riskSnapshotObservedAtMs": self._risk_snapshot_observed_at_ms,
            "killSwitchActive": self._kill_switch_active,
            "killSwitchReason": self._kill_switch_reason,
            "risk": self._risk_controller.checkpoint_state(),
        }

    def restore_state(self, snapshot: Mapping[str, Any]) -> None:
        """Restore local state and lock new risk until the venue is reconciled."""
        state = dict(snapshot)
        identity = (
            state.get("version"),
            state.get("symbol"),
            state.get("backend"),
            state.get("dryRun"),
        )
        expected = (1, self._symbol, self._backend.value, self._dry_run)
        if identity != expected:
            raise ValueError("live order checkpoint identity differs from this session")
        counters = state.get("idCounters")
        rows = state.get("orders")
        if not isinstance(counters, Mapping) or not isinstance(rows, list):
            raise ValueError("invalid live order checkpoint")

        self._orders.clear()
        for row in rows:
            view = _restore_order_view(row)
            if view.client_order_id in self._orders:
                raise ValueError("duplicate client order id in live checkpoint")
            self._orders[view.client_order_id] = view
        self.events.clear()
        self.events.extend(
            _restore_order_event(row) for row in state.get("events") or []
        )
        self._fills.clear()
        self._fills.extend(FillView(**dict(row)) for row in state.get("fills") or [])
        self._fills_by_client_id.clear()
        for fill in self._fills:
            self._fills_by_client_id.setdefault(fill.client_order_id, []).append(fill)
        self.submitted.clear()
        self.submitted.extend(dict(item) for item in state.get("submitted") or [])
        self._venue_to_client = {
            str(key): str(value)
            for key, value in dict(state.get("venueToClient") or {}).items()
        }
        self._venue_update_times = {
            str(key): int(value)
            for key, value in dict(state.get("venueUpdateTimes") or {}).items()
        }
        self._seen_trade_keys = {
            str(item) for item in state.get("seenTradeKeys") or []
        }
        self._reported_anomalies = {
            (str(item[0]), str(item[1]))
            for item in state.get("reportedAnomalies") or []
        }
        self._canonical_sequence = int(state.get(
            "canonicalSequence",
            max(
                [
                    *(event.sequence for event in self.events),
                    *(fill.sequence for fill in self._fills),
                    0,
                ]
            ),
        ))
        self.commands.clear()
        self.commands.extend(
            _restore_order_command(item)
            for item in state.get("commands") or []
        )
        self._approval_consumer = GateApprovalConsumer()
        approval_state = state.get("approvalConsumer")
        if approval_state is not None:
            if not isinstance(approval_state, Mapping):
                raise ValueError("invalid live Gate approval checkpoint")
            self._approval_consumer.restore(approval_state)
        else:
            for command in self.commands:
                self._approval_consumer.consume(command)
        self._leverage_by_symbol = {
            str(key).upper(): float(value)
            for key, value in dict(state.get("leverageBySymbol") or {}).items()
        }
        self._margin_mode_by_symbol = {
            str(key).upper(): str(value)
            for key, value in dict(state.get("marginModeBySymbol") or {}).items()
        }
        self._config_updated_at = {
            str(key).upper(): int(value)
            for key, value in dict(state.get("configUpdatedAt") or {}).items()
        }
        self._risk_snapshot_quantities = {
            str(key).upper(): float(value)
            for key, value in dict(state.get("riskSnapshotQuantities") or {}).items()
        }
        self._unabsorbed_execution_endpoints = {
            str(key).upper(): float(value)
            for key, value in dict(
                state.get("unabsorbedExecutionEndpoints") or {}
            ).items()
        }
        observed = state.get("riskSnapshotObservedAtMs")
        self._risk_snapshot_observed_at_ms = (
            None if observed is None else int(observed)
        )
        self._kill_switch_active = bool(state.get("killSwitchActive", False))
        self._kill_switch_reason = str(state.get("killSwitchReason") or "")
        risk = state.get("risk")
        if not isinstance(risk, Mapping):
            raise ValueError("live checkpoint is missing canonical risk state")
        self._risk_controller.restore_state(risk)
        self._eids.restore(int(counters.get("engine", 0)))
        self._cids.restore(int(counters.get("client", 0)))
        self._fids.restore(int(counters.get("fill", 0)))
        self._risk_account = None
        self._risk_positions = []
        self._restart_reconcile_required = True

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

    def reconcile_user_stream_event(
        self,
        *,
        order: Mapping[str, Any] | None,
        trades: list[dict[str, Any]],
        now: int,
    ) -> dict[str, int]:
        """Merge one incremental stream event without treating it as a snapshot."""
        updated = 0
        if order is not None:
            row = dict(order)
            venue_id = _dict_value(row, "orderId", "order_id")
            client_id = _dict_value(row, "clientOrderId", "client_order_id")
            known_client = (
                self._venue_to_client.get(str(venue_id))
                if venue_id is not None
                else None
            )
            if known_client is None and client_id not in {None, ""}:
                candidate = str(client_id)
                known_client = candidate if candidate in self._orders else None
            if known_client is None:
                if venue_id is None and client_id in {None, ""}:
                    raise ValueError(
                        "user-stream order requires a venue or client order id"
                    )
                self._adopt_venue_open_order(row, now)
                updated = 1
            else:
                view = self._orders.get(known_client)
                if view is not None and self._apply_venue_order(view, row, now):
                    updated = 1

        unmatched_trades = 0
        for trade in trades:
            venue_id = _dict_value(trade, "orderId", "order_id")
            if venue_id is None or str(venue_id) not in self._venue_to_client:
                unmatched_trades += 1
        new_fills = self._reconcile_fills(trades, now)
        unresolved = sum(
            view.status is OrderStatus.UNKNOWN for view in self._orders.values()
        )
        return {
            "updatedOrders": updated,
            "newFills": new_fills,
            "unresolvedOrders": unresolved,
            "unmatchedTrades": unmatched_trades,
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
        self._risk_controller.register_external_order(
            engine_order_id=view.engine_order_id,
            client_order_id=view.client_order_id,
            venue_order_id=view.venue_order_id,
            symbol=view.symbol,
            side=OrderSide(view.side),
            status=OrderLifecycleStatus(view.status.value),
            quantity=decimal_from_number(view.orig_qty),
            filled_quantity=decimal_from_number(view.executed_qty),
            reduce_only=view.reduce_only or view.close_position,
            occurred_at_ms=_risk_time_ms(now),
        )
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
        self._canonical_sequence += 1
        event = OrderEvent(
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
            sequence=self._canonical_sequence,
            source_event_id=(
                f"venue:order:{view.venue_order_id or view.engine_order_id}:"
                f"{self._canonical_sequence}"
            ),
            backend_timestamp=now,
        )
        self._record_execution_event(event)
        self.events.append(event)
        self._audit("order.lifecycle", event.to_dict(), now=now)
        self._record_risk_state(view, now, reconciliation_id="live-runtime")

    def _audit(
        self,
        event_type: str,
        payload: Mapping[str, Any],
        *,
        now: int,
        source_sequence: int | None = None,
    ) -> None:
        if self._audit_sink is None:
            return
        self._audit_sink(
            event_type,
            payload,
            event_time_ns=_risk_time_ms(now) * 1_000_000,
            source_sequence=source_sequence,
        )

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

    def _live_blocking_reason(
        self,
        intent: OrderIntent,
        *,
        reference_price: float | None,
        configured_leverage: float,
    ) -> str:
        if intent.reduce_only or intent.close_position:
            return ""
        if self._kill_switch_active:
            return "kill-switch-active"
        if self._restart_reconcile_required:
            return "restart-reconcile-required"
        if self._external_blocking_reason:
            return self._external_blocking_reason
        if self._require_snapshot and self._risk_account is None:
            return "risk-snapshot-unavailable"
        if not is_positive_finite(configured_leverage):
            return "invalid-leverage"
        if (
            intent.leverage is not None
            and abs(float(intent.leverage) - configured_leverage) > 1e-12
        ):
            return "leverage-mismatch"
        price = notional_reference_price(intent, reference_price)
        if not is_positive_finite(price):
            if self._require_reference_price:
                return "reference-price-unavailable"
            return ""
        if self._max_position_fraction is None and self._max_total_exposure is None:
            return ""
        account = self._risk_account
        if account is None or not is_positive_finite(account.equity):
            return "risk-snapshot-unavailable"
        quantities: dict[str, float] = {}
        marks: dict[str, float] = {}
        for position in self._risk_positions:
            symbol = str(position.symbol).upper()
            quantities[symbol] = quantities.get(symbol, 0.0) + float(position.qty)
            mark = position.mark_price or position.entry_price
            if is_positive_finite(mark):
                marks[symbol] = float(mark)
        marks[self._symbol] = max(
            marks.get(self._symbol, 0.0),
            float(reference_price or 0.0),
            float(price),
        )
        pending: dict[str, list[float]] = {}
        for order in self.open_orders():
            if order.reduce_only or order.close_position:
                continue
            remaining = max(float(order.orig_qty) - float(order.executed_qty), 0.0)
            delta = remaining if order.side == "BUY" else -remaining
            pending.setdefault(str(order.symbol).upper(), []).append(delta)
        candidate = float(intent.quantity) * (1.0 if intent.side == "BUY" else -1.0)
        pending.setdefault(self._symbol, []).append(candidate)
        if any(symbol not in marks for symbol in set(quantities) | set(pending)):
            return "mark-price-unavailable"
        notionals = _worst_case_notionals(quantities, pending, marks)
        equity = float(account.equity)
        if (
            self._max_position_fraction is not None
            and notionals.get(self._symbol, 0.0)
            > equity * self._max_position_fraction + 1e-12
        ):
            return "max-position-fraction-exceeded"
        if (
            self._max_total_exposure is not None
            and sum(notionals.values())
            > equity * self._max_total_exposure + 1e-12
        ):
            return "max-total-exposure-exceeded"
        return ""

    def _runtime_risk_facts(self, *, now: int) -> RuntimeRiskFacts:
        now_ms = _risk_time_ms(now)
        latest_snapshot = self._risk_controller.latest_snapshot
        if latest_snapshot is not None:
            now_ms = max(now_ms, latest_snapshot.generated_at_ms)
        account = self._risk_account
        observed_at_ms = self._risk_snapshot_observed_at_ms or now_ms
        if account is None:
            account_facts = RuntimeRiskAccountFacts(
                equity=positive_limit(None),
                wallet_balance=positive_limit(None),
                available_balance=positive_limit(None),
                initial_margin=Decimal(0),
                maintenance_margin=Decimal(0),
                updated_at_ms=observed_at_ms,
                reconciled=not self._require_snapshot,
            )
        else:
            account_facts = RuntimeRiskAccountFacts(
                equity=decimal_from_number(account.equity),
                wallet_balance=decimal_from_number(account.wallet_balance),
                available_balance=decimal_from_number(account.available_balance),
                initial_margin=decimal_from_number(max(account.initial_margin, 0.0)),
                maintenance_margin=decimal_from_number(max(account.maint_margin, 0.0)),
                updated_at_ms=observed_at_ms,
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
                updated_at_ms=(
                    _risk_time_ms(item.updated_at)
                    if item.updated_at
                    else observed_at_ms
                ),
            )
            for item in self._risk_positions
        )
        return RuntimeRiskFacts(
            account=account_facts,
            positions=positions,
            event_time_ms=now_ms,
        )

    def _risk_trading_rules(self) -> InstrumentTradingRules:
        if self._trading_rules is None:
            raise RuntimeError("venue trading rules are unavailable")
        return self._trading_rules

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
                position_side=view.position_side,
                venue_trade_id=key,
            )
            self._canonical_sequence += 1
            fill.sequence = self._canonical_sequence
            fill.source_event_id = f"venue:fill:{key}"
            fill.liquidity_role = "maker" if fill.is_maker else "taker"
            fill.backend_timestamp = fill_time
            self._record_execution_event(fill)
            self._audit("venue.fill", fill.to_dict(), now=fill_time)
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


def _worst_case_notionals(
    quantities: dict[str, float],
    pending: dict[str, list[float]],
    marks: dict[str, float],
) -> dict[str, float]:
    result: dict[str, float] = {}
    for symbol in set(quantities) | set(pending):
        current = quantities.get(symbol, 0.0)
        deltas = pending.get(symbol, ())
        lower = current + sum(min(delta, 0.0) for delta in deltas)
        upper = current + sum(max(delta, 0.0) for delta in deltas)
        result[symbol] = max(abs(lower), abs(upper)) * marks[symbol]
    return result


def _snapshot_order_view(view: OrderView) -> dict[str, Any]:
    state = asdict(view)
    state["status"] = view.status.value
    return state


def _restore_order_view(snapshot: Any) -> OrderView:
    state = dict(snapshot)
    state["status"] = OrderStatus(str(state["status"]))
    return OrderView(**state)


def _snapshot_order_event(event: OrderEvent) -> dict[str, Any]:
    state = asdict(event)
    state["status"] = event.status.value
    state["order_view"] = (
        None if event.order_view is None else _snapshot_order_view(event.order_view)
    )
    return state


def _restore_order_event(snapshot: Any) -> OrderEvent:
    state = dict(snapshot)
    state["status"] = OrderStatus(str(state["status"]))
    if state.get("order_view") is not None:
        state["order_view"] = _restore_order_view(state["order_view"])
    return OrderEvent(**state)


def _snapshot_order_command(command: OrderCommand) -> dict[str, Any]:
    return {
        "commandId": command.command_id,
        "engineOrderId": command.engine_order_id,
        "clientOrderId": command.client_order_id,
        "intent": asdict(command.intent),
        "approval": {
            "decisionId": command.approval.decision_id,
            "engineOrderId": command.approval.engine_order_id,
            "intentId": command.approval.intent_id,
            "approvedQuantity": str(command.approval.approved_quantity),
        },
        "submittedAt": command.submitted_at,
        "sequence": command.sequence,
    }


def _restore_order_command(value: Any) -> OrderCommand:
    row = dict(value)
    approval = dict(row["approval"])
    return OrderCommand(
        command_id=str(row["commandId"]),
        engine_order_id=str(row["engineOrderId"]),
        client_order_id=str(row["clientOrderId"]),
        intent=OrderIntent(**dict(row["intent"])),
        approval=GateApprovalIdentity(
            decision_id=str(approval["decisionId"]),
            engine_order_id=str(approval["engineOrderId"]),
            intent_id=str(approval["intentId"]),
            approved_quantity=Decimal(str(approval["approvedQuantity"])),
        ),
        submitted_at=int(row["submittedAt"]),
        sequence=int(row["sequence"]),
    )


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
