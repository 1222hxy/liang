"""Thread-safe R2 risk-budget and reservation ledger.

The ledger is deliberately independent from order gateways.  It accepts an
already frozen RiskDecision, atomically checks dynamic budgets, records held
risk, and then consumes explicit venue/order facts through ledger events.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Context, Decimal, ROUND_HALF_EVEN
from threading import RLock
from typing import Callable, TypeVar

from .contracts import (
    ExposurePath,
    GateDecision,
    OrderLifecycleStatus,
    ReservationStatus,
    RiskBudgetSnapshot,
    RiskDecision,
    RiskMode,
    RiskReservation,
    RiskScope,
    RiskSnapshot,
)
from .errors import RiskBudgetExceeded, RiskLedgerConflict, RiskLedgerError
from .ledger_events import (
    ReservationEventType,
    RiskLedgerEvent,
    transition_reservation,
)
from .ledger_positions import (
    PositionRiskReconciliationEvent,
    PositionRiskUpdate,
    position_update_key,
)


_DECIMAL_CONTEXT = Context(prec=34, rounding=ROUND_HALF_EVEN)
_BudgetKey = tuple[str, str, str, str, str]
RiskLedgerRecord = RiskLedgerEvent | PositionRiskReconciliationEvent
T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class _ReservationAllocation:
    reserved_risk: Decimal
    position_risk: Decimal
    unprotected_risk: Decimal
    gross_notional: Decimal


_ZERO_ALLOCATION = _ReservationAllocation(
    reserved_risk=Decimal(0),
    position_risk=Decimal(0),
    unprotected_risk=Decimal(0),
    gross_notional=Decimal(0),
)


class RiskLedger:
    """Atomic in-memory ledger developed offline before the R7 cutover."""

    def __init__(self, source_snapshot: RiskSnapshot):
        if not isinstance(source_snapshot, RiskSnapshot):
            raise RiskLedgerError("source_snapshot must be RiskSnapshot")
        budgets: dict[_BudgetKey, RiskBudgetSnapshot] = {}
        for budget in source_snapshot.budgets:
            key = _budget_key(budget)
            if key in budgets:
                raise RiskLedgerConflict(f"duplicate initial budget key: {key}")
            budgets[key] = budget
        self._source_snapshot = source_snapshot
        self._budgets = budgets
        self._reservations: dict[str, RiskReservation] = {}
        self._decisions: dict[str, RiskDecision] = {}
        self._decision_ids: dict[str, str] = {}
        self._engine_order_ids: dict[str, str] = {}
        self._events: list[RiskLedgerRecord] = []
        self._events_by_id: dict[str, RiskLedgerRecord] = {}
        self._position_source_versions: dict[str, str] = {}
        self._ledger_sequence = 0
        self._lock = RLock()

    @property
    def source_snapshot(self) -> RiskSnapshot:
        return self._source_snapshot

    @property
    def ledger_sequence(self) -> int:
        with self._lock:
            return self._ledger_sequence

    def budget_snapshots(self) -> tuple[RiskBudgetSnapshot, ...]:
        with self._lock:
            return tuple(
                self._budgets[key]
                for key in sorted(self._budgets)
            )

    def reservations(self) -> tuple[RiskReservation, ...]:
        with self._lock:
            return tuple(
                self._reservations[key]
                for key in sorted(self._reservations)
            )

    def events(self) -> tuple[RiskLedgerRecord, ...]:
        with self._lock:
            return tuple(self._events)

    def checkpoint_view(
        self,
    ) -> tuple[RiskSnapshot, int, tuple[RiskLedgerRecord, ...]]:
        """Freeze source, sequence, and events under one lock acquisition."""
        with self._lock:
            return (
                self._source_snapshot,
                self._ledger_sequence,
                tuple(self._events),
            )

    def get_reservation(self, reservation_id: str) -> RiskReservation | None:
        with self._lock:
            return self._reservations.get(reservation_id)

    def run_atomically(self, operation: Callable[[], T]) -> T:
        """Run a Gate-owned calculation and reservation under the ledger lock."""
        if not callable(operation):
            raise RiskLedgerError("atomic ledger operation must be callable")
        with self._lock:
            return operation()

    def reserve(
        self,
        decision: RiskDecision,
        *,
        engine_order_id: str,
        event_id: str,
        occurred_at_ms: int,
    ) -> RiskLedgerEvent:
        """Atomically reserve one approved risk-increasing decision."""
        with self._lock:
            existing = self._events_by_id.get(event_id)
            if existing is not None:
                if _same_reserve_command(
                    existing,
                    decision,
                    engine_order_id=engine_order_id,
                    occurred_at_ms=occurred_at_ms,
                ):
                    return existing
                raise RiskLedgerConflict(f"event_id collision: {event_id}")
            self._validate_decision_for_reserve(
                decision,
                engine_order_id=engine_order_id,
                event_id=event_id,
                occurred_at_ms=occurred_at_ms,
            )
            reservation_id = decision.reservation_id
            assert reservation_id is not None
            if reservation_id in self._reservations:
                raise RiskLedgerConflict(
                    f"reservation_id already exists: {reservation_id}"
                )
            if decision.decision_id in self._decision_ids:
                raise RiskLedgerConflict(
                    f"decision_id already reserved: {decision.decision_id}"
                )
            if engine_order_id in self._engine_order_ids:
                raise RiskLedgerConflict(
                    f"engine_order_id already exists: {engine_order_id}"
                )

            base_keys = self._applicable_base_budget_keys(decision)
            self._check_budget_times(base_keys, occurred_at_ms)
            self._check_hard_notional_room(
                base_keys,
                decision.approved_notional_amount,
            )
            if decision.risk_mode is RiskMode.DYNAMIC:
                self._check_dynamic_budget_room(
                    base_keys,
                    decision.reserved_risk_amount,
                )
            sequence = self._ledger_sequence + 1
            reservation = RiskReservation(
                reservation_id=reservation_id,
                decision_id=decision.decision_id,
                engine_order_id=engine_order_id,
                account_id=decision.account_id,
                strategy_id=decision.strategy_id,
                symbol=decision.symbol,
                status=ReservationStatus.HELD,
                order_status=OrderLifecycleStatus.SUBMITTING,
                exposure_path=decision.exposure_path,
                risk_currency=decision.risk_currency,
                approved_quantity=decision.approved_quantity,
                filled_quantity=Decimal(0),
                remaining_quantity=decision.approved_quantity,
                released_quantity=Decimal(0),
                approved_risk_amount=decision.reserved_risk_amount,
                held_risk_amount=decision.reserved_risk_amount,
                converted_risk_amount=Decimal(0),
                released_risk_amount=Decimal(0),
                protection_plan_id=decision.protection_plan_id,
                reconciliation_required=False,
                reservation_version=1,
                last_event_id=event_id,
                created_at_ms=occurred_at_ms,
                updated_at_ms=occurred_at_ms,
            )
            event = RiskLedgerEvent(
                event_id=event_id,
                ledger_sequence=sequence,
                event_type=ReservationEventType.RESERVED,
                reservation_before_version=None,
                reservation_after=reservation,
                decision=decision,
                occurred_at_ms=occurred_at_ms,
            )
            candidate_budgets = dict(self._budgets)
            order_key = _order_budget_key(reservation)
            if order_key in candidate_budgets:
                raise RiskLedgerConflict(
                    f"order budget already exists: {engine_order_id}"
                )
            candidate_budgets[order_key] = _empty_order_budget(
                reservation,
                decision,
                sequence=sequence,
                occurred_at_ms=occurred_at_ms,
            )
            _apply_reservation_budget_delta(
                candidate_budgets,
                before=None,
                after=reservation,
                decision=decision,
                sequence=sequence,
                occurred_at_ms=occurred_at_ms,
            )
            self._budgets = candidate_budgets
            self._reservations[reservation_id] = reservation
            self._decisions[reservation_id] = decision
            self._decision_ids[decision.decision_id] = reservation_id
            self._engine_order_ids[engine_order_id] = reservation_id
            self._append_event(event)
            return event

    def reconcile_position_risk(
        self,
        *,
        event_id: str,
        source_version: str,
        updates: tuple[PositionRiskUpdate, ...],
        occurred_at_ms: int,
    ) -> PositionRiskReconciliationEvent:
        """Atomically replace confirmed position balances without touching held risk."""
        with self._lock:
            if not isinstance(updates, tuple):
                raise RiskLedgerError("position reconciliation updates must be a tuple")
            ordered_updates = tuple(sorted(updates, key=position_update_key))
            existing = self._events_by_id.get(event_id)
            if existing is not None:
                if (
                    isinstance(existing, PositionRiskReconciliationEvent)
                    and existing.source_version == source_version
                    and existing.updates == ordered_updates
                    and existing.occurred_at_ms == occurred_at_ms
                ):
                    return existing
                raise RiskLedgerConflict(f"event_id collision: {event_id}")
            prior_source_event = self._position_source_versions.get(source_version)
            if prior_source_event is not None:
                raise RiskLedgerConflict(
                    f"position source_version already applied by {prior_source_event}"
                )
            _require_id(event_id, "event_id")
            _require_id(source_version, "source_version")
            sequence = self._ledger_sequence + 1
            try:
                event = PositionRiskReconciliationEvent(
                    event_id=event_id,
                    ledger_sequence=sequence,
                    source_version=source_version,
                    updates=ordered_updates,
                    occurred_at_ms=occurred_at_ms,
                )
            except ValueError as exc:
                raise RiskLedgerError(f"invalid position reconciliation: {exc}") from exc
            if next(iter({update.account_id for update in ordered_updates})) != (
                self._source_snapshot.account.account_id
            ):
                raise RiskLedgerConflict(
                    "position reconciliation account does not match ledger"
                )
            self._validate_position_reconciliation(ordered_updates)
            candidate_budgets = dict(self._budgets)
            for update in ordered_updates:
                key = position_update_key(update)
                current = candidate_budgets.get(key)
                if current is None:
                    raise RiskLedgerError(
                        f"position reconciliation references unknown budget: {key}"
                    )
                if occurred_at_ms < current.updated_at_ms:
                    raise RiskLedgerConflict(
                        "position reconciliation cannot move budget time backward"
                    )
                candidate_budgets[key] = RiskBudgetSnapshot(
                    scope=current.scope,
                    account_id=current.account_id,
                    strategy_id=current.strategy_id,
                    symbol=current.symbol,
                    order_id=current.order_id,
                    position_risk_amount=update.position_risk_amount,
                    reserved_risk_amount=current.reserved_risk_amount,
                    unprotected_risk_amount=(
                        update.unprotected_position_risk_amount
                        + _held_unprotected_risk(current, self._reservations.values())
                    ),
                    gross_notional_amount=(
                        update.gross_position_notional_amount
                        + _pending_notional(
                            current,
                            self._reservations.values(),
                            self._decisions,
                        )
                    ),
                    dynamic_risk_limit_amount=current.dynamic_risk_limit_amount,
                    hard_notional_limit_amount=current.hard_notional_limit_amount,
                    data_version=f"risk-ledger:{sequence}:{source_version}",
                    updated_at_ms=occurred_at_ms,
                )
            self._budgets = candidate_budgets
            self._position_source_versions[source_version] = event_id
            self._append_event(event)
            return event

    def record_order_state(
        self,
        *,
        reservation_id: str,
        event_id: str,
        order_status: OrderLifecycleStatus,
        cumulative_filled_quantity: Decimal,
        occurred_at_ms: int,
    ) -> RiskLedgerEvent:
        """Atomically apply an acknowledged order fact or reconciliation result."""
        with self._lock:
            existing = self._events_by_id.get(event_id)
            if existing is not None:
                if _same_update_command(
                    existing,
                    reservation_id=reservation_id,
                    order_status=order_status,
                    cumulative_filled_quantity=cumulative_filled_quantity,
                    occurred_at_ms=occurred_at_ms,
                ):
                    return existing
                raise RiskLedgerConflict(f"event_id collision: {event_id}")
            current = self._reservations.get(reservation_id)
            if current is None:
                raise RiskLedgerError(f"unknown reservation_id: {reservation_id}")
            decision = self._decisions[reservation_id]
            after, event_type = transition_reservation(
                current,
                event_id=event_id,
                order_status=order_status,
                cumulative_filled_quantity=cumulative_filled_quantity,
                occurred_at_ms=occurred_at_ms,
            )
            sequence = self._ledger_sequence + 1
            event = RiskLedgerEvent(
                event_id=event_id,
                ledger_sequence=sequence,
                event_type=event_type,
                reservation_before_version=current.reservation_version,
                reservation_after=after,
                decision=None,
                occurred_at_ms=occurred_at_ms,
            )
            candidate_budgets = dict(self._budgets)
            _apply_reservation_budget_delta(
                candidate_budgets,
                before=current,
                after=after,
                decision=decision,
                sequence=sequence,
                occurred_at_ms=occurred_at_ms,
            )
            self._budgets = candidate_budgets
            self._reservations[reservation_id] = after
            self._append_event(event)
            return event

    @classmethod
    def replay(
        cls,
        source_snapshot: RiskSnapshot,
        events: tuple[RiskLedgerRecord, ...],
    ) -> "RiskLedger":
        """Rebuild a ledger through the same validated public transitions."""
        if not isinstance(events, tuple):
            raise RiskLedgerError("ledger replay events must be a tuple")
        ledger = cls(source_snapshot)
        for expected_sequence, event in enumerate(events, start=1):
            if not isinstance(
                event,
                (RiskLedgerEvent, PositionRiskReconciliationEvent),
            ):
                raise RiskLedgerError("ledger replay contains an invalid event")
            if event.ledger_sequence != expected_sequence:
                raise RiskLedgerConflict("ledger replay sequence is not contiguous")
            if isinstance(event, PositionRiskReconciliationEvent):
                actual = ledger.reconcile_position_risk(
                    event_id=event.event_id,
                    source_version=event.source_version,
                    updates=event.updates,
                    occurred_at_ms=event.occurred_at_ms,
                )
            elif event.event_type is ReservationEventType.RESERVED:
                if event.decision is None:
                    raise RiskLedgerError("RESERVED replay event is missing its decision")
                actual = ledger.reserve(
                    event.decision,
                    engine_order_id=event.reservation_after.engine_order_id,
                    event_id=event.event_id,
                    occurred_at_ms=event.occurred_at_ms,
                )
            else:
                actual = ledger.record_order_state(
                    reservation_id=event.reservation_after.reservation_id,
                    event_id=event.event_id,
                    order_status=event.reservation_after.order_status,
                    cumulative_filled_quantity=event.reservation_after.filled_quantity,
                    occurred_at_ms=event.occurred_at_ms,
                )
            if actual != event:
                raise RiskLedgerConflict(
                    f"ledger replay diverged at event: {event.event_id}"
                )
        return ledger

    def _validate_decision_for_reserve(
        self,
        decision: RiskDecision,
        *,
        engine_order_id: str,
        event_id: str,
        occurred_at_ms: int,
    ) -> None:
        if not isinstance(decision, RiskDecision):
            raise RiskLedgerError("decision must be RiskDecision")
        _require_id(engine_order_id, "engine_order_id")
        _require_id(event_id, "event_id")
        if type(occurred_at_ms) is not int or occurred_at_ms < decision.decided_at_ms:
            raise RiskLedgerError("reservation time must not predate its decision")
        if decision.outcome not in {GateDecision.PASS, GateDecision.CLIP}:
            raise RiskLedgerError("only approved decisions can reserve risk")
        if decision.exposure_path is ExposurePath.REDUCING:
            raise RiskLedgerError("reducing decisions do not create reservations")
        if decision.reservation_id is None:
            raise RiskLedgerError("approved decision is missing reservation_id")
        if decision.reserved_risk_amount <= 0:
            raise RiskLedgerError("risk reservation amount must be positive")
        if decision.reserved_risk_amount != decision.approved_risk_amount:
            raise RiskLedgerError("R2 requires full approved risk to be reserved")
        snapshot = self._source_snapshot
        if decision.decided_at_ms < snapshot.generated_at_ms:
            raise RiskLedgerConflict("decision predates the ledger source snapshot")
        if decision.account_id != snapshot.account.account_id:
            raise RiskLedgerConflict("decision account does not match ledger account")
        if decision.backend is not snapshot.backend:
            raise RiskLedgerConflict("decision backend does not match ledger backend")
        if decision.risk_currency != snapshot.risk_currency:
            raise RiskLedgerConflict("decision currency does not match ledger currency")
        if decision.model_version != snapshot.model_version:
            raise RiskLedgerConflict("decision model does not match ledger model")
        profile = next(
            (
                item
                for item in snapshot.strategies
                if item.strategy_id == decision.strategy_id
            ),
            None,
        )
        if profile is None:
            raise RiskLedgerConflict("decision references an unknown strategy")
        if profile.risk_mode is not decision.risk_mode:
            raise RiskLedgerConflict("decision risk mode differs from frozen strategy mode")
        if (
            profile.policy_id != decision.policy_id
            or profile.policy_version != decision.policy_version
        ):
            raise RiskLedgerConflict("decision policy differs from frozen strategy policy")
        if decision.symbol not in {
            instrument.symbol for instrument in snapshot.instruments
        }:
            raise RiskLedgerConflict("decision references an unknown symbol")

    def _applicable_base_budget_keys(
        self,
        decision: RiskDecision,
    ) -> tuple[_BudgetKey, ...]:
        account_keys = tuple(
            key
            for key, budget in self._budgets.items()
            if budget.scope is RiskScope.ACCOUNT
            and budget.account_id == decision.account_id
        )
        strategy_keys = tuple(
            key
            for key, budget in self._budgets.items()
            if budget.scope is RiskScope.STRATEGY
            and budget.account_id == decision.account_id
            and budget.strategy_id == decision.strategy_id
        )
        symbol_keys = tuple(
            key
            for key, budget in self._budgets.items()
            if budget.scope is RiskScope.SYMBOL
            and budget.account_id == decision.account_id
            and budget.symbol == decision.symbol
            and budget.strategy_id in {None, decision.strategy_id}
        )
        if len(account_keys) != 1:
            raise RiskLedgerError("ledger requires exactly one account budget")
        if len(strategy_keys) != 1:
            raise RiskLedgerError("ledger requires exactly one strategy budget")
        if not symbol_keys:
            raise RiskLedgerError("ledger requires at least one applicable symbol budget")
        return tuple(sorted((*account_keys, *strategy_keys, *symbol_keys)))

    def _check_dynamic_budget_room(
        self,
        keys: tuple[_BudgetKey, ...],
        requested_risk: Decimal,
    ) -> None:
        for key in keys:
            budget = self._budgets[key]
            limit = budget.dynamic_risk_limit_amount
            if limit is None:
                raise RiskLedgerError(
                    f"dynamic decision requires a limit for {budget.scope.value} budget"
                )
            projected = _DECIMAL_CONTEXT.add(
                budget.used_risk_amount,
                requested_risk,
            )
            if projected > limit:
                raise RiskBudgetExceeded(
                    f"{budget.scope.value} risk budget exceeded: "
                    f"projected={projected}, limit={limit}"
                )

    def _check_hard_notional_room(
        self,
        keys: tuple[_BudgetKey, ...],
        requested_notional: Decimal,
    ) -> None:
        for key in keys:
            budget = self._budgets[key]
            limit = budget.hard_notional_limit_amount
            if limit is None:
                continue
            projected = _DECIMAL_CONTEXT.add(
                budget.gross_notional_amount,
                requested_notional,
            )
            if projected > limit:
                raise RiskBudgetExceeded(
                    f"{budget.scope.value} hard notional limit exceeded: "
                    f"projected={projected}, limit={limit}"
                )

    def _check_budget_times(
        self,
        keys: tuple[_BudgetKey, ...],
        occurred_at_ms: int,
    ) -> None:
        if any(self._budgets[key].updated_at_ms > occurred_at_ms for key in keys):
            raise RiskLedgerConflict("reservation cannot move budget time backward")

    def _validate_position_reconciliation(
        self,
        updates: tuple[PositionRiskUpdate, ...],
    ) -> None:
        expected = {
            key
            for key, budget in self._budgets.items()
            if budget.scope is not RiskScope.ORDER
        }
        actual = {position_update_key(update) for update in updates}
        if actual != expected:
            raise RiskLedgerError(
                "position reconciliation must cover every base budget: "
                f"missing={sorted(expected - actual)}, extra={sorted(actual - expected)}"
            )
        account = next(update for update in updates if update.scope is RiskScope.ACCOUNT)
        strategies = tuple(
            update for update in updates if update.scope is RiskScope.STRATEGY
        )
        _require_position_totals(account, strategies, "strategy")
        for strategy in strategies:
            symbols = tuple(
                update
                for update in updates
                if update.scope is RiskScope.SYMBOL
                and update.strategy_id == strategy.strategy_id
            )
            if symbols:
                _require_position_totals(strategy, symbols, "symbol")
        account_symbols = tuple(
            update
            for update in updates
            if update.scope is RiskScope.SYMBOL and update.strategy_id is None
        )
        if account_symbols:
            _require_position_totals(account, account_symbols, "account symbol")

    def _append_event(self, event: RiskLedgerRecord) -> None:
        if event.ledger_sequence != self._ledger_sequence + 1:
            raise RiskLedgerConflict("ledger event sequence is not contiguous")
        self._events.append(event)
        self._events_by_id[event.event_id] = event
        self._ledger_sequence = event.ledger_sequence


def _apply_reservation_budget_delta(
    budgets: dict[_BudgetKey, RiskBudgetSnapshot],
    *,
    before: RiskReservation | None,
    after: RiskReservation,
    decision: RiskDecision,
    sequence: int,
    occurred_at_ms: int,
) -> None:
    before_allocation = (
        _reservation_allocation(before, decision)
        if before is not None
        else _ZERO_ALLOCATION
    )
    after_allocation = _reservation_allocation(after, decision)
    delta_reserved = after_allocation.reserved_risk - before_allocation.reserved_risk
    delta_position = after_allocation.position_risk - before_allocation.position_risk
    delta_unprotected = (
        after_allocation.unprotected_risk - before_allocation.unprotected_risk
    )
    delta_notional = after_allocation.gross_notional - before_allocation.gross_notional
    matching_keys = tuple(
        key
        for key, budget in budgets.items()
        if _budget_applies_to_reservation(budget, after)
    )
    expected_scopes = {RiskScope.ACCOUNT, RiskScope.STRATEGY, RiskScope.SYMBOL, RiskScope.ORDER}
    if {budgets[key].scope for key in matching_keys} != expected_scopes:
        raise RiskLedgerError("reservation delta requires all four budget scopes")
    for key in matching_keys:
        current = budgets[key]
        if occurred_at_ms < current.updated_at_ms:
            raise RiskLedgerConflict(
                "reservation event cannot move shared budget time backward"
            )
        updated = RiskBudgetSnapshot(
            scope=current.scope,
            account_id=current.account_id,
            strategy_id=current.strategy_id,
            symbol=current.symbol,
            order_id=current.order_id,
            position_risk_amount=_DECIMAL_CONTEXT.add(
                current.position_risk_amount,
                delta_position,
            ),
            reserved_risk_amount=_DECIMAL_CONTEXT.add(
                current.reserved_risk_amount,
                delta_reserved,
            ),
            unprotected_risk_amount=_DECIMAL_CONTEXT.add(
                current.unprotected_risk_amount,
                delta_unprotected,
            ),
            gross_notional_amount=_DECIMAL_CONTEXT.add(
                current.gross_notional_amount,
                delta_notional,
            ),
            dynamic_risk_limit_amount=current.dynamic_risk_limit_amount,
            hard_notional_limit_amount=current.hard_notional_limit_amount,
            data_version=f"risk-ledger:{sequence}",
            updated_at_ms=occurred_at_ms,
        )
        budgets[key] = updated


def _reservation_allocation(
    reservation: RiskReservation,
    decision: RiskDecision,
) -> _ReservationAllocation:
    active_quantity = _DECIMAL_CONTEXT.subtract(
        reservation.approved_quantity,
        reservation.released_quantity,
    )
    if active_quantity == reservation.approved_quantity:
        gross_notional = decision.approved_notional_amount
    elif active_quantity == 0:
        gross_notional = Decimal(0)
    else:
        ratio = _DECIMAL_CONTEXT.divide(
            active_quantity,
            reservation.approved_quantity,
        )
        gross_notional = _DECIMAL_CONTEXT.multiply(
            decision.approved_notional_amount,
            ratio,
        )
    active_risk = _DECIMAL_CONTEXT.add(
        reservation.held_risk_amount,
        reservation.converted_risk_amount,
    )
    return _ReservationAllocation(
        reserved_risk=reservation.held_risk_amount,
        position_risk=reservation.converted_risk_amount,
        unprotected_risk=(
            active_risk
            if reservation.exposure_path is ExposurePath.UNPROTECTED
            else Decimal(0)
        ),
        gross_notional=gross_notional,
    )


def _empty_order_budget(
    reservation: RiskReservation,
    decision: RiskDecision,
    *,
    sequence: int,
    occurred_at_ms: int,
) -> RiskBudgetSnapshot:
    return RiskBudgetSnapshot(
        scope=RiskScope.ORDER,
        account_id=reservation.account_id,
        strategy_id=reservation.strategy_id,
        symbol=reservation.symbol,
        order_id=reservation.engine_order_id,
        position_risk_amount=Decimal(0),
        reserved_risk_amount=Decimal(0),
        unprotected_risk_amount=Decimal(0),
        gross_notional_amount=Decimal(0),
        dynamic_risk_limit_amount=(
            decision.approved_risk_amount
            if decision.risk_mode is RiskMode.DYNAMIC
            else None
        ),
        hard_notional_limit_amount=decision.approved_notional_amount,
        data_version=f"risk-ledger:{sequence}:created",
        updated_at_ms=occurred_at_ms,
    )


def _budget_applies_to_reservation(
    budget: RiskBudgetSnapshot,
    reservation: RiskReservation,
) -> bool:
    if budget.account_id != reservation.account_id:
        return False
    if budget.scope is RiskScope.ACCOUNT:
        return True
    if budget.scope is RiskScope.STRATEGY:
        return budget.strategy_id == reservation.strategy_id
    if budget.scope is RiskScope.SYMBOL:
        return (
            budget.symbol == reservation.symbol
            and budget.strategy_id in {None, reservation.strategy_id}
        )
    return (
        budget.order_id == reservation.engine_order_id
        and budget.strategy_id == reservation.strategy_id
        and budget.symbol == reservation.symbol
    )


def _budget_key(budget: RiskBudgetSnapshot) -> _BudgetKey:
    return (
        budget.scope.value,
        budget.account_id,
        budget.strategy_id or "",
        budget.symbol or "",
        budget.order_id or "",
    )


def _order_budget_key(reservation: RiskReservation) -> _BudgetKey:
    return (
        RiskScope.ORDER.value,
        reservation.account_id,
        reservation.strategy_id,
        reservation.symbol,
        reservation.engine_order_id,
    )


def _same_reserve_command(
    event: RiskLedgerRecord,
    decision: RiskDecision,
    *,
    engine_order_id: str,
    occurred_at_ms: int,
) -> bool:
    return (
        isinstance(event, RiskLedgerEvent)
        and event.event_type is ReservationEventType.RESERVED
        and event.decision == decision
        and event.reservation_after.engine_order_id == engine_order_id
        and event.occurred_at_ms == occurred_at_ms
    )


def _same_update_command(
    event: RiskLedgerRecord,
    *,
    reservation_id: str,
    order_status: OrderLifecycleStatus,
    cumulative_filled_quantity: Decimal,
    occurred_at_ms: int,
) -> bool:
    return (
        isinstance(event, RiskLedgerEvent)
        and event.event_type is not ReservationEventType.RESERVED
        and event.reservation_after.reservation_id == reservation_id
        and event.reservation_after.order_status is order_status
        and event.reservation_after.filled_quantity == cumulative_filled_quantity
        and event.occurred_at_ms == occurred_at_ms
    )


def _require_id(value: str, label: str) -> None:
    if type(value) is not str or not value or value != value.strip():
        raise RiskLedgerError(f"{label} must be a non-empty trimmed string")


def _held_unprotected_risk(
    budget: RiskBudgetSnapshot,
    reservations: Iterable[RiskReservation],
) -> Decimal:
    total = Decimal(0)
    for reservation in reservations:
        if (
            reservation.exposure_path is ExposurePath.UNPROTECTED
            and _budget_applies_to_reservation(budget, reservation)
        ):
            total = _DECIMAL_CONTEXT.add(total, reservation.held_risk_amount)
    return total


def _pending_notional(
    budget: RiskBudgetSnapshot,
    reservations: Iterable[RiskReservation],
    decisions: dict[str, RiskDecision],
) -> Decimal:
    total = Decimal(0)
    for reservation in reservations:
        if not _budget_applies_to_reservation(budget, reservation):
            continue
        if reservation.remaining_quantity == 0:
            continue
        decision = decisions[reservation.reservation_id]
        ratio = _DECIMAL_CONTEXT.divide(
            reservation.remaining_quantity,
            reservation.approved_quantity,
        )
        total = _DECIMAL_CONTEXT.add(
            total,
            _DECIMAL_CONTEXT.multiply(
                decision.approved_notional_amount,
                ratio,
            ),
        )
    return total


def _require_position_totals(
    parent: PositionRiskUpdate,
    children: tuple[PositionRiskUpdate, ...],
    label: str,
) -> None:
    fields = (
        "position_risk_amount",
        "unprotected_position_risk_amount",
        "gross_position_notional_amount",
    )
    for field in fields:
        total = Decimal(0)
        for child in children:
            total = _DECIMAL_CONTEXT.add(total, getattr(child, field))
        if total != getattr(parent, field):
            raise RiskLedgerError(
                f"position reconciliation {label} totals do not conserve {field}"
            )


__all__ = ["RiskLedger", "RiskLedgerRecord"]
