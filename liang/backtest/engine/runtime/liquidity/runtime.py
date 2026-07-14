"""Event-driven runtime for L1 observed-liquidity backtests."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any, Callable, Iterable

from liang.risk import (
    ClipPolicy,
    ExecutionBackend,
    InstrumentTradingRules,
    OrderLifecycleStatus,
    OrderSide,
    PositionSide,
    RiskMode,
)

from ...broker import CostModel, ExchangeRules
from ..contracts import AccountRead, OrderGatewayLike, PositionRead
from ..context import OrdersFacade, RuntimeContext
from ..dispatcher import RuntimeEventDispatcher
from ..providers import DataProvider
from ..risk_gate import (
    RuntimeRiskAccountFacts,
    RuntimeRiskFacts,
    RuntimeRiskGateController,
    RuntimeRiskLimits,
    RuntimeRiskPositionFacts,
    decimal_from_number,
    positive_limit,
    resolve_strategy_risk_settings,
)
from ..types import (
    AccountType,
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
    L1_ORDER_CAPABILITIES,
    validate_order_intent,
)
from .account import ObservedFuturesAccount
from .commands import CommandQueue
from .events import BarClose, BboUpdate, MarketEvent, MarkPriceUpdate, TradeTick
from .fixed_point import InstrumentPrecision
from .l1 import L1ObservedLiquidityMatcher
from .latency import EventLatencyModel
from .types import (
    EffectiveCommandType,
    LiquidityOrder,
    MatchResult,
    MatchingState,
)


L1_BACKEND_CAPABILITIES = {
    "multi_symbol": False,
    "spot": False,
    "futures": True,
}


@dataclass(slots=True)
class L1EngineConfig:
    initial_capital: float = 10_000.0
    rules: ExchangeRules = field(default_factory=ExchangeRules)
    rules_by_symbol: dict[str, ExchangeRules] = field(default_factory=dict)
    cost: CostModel = field(default_factory=CostModel)
    market_type: str = "futures"
    position_mode: str = "one_way"
    margin_mode: str = "isolated"
    submit_latency_ms: float = 0.0
    cancel_latency_ms: float = 0.0
    visible_queue_multiplier: float = 1.0


@dataclass(slots=True)
class L1RuntimeResult:
    final_capital: float
    equity_series: list[dict[str, Any]]
    exposure_series: list[dict[str, Any]]
    trades: list[dict[str, Any]]
    order_events: list[dict[str, Any]]
    fills: list[dict[str, Any]]
    orders: list[dict[str, Any]]
    positions: list[dict[str, Any]]
    events: list[dict[str, Any]] = field(default_factory=list)
    matching_mode: str = "l1_observed"


@dataclass(slots=True)
class _EventExecutionBudget:
    """Simulate position changes in the exact order slices are emitted."""

    position_mode: str
    one_way_lots: int = 0
    hedge_lots: dict[str, int] = field(default_factory=dict)

    def available_lots(self, order: LiquidityOrder) -> int:
        if self.position_mode == "hedge":
            current = max(self.hedge_lots.get(order.position_side, 0), 0)
            if self._hedge_is_opening(order):
                return order.remaining_lots
            return current
        if not (order.reduce_only or order.close_position):
            return order.remaining_lots
        if self.one_way_lots > 0 and order.side == "SELL":
            return self.one_way_lots
        if self.one_way_lots < 0 and order.side == "BUY":
            return -self.one_way_lots
        return 0

    def consume(self, order: LiquidityOrder, quantity_lots: int) -> None:
        if self.position_mode == "hedge":
            current = max(self.hedge_lots.get(order.position_side, 0), 0)
            if self._hedge_is_opening(order):
                self.hedge_lots[order.position_side] = current + quantity_lots
            else:
                self.hedge_lots[order.position_side] = max(
                    current - quantity_lots,
                    0,
                )
            return
        self.one_way_lots += quantity_lots if order.side == "BUY" else -quantity_lots

    @staticmethod
    def _hedge_is_opening(order: LiquidityOrder) -> bool:
        return (
            order.position_side == "LONG" and order.side == "BUY"
        ) or (
            order.position_side == "SHORT" and order.side == "SELL"
        )


class EventDataProvider(DataProvider):
    def __init__(
        self,
        symbol: str,
        precision: InstrumentPrecision,
        instrument_type: str = "usdm_futures",
    ) -> None:
        super().__init__([], symbol, instrument_type)
        self._precision = precision
        self._now_ns = 0
        self._current_event: MarketEvent | None = None
        self._bbo: BboUpdate | None = None
        self._last_trade: TradeTick | None = None
        self._explicit_mark_seen = False

    def ingest(self, event: MarketEvent) -> None:
        self._current_event = event
        self._now_ns = event.local_receive_ts_ns
        if isinstance(event, BboUpdate):
            self._bbo = event
            if not self._explicit_mark_seen:
                self._mark_price = float(
                    self._precision.ticks_to_decimal(
                        (event.bid_price_ticks + event.ask_price_ticks) // 2
                    )
                )
        elif isinstance(event, TradeTick):
            self._last_trade = event
            if not self._explicit_mark_seen and self._bbo is None:
                self._mark_price = float(
                    self._precision.ticks_to_decimal(event.price_ticks)
                )
        elif isinstance(event, MarkPriceUpdate):
            self._explicit_mark_seen = True
            self._mark_price = float(self._precision.ticks_to_decimal(event.price_ticks))
        elif isinstance(event, BarClose):
            self._bars.append({
                "time": event.exchange_ts_ns // 1_000_000_000,
                "open": float(self._precision.ticks_to_decimal(event.open_ticks)),
                "high": float(self._precision.ticks_to_decimal(event.high_ticks)),
                "low": float(self._precision.ticks_to_decimal(event.low_ticks)),
                "close": float(self._precision.ticks_to_decimal(event.close_ticks)),
                "volume": float(self._precision.lots_to_decimal(event.volume_lots)),
                "interval": event.interval,
            })
            self._index = len(self._bars) - 1
            if (
                not self._explicit_mark_seen
                and self._bbo is None
                and self._last_trade is None
            ):
                self._mark_price = float(
                    self._precision.ticks_to_decimal(event.close_ticks)
                )

    @property
    def now(self) -> int:
        return self._now_ns // 1_000_000_000

    @property
    def now_ns(self) -> int:
        return self._now_ns

    @property
    def current_event(self) -> MarketEvent | None:
        return self._current_event

    def value(self, field: str = "close", offset: int = 0) -> float | None:
        if not self._bars:
            return None
        return super().value(field, offset)

    def current_bar(self) -> dict[str, Any]:
        return self._bars[self._index] if self._bars else {}

    def bbo(self) -> dict[str, float] | None:
        if self._bbo is None:
            return None
        return {
            "bidPrice": float(self._precision.ticks_to_decimal(self._bbo.bid_price_ticks)),
            "bidQuantity": float(self._precision.lots_to_decimal(self._bbo.bid_quantity_lots)),
            "askPrice": float(self._precision.ticks_to_decimal(self._bbo.ask_price_ticks)),
            "askQuantity": float(self._precision.lots_to_decimal(self._bbo.ask_quantity_lots)),
        }


class EventAccountProvider(AccountRead):
    """L1 account projection; fee fields are rates, matching other backends."""

    def __init__(self, account: ObservedFuturesAccount, cost: CostModel) -> None:
        self._account = account
        self._cost = cost
        self._mark_price: float | dict[str, float] = 0.0

    def advance(self, mark_price: float | dict[str, float]) -> None:
        self._mark_price = mark_price

    @property
    def account_type(self) -> AccountType:
        return AccountType.SPOT if self._account.is_spot else AccountType.USDM_FUTURES

    @property
    def equity(self) -> float:
        return self._account.equity(self._mark_price)

    @property
    def wallet_balance(self) -> float:
        return self._account.wallet_balance

    @property
    def available_balance(self) -> float:
        return self.wallet_balance if self._account.is_spot else self.equity

    @property
    def initial_margin(self) -> float:
        return 0.0

    @property
    def maint_margin(self) -> float:
        return 0.0

    @property
    def unrealized_pnl(self) -> float:
        if self._account.is_spot:
            return sum(
                position.unrealized_pnl(
                    self._account._mark(self._mark_price, position.symbol)
                )
                for position in self._account.positions.values()
            )
        return self.equity - self.wallet_balance

    @property
    def fee_maker(self) -> float:
        return self._cost.maker_fee

    @property
    def fee_taker(self) -> float:
        return self._cost.taker_fee

    def snapshot(self) -> AccountView:
        return AccountView(
            account_type=self.account_type,
            equity=self.equity,
            wallet_balance=self.wallet_balance,
            available_balance=self.available_balance,
            initial_margin=self.initial_margin,
            maint_margin=self.maint_margin,
            unrealized_pnl=self.unrealized_pnl,
            fee_maker=self.fee_maker,
            fee_taker=self.fee_taker,
            permissions=[self.account_type.value],
        )


class EventPositionProvider(PositionRead):
    def __init__(
        self,
        account: ObservedFuturesAccount,
        symbol: str | Iterable[str],
    ) -> None:
        self._account = account
        configured = [symbol] if isinstance(symbol, str) else list(symbol)
        self._symbols = tuple(dict.fromkeys(str(item).upper() for item in configured))
        self._symbol = self._symbols[0]
        self._mark_price: float | dict[str, float] = 0.0
        self._now = 0

    def advance(self, mark_price: float | dict[str, float], now: int) -> None:
        self._mark_price = mark_price
        self._now = now

    def list(self) -> list[PositionView]:
        return [self._view(position) for position in self._account.positions.values()]

    def get(self, symbol: str | None = None, side: str | None = None) -> PositionView | None:
        for view in self.list():
            if symbol is not None and view.symbol != symbol:
                continue
            if side is not None and view.position_side != side:
                continue
            return view
        return None

    def net_exposure(self, quote_asset: str = "USDT") -> float:
        del quote_asset
        return sum(
            position.quantity * self._mark_for(position.symbol)
            for position in self._account.positions.values()
        )

    def _view(self, position: Any) -> PositionView:
        mark_price = self._mark_for(position.symbol)
        return PositionView(
            symbol=position.symbol,
            kind="synthetic_spot" if self._account.is_spot else "futures",
            qty=position.quantity,
            entry_price=position.entry_price,
            mark_price=mark_price,
            unrealized_pnl=position.unrealized_pnl(mark_price),
            notional=abs(position.quantity) * mark_price,
            position_side=position.position_side if position.position_side != "BOTH" else position.side,
            margin_mode="cash" if self._account.is_spot else "isolated",
            leverage=1.0,
            updated_at=self._now,
        )

    def _mark_for(self, symbol: str) -> float:
        if isinstance(self._mark_price, dict):
            return float(self._mark_price.get(str(symbol).upper(), 0.0))
        return float(self._mark_price)


class EventOrderGateway(OrderGatewayLike):
    def __init__(
        self,
        symbol: str,
        precision: InstrumentPrecision,
        account: ObservedFuturesAccount,
        config: L1EngineConfig,
        *,
        risk_controller: RuntimeRiskGateController | None = None,
        strategy_id: str = "runtime-strategy",
        risk_mode: RiskMode = RiskMode.GUARDRAIL_ONLY,
        clip_policy: ClipPolicy = ClipPolicy.ALL_OR_NONE,
    ) -> None:
        self._symbol = str(symbol).upper()
        self._precision = precision
        self._account = account
        self._config = config
        account_limit = positive_limit(config.initial_capital)
        self._risk_controller = risk_controller or RuntimeRiskGateController(
            backend=ExecutionBackend.L1,
            symbols=(self._symbol,),
            strategy_id=strategy_id,
            risk_mode=risk_mode,
            clip_policy=clip_policy,
            limits=RuntimeRiskLimits(
                max_leverage=Decimal(1),
                max_open_orders=1_000_000,
                max_order_notional=account_limit,
                max_symbol_notional=account_limit,
                max_account_notional=account_limit,
                dynamic_account_budget=account_limit,
                dynamic_strategy_budget=account_limit,
                dynamic_symbol_budget=account_limit,
            ),
        )
        self.risk_context = self._risk_controller.context
        self._matcher = L1ObservedLiquidityMatcher(config.visible_queue_multiplier)
        self._latency = EventLatencyModel(config.submit_latency_ms, config.cancel_latency_ms)
        self._state = MatchingState()
        self._commands = CommandQueue()
        self._views: dict[str, OrderView] = {}
        self._engine_views: dict[str, OrderView] = {}
        self._client_to_engine: dict[str, str] = {}
        self._eids = OrderIdGenerator("eng-l1")
        self._cids = OrderIdGenerator("l1")
        self._fids = OrderIdGenerator("fill-l1")
        self._sequence = 0
        self._now_ns = 0
        self.events: list[OrderEvent] = []
        self.fill_records: list[FillView] = []
        self._fills_by_client_id: dict[str, list[FillView]] = {}
        self.order_records: list[dict[str, Any]] = []
        self._risk_reference_price = 0.0
        self.risk_context.bind_preview(self._preview_risk)

    def advance_time(self, now_ns: int) -> None:
        self._now_ns = now_ns

    def next_client_order_id(self) -> str:
        return self._cids.next()

    def position_config(self, symbol: str) -> PositionConfigView:
        target = str(symbol).upper()
        return PositionConfigView(
            symbol=target,
            leverage=1.0,
            margin_mode="cash" if self._account.is_spot else "isolated",
            updated_at=self._now_ns // 1_000_000_000,
        )

    def set_leverage(
        self,
        symbol: str,
        leverage: float,
        *,
        now: int,
    ) -> PositionConfigView:
        del now
        if float(leverage) != 1.0:
            raise NotImplementedError(
                "observed-liquidity runtime does not model dynamic leverage"
            )
        return self.position_config(symbol)

    def place(self, intent: OrderIntent, *, now: int, reference_price: float | None = None) -> OrderTicket:
        intent = normalize_order_intent(
            intent,
            symbol_fallback=self._symbol,
        )
        cid = intent.client_order_id or self.next_client_order_id()
        eid = self._eids.next()
        duplicate = cid in self._views
        reason = (
            "duplicate-client-order-id"
            if duplicate
            else validate_order_intent(
                intent,
                symbol=self._symbol,
                capabilities=L1_ORDER_CAPABILITIES,
            )
        )
        requested_quantity = self._resolved_quantity(intent)
        intent = replace(intent, quantity=requested_quantity)
        quantity_lots = self._precision.quantity_to_lots(requested_quantity)
        canonical_quantity = (
            float(self._precision.lots_to_decimal(quantity_lots))
            if quantity_lots > 0
            else requested_quantity
        )
        intent = replace(intent, quantity=canonical_quantity)
        blocking_reason = ""
        if not reason:
            blocking_reason = self._validate_backend_intent(
                intent,
                reference_price=reference_price,
            )
        price_ticks: int | None = None
        trigger_ticks: int | None = None
        if not reason:
            try:
                price_ticks = (
                    self._precision.price_to_ticks(intent.price)
                    if intent.price is not None
                    else None
                )
                trigger_ticks = (
                    self._precision.price_to_ticks(intent.trigger_price)
                    if intent.trigger_price is not None
                    else None
                )
            except ValueError as exc:
                reason = f"price-not-aligned:{exc}"
        if not reason:
            gate_price = intent.price or reference_price
            has_gate_price = gate_price is not None and gate_price > 0
            if has_gate_price:
                self._risk_reference_price = float(gate_price)
            if not has_gate_price:
                gate_price = 1.0
                if not blocking_reason:
                    blocking_reason = "reference-price-unavailable"
            runtime_facts = self._runtime_risk_facts(
                now=now,
                mark_price=float(gate_price),
            )
            try:
                authorization = self._risk_controller.authorize(
                    engine_order_id=eid,
                    client_order_id=cid,
                    symbol=self._symbol,
                    side=OrderSide(intent.side),
                    position_side=PositionSide(intent.position_side),
                    quantity=decimal_from_number(canonical_quantity),
                    reference_price=decimal_from_number(gate_price),
                    leverage=Decimal(1),
                    reduce_only=self._is_reducing(intent),
                    liquidity_quantity_limit=decimal_from_number(canonical_quantity),
                    trading_rules=self._risk_trading_rules(
                        enforce_min_notional=has_gate_price,
                    ),
                    facts=runtime_facts,
                    audit_reason=(intent.tags[0] if intent.tags else "runtime-order"),
                    blocking_reason=blocking_reason,
                )
            except Exception as exc:
                reason = f"risk-engine-error:{type(exc).__name__}"
            else:
                if not authorization.accepted:
                    reason = authorization.reason or "risk-rejected"
                elif authorization.approved_quantity < decimal_from_number(
                    canonical_quantity
                ):
                    quantity_lots = self._precision.quantity_to_lots(
                        authorization.approved_quantity
                    )
                    canonical_quantity = float(
                        self._precision.lots_to_decimal(quantity_lots)
                    )
                    intent = replace(intent, quantity=canonical_quantity)
        view = OrderView(
            client_order_id=cid,
            symbol=intent.symbol or self._symbol,
            side=intent.side,
            type=intent.type,
            status=OrderStatus.SUBMITTING,
            orig_qty=canonical_quantity,
            price=intent.price,
            reduce_only=intent.reduce_only,
            close_position=intent.close_position,
            position_side=intent.position_side,
            engine_order_id=eid,
            created_at=now,
            updated_at=now,
            reject_reason=reason,
            tags=list(intent.tags),
        )
        if not duplicate:
            self._views[cid] = view
            self._engine_views[eid] = view
            self._client_to_engine[cid] = eid
        if reason:
            view.status = OrderStatus.REJECTED
            self.events.append(OrderEvent(
                time=now, client_order_id=cid, engine_order_id=eid,
                event_type="REJECTED", status=OrderStatus.REJECTED,
                symbol=view.symbol, side=view.side, order_type=view.type,
                price=view.price, quantity=view.orig_qty, reason=reason,
                order_view=snapshot_order_view(view),
            ))
            return self._ticket(view)
        self._sequence += 1
        order = LiquidityOrder(
            order_id=eid,
            symbol=view.symbol,
            side=view.side,
            order_type=view.type,
            quantity_lots=quantity_lots,
            accepted_at_ns=self._now_ns,
            sequence_id=self._sequence,
            price_ticks=price_ticks,
            trigger_ticks=trigger_ticks,
            working_type=intent.working_type,
            time_in_force=intent.time_in_force or "GTC",
            position_side=intent.position_side,
            post_only=intent.post_only or intent.time_in_force == "GTX",
            reduce_only=intent.reduce_only,
            close_position=intent.close_position,
        )
        self._state.orders[eid] = order
        self._commands.put(self._latency.effective_command(
            command_id=f"activate-{eid}", order_id=eid,
            command_type=EffectiveCommandType.ACTIVATE,
            submitted_at_ns=self._now_ns, sequence_id=self._sequence,
        ))
        self.events.append(OrderEvent(
            time=now, client_order_id=cid, engine_order_id=eid,
            event_type="SUBMITTED", status=OrderStatus.SUBMITTING,
            symbol=view.symbol, side=view.side, order_type=view.type,
            price=view.price, quantity=view.orig_qty, reason="place",
            order_view=snapshot_order_view(view),
        ))
        return self._ticket(view)

    def cancel(self, client_order_id: str, *, now: int) -> bool:
        view = self._views.get(client_order_id)
        if view is None or view.status.is_terminal:
            return False
        self._sequence += 1
        self._commands.put(self._latency.effective_command(
            command_id=f"cancel-{view.engine_order_id}-{self._sequence}",
            order_id=view.engine_order_id,
            command_type=EffectiveCommandType.CANCEL,
            submitted_at_ns=self._now_ns,
            sequence_id=self._sequence,
        ))
        return True

    def cancel_all(self, symbol: str | None = None, *, now: int) -> int:
        target = str(symbol).upper() if symbol is not None else None
        count = 0
        for view in list(self._views.values()):
            if (target is None or view.symbol == target) and self.cancel(view.client_order_id, now=now):
                count += 1
        return count

    def open_orders(self, symbol: str | None = None) -> list[OrderView]:
        return [
            view for view in self._views.values()
            if view.status.is_active and (symbol is None or view.symbol == symbol)
        ]

    def open_order_count(self, symbol: str | None = None) -> int:
        return len(self.open_orders(symbol))

    def get(self, client_order_id: str) -> OrderView | None:
        return self._views.get(client_order_id)

    def fills(self, client_order_id: str | None = None) -> list[FillView]:
        if client_order_id is None:
            return list(self.fill_records)
        return list(self._fills_by_client_id.get(client_order_id, ()))

    def estimate(self, intent: OrderIntent, reference_price: float, *, is_maker: bool = False) -> OrderEstimate:
        intent = normalize_order_intent(intent, symbol_fallback=self._symbol)
        quantity = float(intent.quantity or 0.0)
        notional = reference_price * quantity
        rate = self._config.cost.maker_fee if is_maker else self._config.cost.taker_fee
        return OrderEstimate(
            symbol=intent.symbol or self._symbol, side=intent.side,
            reference_price=reference_price, expected_fill_price=reference_price,
            quantity=quantity, notional=notional, fee=notional * rate,
            slippage=0.0, is_maker=is_maker,
        )

    def _preview_risk(self, value: Any):
        intent = normalize_order_intent(value, symbol_fallback=self._symbol)
        requested = self._resolved_quantity(intent)
        lots = self._precision.quantity_to_lots(requested)
        quantity = decimal_from_number(
            self._precision.lots_to_decimal(lots) if lots > 0 else requested
        )
        reference = intent.price or self._risk_reference_price
        has_reference = reference > 0
        if not has_reference:
            reference = 1.0
        return self._risk_controller.preview(
            engine_order_id="runtime-preview-l1",
            symbol=self._symbol,
            side=OrderSide(intent.side),
            position_side=PositionSide(intent.position_side),
            quantity=quantity,
            reference_price=decimal_from_number(reference),
            leverage=Decimal(1),
            reduce_only=self._is_reducing(intent),
            liquidity_quantity_limit=quantity,
            trading_rules=self._risk_trading_rules(
                enforce_min_notional=has_reference,
            ),
            facts=self._runtime_risk_facts(
                now=self._now_ns // 1_000_000_000,
                mark_price=float(reference),
            ),
        )

    def on_event(self, event: MarketEvent) -> MatchResult:
        self._now_ns = event.local_receive_ts_ns
        if isinstance(event, BboUpdate):
            self._risk_reference_price = float(
                self._precision.ticks_to_decimal(
                    (event.bid_price_ticks + event.ask_price_ticks) // 2
                )
            )
        elif isinstance(event, (TradeTick, MarkPriceUpdate)):
            self._risk_reference_price = float(
                self._precision.ticks_to_decimal(event.price_ticks)
            )
        elif isinstance(event, BarClose):
            self._risk_reference_price = float(
                self._precision.ticks_to_decimal(event.close_ticks)
            )
        commands = self._commands.drain(event.local_receive_ts_ns)
        self._state.execution_budget = self._event_execution_budget()
        try:
            result = self._matcher.on_event(event, commands, self._state)
        finally:
            self._state.execution_budget = None
        for match_slice in result.slices:
            self._apply_slice(event, match_slice)
        for transition in result.transitions:
            self._apply_transition(event, transition.order_id, transition.status, transition.reason)
        return result

    def expire_all(self, now: int) -> None:
        for view in self._views.values():
            if view.status.is_active:
                view.status = OrderStatus.EXPIRED
                view.updated_at = now
                order = self._state.orders.get(view.engine_order_id)
                if order is not None:
                    order.active = False
                    order.resting = False
                    order.terminal_status = "EXPIRED"
                self.events.append(OrderEvent(
                    time=now, client_order_id=view.client_order_id,
                    engine_order_id=view.engine_order_id, event_type="EXPIRED",
                    status=OrderStatus.EXPIRED, symbol=view.symbol, side=view.side,
                    order_type=view.type, price=view.price,
                    quantity=view.executed_qty or view.orig_qty, reason="end-of-data",
                    order_view=snapshot_order_view(view),
                ))
                self._record_risk_state(view, now)

    def _runtime_risk_facts(
        self,
        *,
        now: int,
        mark_price: float,
    ) -> RuntimeRiskFacts:
        now_ms = _risk_time_ms(now)
        latest_snapshot = self._risk_controller.latest_snapshot
        if latest_snapshot is not None:
            now_ms = max(now_ms, latest_snapshot.generated_at_ms)
        mark = positive_limit(mark_price, fallback=Decimal("0.00000001"))
        positions = tuple(
            RuntimeRiskPositionFacts(
                symbol=self._symbol,
                quantity=decimal_from_number(position.quantity),
                mark_price=mark,
                updated_at_ms=now_ms,
            )
            for position in self._account.positions.values()
        )
        equity = decimal_from_number(self._account.equity(float(mark)))
        gross = sum(
            (abs(position.quantity) * mark for position in positions),
            Decimal(0),
        )
        return RuntimeRiskFacts(
            account=RuntimeRiskAccountFacts(
                equity=equity,
                wallet_balance=decimal_from_number(self._account.wallet_balance),
                available_balance=max(equity - gross, Decimal(0)),
                initial_margin=gross,
                maintenance_margin=Decimal(0),
                updated_at_ms=now_ms,
                reconciled=True,
            ),
            positions=positions,
            event_time_ms=now_ms,
        )

    def _risk_trading_rules(
        self,
        *,
        enforce_min_notional: bool,
    ) -> InstrumentTradingRules:
        minimum_notional = (
            positive_limit(
                self._config.rules.min_notional,
                fallback=Decimal("0.00000001"),
            )
            if enforce_min_notional
            else Decimal("0.00000001")
        )
        return InstrumentTradingRules(
            contract_multiplier=Decimal(1),
            quantity_step=self._precision.lot_size,
            minimum_quantity=self._precision.lot_size,
            minimum_notional_amount=minimum_notional,
        )

    def _record_risk_state(self, view: OrderView, now: int) -> None:
        status = OrderLifecycleStatus(view.status.value)
        if view.status is OrderStatus.FILLED and view.executed_qty < view.orig_qty - 1e-12:
            status = OrderLifecycleStatus.PARTIALLY_FILLED
        self._risk_controller.record_order_state(
            engine_order_id=view.engine_order_id,
            status=status,
            cumulative_filled_quantity=decimal_from_number(view.executed_qty),
            occurred_at_ms=_risk_time_ms(now),
            reconciliation_id="l1-runtime",
        )

    def _reconcile_risk_positions(self, *, now: int, mark_price: float) -> None:
        self._risk_controller.reconcile_positions(
            self._runtime_risk_facts(now=now, mark_price=mark_price),
            complete=True,
            reconciliation_id=f"l1-position:{self._sequence}:{now}",
        )

    def _validate_backend_intent(
        self,
        intent: OrderIntent,
        *,
        reference_price: float | None,
    ) -> str:
        allowed_margin_mode = "cash" if self._account.is_spot else "isolated"
        if intent.margin_mode and intent.margin_mode.lower() != allowed_margin_mode:
            return f"l1-replay-requires-{allowed_margin_mode}-margin"
        quantity_lots = self._precision.quantity_to_lots(intent.quantity)
        if quantity_lots <= 0:
            return "quantity-below-lot-step"
        if self._account.position_mode == "hedge":
            if intent.position_side not in {"LONG", "SHORT"}:
                return "hedge-requires-position-side"
            if intent.reduce_only:
                return "hedge-rejects-reduce-only"
        elif intent.position_side not in {"", "BOTH"}:
            return "one-way-requires-BOTH"
        reducing = self._is_reducing(intent)
        if (intent.reduce_only or intent.close_position) and not reducing:
            return "reduce-only-would-increase-position"
        if reducing and (
            self._account.position_mode == "hedge"
            or intent.reduce_only
            or intent.close_position
        ):
            position = self._account.position(
                intent.position_side,
                symbol=self._symbol,
            )
            if position is None:
                return "no-position-to-close"
            available_lots = self._precision.quantity_to_lots(abs(position.quantity))
            available_lots -= self._reserved_reducing_lots(intent.position_side)
            if quantity_lots > max(available_lots, 0):
                return "close-quantity-exceeds-position"
        notional_price = intent.price or reference_price or 0.0
        closing_only = reducing and (
            self._account.position_mode == "hedge"
            or intent.reduce_only
            or intent.close_position
        )
        if (
            not closing_only
            and notional_price > 0
            and not self._config.rules.meets_min_notional(
                notional_price,
                float(self._precision.lots_to_decimal(quantity_lots)),
            )
        ):
            return "below-min-notional"
        return ""

    def _resolved_quantity(self, intent: OrderIntent) -> float:
        if not intent.close_position:
            return float(intent.quantity or 0.0)
        position = self._account.position(intent.position_side, symbol=self._symbol)
        return abs(position.quantity) if position is not None else 0.0

    def _is_reducing(self, intent: OrderIntent) -> bool:
        position = self._account.position(intent.position_side, symbol=self._symbol)
        if position is None:
            return False
        if self._account.position_mode == "hedge":
            return (
                (intent.position_side == "LONG" and intent.side == "SELL")
                or (intent.position_side == "SHORT" and intent.side == "BUY")
            )
        return (
            (position.quantity > 0 and intent.side == "SELL")
            or (position.quantity < 0 and intent.side == "BUY")
        )

    def _reserved_reducing_lots(self, position_side: str) -> int:
        reserved = 0
        for order in self._state.orders.values():
            view = self._engine_views.get(order.order_id)
            if view is None or view.status.is_terminal:
                continue
            if order.remaining_lots <= 0:
                continue
            if self._account.position_mode == "hedge":
                reducing = (
                    (position_side == "LONG" and order.position_side == "LONG" and order.side == "SELL")
                    or (position_side == "SHORT" and order.position_side == "SHORT" and order.side == "BUY")
                )
            else:
                reducing = order.reduce_only or order.close_position
            if reducing:
                reserved += order.remaining_lots
        return reserved

    def _event_execution_budget(self) -> _EventExecutionBudget:
        if self._account.position_mode == "hedge":
            return _EventExecutionBudget(
                position_mode="hedge",
                hedge_lots={
                    side: self._position_lots(side)
                    for side in ("LONG", "SHORT")
                },
            )
        position = self._account.position("BOTH", symbol=self._symbol)
        signed_lots = 0
        if position is not None:
            magnitude = self._precision.quantity_to_lots(abs(position.quantity))
            signed_lots = magnitude if position.quantity > 0 else -magnitude
        return _EventExecutionBudget(
            position_mode="one_way",
            one_way_lots=signed_lots,
        )

    def _position_lots(self, position_side: str) -> int:
        position = self._account.position(position_side, symbol=self._symbol)
        if position is None:
            return 0
        return self._precision.quantity_to_lots(abs(position.quantity))

    def _assert_reduction_slice_safe(
        self,
        order: LiquidityOrder,
        quantity_lots: int,
    ) -> None:
        if self._account.position_mode == "hedge":
            closing = (
                order.position_side == "LONG" and order.side == "SELL"
            ) or (
                order.position_side == "SHORT" and order.side == "BUY"
            )
            if not closing:
                return
            available = self._position_lots(order.position_side)
        else:
            if not (order.reduce_only or order.close_position):
                return
            position = self._account.position("BOTH", symbol=self._symbol)
            reducing = (
                position is not None
                and (
                    (position.quantity > 0 and order.side == "SELL")
                    or (position.quantity < 0 and order.side == "BUY")
                )
            )
            available = self._position_lots("BOTH") if reducing else 0
        if quantity_lots > available:
            raise RuntimeError(
                "liquidity matcher violated reduce-only execution bound: "
                f"order={order.order_id} requested={quantity_lots} available={available}"
            )

    def _apply_slice(self, event: MarketEvent, item: Any) -> None:
        order = self._state.orders[item.order_id]
        view = self._engine_views[item.order_id]
        self._assert_reduction_slice_safe(order, item.quantity_lots)
        price = float(self._precision.ticks_to_decimal(item.execution_price_ticks))
        reference = float(self._precision.ticks_to_decimal(item.reference_price_ticks))
        quantity = float(self._precision.lots_to_decimal(item.quantity_lots))
        is_maker = item.liquidity == "maker"
        fee_rate = self._config.cost.maker_fee if is_maker else self._config.cost.taker_fee
        fee = abs(price * quantity) * fee_rate
        execution_slippage = abs(price - reference) * quantity
        view.executed_qty += quantity
        view.updated_at = event.local_receive_ts_ns // 1_000_000_000
        self._account.apply_fill(
            symbol=order.symbol, side=order.side, position_side=order.position_side,
            price=price, quantity=quantity, fee=fee, is_maker=is_maker,
            execution_slippage=execution_slippage,
            time=view.updated_at, sequence=event.receive_seq,
            reason="l1-observed",
        )
        fill = FillView(
            fill_id=self._fids.next(), engine_order_id=view.engine_order_id,
            client_order_id=view.client_order_id, symbol=view.symbol, side=view.side,
            price=price, quantity=quantity, fee=fee, slippage=execution_slippage,
            precision_loss=0.0, notional=price * quantity,
            is_maker=is_maker, time=view.updated_at, role="observed",
        )
        self.fill_records.append(fill)
        self._fills_by_client_id.setdefault(fill.client_order_id, []).append(fill)
        self._record_risk_state(view, view.updated_at)
        self._reconcile_risk_positions(now=view.updated_at, mark_price=price)
        self.order_records.append({
            "engineOrderId": view.engine_order_id,
            "clientOrderId": view.client_order_id,
            "eventId": event.event_id,
            "side": view.side,
            "orderType": view.type,
            "actualFillPrice": price,
            "quantity": quantity,
            "fee": fee,
            "executionSlippage": execution_slippage,
            "isMaker": is_maker,
            "capacityBeforeLots": item.capacity_before_lots,
            "capacityAfterLots": item.capacity_after_lots,
            "queueBeforeLots": item.queue_before_lots,
            "queueAfterLots": item.queue_after_lots,
            "modelFlags": sorted(item.model_flags),
        })

    def _apply_transition(self, event: MarketEvent, order_id: str, status: str, reason: str) -> None:
        view = self._engine_views.get(order_id)
        if view is None:
            return
        mapped = {
            "ACCEPTED": OrderStatus.ACCEPTED,
            "WORKING": OrderStatus.WORKING,
            "PARTIALLY_FILLED": OrderStatus.PARTIALLY_FILLED,
            "FILLED": OrderStatus.FILLED,
            "CANCELED": OrderStatus.CANCELED,
            "REJECTED": OrderStatus.REJECTED,
            "EXPIRED": OrderStatus.EXPIRED,
        }.get(status)
        if mapped is not None:
            view.status = mapped
        if status == "TRIGGERED":
            view.triggered = True
        view.updated_at = event.local_receive_ts_ns // 1_000_000_000
        self.events.append(OrderEvent(
            time=view.updated_at, client_order_id=view.client_order_id,
            engine_order_id=view.engine_order_id, event_type=status,
            status=view.status, symbol=view.symbol, side=view.side,
            order_type=view.type, price=view.price,
            quantity=view.executed_qty or view.orig_qty, reason=reason,
            order_view=snapshot_order_view(view),
        ))
        self._record_risk_state(view, view.updated_at)

    @staticmethod
    def _ticket(view: OrderView) -> OrderTicket:
        return OrderTicket(
            engine_order_id=view.engine_order_id, client_order_id=view.client_order_id,
            symbol=view.symbol, side=view.side, type=view.type, status=view.status,
            accepted=order_ticket_accepted(view.status),
            created_at=view.created_at, venue_order_id=None,
            reject_reason=view.reject_reason,
        )


def run_l1_backtest(
    events: Iterable[MarketEvent],
    strategy: Any,
    config: L1EngineConfig,
    *,
    symbol: str,
    on_progress: Callable[[int, int], None] | None = None,
) -> L1RuntimeResult:
    rows = _canonical_l1_events(events)
    if not rows:
        raise ValueError("L1 replay requires at least one market event")
    if any(event.symbol != symbol for event in rows):
        raise ValueError("L1 replay is single-symbol; dataset contains another symbol")
    precision = InstrumentPrecision.from_values(config.rules.tick_size, config.rules.step_size)
    account = ObservedFuturesAccount(
        config.initial_capital,
        position_mode=config.position_mode,
        margin_mode=config.margin_mode,
    )
    data = EventDataProvider(symbol, precision)
    account_provider = EventAccountProvider(account, config.cost)
    position_provider = EventPositionProvider(account, symbol)
    strategy_id, risk_mode, clip_policy = resolve_strategy_risk_settings(strategy)
    gateway = EventOrderGateway(
        symbol,
        precision,
        account,
        config,
        strategy_id=strategy_id,
        risk_mode=risk_mode,
        clip_policy=clip_policy,
    )
    orders = OrdersFacade(gateway)
    ctx = RuntimeContext(
        data=data, account=account_provider, positions=position_provider,
        orders=orders, symbol=symbol, instrument_type="usdm_futures",
        params=getattr(strategy, "params", {}) or {},
        risk=gateway.risk_context,
        candidate_symbols=(symbol,),
    )
    dispatcher = RuntimeEventDispatcher(
        gateway, ctx, report_events=ctx.runtime_events
    )
    bar_rows = [event for event in rows if isinstance(event, BarClose)]
    prepare = getattr(strategy, "prepare", None)
    if callable(prepare):
        prepare([
            {
                "time": event.exchange_ts_ns // 1_000_000_000,
                "open": float(precision.ticks_to_decimal(event.open_ticks)),
                "high": float(precision.ticks_to_decimal(event.high_ticks)),
                "low": float(precision.ticks_to_decimal(event.low_ticks)),
                "close": float(precision.ticks_to_decimal(event.close_ticks)),
                "volume": float(precision.lots_to_decimal(event.volume_lots)),
                "interval": event.interval,
            }
            for event in bar_rows
        ])

    equity_series: list[dict[str, Any]] = []
    exposure_series: list[dict[str, Any]] = []
    last_mark = 0.0
    initialized = False
    previous_bar_time: int | None = None
    total = len(rows)
    for index, event in enumerate(rows):
        data.ingest(event)
        gateway.advance_time(event.local_receive_ts_ns)
        gateway.on_event(event)
        last_mark = data.mark_price()
        account_provider.advance(last_mark)
        position_provider.advance(last_mark, data.now)
        orders._advance(data.now, last_mark)
        if not initialized:
            initialize = getattr(strategy, "initialize_context", None)
            if not callable(initialize):
                initialize = getattr(strategy, "initialize", None)
            if callable(initialize):
                initialize(ctx)
            initialized = True
        if isinstance(event, BarClose):
            callback = getattr(strategy, "on_bar", None)
            if callable(callback):
                dispatcher.dispatch_once()
                ctx.scheduler.advance(previous_bar_time, data.now, ctx)
                callback(ctx)
                previous_bar_time = data.now
        elif isinstance(event, (BboUpdate, TradeTick, MarkPriceUpdate)):
            callback = getattr(strategy, "on_market_event", None)
            if callable(callback):
                callback(ctx, event)
        equity_series.append({"time": data.now, "sequence": event.receive_seq, "value": account.equity(last_mark)})
        exposure_series.append({"time": data.now, "sequence": event.receive_seq, "value": account.exposure(last_mark)})
        if on_progress is not None:
            on_progress(index + 1, total)

    gateway.expire_all(data.now)
    dispatcher.dispatch_once()
    return L1RuntimeResult(
        final_capital=account.equity(last_mark),
        equity_series=equity_series,
        exposure_series=exposure_series,
        trades=account.trades,
        order_events=[event.to_dict() for event in gateway.events],
        fills=[fill.to_dict() for fill in gateway.fill_records],
        orders=gateway.order_records,
        positions=[
            {
                "symbol": position.symbol,
                "positionSide": position.position_side,
                "quantity": position.quantity,
                "entryPrice": position.entry_price,
            }
            for position in account.positions.values()
        ],
        events=list(ctx.runtime_events),
    )


def _canonical_l1_events(events: Iterable[MarketEvent]) -> list[MarketEvent]:
    """Deduplicate stable identities and reject ambiguous replay ordering."""
    rows: list[MarketEvent] = []
    by_event_id: dict[str, MarketEvent] = {}
    by_receive_seq: dict[int, MarketEvent] = {}
    stable: dict[tuple[Any, ...], tuple[Any, ...]] = {}
    for event in events:
        if not isinstance(event, MarketEvent):
            raise TypeError("L1 replay events must be MarketEvent instances")
        if not str(event.event_id).strip():
            raise ValueError("L1 replay event_id cannot be empty")

        previous = by_event_id.get(event.event_id)
        if previous is not None:
            if previous == event:
                continue
            raise ValueError(
                f"L1 replay contains conflicting event_id {event.event_id!r}"
            )
        previous = by_receive_seq.get(event.receive_seq)
        if previous is not None:
            if previous == event:
                continue
            raise ValueError(
                "L1 replay contains conflicting receive_seq "
                f"{event.receive_seq}"
            )

        identity, fingerprint = _stable_market_identity(event)
        previous_fingerprint = stable.get(identity)
        if previous_fingerprint is not None:
            if previous_fingerprint == fingerprint:
                by_event_id[event.event_id] = event
                by_receive_seq[event.receive_seq] = event
                continue
            raise ValueError(
                f"L1 replay contains conflicting stable identity {identity!r}"
            )

        by_event_id[event.event_id] = event
        by_receive_seq[event.receive_seq] = event
        stable[identity] = fingerprint
        rows.append(event)
    rows.sort(key=lambda event: (event.local_receive_ts_ns, event.receive_seq))
    return rows


def _stable_market_identity(
    event: MarketEvent,
) -> tuple[tuple[Any, ...], tuple[Any, ...]]:
    if isinstance(event, BboUpdate):
        return (
            (event.symbol, "bbo", event.update_id),
            (
                event.bid_price_ticks,
                event.bid_quantity_lots,
                event.ask_price_ticks,
                event.ask_quantity_lots,
            ),
        )
    if isinstance(event, TradeTick):
        return (
            (event.symbol, "trade", event.trade_id),
            (
                event.price_ticks,
                event.quantity_lots,
                event.aggressor_side.upper(),
            ),
        )
    if isinstance(event, BarClose):
        return (
            (event.symbol, "bar_close", event.interval, event.exchange_ts_ns),
            (
                event.open_ticks,
                event.high_ticks,
                event.low_ticks,
                event.close_ticks,
                event.volume_lots,
            ),
        )
    return (
        (event.symbol, event.event_type, event.event_id),
        (event.exchange_ts_ns, event.local_receive_ts_ns, event.receive_seq),
    )


def _risk_time_ms(value: int) -> int:
    parsed = max(int(value), 0)
    return parsed * 1000 if parsed < 10_000_000_000 else parsed


__all__ = [
    "EventAccountProvider",
    "EventDataProvider",
    "EventOrderGateway",
    "EventPositionProvider",
    "L1EngineConfig",
    "L1RuntimeResult",
    "L1_BACKEND_CAPABILITIES",
    "run_l1_backtest",
]
