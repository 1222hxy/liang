"""R7 assembly of the canonical Liang Gate for every standard runtime backend."""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal
from types import MappingProxyType
from typing import Any, Callable, Iterable, Mapping, Sequence

from liang.risk import (
    AccountRiskSnapshot,
    ClipPolicy,
    DataQualitySnapshot,
    DataQualityStatus,
    DisasterState,
    DynamicRiskLevel,
    DynamicStateMultipliers,
    ExecutionBackend,
    ExposurePath,
    GateDecision,
    HardRiskLimits,
    InstrumentRiskSnapshot,
    InstrumentTradingRules,
    OrderLifecycleStatus,
    OrderRiskSnapshot,
    OrderSide,
    PositionRiskUpdate,
    PositionSide,
    PriceSource,
    ProtectionPlan,
    RiskBudgetPolicy,
    RiskBudgetSnapshot,
    RiskActivationStatus,
    RiskContextRead,
    RiskCostPolicy,
    RiskDecision,
    RiskDecisionJournal,
    RiskGate,
    RiskGateConstraint,
    RiskGatePlacement,
    RiskGateRequest,
    RiskMode,
    RiskOrderIntent,
    RiskPolicy,
    RiskPreflight,
    RiskScope,
    RiskSnapshot,
    RiskState,
    StrategyRiskProfile,
    VenueCursor,
    VenueOrderFact,
    VenuePositionFact,
    VenueRiskReconciler,
    build_risk_report,
    contract_from_dict,
    contract_to_dict,
    evaluate_risk,
    risk_report_to_dict,
    validate_risk_report_payload,
)


_D = Decimal
_UNBOUNDED = _D("1E+24")
_REASON_MAP = {
    "risk.gate.max_open_orders": "max-open-orders-exceeded",
    "risk.gate.leverage_limit": "max-leverage-exceeded",
    "risk.gate.max_order_notional": "max-order-notional-exceeded",
    "risk.gate.max_account_gross": "max-total-notional-exceeded",
    "risk.gate.max_symbol_gross": "max-symbol-notional-exceeded",
    "risk.gate.margin_room": "insufficient-initial-margin",
    "risk.gate.max_margin_utilization": "max-margin-utilization-exceeded",
    "risk.gate.snapshot_stale": "risk-snapshot-unavailable",
    "risk.gate.disaster_halted": "risk-halted",
    "risk.gate.hard_rule_blocked": "risk-hard-rule-blocked",
    "risk.gate.no_reducible_position": "reduce-only-no-position",
    "risk.gate.min_quantity": "invalid-quantity",
    "risk.gate.min_notional": "below-min-notional",
}


@dataclass(frozen=True, slots=True, kw_only=True)
class RuntimeRiskLimits:
    max_leverage: Decimal = _D("125")
    max_open_orders: int = 100
    max_order_notional: Decimal = _UNBOUNDED
    max_symbol_notional: Decimal = _UNBOUNDED
    max_account_notional: Decimal = _UNBOUNDED
    max_margin_utilization: Decimal = _D("1")
    dynamic_account_budget: Decimal | None = None
    dynamic_strategy_budget: Decimal | None = None
    dynamic_symbol_budget: Decimal | None = None
    max_snapshot_age_ms: int = 60_000

    def __post_init__(self) -> None:
        for label, value in (
            ("max_leverage", self.max_leverage),
            ("max_order_notional", self.max_order_notional),
            ("max_symbol_notional", self.max_symbol_notional),
            ("max_account_notional", self.max_account_notional),
            ("max_margin_utilization", self.max_margin_utilization),
        ):
            if not isinstance(value, Decimal) or not value.is_finite() or value <= 0:
                raise ValueError(f"{label} must be a positive finite Decimal")
        if self.max_margin_utilization > 1:
            raise ValueError("max_margin_utilization cannot exceed one")
        if type(self.max_open_orders) is not int or self.max_open_orders <= 0:
            raise ValueError("max_open_orders must be a positive integer")
        if type(self.max_snapshot_age_ms) is not int or self.max_snapshot_age_ms <= 0:
            raise ValueError("max_snapshot_age_ms must be a positive integer")
        for label, value in (
            ("dynamic_account_budget", self.dynamic_account_budget),
            ("dynamic_strategy_budget", self.dynamic_strategy_budget),
            ("dynamic_symbol_budget", self.dynamic_symbol_budget),
        ):
            if value is not None and (
                not isinstance(value, Decimal) or not value.is_finite() or value <= 0
            ):
                raise ValueError(f"{label} must be positive when present")


@dataclass(frozen=True, slots=True, kw_only=True)
class RuntimeRiskStrategySpec:
    strategy_id: str
    risk_mode: RiskMode = RiskMode.GUARDRAIL_ONLY
    clip_policy: ClipPolicy = ClipPolicy.ALL_OR_NONE
    dynamic_risk_budget: Decimal | None = None

    def __post_init__(self) -> None:
        if type(self.strategy_id) is not str or not self.strategy_id.strip():
            raise ValueError("strategy_id must be a non-empty string")
        if self.strategy_id != self.strategy_id.strip():
            raise ValueError("strategy_id must be trimmed")
        if not isinstance(self.risk_mode, RiskMode):
            raise ValueError("risk_mode must be RiskMode")
        if not isinstance(self.clip_policy, ClipPolicy):
            raise ValueError("clip_policy must be ClipPolicy")
        if self.dynamic_risk_budget is not None and (
            not isinstance(self.dynamic_risk_budget, Decimal)
            or not self.dynamic_risk_budget.is_finite()
            or self.dynamic_risk_budget <= 0
        ):
            raise ValueError("dynamic_risk_budget must be positive when present")


@dataclass(frozen=True, slots=True, kw_only=True)
class RuntimeRiskAccountFacts:
    equity: Decimal
    wallet_balance: Decimal
    available_balance: Decimal
    initial_margin: Decimal
    maintenance_margin: Decimal
    updated_at_ms: int
    reconciled: bool = True

    def __post_init__(self) -> None:
        for label, value in (
            ("equity", self.equity),
            ("wallet_balance", self.wallet_balance),
            ("available_balance", self.available_balance),
            ("initial_margin", self.initial_margin),
            ("maintenance_margin", self.maintenance_margin),
        ):
            if not isinstance(value, Decimal) or not value.is_finite():
                raise ValueError(f"{label} must be a finite Decimal")
        if self.initial_margin < 0 or self.maintenance_margin < 0:
            raise ValueError("margin facts must be non-negative")
        if type(self.updated_at_ms) is not int or self.updated_at_ms < 0:
            raise ValueError("updated_at_ms must be a non-negative integer")
        if type(self.reconciled) is not bool:
            raise ValueError("reconciled must be bool")


@dataclass(frozen=True, slots=True, kw_only=True)
class RuntimeRiskPositionFacts:
    symbol: str
    quantity: Decimal
    mark_price: Decimal
    updated_at_ms: int

    def __post_init__(self) -> None:
        if type(self.symbol) is not str or not self.symbol or self.symbol != self.symbol.upper():
            raise ValueError("symbol must use canonical uppercase spelling")
        if not isinstance(self.quantity, Decimal) or not self.quantity.is_finite():
            raise ValueError("quantity must be a finite Decimal")
        if not isinstance(self.mark_price, Decimal) or not self.mark_price.is_finite() or self.mark_price <= 0:
            raise ValueError("mark_price must be a positive finite Decimal")
        if type(self.updated_at_ms) is not int or self.updated_at_ms < 0:
            raise ValueError("updated_at_ms must be a non-negative integer")


@dataclass(frozen=True, slots=True, kw_only=True)
class RuntimeRiskFacts:
    account: RuntimeRiskAccountFacts
    positions: tuple[RuntimeRiskPositionFacts, ...]
    event_time_ms: int
    data_quality: DataQualityStatus = DataQualityStatus.HEALTHY
    data_quality_reasons: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.account, RuntimeRiskAccountFacts):
            raise ValueError("account must be RuntimeRiskAccountFacts")
        if not isinstance(self.positions, tuple) or any(
            not isinstance(item, RuntimeRiskPositionFacts) for item in self.positions
        ):
            raise ValueError("positions must contain RuntimeRiskPositionFacts")
        if type(self.event_time_ms) is not int or self.event_time_ms < 0:
            raise ValueError("event_time_ms must be a non-negative integer")
        if not isinstance(self.data_quality, DataQualityStatus):
            raise ValueError("data_quality must be DataQualityStatus")
        if self.data_quality is not DataQualityStatus.HEALTHY and not self.data_quality_reasons:
            raise ValueError("unhealthy data requires a reason")


@dataclass(frozen=True, slots=True, kw_only=True)
class RuntimeGateAuthorization:
    accepted: bool
    approved_quantity: Decimal
    reason: str
    placement: RiskGatePlacement | None
    intent: RiskOrderIntent | None = None

    @property
    def decision(self) -> RiskDecision | None:
        return self.placement.decision if self.placement is not None else None


class RuntimeRiskContext:
    """Read-only strategy view; the real place path always re-evaluates."""

    __slots__ = ("_controller", "_preview", "_strategy_id")

    def __init__(
        self,
        controller: "RuntimeRiskGateController",
        strategy_id: str,
    ) -> None:
        self._controller = controller
        self._strategy_id = strategy_id
        self._preview: Callable[[Any], RiskPreflight] | None = None

    def bind_preview(self, callback: Callable[[Any], RiskPreflight]) -> None:
        if self._preview is not None and self._preview is not callback:
            raise RuntimeError("risk preview callback is already bound")
        self._preview = callback

    def snapshot(self) -> RiskSnapshot | None:
        return self._controller.latest_snapshot

    def read(self) -> RiskContextRead | None:
        return self._controller.read(self._strategy_id)

    def preview(self, intent: Any) -> RiskPreflight:
        if self._preview is None:
            raise RuntimeError("risk preview is unavailable before runtime assembly")
        return self._preview(intent)

    def preflight(self, intent: Any) -> RiskPreflight:
        """Side-effect-free estimate; placement always re-evaluates."""
        return self.preview(intent)

    @property
    def state(self) -> RiskState | None:
        value = self.read()
        return None if value is None else value.evaluation.next_state

    @property
    def risk_mode(self) -> RiskMode:
        return self._controller._strategy_spec(self._strategy_id).risk_mode

    @property
    def clip_policy(self) -> ClipPolicy:
        return self._controller._strategy_spec(self._strategy_id).clip_policy

    @property
    def limits(self) -> Any:
        value = self.read()
        if value is not None:
            return value.limits
        return MappingProxyType(self._controller.limit_view(self._strategy_id))

    @property
    def is_trading_allowed(self) -> bool:
        snapshot = self._controller.latest_snapshot
        return bool(
            snapshot is not None
            and snapshot.state.disaster_state is DisasterState.CLEAR
            and snapshot.state.dynamic_level is not DynamicRiskLevel.LOCKED
            and not self._controller.reconciler.result.protection.lock_new_risk
        )

    @property
    def block_reasons(self) -> tuple[str, ...]:
        snapshot = self._controller.latest_snapshot
        reasons = set(snapshot.state.reason_codes if snapshot is not None else ())
        reasons.update(self._controller.reconciler.result.protection.reason_codes)
        return tuple(sorted(reasons))

    def decisions(self):
        return self._controller.journal.notices()

    def decision(self, decision_id: str):
        return self._controller.journal.get(decision_id)

    def latest_decision(self, *, intent_id: str | None = None):
        return self._controller.journal.latest(intent_id=intent_id)

    def on_decision(self, callback: Callable[[Any], None]) -> None:
        self._controller.journal.subscribe(callback)

    def callback_failures(self):
        return self._controller.journal.callback_failures()


class RuntimeRiskGateController:
    """One non-bypassable Gate, ledger, reconciler, and evidence chain per run."""

    def __init__(
        self,
        *,
        backend: ExecutionBackend,
        symbols: Sequence[str],
        strategy_id: str,
        risk_mode: RiskMode,
        clip_policy: ClipPolicy,
        limits: RuntimeRiskLimits,
        account_id: str = "runtime-account",
        run_id: str = "runtime-run",
        policy: RiskPolicy | None = None,
        policy_id: str = "runtime-risk-policy",
        policy_version: str = "runtime-risk-v1",
        model_version: str = "risk-kernel-r1",
        strategies: Sequence[RuntimeRiskStrategySpec] = (),
    ) -> None:
        if not isinstance(backend, ExecutionBackend):
            raise ValueError("backend must be ExecutionBackend")
        canonical_symbols = tuple(dict.fromkeys(str(item).strip().upper() for item in symbols))
        if not canonical_symbols or any(not item for item in canonical_symbols):
            raise ValueError("symbols must contain canonical symbols")
        if type(strategy_id) is not str or not strategy_id.strip():
            raise ValueError("strategy_id must be a non-empty string")
        if not isinstance(risk_mode, RiskMode) or not isinstance(clip_policy, ClipPolicy):
            raise ValueError("risk mode and clip policy must be risk enums")
        if not isinstance(limits, RuntimeRiskLimits):
            raise ValueError("limits must be RuntimeRiskLimits")
        configured_strategies = tuple(strategies) or (
            RuntimeRiskStrategySpec(
                strategy_id=strategy_id,
                risk_mode=risk_mode,
                clip_policy=clip_policy,
            ),
        )
        if any(not isinstance(item, RuntimeRiskStrategySpec) for item in configured_strategies):
            raise ValueError("strategies must contain RuntimeRiskStrategySpec values")
        strategy_ids = tuple(item.strategy_id for item in configured_strategies)
        if len(set(strategy_ids)) != len(strategy_ids):
            raise ValueError("strategy ids must be unique")
        if strategy_id not in strategy_ids:
            raise ValueError("default strategy_id must be present in strategies")
        default_spec = next(
            item for item in configured_strategies if item.strategy_id == strategy_id
        )
        if default_spec.risk_mode is not risk_mode or default_spec.clip_policy is not clip_policy:
            raise ValueError("default strategy settings differ from controller settings")
        self.backend = backend
        self.symbols = canonical_symbols
        self.strategy_id = strategy_id
        self.risk_mode = risk_mode
        self.clip_policy = clip_policy
        self.strategy_specs = MappingProxyType(
            {item.strategy_id: item for item in configured_strategies}
        )
        self.limits_config = limits
        self.account_id = account_id
        self.run_id = run_id
        self._policy = policy
        self._policy_identity = (policy_id, policy_version, model_version)
        self._profile: StrategyRiskProfile | None = None
        self._profiles: dict[str, StrategyRiskProfile] = {}
        self._reconciler: VenueRiskReconciler | None = None
        self._state: RiskState | None = None
        self._latest_snapshot: RiskSnapshot | None = None
        self._latest_facts: RuntimeRiskFacts | None = None
        self._snapshot_history: list[RiskSnapshot] = []
        self._snapshot_sequence = 0
        self._decision_sequence = 0
        self._source_sequence = 0
        self._fill_sequence = 0
        self._cumulative_fills: dict[str, Decimal] = {}
        self._reservation_by_engine: dict[str, str] = {}
        self._order_metadata: dict[str, tuple[str, OrderSide]] = {}
        self._external_orders: dict[str, OrderRiskSnapshot] = {}
        self.journal = RiskDecisionJournal()
        self._contexts = {
            item.strategy_id: RuntimeRiskContext(self, item.strategy_id)
            for item in configured_strategies
        }
        self.context = self._contexts[self.strategy_id]

    @property
    def policy(self) -> RiskPolicy:
        if self._policy is None:
            raise RuntimeError("risk policy is initialized with the first atomic snapshot")
        return self._policy

    @property
    def reconciler(self) -> VenueRiskReconciler:
        if self._reconciler is None:
            raise RuntimeError("risk reconciler is initialized with the first atomic snapshot")
        return self._reconciler

    @property
    def latest_snapshot(self) -> RiskSnapshot | None:
        return self._latest_snapshot

    def context_for(self, strategy_id: str) -> RuntimeRiskContext:
        try:
            return self._contexts[strategy_id]
        except KeyError as exc:
            raise KeyError(f"unknown runtime risk strategy {strategy_id!r}") from exc

    def _strategy_spec(self, strategy_id: str | None) -> RuntimeRiskStrategySpec:
        selected = self.strategy_id if strategy_id is None else strategy_id
        try:
            return self.strategy_specs[selected]
        except KeyError as exc:
            raise ValueError(f"unknown runtime risk strategy {selected!r}") from exc

    def authorize(
        self,
        *,
        engine_order_id: str,
        client_order_id: str,
        symbol: str,
        side: OrderSide,
        position_side: PositionSide,
        quantity: Decimal,
        reference_price: Decimal,
        leverage: Decimal,
        reduce_only: bool,
        liquidity_quantity_limit: Decimal,
        trading_rules: InstrumentTradingRules,
        facts: RuntimeRiskFacts,
        protection_plan: ProtectionPlan | None = None,
        audit_reason: str = "runtime-order",
        blocking_reason: str = "",
        strategy_id: str | None = None,
    ) -> RuntimeGateAuthorization:
        strategy = self._strategy_spec(strategy_id)
        self._ensure_initialized(facts)
        snapshot = self._build_snapshot(facts)
        self._latest_facts = facts
        evaluation = evaluate_risk(self.policy, snapshot)
        self._decision_sequence += 1
        intent_id = f"runtime-intent:{self._decision_sequence}"
        reservation_id = f"runtime-reservation:{self._decision_sequence}"
        intent = RiskOrderIntent(
            intent_id=intent_id,
            engine_order_id=engine_order_id,
            reservation_id=reservation_id,
            account_id=self.account_id,
            strategy_id=strategy.strategy_id,
            symbol=symbol,
            side=side,
            position_side=position_side,
            quantity=quantity,
            reference_price=reference_price,
            leverage_multiple=leverage,
            reduce_only=reduce_only,
            risk_mode=strategy.risk_mode,
            clip_policy=strategy.clip_policy,
            liquidity_quantity_limit=liquidity_quantity_limit,
            protection_plan=protection_plan,
            audit_reason=audit_reason,
            submitted_at_ms=max(facts.event_time_ms, snapshot.generated_at_ms),
        )
        gate = RiskGate(self.policy, self.reconciler.ledger)
        placement = gate.evaluate_and_reserve(
            RiskGateRequest(
                snapshot=snapshot,
                evaluation=evaluation,
                intent=intent,
                trading_rules=trading_rules,
                constraints=(
                    (
                        RiskGateConstraint(
                            rule_id=f"runtime.constraint.{blocking_reason}",
                            quantity_limit=Decimal(0),
                            scope=RiskScope.ORDER,
                            scope_id=intent_id,
                        ),
                    )
                    if blocking_reason
                    else ()
                ),
            ),
            decision_id=f"runtime-decision:{self._decision_sequence}",
            reservation_event_id=f"runtime-reserve:{self._decision_sequence}",
        )
        self._state = evaluation.next_state
        self._latest_snapshot = snapshot
        self.journal.publish(placement, intent=intent)
        if placement.reservation_event is not None:
            self.reconciler.register_reservation(
                placement.reservation_event,
                protection_plan=protection_plan,
            )
            assert placement.decision.reservation_id is not None
            self._reservation_by_engine[engine_order_id] = placement.decision.reservation_id
            self._order_metadata[engine_order_id] = (client_order_id, side)
            self._cumulative_fills[engine_order_id] = Decimal(0)
        accepted = placement.decision.outcome in {GateDecision.PASS, GateDecision.CLIP}
        return RuntimeGateAuthorization(
            accepted=accepted,
            approved_quantity=placement.decision.approved_quantity,
            reason=(
                ""
                if accepted
                else (blocking_reason or _runtime_reason(placement.decision.reason_codes))
            ),
            placement=placement,
            intent=intent,
        )

    def refresh(self, facts: RuntimeRiskFacts) -> RiskSnapshot:
        """Commit an atomic read snapshot without placing or reserving an order."""
        self._ensure_initialized(facts)
        self._latest_facts = facts
        snapshot = self._build_snapshot(facts)
        self._latest_snapshot = snapshot
        return snapshot

    def evidence_payload(
        self,
        *,
        generated_at_ms: int | None = None,
    ) -> dict[str, Any] | None:
        """Build and revalidate complete canonical evidence for this run."""
        if self._reconciler is None or self._latest_snapshot is None:
            return None
        latest_time = self._latest_snapshot.generated_at_ms
        generated = max(
            latest_time,
            latest_time if generated_at_ms is None else int(generated_at_ms),
        )
        report = build_risk_report(
            report_id=f"runtime-risk-evidence:{self.run_id}",
            policy=self.policy,
            snapshots=tuple(self._snapshot_history),
            notices=self.journal.notices(),
            ledger=self.reconciler.ledger,
            generated_at_ms=generated,
            activation_status=RiskActivationStatus.ACTIVE,
        )
        payload = risk_report_to_dict(report)
        validate_risk_report_payload(payload)
        return payload

    def preview(
        self,
        *,
        engine_order_id: str,
        symbol: str,
        side: OrderSide,
        position_side: PositionSide,
        quantity: Decimal,
        reference_price: Decimal,
        leverage: Decimal,
        reduce_only: bool,
        liquidity_quantity_limit: Decimal,
        trading_rules: InstrumentTradingRules,
        facts: RuntimeRiskFacts,
        protection_plan: ProtectionPlan | None = None,
        strategy_id: str | None = None,
    ) -> RiskPreflight:
        strategy = self._strategy_spec(strategy_id)
        self._ensure_initialized(facts)
        snapshot = self._build_snapshot(facts, commit=False)
        evaluation = evaluate_risk(self.policy, snapshot)
        intent = RiskOrderIntent(
            intent_id=f"runtime-preview:{self._decision_sequence + 1}",
            engine_order_id=engine_order_id,
            reservation_id=f"runtime-preview-reservation:{self._decision_sequence + 1}",
            account_id=self.account_id,
            strategy_id=strategy.strategy_id,
            symbol=symbol,
            side=side,
            position_side=position_side,
            quantity=quantity,
            reference_price=reference_price,
            leverage_multiple=leverage,
            reduce_only=reduce_only,
            risk_mode=strategy.risk_mode,
            clip_policy=strategy.clip_policy,
            liquidity_quantity_limit=liquidity_quantity_limit,
            protection_plan=protection_plan,
            audit_reason="runtime-preview",
            submitted_at_ms=max(facts.event_time_ms, snapshot.generated_at_ms),
        )
        return RiskGate(self.policy, self.reconciler.ledger).preflight(
            RiskGateRequest(
                snapshot=snapshot,
                evaluation=evaluation,
                intent=intent,
                trading_rules=trading_rules,
            )
        )

    def record_order_state(
        self,
        *,
        engine_order_id: str,
        status: OrderLifecycleStatus,
        cumulative_filled_quantity: Decimal,
        occurred_at_ms: int,
        venue_order_id: str | None = None,
        source_sequence: int | None = None,
        fill_sequence: int | None = None,
        reconciliation_id: str = "runtime-order-stream",
    ) -> None:
        if status in {OrderLifecycleStatus.DRAFT, OrderLifecycleStatus.SUBMITTING}:
            return
        reservation_id = self._reservation_by_engine.get(engine_order_id)
        if reservation_id is None:
            external = self._external_orders.get(engine_order_id)
            if external is not None:
                filled = min(
                    max(cumulative_filled_quantity, external.filled_quantity),
                    external.approved_quantity,
                )
                terminal = status in {
                    OrderLifecycleStatus.FILLED,
                    OrderLifecycleStatus.CANCELED,
                    OrderLifecycleStatus.REJECTED,
                    OrderLifecycleStatus.EXPIRED,
                }
                remaining = (
                    Decimal(0)
                    if terminal
                    else external.approved_quantity - filled
                )
                self._external_orders[engine_order_id] = replace(
                    external,
                    venue_order_id=venue_order_id or external.venue_order_id,
                    status=status,
                    filled_quantity=filled,
                    remaining_quantity=remaining,
                    released_quantity=(
                        external.approved_quantity - filled
                        if terminal
                        else Decimal(0)
                    ),
                    reconciliation_required=status is OrderLifecycleStatus.UNKNOWN,
                    order_version=f"runtime-external-order:{occurred_at_ms}",
                    updated_at_ms=occurred_at_ms,
                )
            return
        prior = self._cumulative_fills.get(engine_order_id, Decimal(0))
        if cumulative_filled_quantity > prior:
            self._fill_sequence += 1
        self._cumulative_fills[engine_order_id] = max(prior, cumulative_filled_quantity)
        self._source_sequence = max(
            self._source_sequence + 1,
            source_sequence if source_sequence is not None else 0,
        )
        self.reconciler.ingest(
            VenueOrderFact(
                fact_id=(
                    f"runtime-order:{engine_order_id}:{self._source_sequence}:"
                    f"{status.value}:{cumulative_filled_quantity}"
                ),
                cursor=VenueCursor(
                    source_id=self.reconciler.source_id,
                    source_epoch=self.reconciler.source_snapshot.recovery_epoch,
                    source_sequence=self._source_sequence,
                ),
                reconciliation_id=reconciliation_id,
                reservation_id=reservation_id,
                engine_order_id=engine_order_id,
                venue_order_id=venue_order_id,
                status=status,
                cumulative_filled_quantity=cumulative_filled_quantity,
                fill_sequence=(self._fill_sequence if fill_sequence is None else fill_sequence),
                occurred_at_ms=occurred_at_ms,
            )
        )

    def register_external_order(
        self,
        *,
        engine_order_id: str,
        client_order_id: str,
        venue_order_id: str | None,
        symbol: str,
        side: OrderSide,
        status: OrderLifecycleStatus,
        quantity: Decimal,
        filled_quantity: Decimal,
        reduce_only: bool,
        occurred_at_ms: int,
    ) -> None:
        """Register a venue order that has no Liang reservation."""
        approved = max(quantity, Decimal("0.00000001"))
        filled = min(max(filled_quantity, Decimal(0)), approved)
        terminal = status in {
            OrderLifecycleStatus.FILLED,
            OrderLifecycleStatus.CANCELED,
            OrderLifecycleStatus.REJECTED,
            OrderLifecycleStatus.EXPIRED,
        }
        self._external_orders[engine_order_id] = OrderRiskSnapshot(
            engine_order_id=engine_order_id,
            client_order_id=client_order_id,
            venue_order_id=venue_order_id,
            strategy_id=self.strategy_id,
            symbol=str(symbol).upper(),
            side=side,
            status=status,
            exposure_path=(
                ExposurePath.REDUCING if reduce_only else ExposurePath.UNPROTECTED
            ),
            requested_quantity=approved,
            approved_quantity=approved,
            filled_quantity=filled,
            remaining_quantity=(Decimal(0) if terminal else approved - filled),
            released_quantity=(approved - filled if terminal else Decimal(0)),
            protection_plan_id=None,
            reservation_id=None,
            reconciliation_required=status is OrderLifecycleStatus.UNKNOWN,
            order_version=f"runtime-external-order:{occurred_at_ms}",
            updated_at_ms=occurred_at_ms,
        )

    def reconcile_positions(
        self,
        facts: RuntimeRiskFacts,
        *,
        complete: bool,
        reconciliation_id: str,
        source_sequence: int | None = None,
        fill_watermark: int | None = None,
    ) -> None:
        self._ensure_initialized(facts)
        self._source_sequence = max(
            self._source_sequence + 1,
            source_sequence if source_sequence is not None else 0,
        )
        updates = _position_updates_for_runtime(
            self.account_id,
            tuple(self._profiles),
            self.strategy_id,
            self.symbols,
            facts.positions,
            self.reconciler.ledger.budget_snapshots(),
        )
        self.reconciler.ingest(
            VenuePositionFact(
                fact_id=f"runtime-position:{self._source_sequence}:{reconciliation_id}",
                cursor=VenueCursor(
                    source_id=self.reconciler.source_id,
                    source_epoch=self.reconciler.source_snapshot.recovery_epoch,
                    source_sequence=self._source_sequence,
                ),
                reconciliation_id=reconciliation_id,
                fill_watermark=(self._fill_sequence if fill_watermark is None else fill_watermark),
                updates=updates,
                occurred_at_ms=facts.event_time_ms,
                complete=complete,
            )
        )
        self._latest_facts = facts
        self._latest_snapshot = self._build_snapshot(facts)

    def read(self, strategy_id: str | None = None) -> RiskContextRead | None:
        snapshot = self._latest_snapshot
        selected = self.strategy_id if strategy_id is None else strategy_id
        profile = self._profiles.get(selected)
        if snapshot is None or profile is None:
            return None
        evaluation = evaluate_risk(self.policy, snapshot)
        budgets = self.reconciler.ledger.budget_snapshots()
        if self._latest_facts is not None:
            budgets = _budgets_with_account_gross(
                budgets,
                registered_symbols=self.symbols,
                positions=self._latest_facts.positions,
            )
        limits = __import__(
            "liang.risk.strategy_api",
            fromlist=["_limits_view"],
        )._limits_view(self.policy, snapshot, profile, evaluation, budgets=budgets)
        return RiskContextRead(
            policy=self.policy,
            snapshot=snapshot,
            profile=profile,
            evaluation=evaluation,
            limits=limits,
        )

    def limit_view(self, strategy_id: str | None = None) -> dict[str, Any]:
        strategy = self._strategy_spec(strategy_id)
        return {
            "policyId": self.policy.policy_id if self._policy is not None else "",
            "policyVersion": self.policy.policy_version if self._policy is not None else "",
            "maxLeverage": str(self.limits_config.max_leverage),
            "maxOrderNotional": str(self.limits_config.max_order_notional),
            "maxSymbolNotional": str(self.limits_config.max_symbol_notional),
            "maxAccountNotional": str(self.limits_config.max_account_notional),
            "maxOpenOrders": self.limits_config.max_open_orders,
            "strategyId": strategy.strategy_id,
            "riskMode": strategy.risk_mode.value,
            "clipPolicy": strategy.clip_policy.value,
        }

    def checkpoint_state(self) -> dict[str, Any]:
        """Return deterministic state needed for runtime checkpoint/resume."""
        if self._reconciler is None:
            return {
                "version": 1,
                "initialized": False,
                "backend": self.backend.value,
                "symbols": list(self.symbols),
                "strategyId": self.strategy_id,
                "riskMode": self.risk_mode.value,
                "clipPolicy": self.clip_policy.value,
                "strategies": _strategy_specs_to_dict(self.strategy_specs.values()),
            }
        assert self._profile is not None and self._state is not None
        return {
            "version": 1,
            "initialized": True,
            "backend": self.backend.value,
            "symbols": list(self.symbols),
            "strategyId": self.strategy_id,
            "riskMode": self.risk_mode.value,
            "clipPolicy": self.clip_policy.value,
            "strategies": _strategy_specs_to_dict(self.strategy_specs.values()),
            "policy": contract_to_dict(self.policy),
            "state": contract_to_dict(self._state),
            "latestSnapshot": (
                contract_to_dict(self._latest_snapshot)
                if self._latest_snapshot is not None
                else None
            ),
            "snapshotHistory": [
                contract_to_dict(item) for item in self._snapshot_history
            ],
            "journal": self.journal.checkpoint(),
            "latestFacts": (
                _runtime_facts_to_dict(self._latest_facts)
                if self._latest_facts is not None
                else None
            ),
            "venueCheckpoint": self._reconciler.checkpoint(),
            "snapshotSequence": self._snapshot_sequence,
            "decisionSequence": self._decision_sequence,
            "sourceSequence": self._source_sequence,
            "fillSequence": self._fill_sequence,
            "cumulativeFills": {
                key: str(value)
                for key, value in sorted(self._cumulative_fills.items())
            },
            "reservationByEngine": dict(sorted(self._reservation_by_engine.items())),
            "orderMetadata": {
                key: {"clientOrderId": value[0], "side": value[1].value}
                for key, value in sorted(self._order_metadata.items())
            },
        }

    def restore_state(self, value: Mapping[str, Any]) -> None:
        state = dict(value)
        if state.get("version") != 1:
            raise ValueError("unsupported runtime risk checkpoint version")
        expected = (
            self.backend.value,
            list(self.symbols),
            self.strategy_id,
            self.risk_mode.value,
            self.clip_policy.value,
        )
        actual = (
            state.get("backend"),
            state.get("symbols"),
            state.get("strategyId"),
            state.get("riskMode"),
            state.get("clipPolicy"),
        )
        if actual != expected:
            raise ValueError("runtime risk checkpoint identity differs from this session")
        checkpoint_strategies = state.get("strategies")
        if checkpoint_strategies is not None and checkpoint_strategies != _strategy_specs_to_dict(
            self.strategy_specs.values()
        ):
            raise ValueError("runtime risk checkpoint strategy set differs from this session")
        if not state.get("initialized"):
            return
        policy = contract_from_dict(state["policy"], RiskPolicy)
        risk_state = contract_from_dict(state["state"], RiskState)
        latest = (
            contract_from_dict(state["latestSnapshot"], RiskSnapshot)
            if state.get("latestSnapshot") is not None
            else None
        )
        assert isinstance(policy, RiskPolicy)
        assert isinstance(risk_state, RiskState)
        assert latest is None or isinstance(latest, RiskSnapshot)
        reconciler = VenueRiskReconciler.restore(str(state["venueCheckpoint"]))
        if reconciler.source_snapshot.backend is not self.backend:
            raise ValueError("runtime risk checkpoint backend mismatch")
        profiles = {
            item.strategy_id: item
            for item in reconciler.source_snapshot.strategies
        }
        profile = profiles.get(self.strategy_id)
        if profile is None:
            raise ValueError("runtime risk checkpoint is missing its strategy profile")
        if set(profiles) != set(self.strategy_specs):
            raise ValueError("runtime risk checkpoint strategy profiles differ")
        self._policy = policy
        self._profile = profile
        self._profiles = profiles
        self._state = risk_state
        self._latest_snapshot = latest
        history = state.get("snapshotHistory")
        if not isinstance(history, list) or not history:
            history = [state["latestSnapshot"]] if state.get("latestSnapshot") else []
        self._snapshot_history = []
        for item in history:
            snapshot = contract_from_dict(item, RiskSnapshot)
            assert isinstance(snapshot, RiskSnapshot)
            self._remember_snapshot(snapshot)
        journal = state.get("journal")
        if journal is not None:
            if not isinstance(journal, Mapping):
                raise ValueError("runtime risk journal checkpoint must be an object")
            self.journal.restore(journal)
        self._latest_facts = (
            _runtime_facts_from_dict(state["latestFacts"])
            if state.get("latestFacts") is not None
            else None
        )
        self._reconciler = reconciler
        self._snapshot_sequence = int(state["snapshotSequence"])
        self._decision_sequence = int(state["decisionSequence"])
        self._source_sequence = int(state["sourceSequence"])
        self._fill_sequence = int(state["fillSequence"])
        self._cumulative_fills = {
            str(key): Decimal(str(item))
            for key, item in dict(state["cumulativeFills"]).items()
        }
        self._reservation_by_engine = {
            str(key): str(item)
            for key, item in dict(state["reservationByEngine"]).items()
        }
        self._order_metadata = {
            str(key): (
                str(dict(item)["clientOrderId"]),
                OrderSide(str(dict(item)["side"])),
            )
            for key, item in dict(state["orderMetadata"]).items()
        }
        self._external_orders = {
            item.engine_order_id: item
            for item in (latest.orders if latest is not None else ())
            if item.reservation_id is None
        }

    def _ensure_initialized(self, facts: RuntimeRiskFacts) -> None:
        if self._reconciler is not None:
            return
        now = facts.event_time_ms
        if self._policy is None:
            self._policy = _runtime_policy(
                limits=self.limits_config,
                created_at_ms=max(0, now - 1),
                policy_id=self._policy_identity[0],
                policy_version=self._policy_identity[1],
                model_version=self._policy_identity[2],
                risk_mode=self.risk_mode,
                clip_policy=self.clip_policy,
            )
        self._profiles = {
            spec.strategy_id: StrategyRiskProfile(
                strategy_id=spec.strategy_id,
                policy_id=self.policy.policy_id,
                policy_version=self.policy.policy_version,
                risk_mode=spec.risk_mode,
                clip_policy=spec.clip_policy,
                dynamic_risk_budget_amount=(
                    spec.dynamic_risk_budget
                    or self.limits_config.dynamic_strategy_budget
                    or self.policy.budgets.default_strategy_risk_budget_amount
                    if spec.risk_mode is RiskMode.DYNAMIC
                    else None
                ),
            )
            for spec in self.strategy_specs.values()
        }
        self._profile = self._profiles[self.strategy_id]
        self._state = _initial_state(facts.account.equity, now)
        source = self._snapshot_from_facts(
            facts,
            budgets=_initial_budgets(
                account_id=self.account_id,
                profiles=tuple(self._profiles.values()),
                default_strategy_id=self.strategy_id,
                symbols=self.symbols,
                positions=facts.positions,
                policy=self.policy,
                occurred_at_ms=now,
            ),
            orders=tuple(self._external_orders.values()),
            snapshot_id="runtime-risk-source",
            generated_at_ms=now,
            snapshot_sequence=0,
        )
        self._reconciler = VenueRiskReconciler(
            source,
            source_id=f"runtime:{self.backend.value.lower()}:{self.run_id}",
        )
        self._latest_snapshot = source
        self._latest_facts = facts
        self._remember_snapshot(source)

    def _build_snapshot(
        self,
        facts: RuntimeRiskFacts,
        *,
        commit: bool = True,
    ) -> RiskSnapshot:
        sequence = self._snapshot_sequence + 1
        if commit:
            self._snapshot_sequence = sequence
        budgets = self.reconciler.ledger.budget_snapshots()
        orders = self._order_snapshots()
        generated_at_ms = max(
            facts.event_time_ms,
            self._latest_snapshot.generated_at_ms if self._latest_snapshot is not None else 0,
            *(item.updated_at_ms for item in budgets),
            *(item.updated_at_ms for item in orders),
        )
        snapshot = self._snapshot_from_facts(
            facts,
            budgets=budgets,
            orders=orders,
            snapshot_id=f"runtime-risk-snapshot:{sequence}",
            generated_at_ms=generated_at_ms,
            snapshot_sequence=sequence,
        )
        if commit:
            self._latest_snapshot = snapshot
            self._remember_snapshot(snapshot)
        return snapshot

    def _remember_snapshot(self, snapshot: RiskSnapshot) -> None:
        existing = next(
            (
                item
                for item in self._snapshot_history
                if item.snapshot_id == snapshot.snapshot_id
            ),
            None,
        )
        if existing is not None:
            if existing != snapshot:
                raise ValueError("risk snapshot id identifies conflicting evidence")
            return
        self._snapshot_history.append(snapshot)

    def _snapshot_from_facts(
        self,
        facts: RuntimeRiskFacts,
        *,
        budgets: tuple[RiskBudgetSnapshot, ...],
        orders: tuple[OrderRiskSnapshot, ...],
        snapshot_id: str,
        generated_at_ms: int,
        snapshot_sequence: int,
    ) -> RiskSnapshot:
        gross_by_symbol = _gross_by_symbol(self.symbols, facts.positions)
        long_quantities, short_quantities = _directional_quantities_by_symbol(
            self.symbols,
            facts.positions,
        )
        gross = _account_gross(facts.positions)
        account = facts.account
        data_age = max(0, generated_at_ms - min(account.updated_at_ms, generated_at_ms))
        state = self._state or _initial_state(account.equity, generated_at_ms)
        protection = (
            self._reconciler.result.protection if self._reconciler is not None else None
        )
        if protection is not None and protection.halt:
            state = replace(
                state,
                state_id=f"{state.state_id}:protection-halt",
                state_version=state.state_version + 1,
                disaster_state=DisasterState.HALTED,
                dynamic_level=DynamicRiskLevel.LOCKED,
                dynamic_multiplier=Decimal(0),
                reason_codes=tuple(sorted(set(state.reason_codes) | set(protection.reason_codes))),
                evaluated_at_ms=generated_at_ms,
                last_transition_at_ms=generated_at_ms,
                entered_at_ms=min(state.entered_at_ms, generated_at_ms),
                manual_recovery_required=True,
            )
        elif protection is not None and protection.lock_new_risk:
            state = replace(
                state,
                state_id=f"{state.state_id}:protection-lock",
                state_version=state.state_version + 1,
                dynamic_level=DynamicRiskLevel.LOCKED,
                dynamic_multiplier=Decimal(0),
                reason_codes=tuple(sorted(set(state.reason_codes) | set(protection.reason_codes))),
                evaluated_at_ms=generated_at_ms,
                last_transition_at_ms=generated_at_ms,
                entered_at_ms=min(state.entered_at_ms, generated_at_ms),
            )
        instruments = tuple(
            InstrumentRiskSnapshot(
                symbol=symbol,
                mark_price=_mark_for(symbol, facts.positions),
                price_source=(
                    PriceSource.MARK if _mark_for(symbol, facts.positions) is not None else None
                ),
                long_quantity=long_quantities[symbol],
                short_quantity=short_quantities[symbol],
                unprotected_quantity=(
                    long_quantities[symbol] + short_quantities[symbol]
                ),
                gross_notional_amount=gross_by_symbol[symbol],
                market_version=f"runtime-market:{snapshot_sequence}:{symbol}",
                data_quality=facts.data_quality,
                updated_at_ms=generated_at_ms,
            )
            for symbol in self.symbols
        )
        return RiskSnapshot(
            snapshot_id=snapshot_id,
            run_id=self.run_id,
            backend=self.backend,
            risk_currency=self.policy.risk_currency,
            model_version=self.policy.model_version,
            account=AccountRiskSnapshot(
                account_id=self.account_id,
                account_version=f"runtime-account:{snapshot_sequence}",
                equity_amount=account.equity,
                wallet_balance_amount=account.wallet_balance,
                available_balance_amount=account.available_balance,
                initial_margin_amount=account.initial_margin,
                maintenance_margin_amount=account.maintenance_margin,
                gross_notional_amount=gross,
                updated_at_ms=min(account.updated_at_ms, generated_at_ms),
                is_reconciled=(
                    account.reconciled
                    and (
                        self._reconciler is None
                        or self._reconciler.result.reconciliation_complete
                    )
                ),
            ),
            strategies=tuple(
                self._profiles[key] for key in sorted(self._profiles)
            ),
            instruments=instruments,
            budgets=budgets,
            orders=orders,
            data_quality=DataQualitySnapshot(
                status=facts.data_quality,
                market_data_age_ms=0,
                account_data_age_ms=data_age,
                order_data_age_ms=0,
                reason_codes=facts.data_quality_reasons,
                source_version=f"runtime-quality:{snapshot_sequence}",
                as_of_ms=generated_at_ms,
            ),
            state=replace(state, evaluated_at_ms=generated_at_ms),
            order_book_version=f"runtime-orders:{self._source_sequence}",
            reconciliation_id=(
                self._reconciler.result.reconciliation_id
                if self._reconciler is not None
                else "runtime-initial"
            ),
            recovery_epoch=(
                self._reconciler.source_snapshot.recovery_epoch
                if self._reconciler is not None
                else 0
            ),
            event_time_ms=min(facts.event_time_ms, generated_at_ms),
            generated_at_ms=generated_at_ms,
        )

    def _order_snapshots(self) -> tuple[OrderRiskSnapshot, ...]:
        decisions = {
            event.reservation_after.reservation_id: event.decision
            for event in self.reconciler.ledger.events()
            if getattr(event, "event_type", None) is not None
            and event.event_type is __import__(
                "liang.risk", fromlist=["ReservationEventType"]
            ).ReservationEventType.RESERVED
            and event.decision is not None
        }
        values = []
        for reservation in self.reconciler.ledger.reservations():
            decision = decisions[reservation.reservation_id]
            client_id, side = self._order_metadata.get(
                reservation.engine_order_id,
                (reservation.engine_order_id, OrderSide.BUY),
            )
            values.append(
                OrderRiskSnapshot(
                    engine_order_id=reservation.engine_order_id,
                    client_order_id=client_id,
                    venue_order_id=None,
                    strategy_id=reservation.strategy_id,
                    symbol=reservation.symbol,
                    side=side,
                    status=reservation.order_status,
                    exposure_path=reservation.exposure_path,
                    requested_quantity=decision.requested_quantity,
                    approved_quantity=reservation.approved_quantity,
                    filled_quantity=reservation.filled_quantity,
                    remaining_quantity=reservation.remaining_quantity,
                    released_quantity=reservation.released_quantity,
                    protection_plan_id=reservation.protection_plan_id,
                    reservation_id=reservation.reservation_id,
                    reconciliation_required=reservation.reconciliation_required,
                    order_version=f"runtime-order:{reservation.reservation_version}",
                    updated_at_ms=reservation.updated_at_ms,
                )
            )
        values.extend(self._external_orders.values())
        return tuple(sorted(values, key=lambda item: item.engine_order_id))


def _runtime_policy(
    *,
    limits: RuntimeRiskLimits,
    created_at_ms: int,
    policy_id: str,
    policy_version: str,
    model_version: str,
    risk_mode: RiskMode,
    clip_policy: ClipPolicy,
) -> RiskPolicy:
    account_budget = limits.dynamic_account_budget or limits.max_account_notional
    strategy_budget = min(
        limits.dynamic_strategy_budget or account_budget,
        account_budget,
    )
    symbol_budget = min(
        limits.dynamic_symbol_budget or strategy_budget,
        strategy_budget,
    )
    return RiskPolicy(
        policy_id=policy_id,
        policy_version=policy_version,
        model_version=model_version,
        created_at_ms=created_at_ms,
        risk_currency="USDT",
        timezone="UTC",
        default_risk_mode=risk_mode,
        default_clip_policy=clip_policy,
        hard_limits=HardRiskLimits(
            max_leverage_multiple=limits.max_leverage,
            max_order_notional_amount=limits.max_order_notional,
            max_symbol_gross_notional_amount=limits.max_symbol_notional,
            max_account_gross_notional_amount=limits.max_account_notional,
            max_margin_utilization_ratio=limits.max_margin_utilization,
            max_open_orders=limits.max_open_orders,
            max_snapshot_age_ms=limits.max_snapshot_age_ms,
            halt_drawdown_ratio=Decimal("0.5"),
            halt_margin_utilization_ratio=Decimal("0.99"),
        ),
        budgets=RiskBudgetPolicy(
            account_risk_budget_amount=account_budget,
            default_strategy_risk_budget_amount=strategy_budget,
            default_symbol_risk_budget_amount=symbol_budget,
            unprotected_budget_multiplier=Decimal(1),
        ),
        costs=RiskCostPolicy(
            round_trip_fee_ratio=Decimal(0),
            round_trip_slippage_ratio=Decimal(0),
            gap_latency_buffer_ratio=Decimal(0),
        ),
        state_multipliers=DynamicStateMultipliers(
            normal=Decimal(1),
            caution=Decimal("0.5"),
            deleverage=Decimal("0.25"),
            locked=Decimal(0),
        ),
        rules=(),
    )


def _initial_state(equity: Decimal, now: int) -> RiskState:
    return RiskState(
        state_id="runtime-risk-state:1",
        state_version=1,
        risk_currency="USDT",
        dynamic_level=DynamicRiskLevel.NORMAL,
        dynamic_multiplier=Decimal(1),
        disaster_state=DisasterState.CLEAR,
        reason_codes=(),
        entered_at_ms=now,
        last_transition_at_ms=now,
        evaluated_at_ms=now,
        minimum_hold_until_ms=None,
        recovery_conditions=(),
        manual_recovery_required=False,
        equity_high_watermark_amount=max(equity, Decimal(0)),
        trading_day_start_ms=now,
        trading_day_start_equity_amount=equity,
        consecutive_loss_count=0,
    )


def _initial_budgets(
    *,
    account_id: str,
    profiles: tuple[StrategyRiskProfile, ...],
    default_strategy_id: str,
    symbols: tuple[str, ...],
    positions: tuple[RuntimeRiskPositionFacts, ...],
    policy: RiskPolicy,
    occurred_at_ms: int,
) -> tuple[RiskBudgetSnapshot, ...]:
    gross_by_symbol = _gross_by_symbol(symbols, positions)
    strategy_total = sum(gross_by_symbol.values(), Decimal(0))
    any_dynamic = any(item.risk_mode is RiskMode.DYNAMIC for item in profiles)
    values = [
        RiskBudgetSnapshot(
            scope=RiskScope.ACCOUNT,
            account_id=account_id,
            strategy_id=None,
            symbol=None,
            order_id=None,
            position_risk_amount=strategy_total,
            reserved_risk_amount=Decimal(0),
            unprotected_risk_amount=strategy_total,
            gross_notional_amount=strategy_total,
            dynamic_risk_limit_amount=(
                policy.budgets.account_risk_budget_amount if any_dynamic else None
            ),
            hard_notional_limit_amount=policy.hard_limits.max_account_gross_notional_amount,
            data_version="runtime-budget:account:0",
            updated_at_ms=occurred_at_ms,
        ),
    ]
    for profile in profiles:
        profile_total = (
            strategy_total if profile.strategy_id == default_strategy_id else Decimal(0)
        )
        values.append(
            RiskBudgetSnapshot(
                scope=RiskScope.STRATEGY,
                account_id=account_id,
                strategy_id=profile.strategy_id,
                symbol=None,
                order_id=None,
                position_risk_amount=profile_total,
                reserved_risk_amount=Decimal(0),
                unprotected_risk_amount=profile_total,
                gross_notional_amount=profile_total,
                dynamic_risk_limit_amount=profile.dynamic_risk_budget_amount,
                hard_notional_limit_amount=policy.hard_limits.max_account_gross_notional_amount,
                data_version=f"runtime-budget:strategy:{profile.strategy_id}:0",
                updated_at_ms=occurred_at_ms,
            )
        )
        for symbol in symbols:
            gross = (
                gross_by_symbol[symbol]
                if profile.strategy_id == default_strategy_id
                else Decimal(0)
            )
            values.append(
                RiskBudgetSnapshot(
                    scope=RiskScope.SYMBOL,
                    account_id=account_id,
                    strategy_id=profile.strategy_id,
                    symbol=symbol,
                    order_id=None,
                    position_risk_amount=gross,
                    reserved_risk_amount=Decimal(0),
                    unprotected_risk_amount=gross,
                    gross_notional_amount=gross,
                    dynamic_risk_limit_amount=(
                        policy.budgets.default_symbol_risk_budget_amount
                        if profile.risk_mode is RiskMode.DYNAMIC
                        else None
                    ),
                    hard_notional_limit_amount=policy.hard_limits.max_symbol_gross_notional_amount,
                    data_version=(
                        f"runtime-budget:symbol:{profile.strategy_id}:{symbol}:0"
                    ),
                    updated_at_ms=occurred_at_ms,
                )
            )
    return tuple(values)


def _position_updates_for_runtime(
    account_id: str,
    strategy_ids: tuple[str, ...],
    default_strategy_id: str,
    symbols: tuple[str, ...],
    positions: tuple[RuntimeRiskPositionFacts, ...],
    budgets: tuple[RiskBudgetSnapshot, ...],
) -> tuple[PositionRiskUpdate, ...]:
    gross_by_symbol = _gross_by_symbol(symbols, positions)
    registered_total = sum(gross_by_symbol.values(), Decimal(0))
    budget_by_strategy_symbol = {
        (item.strategy_id, item.symbol): item
        for item in budgets
        if item.scope is RiskScope.SYMBOL and item.strategy_id is not None
    }
    allocated = {
        strategy_id: {symbol: Decimal(0) for symbol in symbols}
        for strategy_id in strategy_ids
    }
    for symbol in symbols:
        actual = gross_by_symbol[symbol]
        weights: dict[str, Decimal] = {}
        for strategy_id in strategy_ids:
            budget = budget_by_strategy_symbol.get((strategy_id, symbol))
            weights[strategy_id] = (
                max(budget.position_risk_amount, Decimal(0))
                if budget is not None
                else Decimal(0)
            )
        weight_total = sum(weights.values(), Decimal(0))
        if weight_total == 0:
            allocated[default_strategy_id][symbol] = actual
            continue
        remaining = actual
        weighted_ids = [key for key in sorted(strategy_ids) if weights[key] > 0]
        for strategy_id in weighted_ids[:-1]:
            share = actual * weights[strategy_id] / weight_total
            allocated[strategy_id][symbol] = share
            remaining -= share
        allocated[weighted_ids[-1]][symbol] = remaining
    values = [
        PositionRiskUpdate(
            scope=RiskScope.ACCOUNT,
            account_id=account_id,
            strategy_id=None,
            symbol=None,
            position_risk_amount=registered_total,
            unprotected_position_risk_amount=registered_total,
            gross_position_notional_amount=registered_total,
        ),
    ]
    for strategy_id in strategy_ids:
        strategy_total = sum(allocated[strategy_id].values(), Decimal(0))
        values.append(
            PositionRiskUpdate(
                scope=RiskScope.STRATEGY,
                account_id=account_id,
                strategy_id=strategy_id,
                symbol=None,
                position_risk_amount=strategy_total,
                unprotected_position_risk_amount=strategy_total,
                gross_position_notional_amount=strategy_total,
            )
        )
        values.extend(
            PositionRiskUpdate(
                scope=RiskScope.SYMBOL,
                account_id=account_id,
                strategy_id=strategy_id,
                symbol=symbol,
                position_risk_amount=allocated[strategy_id][symbol],
                unprotected_position_risk_amount=allocated[strategy_id][symbol],
                gross_position_notional_amount=allocated[strategy_id][symbol],
            )
            for symbol in symbols
        )
    return tuple(values)


def _gross_by_symbol(
    symbols: tuple[str, ...],
    positions: tuple[RuntimeRiskPositionFacts, ...],
) -> dict[str, Decimal]:
    result = {symbol: Decimal(0) for symbol in symbols}
    for item in positions:
        if item.symbol in result:
            result[item.symbol] += abs(item.quantity) * item.mark_price
    return result


def _account_gross(
    positions: tuple[RuntimeRiskPositionFacts, ...],
) -> Decimal:
    return sum(
        (abs(item.quantity) * item.mark_price for item in positions),
        Decimal(0),
    )


def _budgets_with_account_gross(
    budgets: tuple[RiskBudgetSnapshot, ...],
    *,
    registered_symbols: tuple[str, ...],
    positions: tuple[RuntimeRiskPositionFacts, ...],
) -> tuple[RiskBudgetSnapshot, ...]:
    registered = sum(
        _gross_by_symbol(registered_symbols, positions).values(),
        Decimal(0),
    )
    external = max(_account_gross(positions) - registered, Decimal(0))
    if external == 0:
        return budgets
    return tuple(
        replace(
            item,
            position_risk_amount=item.position_risk_amount + external,
            unprotected_risk_amount=item.unprotected_risk_amount + external,
            gross_notional_amount=item.gross_notional_amount + external,
        )
        if item.scope is RiskScope.ACCOUNT
        else item
        for item in budgets
    )


def _directional_quantities_by_symbol(
    symbols: tuple[str, ...],
    positions: tuple[RuntimeRiskPositionFacts, ...],
) -> tuple[dict[str, Decimal], dict[str, Decimal]]:
    long = {symbol: Decimal(0) for symbol in symbols}
    short = {symbol: Decimal(0) for symbol in symbols}
    for item in positions:
        if item.symbol not in long:
            continue
        if item.quantity >= 0:
            long[item.symbol] += item.quantity
        else:
            short[item.symbol] += abs(item.quantity)
    return long, short


def _mark_for(
    symbol: str,
    positions: tuple[RuntimeRiskPositionFacts, ...],
) -> Decimal | None:
    matches = [item.mark_price for item in positions if item.symbol == symbol]
    return matches[-1] if matches else None


def _runtime_reason(reason_codes: tuple[str, ...]) -> str:
    if not reason_codes:
        return "risk-rejected"
    specific = next(
        (code for code in reason_codes if code != "risk.gate.all_or_none"),
        reason_codes[0],
    )
    return _REASON_MAP.get(specific, specific)


def _runtime_facts_to_dict(value: RuntimeRiskFacts) -> dict[str, Any]:
    return {
        "account": {
            "equity": str(value.account.equity),
            "walletBalance": str(value.account.wallet_balance),
            "availableBalance": str(value.account.available_balance),
            "initialMargin": str(value.account.initial_margin),
            "maintenanceMargin": str(value.account.maintenance_margin),
            "updatedAtMs": value.account.updated_at_ms,
            "reconciled": value.account.reconciled,
        },
        "positions": [
            {
                "symbol": item.symbol,
                "quantity": str(item.quantity),
                "markPrice": str(item.mark_price),
                "updatedAtMs": item.updated_at_ms,
            }
            for item in value.positions
        ],
        "eventTimeMs": value.event_time_ms,
        "dataQuality": value.data_quality.value,
        "dataQualityReasons": list(value.data_quality_reasons),
    }


def _runtime_facts_from_dict(value: Any) -> RuntimeRiskFacts:
    if not isinstance(value, Mapping):
        raise ValueError("runtime risk facts checkpoint must be an object")
    account = dict(value["account"])
    positions = value["positions"]
    if not isinstance(positions, list):
        raise ValueError("runtime risk position checkpoint must be an array")
    return RuntimeRiskFacts(
        account=RuntimeRiskAccountFacts(
            equity=Decimal(str(account["equity"])),
            wallet_balance=Decimal(str(account["walletBalance"])),
            available_balance=Decimal(str(account["availableBalance"])),
            initial_margin=Decimal(str(account["initialMargin"])),
            maintenance_margin=Decimal(str(account["maintenanceMargin"])),
            updated_at_ms=int(account["updatedAtMs"]),
            reconciled=bool(account["reconciled"]),
        ),
        positions=tuple(
            RuntimeRiskPositionFacts(
                symbol=str(dict(item)["symbol"]),
                quantity=Decimal(str(dict(item)["quantity"])),
                mark_price=Decimal(str(dict(item)["markPrice"])),
                updated_at_ms=int(dict(item)["updatedAtMs"]),
            )
            for item in positions
        ),
        event_time_ms=int(value["eventTimeMs"]),
        data_quality=DataQualityStatus(str(value["dataQuality"])),
        data_quality_reasons=tuple(str(item) for item in value["dataQualityReasons"]),
    )


def decimal_from_number(value: Any, *, fallback: Decimal | None = None) -> Decimal:
    try:
        parsed = Decimal(str(value))
    except Exception:
        if fallback is not None:
            return fallback
        raise ValueError("runtime risk value must be numeric") from None
    if not parsed.is_finite():
        if fallback is not None:
            return fallback
        raise ValueError("runtime risk value must be finite")
    return parsed


def positive_limit(value: Any, *, fallback: Decimal = _UNBOUNDED) -> Decimal:
    if value is None:
        return fallback
    parsed = decimal_from_number(value)
    return parsed if parsed > 0 else fallback


def resolve_strategy_risk_settings(
    strategy: Any,
) -> tuple[str, RiskMode, ClipPolicy]:
    strategy_id = str(getattr(strategy, "id", "runtime-strategy") or "runtime-strategy")
    raw_mode = str(getattr(strategy, "risk_mode", "guardrail_only"))
    raw_clip = str(getattr(strategy, "risk_clip_policy", "all_or_none"))
    modes = {
        "dynamic": RiskMode.DYNAMIC,
        "guardrail_only": RiskMode.GUARDRAIL_ONLY,
    }
    clips = {
        "auto": ClipPolicy.AUTO,
        "all_or_none": ClipPolicy.ALL_OR_NONE,
    }
    if raw_mode not in modes or raw_clip not in clips:
        raise ValueError("strategy risk declaration is outside the frozen contract")
    return strategy_id, modes[raw_mode], clips[raw_clip]


def build_runtime_risk_evidence(
    controller: RuntimeRiskGateController,
    *,
    generated_at_ms: int,
) -> dict[str, Any]:
    """Return report facts and explicit enforcement status without overclaiming."""
    try:
        payload = controller.evidence_payload(generated_at_ms=generated_at_ms)
    except Exception as exc:  # evidence failure must remain visible and fail closed
        return {
            "riskCapabilityStatus": "active",
            "riskEnforcementStatus": "invalid",
            "riskEvidence": None,
            "riskEvidenceError": f"{type(exc).__name__}: {exc}",
        }
    if payload is None:
        return {
            "riskCapabilityStatus": "active",
            "riskEnforcementStatus": "unavailable",
            "riskEvidence": None,
            "riskEvidenceError": "",
        }
    return {
        "riskCapabilityStatus": "active",
        "riskEnforcementStatus": "enforced",
        "riskEvidence": payload,
        "riskEvidenceError": "",
    }


def _strategy_specs_to_dict(
    values: Iterable[RuntimeRiskStrategySpec],
) -> list[dict[str, Any]]:
    return [
        {
            "strategyId": item.strategy_id,
            "riskMode": item.risk_mode.value,
            "clipPolicy": item.clip_policy.value,
            "dynamicRiskBudget": (
                str(item.dynamic_risk_budget)
                if item.dynamic_risk_budget is not None
                else None
            ),
        }
        for item in sorted(values, key=lambda value: value.strategy_id)
    ]


__all__ = [
    "RuntimeGateAuthorization",
    "RuntimeRiskAccountFacts",
    "RuntimeRiskContext",
    "build_runtime_risk_evidence",
    "RuntimeRiskFacts",
    "RuntimeRiskGateController",
    "RuntimeRiskLimits",
    "RuntimeRiskPositionFacts",
    "RuntimeRiskStrategySpec",
    "decimal_from_number",
    "positive_limit",
    "resolve_strategy_risk_settings",
]
