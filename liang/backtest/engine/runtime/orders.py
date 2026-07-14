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

from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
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

from ..broker import Broker, Side
from ..futures.position import FuturesAccount
from .contracts import OrderGatewayLike
from .drivers import (
    ExecutionDriver,
    GateApprovalConsumer,
    GateApprovalIdentity,
    OrderCommand,
)
from .execution import BacktestExecutionEngine
from .guardrails import causal_earliest_match_index, safe_match_decision
from .latency import BarLatencyEngine, LatencyEngine
from .matching import (
    BarLiquidityBudget,
    BarMatcher,
    MatchDecision,
    MatchOutcome,
    MatchingStrategy,
)
from .risk_gate import (
    RuntimeRiskAccountFacts,
    RuntimeRiskFacts,
    RuntimeRiskGateController,
    RuntimeRiskLimits,
    RuntimeRiskPositionFacts,
    RuntimeRiskStrategySpec,
    decimal_from_number,
    positive_limit,
)
from .types import (
    FillView,
    OrderEstimate,
    OrderEvent,
    OrderIdGenerator,
    OrderIntent,
    OrderStatus,
    OrderTicket,
    OrderView,
    PositionConfigView,
    normalize_order_intent,
    order_ticket_accepted,
    snapshot_order_view,
)
from .validation import (
    BAR_ORDER_CAPABILITIES,
    is_positive_finite,
    notional_reference_price,
    validate_order_intent,
)


class _LiveOrder:
    """Mutable gateway record: the public view + the originating intent."""

    __slots__ = (
        "view",
        "intent",
        "strategy_id",
        "earliest_match_index",
        "accepted_at",
        "sequence_id",
    )

    def __init__(self, view: OrderView, intent: OrderIntent, strategy_id: str) -> None:
        self.view = view
        self.intent = intent
        self.strategy_id = strategy_id
        self.earliest_match_index = 0  # first bar eligible for matching (latency)
        self.accepted_at = 0
        self.sequence_id = 0


@dataclass(frozen=True, slots=True)
class OrderAuthorization:
    accepted: bool
    reason: str = ""
    approved_quantity: float | None = None
    canonical_decision: object | None = None
    canonical_authorization: object | None = None


class BacktestOrderGateway(OrderGatewayLike):
    """Deterministic multi-symbol order book and bar matcher."""

    def __init__(self, symbol: str, account: FuturesAccount, leverage: float,
                 *, broker: Broker | Mapping[str, Broker] | None = None,
                 matcher: MatchingStrategy | None = None,
                 latency: LatencyEngine | None = None,
                 risk_controller: RuntimeRiskGateController | None = None,
                 risk_limits: RuntimeRiskLimits | None = None,
                 allow_short: bool = True,
                 require_reference_price: bool = False,
                 strategy_id: str = "runtime-strategy",
                 risk_mode: RiskMode = RiskMode.GUARDRAIL_ONLY,
                 clip_policy: ClipPolicy = ClipPolicy.ALL_OR_NONE,
                 risk_strategies: Sequence[RuntimeRiskStrategySpec] = ()) -> None:
        self._symbol = str(symbol).upper()
        self._account = account
        self._leverage = leverage if leverage > 0 else 1.0
        self._leverage_by_symbol: dict[str, float] = {}
        self._config_updated_at: dict[str, int] = {}
        self._broker = broker                          # stored so estimate() can dry-run
        self._allowed_symbols = frozenset(
            str(item).upper() for item in broker
        ) if isinstance(broker, Mapping) else frozenset({self._symbol})
        self._active_symbols: frozenset[str] | None = None
        self._matcher = matcher if matcher is not None else BarMatcher()
        self._latency = latency if latency is not None else BarLatencyEngine()
        self._allow_short = bool(allow_short)
        self._require_reference_price = bool(require_reference_price)
        initial_equity = max(decimal_from_number(account.initial_capital), Decimal("0.00000001"))
        symbol_cap = positive_limit(
            initial_equity * decimal_from_number(account.max_position_fraction)
        )
        account_cap = positive_limit(
            initial_equity * decimal_from_number(account.max_total_exposure)
        )
        configured_limits = risk_limits or RuntimeRiskLimits(
            max_leverage=Decimal("125"),
            max_open_orders=1_000_000,
            max_order_notional=positive_limit(None),
            max_symbol_notional=symbol_cap,
            max_account_notional=account_cap,
            dynamic_account_budget=account_cap,
            dynamic_strategy_budget=account_cap,
            dynamic_symbol_budget=symbol_cap,
        )
        self._risk_controller = risk_controller or RuntimeRiskGateController(
            backend=ExecutionBackend.BAR,
            symbols=tuple(sorted(self._allowed_symbols)),
            strategy_id=strategy_id,
            risk_mode=risk_mode,
            clip_policy=clip_policy,
            strategies=risk_strategies,
            limits=configured_limits,
        )
        self._default_strategy_id = strategy_id
        self.risk_context = self._risk_controller.context_for(strategy_id)
        self._eids = OrderIdGenerator("eng")           # engine ids (internal primary key)
        self._cids = OrderIdGenerator("rt")            # client-order-ids (sent to a venue)
        self._fids = OrderIdGenerator("fill")          # fill ids
        self._orders: dict[str, _LiveOrder] = {}       # keyed by engine_order_id
        self._active_orders: dict[str, _LiveOrder] = {}
        self._active_orders_by_symbol: dict[str, dict[str, _LiveOrder]] = {}
        self._cid_index: dict[str, str] = {}           # client_order_id -> engine_order_id
        self._fills_by_client_id: dict[str, list[FillView]] = {}
        self._bar_index = 0
        self._mark_prices: dict[str, float] = {}
        self._order_sequence = 0
        self._canonical_sequence = 0
        self._approval_consumer = GateApprovalConsumer()
        self._execution_driver: ExecutionDriver | None = None
        self.commands: list[OrderCommand] = []
        self.events: list[OrderEvent] = []
        self.order_records: list[dict[str, Any]] = []
        self.fill_records: list[FillView] = []
        self.markers: list[dict[str, Any]] = []
        self._executions: dict[str, BacktestExecutionEngine] = {}
        self._execution = self._execution_for(self._symbol)
        for configured_strategy_id in self._risk_controller.strategy_specs:
            self._risk_controller.context_for(configured_strategy_id).bind_preview(
                lambda intent, selected=configured_strategy_id: self._preview_risk(
                    intent,
                    strategy_id=selected,
                )
            )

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

    def _execution_for(self, symbol: str) -> BacktestExecutionEngine:
        normalized = str(symbol).upper()
        execution = self._executions.get(normalized)
        if execution is None:
            execution = BacktestExecutionEngine(
                normalized, self._account, self.leverage_for(normalized), self._fids
            )
            execution.order_records = self.order_records
            execution.fill_records = self.fill_records
            execution.markers = self.markers
            self._executions[normalized] = execution
        return execution

    def leverage_for(self, symbol: str) -> float:
        normalized = str(symbol).upper()
        return self._leverage_by_symbol.get(
            normalized,
            self._account.leverage_for(
                normalized if self._account.multi_symbol_mode else None
            ),
        )

    def position_config(self, symbol: str) -> PositionConfigView:
        normalized = str(symbol).upper()
        return PositionConfigView(
            symbol=normalized,
            leverage=self.leverage_for(normalized),
            margin_mode=self._account.margin_mode,
            updated_at=self._config_updated_at.get(normalized, 0),
        )

    def set_leverage(
        self,
        symbol: str,
        leverage: float,
        *,
        now: int,
    ) -> PositionConfigView:
        normalized = str(symbol).upper()
        value = float(leverage)
        if not value.is_integer() or not 1 <= value <= 125:
            raise ValueError("leverage must be a whole number between 1 and 125")
        if normalized not in self._allowed_symbols:
            raise ValueError(f"symbol is outside the runtime universe: {normalized}")
        mark = self._mark_prices.get(normalized)
        position = self._account.get_position(
            normalized if self._account.multi_symbol_mode else None
        )
        if position is not None:
            margin_price = float(mark or position.entry_price)
            proposed_margin = position.notional(margin_price) / value
            position_margin = sum(
                item.initial_margin for item in self._account.positions.values()
            ) - position.initial_margin + proposed_margin
            try:
                equity = self._account.equity(self._mark_prices)
            except (KeyError, TypeError, ValueError):
                equity = self._account.wallet_balance + position.unrealized_pnl(
                    margin_price
                )
            if position_margin + self.reserved_margin() > equity + 1e-12:
                raise ValueError(
                    "leverage change would exceed available account margin"
                )
        self._account.set_leverage(
            value,
            symbol=(normalized if self._account.multi_symbol_mode else None),
            mark_price=mark,
        )
        self._leverage_by_symbol[normalized] = value
        self._config_updated_at[normalized] = int(now)
        execution = self._executions.get(normalized)
        if execution is not None:
            execution.set_leverage(value)
        return self.position_config(normalized)

    # --- strategy-facing API --------------------------------------------
    def next_client_order_id(self) -> str:
        return self._cids.next()

    def place(
        self,
        intent: OrderIntent,
        *,
        now: int,
        reference_price: float | None = None,
        _strategy_id: str | None = None,
    ) -> OrderTicket:
        """Register a new order and return a tracking ticket (not a fill).

        The order is matched at the next bar's open; its final state is read back
        via ``get(client_order_id)`` / the event stream, never inferred from the
        ticket. All three ids are assigned here (venue id stays ``None`` in a
        backtest).
        """
        intent = normalize_order_intent(intent, symbol_fallback=self._symbol)
        if intent.quantity is not None:
            broker = self._broker_for(intent.symbol or self._symbol)
            if broker is not None:
                intent = replace(
                    intent,
                    quantity=max(
                        broker.rules.floor_quantity(float(intent.quantity)),
                        0.0,
                    ),
                )
        if intent.leverage is None:
            intent = replace(intent, leverage=self.leverage_for(intent.symbol))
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
            activation_price=intent.activation_price,
            callback_rate=intent.callback_rate,
            reduce_only=intent.reduce_only,
            close_position=intent.close_position,
            position_side=intent.position_side,
            engine_order_id=eid,
            created_at=now,
            updated_at=now,
            tags=list(intent.tags),
        )
        selected_strategy = self._default_strategy_id if _strategy_id is None else _strategy_id
        self._risk_controller.context_for(selected_strategy)
        live = _LiveOrder(view, intent, selected_strategy)
        if cid in self._cid_index:
            self._reject(live, now, "duplicate-client-order-id")
            return self._ticket(live)
        self._orders[eid] = live
        self._active_orders[eid] = live
        self._active_orders_by_symbol.setdefault(view.symbol, {})[eid] = live
        self._cid_index[cid] = eid
        self._emit(live, "SUBMITTED", OrderStatus.SUBMITTING, now, reason="place")
        decision = self._risk_decision(intent, reference_price, live)
        if not decision.accepted:
            self._reject(live, now, decision.reason)
            return self._ticket(live)
        if decision.approved_quantity is not None:
            approved_quantity = max(float(decision.approved_quantity), 0.0)
            if approved_quantity < live.view.orig_qty - 1e-12:
                intent = replace(intent, quantity=approved_quantity)
                live.intent = intent
                live.view.orig_qty = approved_quantity
        approval = GateApprovalIdentity.from_authorization(
            decision.canonical_authorization
        )
        command = OrderCommand(
            command_id=f"bar-command-{len(self.commands) + 1}",
            engine_order_id=eid,
            client_order_id=cid,
            intent=intent,
            approval=approval,
            submitted_at=now,
            sequence=len(self.commands) + 1,
        )
        self._submit_command(command)
        self.commands.append(command)
        self._initialize_trailing(live, reference_price)
        live.earliest_match_index = causal_earliest_match_index(
            self._latency,
            submitted_bar_index=self._bar_index,
            intent=intent,
        )
        self._order_sequence += 1
        live.accepted_at = now
        live.sequence_id = self._order_sequence
        # A backtest place() is synchronously accepted (no network round-trip).
        self._transition(live, OrderStatus.ACCEPTED, "ACCEPTED", now, reason="accept")
        return self._ticket(live)

    def _risk_decision(
        self,
        intent: OrderIntent,
        reference_price: float | None,
        current: _LiveOrder,
    ) -> OrderAuthorization:
        requested_symbol = str(intent.symbol or self._symbol).upper()
        if (
            self._account.multi_symbol_mode
            and requested_symbol not in self._allowed_symbols
        ):
            return OrderAuthorization(False, "symbol-not-in-universe")
        routed_symbol = (
            intent.symbol if self._account.multi_symbol_mode else self._symbol
        ) or self._symbol
        reason = validate_order_intent(
            intent,
            symbol=routed_symbol,
            capabilities=BAR_ORDER_CAPABILITIES,
        )
        if reason:
            return OrderAuthorization(False, reason)
        if (
            intent.margin_mode is not None
            and intent.margin_mode.lower() != self._account.margin_mode
        ):
            return OrderAuthorization(False, "margin-mode-mismatch")
        if abs(float(intent.leverage) - self.leverage_for(routed_symbol)) > 1e-12:
            return OrderAuthorization(False, "leverage-mismatch")
        try:
            if reference_price is not None:
                self._mark_prices[str(routed_symbol).upper()] = float(reference_price)
            gate_price = notional_reference_price(intent, reference_price)
            has_gate_price = is_positive_finite(gate_price)
            if not has_gate_price:
                gate_price = 1.0
            blocking_reason = self._runtime_blocking_reason(
                intent,
                symbol=str(routed_symbol).upper(),
                reference_price=(float(gate_price) if has_gate_price else None),
                exclude_engine_id=current.view.engine_order_id,
            )
            if (
                not has_gate_price
                and self._require_reference_price
                and not blocking_reason
            ):
                blocking_reason = "reference-price-unavailable"
            runtime_facts = self._runtime_risk_facts(now=current.view.updated_at)
            controller_decision = self._risk_controller.authorize(
                engine_order_id=current.view.engine_order_id,
                client_order_id=current.view.client_order_id,
                symbol=str(routed_symbol).upper(),
                side=OrderSide(intent.side),
                position_side=PositionSide(intent.position_side),
                quantity=decimal_from_number(intent.quantity),
                reference_price=decimal_from_number(gate_price),
                leverage=decimal_from_number(intent.leverage),
                reduce_only=bool(intent.reduce_only or intent.close_position),
                liquidity_quantity_limit=decimal_from_number(intent.quantity),
                trading_rules=self._risk_trading_rules(
                    str(routed_symbol).upper(),
                    enforce_min_notional=has_gate_price,
                ),
                facts=runtime_facts,
                audit_reason=(intent.tags[0] if intent.tags else "runtime-order"),
                blocking_reason=blocking_reason,
                strategy_id=current.strategy_id,
            )
            decision = OrderAuthorization(
                controller_decision.accepted,
                controller_decision.reason,
                approved_quantity=float(controller_decision.approved_quantity),
                canonical_decision=controller_decision.decision,
                canonical_authorization=controller_decision,
            )
        except Exception as exc:
            return OrderAuthorization(False, f"risk-engine-error:{type(exc).__name__}")
        if decision.accepted:
            return decision
        return OrderAuthorization(False, decision.reason or "risk-rejected")

    def _runtime_blocking_reason(
        self,
        intent: OrderIntent,
        *,
        symbol: str,
        reference_price: float | None,
        exclude_engine_id: str,
    ) -> str:
        pending = self._pending_position_deltas(exclude_engine_id=exclude_engine_id)
        only_reduces = self._only_reduces_existing_exposure(
            intent,
            symbol=symbol,
            pending_position_deltas=pending,
        )
        if (
            self._active_symbols is not None
            and symbol not in self._active_symbols
            and not only_reduces
        ):
            return "symbol-not-active"
        if not self._allow_short and intent.side == "SELL":
            position = self._account.get_position(
                symbol if self._account.multi_symbol_mode else None
            )
            available = float(position.quantity) if position is not None else 0.0
            available += sum(
                min(float(delta), 0.0)
                for delta in pending.get(symbol, ())
            )
            if float(intent.quantity) > available + 1e-12:
                return "spot-short-not-allowed"
        if only_reduces or reference_price is None:
            return ""
        current = self._account.get_position(
            symbol if self._account.multi_symbol_mode else None
        )
        baseline = float(current.quantity) if current is not None else 0.0
        deltas = tuple(pending.get(symbol, ()))
        candidate = float(intent.quantity) * (1.0 if intent.side == "BUY" else -1.0)
        lower = baseline + sum(min(float(delta), 0.0) for delta in (*deltas, candidate))
        upper = baseline + sum(max(float(delta), 0.0) for delta in (*deltas, candidate))
        projected_notional = max(abs(lower), abs(upper)) * reference_price
        if (
            self._account.multi_symbol_mode
            and self._account.maintenance_model_enabled
            and not self._account.maintenance_brackets_for(symbol)
        ):
            return "maintenance-brackets-unavailable"
        maximum_leverage = self._account.max_initial_leverage(
            projected_notional,
            symbol,
        )
        leverage = float(intent.leverage or self.leverage_for(symbol))
        if maximum_leverage is not None and leverage > maximum_leverage + 1e-12:
            return "leverage-bracket-exceeded"
        return ""

    def _only_reduces_existing_exposure(
        self,
        intent: OrderIntent,
        *,
        symbol: str,
        pending_position_deltas: Mapping[str, Sequence[float]],
    ) -> bool:
        if intent.reduce_only or intent.close_position:
            return True
        position = self._account.get_position(
            symbol if self._account.multi_symbol_mode else None
        )
        baseline = float(position.quantity) if position is not None else 0.0
        baseline += sum(float(delta) for delta in pending_position_deltas.get(symbol, ()))
        quantity = float(intent.quantity or 0.0)
        delta = quantity if intent.side == "BUY" else -quantity
        return (
            abs(baseline) > 1e-12
            and baseline * delta < 0
            and abs(delta) <= abs(baseline) + 1e-12
        )

    def _preview_risk(self, value: Any, *, strategy_id: str):
        intent = normalize_order_intent(value, symbol_fallback=self._symbol)
        symbol = str(intent.symbol or self._symbol).upper()
        quantity = decimal_from_number(intent.quantity)
        leverage = decimal_from_number(
            intent.leverage if intent.leverage is not None else self.leverage_for(symbol)
        )
        reference = notional_reference_price(intent, self._mark_prices.get(symbol))
        has_reference = is_positive_finite(reference)
        if not has_reference:
            reference = 1.0
        now_ms = (
            self._risk_controller.latest_snapshot.generated_at_ms
            if self._risk_controller.latest_snapshot is not None
            else 0
        )
        return self._risk_controller.preview(
            engine_order_id=f"runtime-preview-bar:{strategy_id}",
            symbol=symbol,
            side=OrderSide(intent.side),
            position_side=PositionSide(intent.position_side),
            quantity=quantity,
            reference_price=decimal_from_number(reference),
            leverage=leverage,
            reduce_only=bool(intent.reduce_only or intent.close_position),
            liquidity_quantity_limit=quantity,
            trading_rules=self._risk_trading_rules(
                symbol,
                enforce_min_notional=has_reference,
            ),
            facts=self._runtime_risk_facts(now=now_ms),
            strategy_id=strategy_id,
        )

    def _runtime_risk_facts(self, *, now: int) -> RuntimeRiskFacts:
        now_ms = _risk_time_ms(now)
        marks = dict(self._mark_prices)
        positions: list[RuntimeRiskPositionFacts] = []
        for key, position in self._account.positions.items():
            symbol = self._symbol if key == "__PRIMARY__" else str(key).upper()
            mark = marks.get(symbol, position.entry_price)
            positions.append(
                RuntimeRiskPositionFacts(
                    symbol=symbol,
                    quantity=decimal_from_number(position.quantity),
                    mark_price=positive_limit(mark, fallback=Decimal("0.00000001")),
                    updated_at_ms=now_ms,
                )
            )
            marks[symbol] = mark
        try:
            equity = self._account.equity(marks or 0.0)
        except (KeyError, TypeError, ValueError):
            equity = self._account.wallet_balance
        initial_margin = sum(
            max(float(position.initial_margin), 0.0)
            for position in self._account.positions.values()
        )
        try:
            maintenance = self._account.maint_margin(marks or 0.0)
        except (KeyError, TypeError, ValueError):
            maintenance = 0.0
        return RuntimeRiskFacts(
            account=RuntimeRiskAccountFacts(
                equity=decimal_from_number(equity),
                wallet_balance=decimal_from_number(self._account.wallet_balance),
                available_balance=decimal_from_number(max(equity - initial_margin, 0.0)),
                initial_margin=decimal_from_number(initial_margin),
                maintenance_margin=decimal_from_number(max(maintenance, 0.0)),
                updated_at_ms=now_ms,
                reconciled=True,
            ),
            positions=tuple(positions),
            event_time_ms=now_ms,
        )

    def _risk_trading_rules(
        self,
        symbol: str,
        *,
        enforce_min_notional: bool,
    ) -> InstrumentTradingRules:
        broker = self._broker_for(symbol)
        step = (
            positive_limit(broker.rules.step_size, fallback=Decimal("0.00000001"))
            if broker is not None
            else Decimal("0.00000001")
        )
        minimum_notional = (
            positive_limit(broker.rules.min_notional, fallback=Decimal("0.00000001"))
            if broker is not None and enforce_min_notional
            else Decimal("0.00000001")
        )
        return InstrumentTradingRules(
            contract_multiplier=Decimal(1),
            quantity_step=step,
            minimum_quantity=step,
            minimum_notional_amount=minimum_notional,
        )

    def _pending_position_deltas(
        self,
        *,
        exclude_engine_id: str | None,
    ) -> dict[str, list[float]]:
        """Independent signed deltas for accepted non-reduce orders.

        Keeping each order separate lets risk evaluate every reachable endpoint;
        opposite-side orders must not disappear through netting before they fill.
        """
        deltas: dict[str, list[float]] = {}
        for live in self._active_orders.values():
            if live.view.engine_order_id == exclude_engine_id:
                continue
            if live.view.reduce_only or live.view.close_position:
                continue
            remaining = max(live.view.orig_qty - live.view.executed_qty, 0.0)
            signed = remaining if live.view.side == "BUY" else -remaining
            symbol = str(live.view.symbol).upper()
            deltas.setdefault(symbol, []).append(signed)
        return deltas

    def set_mark_prices(self, marks: Mapping[str, float]) -> None:
        """Refresh the account-wide mark snapshot used by pre-order risk."""
        self._mark_prices = {
            str(symbol).upper(): float(price)
            for symbol, price in marks.items()
        }

    def refresh_risk_snapshot(self, *, now: int) -> None:
        self._risk_controller.refresh(self._runtime_risk_facts(now=now))

    def set_active_symbols(self, symbols: Collection[str]) -> None:
        """Set the risk-approved subset without changing the data universe."""
        active = frozenset(str(symbol).strip().upper() for symbol in symbols)
        unknown = sorted(active - self._allowed_symbols)
        if unknown:
            raise ValueError(
                "active symbol(s) are outside the runtime universe: "
                + ", ".join(unknown)
            )
        self._active_symbols = active

    def snapshot_state(self) -> dict[str, Any]:
        """Return the complete deterministic order-book and audit state."""
        return {
            "version": 1,
            "barIndex": self._bar_index,
            "markPrices": dict(sorted(self._mark_prices.items())),
            "leverageBySymbol": dict(sorted(self._leverage_by_symbol.items())),
            "configUpdatedAt": dict(sorted(self._config_updated_at.items())),
            "activeSymbols": (
                None
                if self._active_symbols is None
                else sorted(self._active_symbols)
            ),
            "orderSequence": self._order_sequence,
            "canonicalSequence": self._canonical_sequence,
            "idCounters": {
                "engine": self._eids.snapshot(),
                "client": self._cids.snapshot(),
                "fill": self._fids.snapshot(),
            },
            "orders": [
                {
                    "view": _snapshot_order_view_state(live.view),
                    "intent": asdict(live.intent),
                    "strategyId": live.strategy_id,
                    "earliestMatchIndex": live.earliest_match_index,
                    "acceptedAt": live.accepted_at,
                    "sequenceId": live.sequence_id,
                }
                for live in self._orders.values()
            ],
            "events": [_snapshot_order_event_state(event) for event in self.events],
            "orderRecords": [dict(item) for item in self.order_records],
            "fills": [asdict(fill) for fill in self.fill_records],
            "markers": [dict(item) for item in self.markers],
            "commands": [_snapshot_order_command(item) for item in self.commands],
            "approvalConsumer": self._approval_consumer.snapshot(),
            "risk": self._risk_controller.checkpoint_state(),
        }

    def restore_state(self, snapshot: Mapping[str, Any]) -> None:
        """Restore state into a gateway configured with the same runtime rules."""
        state = dict(snapshot)
        if state.get("version") != 1:
            raise ValueError("unsupported order gateway checkpoint version")
        counters = state.get("idCounters")
        rows = state.get("orders")
        if not isinstance(counters, Mapping) or not isinstance(rows, list):
            raise ValueError("invalid order gateway checkpoint")

        self._orders.clear()
        self._active_orders.clear()
        self._active_orders_by_symbol.clear()
        self._cid_index.clear()
        for row in rows:
            if not isinstance(row, Mapping):
                raise ValueError("invalid checkpoint order row")
            view = _restore_order_view_state(row["view"])
            live = _LiveOrder(
                view,
                OrderIntent(**dict(row["intent"])),
                str(row.get("strategyId") or self._default_strategy_id),
            )
            self._risk_controller.context_for(live.strategy_id)
            live.earliest_match_index = int(row.get("earliestMatchIndex", 0))
            live.accepted_at = int(row.get("acceptedAt", 0))
            live.sequence_id = int(row.get("sequenceId", 0))
            self._orders[view.engine_order_id] = live
            self._cid_index[view.client_order_id] = view.engine_order_id
            if view.status.is_active:
                self._active_orders[view.engine_order_id] = live
                self._active_orders_by_symbol.setdefault(view.symbol, {})[
                    view.engine_order_id
                ] = live

        self.events.clear()
        self.events.extend(
            _restore_order_event_state(row)
            for row in state.get("events") or []
        )
        self.order_records.clear()
        self.order_records.extend(
            dict(item) for item in state.get("orderRecords") or []
        )
        self.fill_records.clear()
        self.fill_records.extend(
            FillView(**dict(item)) for item in state.get("fills") or []
        )
        self.markers.clear()
        self.markers.extend(dict(item) for item in state.get("markers") or [])
        self.commands.clear()
        self.commands.extend(
            _restore_order_command(item)
            for item in state.get("commands") or []
        )
        approval_state = state.get("approvalConsumer")
        self._approval_consumer = GateApprovalConsumer()
        if approval_state is not None:
            if not isinstance(approval_state, Mapping):
                raise ValueError("invalid Gate approval checkpoint")
            self._approval_consumer.restore(approval_state)
        else:
            for command in self.commands:
                self._approval_consumer.consume(command)
        risk_state = state.get("risk")
        if risk_state is not None:
            if not isinstance(risk_state, Mapping):
                raise ValueError("invalid runtime risk checkpoint")
            self._risk_controller.restore_state(risk_state)
        self._fills_by_client_id.clear()
        for fill in self.fill_records:
            self._fills_by_client_id.setdefault(fill.client_order_id, []).append(fill)

        self._bar_index = int(state.get("barIndex", 0))
        self._mark_prices = {
            str(symbol).upper(): float(price)
            for symbol, price in dict(state.get("markPrices") or {}).items()
        }
        self._leverage_by_symbol = {
            str(symbol).upper(): float(value)
            for symbol, value in dict(state.get("leverageBySymbol") or {}).items()
        }
        self._config_updated_at = {
            str(symbol).upper(): int(value)
            for symbol, value in dict(state.get("configUpdatedAt") or {}).items()
        }
        active = state.get("activeSymbols")
        self._active_symbols = (
            None
            if active is None
            else frozenset(str(symbol).upper() for symbol in active)
        )
        if (
            self._active_symbols is not None
            and not self._active_symbols <= self._allowed_symbols
        ):
            raise ValueError("checkpoint active symbols exceed runtime universe")
        self._order_sequence = int(state.get("orderSequence", 0))
        self._canonical_sequence = int(state.get(
            "canonicalSequence",
            max(
                [
                    *(event.sequence for event in self.events),
                    *(fill.sequence for fill in self.fill_records),
                    0,
                ]
            ),
        ))
        self._eids.restore(int(counters.get("engine", 0)))
        self._cids.restore(int(counters.get("client", 0)))
        self._fids.restore(int(counters.get("fill", 0)))
        self._executions.clear()
        self._execution = self._execution_for(self._symbol)

    def _ticket(self, live: _LiveOrder) -> OrderTicket:
        v = live.view
        return OrderTicket(
            engine_order_id=v.engine_order_id, client_order_id=v.client_order_id,
            symbol=v.symbol, side=v.side, type=v.type, status=v.status,
            accepted=order_ticket_accepted(v.status),
            created_at=v.created_at, venue_order_id=v.venue_order_id,
            reject_reason=v.reject_reason,
        )

    @staticmethod
    def _initialize_trailing(
        live: _LiveOrder,
        reference_price: float | None,
    ) -> None:
        """Start an activation-less trailing order from the submission mark."""
        if live.view.type != "TRAILING_STOP_MARKET":
            return
        if live.intent.activation_price is not None:
            return
        if not is_positive_finite(reference_price):
            return
        live.view.trailing_activated = True
        live.view.trailing_watermark = float(reference_price)

    def _live_by_cid(self, client_order_id: str) -> _LiveOrder | None:
        eid = self._cid_index.get(client_order_id)
        return self._orders.get(eid) if eid is not None else None

    def for_strategy(self, strategy_id: str) -> "StrategyScopedOrderGateway":
        self._risk_controller.context_for(strategy_id)
        return StrategyScopedOrderGateway(self, strategy_id)

    def cancel(self, client_order_id: str, *, now: int) -> bool:
        live = self._live_by_cid(client_order_id)
        if live is None or not live.view.status.is_active:
            return False
        self._transition(live, OrderStatus.CANCELED, "CANCELED", now, reason="user-cancel")
        return True

    def cancel_all(self, symbol: str | None = None, *, now: int) -> int:
        target = str(symbol).upper() if symbol is not None else None
        count = 0
        for live in list(self._active_orders.values()):
            if target is not None and live.view.symbol != target:
                continue
            self._transition(live, OrderStatus.CANCELED, "CANCELED", now, reason="cancel-all")
            count += 1
        return count

    def open_orders(self, symbol: str | None = None) -> list[OrderView]:
        return sorted([
            live.view for live in self._active_orders.values()
            if symbol is None or live.view.symbol == symbol
        ], key=lambda view: (view.symbol, int(view.created_at or 0), view.engine_order_id or ""))

    def open_order_count(self, symbol: str | None = None) -> int:
        if symbol is None:
            return len(self._active_orders)
        return sum(1 for live in self._active_orders.values() if live.view.symbol == symbol)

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
        return list(self._fills_by_client_id.get(client_order_id, ()))

    def estimate(self, intent: OrderIntent, reference_price: float,
                 *, is_maker: bool = False) -> OrderEstimate:
        """Dry-run an order at ``reference_price`` — no state change, no fill booked."""
        if self._broker is None:
            raise RuntimeError("estimate() requires a broker; construct the gateway with broker=")
        intent = normalize_order_intent(intent, symbol_fallback=self._symbol)
        broker = (
            self._broker.get(intent.symbol or self._symbol)
            if isinstance(self._broker, Mapping) else self._broker
        )
        if broker is None:
            raise RuntimeError(f"estimate() has no exchange filters for {intent.symbol}")
        side: Side = intent.side
        qty = self._intended_quantity(intent)
        fill = broker.build_fill(side=side, reference_price=reference_price,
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
        total = 0.0
        for live in self._active_orders.values():
            if live.view.reduce_only or live.view.close_position:
                continue
            pos = self._account.get_position(
                live.view.symbol if self._account.multi_symbol_mode else None
            )
            pos_sign = pos.sign if pos else 0
            order_sign = 1 if live.view.side == "BUY" else -1
            if pos_sign != 0 and order_sign != pos_sign:
                continue  # closing/reducing order reserves no new margin
            if live.view.price:  # only resting limit orders have a known price
                remaining = live.view.orig_qty - live.view.executed_qty
                leverage = live.intent.leverage or self.leverage_for(live.view.symbol)
                total += (live.view.price * remaining) / leverage
        return total

    # --- runner-facing matching -----------------------------------------
    def match(
        self,
        bar: dict[str, Any],
        broker: Broker,
        index: int,
        *,
        position_index: int | None = None,
        mark_bar: dict[str, Any] | None = None,
        phase: str | None = None,
        liquidity_budget: BarLiquidityBudget | None = None,
    ) -> BarLiquidityBudget:
        """Evaluate active orders while keeping clock and ledger indices distinct.

        ``index`` is the merged runtime clock used by latency and matching.
        ``position_index`` is the symbol-local source-bar index written to the
        position/trade ledger.  They are identical in single-symbol runs.
        ``mark_bar`` is an optional mark-price OHLC used only by order types
        whose trigger contract explicitly requires it (currently trailing).
        ``phase`` lets the runner process open fills before bar-range events.
        Non-fill lifecycle outcomes are finalized during the intrabar phase.
        """
        if phase not in {None, "open", "intrabar"}:
            raise ValueError("match phase must be 'open', 'intrabar', or None")
        self._bar_index = index
        ledger_index = index if position_index is None else position_index
        now = int(bar["time"])
        bar_symbol = str(bar.get("symbol") or self._symbol).upper()
        volume = float(bar.get("volume", 0.0))
        candidates: list[tuple[_LiveOrder, MatchDecision]] = []
        active = self._active_orders_by_symbol.get(bar_symbol, {})
        for live in list(active.values()):
            if index < live.earliest_match_index:
                continue
            decision = safe_match_decision(
                self._matcher,
                view=live.view,
                intent=live.intent,
                bar=bar,
                bar_index=index,
                mark_bar=mark_bar,
            )
            if phase is not None:
                decision_phase = (
                    decision.fill_phase
                    if decision.outcome == MatchOutcome.FILL
                    else "intrabar"
                )
                # Custom matchers predate phase metadata. Treat their fills as
                # intrabar so an unclassified fill cannot bypass liquidation.
                decision_phase = decision_phase or "intrabar"
                if decision_phase != phase:
                    continue
            if decision.trailing_activated is not None:
                live.view.trailing_activated = bool(decision.trailing_activated)
            if decision.trailing_watermark is not None:
                live.view.trailing_watermark = float(decision.trailing_watermark)
            if decision.triggered:
                live.view.triggered = True
            candidates.append((live, decision))

        budget = liquidity_budget or (
            self._matcher.new_budget(bar)
            if isinstance(self._matcher, BarMatcher)
            else BarLiquidityBudget(float("inf"), float("inf"))
        )
        for live, decision in _ordered_match_candidates(candidates):
            if not live.view.status.is_active:
                continue
            outcome = decision.outcome
            if outcome == MatchOutcome.SKIP:
                continue
            if outcome == MatchOutcome.REST:
                if live.view.status == OrderStatus.ACCEPTED:
                    self._transition(live, OrderStatus.WORKING, "WORKING", now, reason="rest")
                continue
            if outcome == MatchOutcome.FILL:
                remaining = max(live.view.orig_qty - live.view.executed_qty, 0.0)
                requested = remaining if decision.fill_quantity is None else min(
                    decision.fill_quantity,
                    remaining,
                )
                bypasses_budget = (
                    isinstance(self._matcher, BarMatcher)
                    and self._matcher.bypasses_budget(live.view)
                )
                available = requested if bypasses_budget else budget.consume(requested)
                tif = (live.intent.time_in_force or "GTC").upper()
                if tif == "FOK" and available + 1e-12 < remaining:
                    if not bypasses_budget:
                        budget.refund(available)
                    self._transition(
                        live,
                        OrderStatus.EXPIRED,
                        "EXPIRED",
                        now,
                        reason="FOK-liquidity-exhausted",
                    )
                    continue
                if tif == "FOK" and not self._execution_for(
                    live.view.symbol
                ).can_execute_fully(
                    live.view,
                    broker,
                    reference_price=float(decision.fill_price),
                    quantity=remaining,
                    volume=volume,
                    is_maker=decision.is_maker,
                ):
                    if not bypasses_budget:
                        budget.refund(available)
                    self._transition(
                        live,
                        OrderStatus.EXPIRED,
                        "EXPIRED",
                        now,
                        reason="FOK-execution-unavailable",
                    )
                    continue
                if available <= 0:
                    if _expires_without_capacity(live):
                        self._transition(
                            live,
                            OrderStatus.EXPIRED,
                            "EXPIRED",
                            now,
                            reason="liquidity-exhausted",
                        )
                    elif live.view.status == OrderStatus.ACCEPTED:
                        self._transition(live, OrderStatus.WORKING, "WORKING", now, reason="rest")
                    continue
                executed = self._fill(
                    live,
                    bar,
                    broker,
                    decision.fill_price,
                    volume,
                    now,
                    ledger_index,
                    is_maker=decision.is_maker,
                    fill_quantity=available,
                )
                if not bypasses_budget:
                    budget.refund(available - executed)
                continue
            if outcome == MatchOutcome.REJECT:
                self._reject(live, now, decision.reject_reason)
                continue
            if outcome == MatchOutcome.EXPIRE:
                self._transition(live, OrderStatus.EXPIRED, "EXPIRED", now,
                                 reason=decision.reject_reason)
                continue
        return budget

    def expire_all(self, *, now: int, reason: str = "end-of-range") -> None:
        """Cancel every still-active order (end of backtest range)."""
        for live in list(self._active_orders.values()):
            self._transition(live, OrderStatus.EXPIRED, "EXPIRED", now, reason=reason)

    def force_close(self, bar: dict[str, Any], broker: Broker, reference_price: float,
                    reason: str, volume: float, index: int,
                    symbol: str | None = None, *, now: int | None = None,
                    position_index: int | None = None) -> None:
        """Engine-initiated close of the open position (end-of-range / time-exit).

        Not a strategy order — recorded as a synthetic FILLED event so the audit
        trail and marker set stay complete.
        """
        close_symbol = str(symbol or bar.get("symbol") or self._symbol).upper()
        pos = self._account.get_position(
            close_symbol if self._account.multi_symbol_mode else None
        )
        if pos is None:
            return
        now = int(bar["time"] if now is None else now)
        self._bar_index = index
        ledger_index = index if position_index is None else position_index
        order_side: Side = "SELL" if pos.sign > 0 else "BUY"
        qty = abs(pos.quantity)
        cid = self.next_client_order_id()
        eid = self._eids.next()
        synthetic = OrderView(client_order_id=cid, symbol=close_symbol, side=order_side,
                              type="MARKET", status=OrderStatus.SUBMITTING, orig_qty=qty,
                              engine_order_id=eid, created_at=now, updated_at=now, tags=[reason])
        fill_start = len(self.fill_records)
        outcome = self._execution_for(close_symbol).force_close(
            synthetic,
            broker,
            reference_price=reference_price,
            volume=volume,
            now=now,
            index=ledger_index,
            reason=reason,
        )
        self._index_new_fills(fill_start)
        if outcome.status != OrderStatus.FILLED:
            return
        synthetic.status = OrderStatus.FILLED
        self._append_order_event(OrderEvent(
            time=now, client_order_id=cid, engine_order_id=eid, event_type="FILLED",
            status=OrderStatus.FILLED, symbol=close_symbol, side=order_side, order_type="MARKET",
            price=outcome.price, quantity=outcome.quantity, reason=reason,
            order_view=snapshot_order_view(synthetic)))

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
              reference_price: float, volume: float, now: int, index: int, *,
              is_maker: bool, fill_quantity: float | None = None) -> float:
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
            return 0.0

        fill_start = len(self.fill_records)
        outcome = self._execution_for(view.symbol).execute(
            view,
            broker,
            reference_price=reference_price,
            quantity=trade_qty,
            volume=volume,
            now=now,
            index=index,
            is_maker=is_maker,
        )
        self._index_new_fills(fill_start)
        if outcome.status == OrderStatus.REJECTED:
            self._reject(live, now, outcome.reason)
            return 0.0
        self._transition(live, OrderStatus.FILLED, "FILLED", now, reason=outcome.reason,
                         price=outcome.price, qty=outcome.quantity)
        self._finalize_fill(live, now)
        return max(outcome.quantity, 0.0)

    def _index_new_fills(self, start: int) -> None:
        """Index the one or two execution legs appended by a gateway action."""
        for fill in self.fill_records[start:]:
            self._canonical_sequence += 1
            fill.sequence = self._canonical_sequence
            fill.source_event_id = (
                f"bar:fill:{fill.fill_id}:{self._canonical_sequence}"
            )
            fill.liquidity_role = "maker" if fill.is_maker else "taker"
            fill.backend_timestamp = fill.time
            self._record_execution_event(fill)
            self._fills_by_client_id.setdefault(fill.client_order_id, []).append(fill)

    def _finalize_fill(self, live: _LiveOrder, now: int) -> None:
        """After an execution leg, keep fillable remainder active as PARTIALLY_FILLED."""
        view = live.view
        if view.status != OrderStatus.FILLED:
            return
        has_remainder = view.orig_qty - view.executed_qty > 1e-12
        if has_remainder and self._can_continue_filling(view):
            self._transition(live, OrderStatus.PARTIALLY_FILLED, "PARTIAL_FILL", now,
                             reason="partial-fill")
            if (
                (live.intent.time_in_force or "GTC").upper() == "IOC"
                or (view.type or "MARKET") in {"MARKET", "STOP_MARKET", "TAKE_PROFIT_MARKET"}
            ):
                self._transition(live, OrderStatus.EXPIRED, "EXPIRED", now,
                                 reason="remainder-expired")

    def _can_continue_filling(self, view: OrderView) -> bool:
        """A remaining reduce-only order is done once there is no opposite position."""
        if not (view.reduce_only or view.close_position):
            return True
        pos = self._account.get_position(
            view.symbol if self._account.multi_symbol_mode else None
        )
        if pos is None:
            return False
        order_sign = 1 if view.side == "BUY" else -1
        return pos.sign == -order_sign

    def _reject(self, live: _LiveOrder, now: int, reason: str) -> None:
        self._transition(live, OrderStatus.REJECTED, "REJECTED", now, reason=reason)

    def _transition(self, live: _LiveOrder, status: OrderStatus, event_type: str, now: int,
                    *, reason: str, price: float | None = None, qty: float = 0.0) -> None:
        live.view.status = status
        if status.is_active:
            self._active_orders[live.view.engine_order_id] = live
            self._active_orders_by_symbol.setdefault(live.view.symbol, {})[
                live.view.engine_order_id
            ] = live
        else:
            self._active_orders.pop(live.view.engine_order_id, None)
            self._active_orders_by_symbol.get(live.view.symbol, {}).pop(
                live.view.engine_order_id, None
            )
        live.view.updated_at = now
        if reason and status in (OrderStatus.REJECTED,):
            live.view.reject_reason = reason
        self._emit(live, event_type, status, now, reason=reason, price=price, qty=qty)
        risk_status = OrderLifecycleStatus(status.value)
        risk_filled = decimal_from_number(live.view.executed_qty)
        if status is OrderStatus.FILLED and live.view.executed_qty < live.view.orig_qty - 1e-12:
            if event_type.startswith("RECONCILED_"):
                risk_filled = decimal_from_number(live.view.orig_qty)
            else:
                risk_status = OrderLifecycleStatus.PARTIALLY_FILLED
        self._risk_controller.record_order_state(
            engine_order_id=live.view.engine_order_id,
            status=risk_status,
            cumulative_filled_quantity=risk_filled,
            occurred_at_ms=_risk_time_ms(now),
            reconciliation_id="bar-runtime",
        )

    def _emit(self, live: _LiveOrder, event_type: str, status: OrderStatus, now: int,
              *, reason: str, price: float | None = None, qty: float = 0.0) -> None:
        self._append_order_event(OrderEvent(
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
            order_view=snapshot_order_view(live.view),
        ))

    def _append_order_event(self, event: OrderEvent) -> None:
        self._canonical_sequence += 1
        event.sequence = self._canonical_sequence
        event.source_event_id = (
            f"bar:order:{event.engine_order_id}:{self._canonical_sequence}"
        )
        event.backend_timestamp = event.time
        self._record_execution_event(event)
        self.events.append(event)

    @staticmethod
    def _intended_quantity(intent: OrderIntent) -> float:
        if intent.quantity is not None:
            return max(float(intent.quantity), 0.0)
        return 0.0

    def _broker_for(self, symbol: str) -> Broker | None:
        if isinstance(self._broker, Mapping):
            return self._broker.get(str(symbol).upper())
        return self._broker


class StrategyScopedOrderGateway(OrderGatewayLike):
    """Restrict one shared order book to a stable strategy identity."""

    def __init__(self, gateway: BacktestOrderGateway, strategy_id: str) -> None:
        self._gateway = gateway
        self.strategy_id = strategy_id
        self.risk_context = gateway._risk_controller.context_for(strategy_id)

    def next_client_order_id(self) -> str:
        return self._gateway.next_client_order_id()

    @property
    def events(self) -> list[OrderEvent]:
        owned_engine_ids = {
            live.view.engine_order_id
            for live in self._gateway._orders.values()
            if live.strategy_id == self.strategy_id
        }
        return [
            event for event in self._gateway.events
            if event.engine_order_id in owned_engine_ids
        ]

    @property
    def fill_records(self) -> list[FillView]:
        return self.fills()

    def place(
        self,
        intent: OrderIntent,
        *,
        now: int,
        reference_price: float | None = None,
    ) -> OrderTicket:
        return self._gateway.place(
            intent,
            now=now,
            reference_price=reference_price,
            _strategy_id=self.strategy_id,
        )

    def _owned(self, client_order_id: str) -> _LiveOrder | None:
        live = self._gateway._live_by_cid(client_order_id)
        return live if live is not None and live.strategy_id == self.strategy_id else None

    def cancel(self, client_order_id: str, *, now: int) -> bool:
        return bool(
            self._owned(client_order_id) is not None
            and self._gateway.cancel(client_order_id, now=now)
        )

    def cancel_all(self, symbol: str | None = None, *, now: int) -> int:
        target = str(symbol).upper() if symbol is not None else None
        owned = [
            live.view.client_order_id
            for live in self._gateway._active_orders.values()
            if live.strategy_id == self.strategy_id
            and (target is None or live.view.symbol == target)
        ]
        return sum(self._gateway.cancel(client_id, now=now) for client_id in owned)

    def open_orders(self, symbol: str | None = None) -> list[OrderView]:
        target = str(symbol).upper() if symbol is not None else None
        return sorted(
            (
                live.view
                for live in self._gateway._active_orders.values()
                if live.strategy_id == self.strategy_id
                and (target is None or live.view.symbol == target)
            ),
            key=lambda view: (
                view.symbol,
                int(view.created_at or 0),
                view.engine_order_id or "",
            ),
        )

    def open_order_count(self, symbol: str | None = None) -> int:
        return len(self.open_orders(symbol))

    def get(self, client_order_id: str) -> OrderView | None:
        live = self._owned(client_order_id)
        return live.view if live is not None else None

    def fills(self, client_order_id: str | None = None) -> list[FillView]:
        if client_order_id is not None:
            return (
                self._gateway.fills(client_order_id)
                if self._owned(client_order_id) is not None
                else []
            )
        owned_engine_ids = {
            live.view.engine_order_id
            for live in self._gateway._orders.values()
            if live.strategy_id == self.strategy_id
        }
        return [
            fill for fill in self._gateway.fill_records
            if fill.engine_order_id in owned_engine_ids
        ]

    def position_config(self, symbol: str) -> PositionConfigView:
        return self._gateway.position_config(symbol)

    def set_leverage(
        self,
        symbol: str,
        leverage: float,
        *,
        now: int,
    ) -> PositionConfigView:
        return self._gateway.set_leverage(symbol, leverage, now=now)

    def estimate(
        self,
        intent: OrderIntent,
        reference_price: float,
        *,
        is_maker: bool = False,
    ) -> OrderEstimate:
        return self._gateway.estimate(
            intent,
            reference_price,
            is_maker=is_maker,
        )


def _expires_without_capacity(live: _LiveOrder) -> bool:
    if (live.intent.time_in_force or "GTC").upper() in {"IOC", "FOK"}:
        return True
    return (live.view.type or "MARKET") in {
        "MARKET",
        "STOP_MARKET",
        "TAKE_PROFIT_MARKET",
        "TRAILING_STOP_MARKET",
    }


def _snapshot_order_view_state(view: OrderView) -> dict[str, Any]:
    state = asdict(view)
    state["status"] = view.status.value
    return state


def _restore_order_view_state(snapshot: Any) -> OrderView:
    state = dict(snapshot)
    state["status"] = OrderStatus(str(state["status"]))
    return OrderView(**state)


def _snapshot_order_event_state(event: OrderEvent) -> dict[str, Any]:
    return {
        "time": event.time,
        "client_order_id": event.client_order_id,
        "event_type": event.event_type,
        "status": event.status.value,
        "symbol": event.symbol,
        "side": event.side,
        "order_type": event.order_type,
        "price": event.price,
        "quantity": event.quantity,
        "reason": event.reason,
        "engine_order_id": event.engine_order_id,
        "sequence": event.sequence,
        "source_event_id": event.source_event_id,
        "backend_timestamp": event.backend_timestamp,
        "order_view": (
            None
            if event.order_view is None
            else _snapshot_order_view_state(event.order_view)
        ),
    }


def _restore_order_event_state(snapshot: Any) -> OrderEvent:
    state = dict(snapshot)
    state["status"] = OrderStatus(str(state["status"]))
    if state.get("order_view") is not None:
        state["order_view"] = _restore_order_view_state(state["order_view"])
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


def _ordered_match_candidates(
    candidates: list[tuple[_LiveOrder, MatchDecision]],
) -> list[tuple[_LiveOrder, MatchDecision]]:
    """Deterministic taker-first and price-time ordering, independent of dict order."""

    non_fills = [item for item in candidates if item[1].outcome != MatchOutcome.FILL]
    fills = [item for item in candidates if item[1].outcome == MatchOutcome.FILL]
    takers = [item for item in fills if not item[1].is_maker]
    makers = [item for item in fills if item[1].is_maker]
    takers.sort(key=lambda item: (item[0].accepted_at, item[0].sequence_id))

    buys = sorted(
        (item for item in makers if item[0].view.side == "BUY"),
        key=lambda item: (
            -float(item[0].view.price or item[1].fill_price or 0.0),
            item[0].accepted_at,
            item[0].sequence_id,
        ),
    )
    sells = sorted(
        (item for item in makers if item[0].view.side == "SELL"),
        key=lambda item: (
            float(item[0].view.price or item[1].fill_price or 0.0),
            item[0].accepted_at,
            item[0].sequence_id,
        ),
    )
    passive: list[tuple[_LiveOrder, MatchDecision]] = []
    buy_index = 0
    sell_index = 0
    while buy_index < len(buys) or sell_index < len(sells):
        if buy_index >= len(buys):
            passive.append(sells[sell_index])
            sell_index += 1
        elif sell_index >= len(sells):
            passive.append(buys[buy_index])
            buy_index += 1
        else:
            buy_priority = (
                buys[buy_index][0].accepted_at,
                buys[buy_index][0].sequence_id,
            )
            sell_priority = (
                sells[sell_index][0].accepted_at,
                sells[sell_index][0].sequence_id,
            )
            if buy_priority <= sell_priority:
                passive.append(buys[buy_index])
                buy_index += 1
            else:
                passive.append(sells[sell_index])
                sell_index += 1

    non_fills.sort(key=lambda item: (item[0].accepted_at, item[0].sequence_id))
    return non_fills + takers + passive
