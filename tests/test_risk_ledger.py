"""R2 four-scope budget, reservation event, and checkpoint tests."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal
from hashlib import sha256
import json
from threading import Barrier

import pytest

from liang.risk import (
    AccountRiskSnapshot,
    ClipPolicy,
    DataQualitySnapshot,
    DataQualityStatus,
    DisasterState,
    DynamicRiskLevel,
    ExecutionBackend,
    ExposurePath,
    GateDecision,
    InstrumentRiskSnapshot,
    OrderLifecycleStatus,
    PositionRiskReconciliationEvent,
    PositionRiskUpdate,
    PriceSource,
    ReservationEventType,
    ReservationStatus,
    RiskBudgetExceeded,
    RiskBudgetSnapshot,
    RiskDecision,
    RiskLedger,
    RiskLedgerConflict,
    RiskLedgerError,
    RiskMeasure,
    RiskMode,
    RiskScope,
    RiskSnapshot,
    RiskState,
    StrategyRiskProfile,
    dumps_ledger_checkpoint,
    ledger_checkpoint_fingerprint,
    loads_ledger_checkpoint,
)


D = Decimal
T0 = 1_704_067_200_000


def _state() -> RiskState:
    return RiskState(
        state_id="ledger-state-1",
        state_version=1,
        risk_currency="USDT",
        dynamic_level=DynamicRiskLevel.NORMAL,
        dynamic_multiplier=D("1"),
        disaster_state=DisasterState.CLEAR,
        reason_codes=(),
        entered_at_ms=T0,
        last_transition_at_ms=T0,
        evaluated_at_ms=T0,
        minimum_hold_until_ms=None,
        recovery_conditions=(),
        manual_recovery_required=False,
        equity_high_watermark_amount=D("10000"),
        trading_day_start_ms=T0,
        trading_day_start_equity_amount=D("10000"),
        consecutive_loss_count=0,
    )


def _source_snapshot(
    *,
    mode: RiskMode = RiskMode.DYNAMIC,
    account_limit: str | None = "100",
    strategy_limit: str | None = "100",
    symbol_limit: str | None = "100",
    baseline_position_risk: str = "0",
    strategies: tuple[str, ...] = ("alpha",),
    hard_notional_limit: str = "100000",
) -> RiskSnapshot:
    profiles = tuple(
        StrategyRiskProfile(
            strategy_id=strategy_id,
            policy_id="ledger-policy",
            policy_version="ledger-v1",
            risk_mode=mode,
            clip_policy=ClipPolicy.AUTO,
            dynamic_risk_budget_amount=(D("100") if mode is RiskMode.DYNAMIC else None),
        )
        for strategy_id in strategies
    )
    budgets: list[RiskBudgetSnapshot] = [
        RiskBudgetSnapshot(
            scope=RiskScope.ACCOUNT,
            account_id="account-1",
            strategy_id=None,
            symbol=None,
            order_id=None,
            position_risk_amount=D(baseline_position_risk),
            reserved_risk_amount=D("0"),
            unprotected_risk_amount=D(baseline_position_risk),
            gross_notional_amount=D("0"),
            dynamic_risk_limit_amount=(
                D(account_limit) if account_limit is not None else None
            ),
            hard_notional_limit_amount=D(hard_notional_limit),
            data_version="account-budget-v1",
            updated_at_ms=T0,
        )
    ]
    for strategy_id in strategies:
        budgets.extend(
            (
                RiskBudgetSnapshot(
                    scope=RiskScope.STRATEGY,
                    account_id="account-1",
                    strategy_id=strategy_id,
                    symbol=None,
                    order_id=None,
                    position_risk_amount=D("0"),
                    reserved_risk_amount=D("0"),
                    unprotected_risk_amount=D("0"),
                    gross_notional_amount=D("0"),
                    dynamic_risk_limit_amount=(
                        D(strategy_limit) if strategy_limit is not None else None
                    ),
                    hard_notional_limit_amount=D(hard_notional_limit),
                    data_version=f"strategy-{strategy_id}-v1",
                    updated_at_ms=T0,
                ),
                RiskBudgetSnapshot(
                    scope=RiskScope.SYMBOL,
                    account_id="account-1",
                    strategy_id=strategy_id,
                    symbol="BTCUSDT",
                    order_id=None,
                    position_risk_amount=D("0"),
                    reserved_risk_amount=D("0"),
                    unprotected_risk_amount=D("0"),
                    gross_notional_amount=D("0"),
                    dynamic_risk_limit_amount=(
                        D(symbol_limit) if symbol_limit is not None else None
                    ),
                    hard_notional_limit_amount=D(hard_notional_limit),
                    data_version=f"symbol-{strategy_id}-v1",
                    updated_at_ms=T0,
                ),
            )
        )
    return RiskSnapshot(
        snapshot_id="ledger-snapshot-1",
        run_id="ledger-run-1",
        backend=ExecutionBackend.BAR,
        risk_currency="USDT",
        model_version="risk-kernel-r1",
        account=AccountRiskSnapshot(
            account_id="account-1",
            account_version="account-v1",
            equity_amount=D("10000"),
            wallet_balance_amount=D("10000"),
            available_balance_amount=D("9000"),
            initial_margin_amount=D("1000"),
            maintenance_margin_amount=D("100"),
            gross_notional_amount=D("0"),
            updated_at_ms=T0,
            is_reconciled=True,
        ),
        strategies=profiles,
        instruments=(
            InstrumentRiskSnapshot(
                symbol="BTCUSDT",
                mark_price=D("50000"),
                price_source=PriceSource.LAST,
                long_quantity=D("0"),
                short_quantity=D("0"),
                unprotected_quantity=D("0"),
                gross_notional_amount=D("0"),
                market_version="market-v1",
                data_quality=DataQualityStatus.HEALTHY,
                updated_at_ms=T0,
            ),
        ),
        budgets=tuple(budgets),
        orders=(),
        data_quality=DataQualitySnapshot(
            status=DataQualityStatus.HEALTHY,
            market_data_age_ms=0,
            account_data_age_ms=0,
            order_data_age_ms=0,
            reason_codes=(),
            source_version="quality-v1",
            as_of_ms=T0,
        ),
        state=_state(),
        order_book_version="orders-v1",
        reconciliation_id="reconcile-v1",
        recovery_epoch=0,
        event_time_ms=T0,
        generated_at_ms=T0,
    )


def _decision(
    snapshot: RiskSnapshot,
    *,
    suffix: str,
    risk: str = "60",
    quantity: str = "6",
    notional: str = "600",
    strategy_id: str = "alpha",
    mode: RiskMode = RiskMode.DYNAMIC,
    exposure_path: ExposurePath = ExposurePath.UNPROTECTED,
) -> RiskDecision:
    protected = exposure_path is ExposurePath.PROTECTED
    return RiskDecision(
        decision_id=f"decision-{suffix}",
        intent_id=f"intent-{suffix}",
        account_id=snapshot.account.account_id,
        strategy_id=strategy_id,
        symbol="BTCUSDT",
        backend=snapshot.backend,
        risk_mode=mode,
        clip_policy=ClipPolicy.AUTO,
        outcome=GateDecision.PASS,
        exposure_path=exposure_path,
        risk_measure=(
            RiskMeasure.MAXIMUM_LOSS if protected else RiskMeasure.NOMINAL_EXPOSURE
        ),
        risk_currency="USDT",
        requested_quantity=D(quantity),
        approved_quantity=D(quantity),
        requested_notional_amount=D(notional),
        approved_notional_amount=D(notional),
        requested_risk_amount=D(risk),
        approved_risk_amount=D(risk),
        reserved_risk_amount=D(risk),
        protection_plan_id=f"protection-{suffix}" if protected else None,
        reservation_id=f"reservation-{suffix}",
        decisive_rule_id=None,
        reason_codes=(),
        rule_results=(),
        snapshot_id=snapshot.snapshot_id,
        policy_id="ledger-policy",
        policy_version="ledger-v1",
        model_version=snapshot.model_version,
        capability_version="ledger-capability-v1",
        decided_at_ms=T0 + 1,
    )


def _budget(
    ledger: RiskLedger,
    scope: RiskScope,
    *,
    strategy_id: str | None = None,
    order_id: str | None = None,
) -> RiskBudgetSnapshot:
    matches = [
        budget
        for budget in ledger.budget_snapshots()
        if budget.scope is scope
        and (strategy_id is None or budget.strategy_id == strategy_id)
        and (order_id is None or budget.order_id == order_id)
    ]
    assert len(matches) == 1
    return matches[0]


def _reserve(
    ledger: RiskLedger,
    decision: RiskDecision,
    *,
    suffix: str,
    at_ms: int = T0 + 2,
):
    return ledger.reserve(
        decision,
        engine_order_id=f"engine-{suffix}",
        event_id=f"event-reserve-{suffix}",
        occurred_at_ms=at_ms,
    )


def _position_updates(
    *,
    risk: str,
    notional: str,
    strategy_id: str = "alpha",
) -> tuple[PositionRiskUpdate, ...]:
    return (
        PositionRiskUpdate(
            scope=RiskScope.ACCOUNT,
            account_id="account-1",
            strategy_id=None,
            symbol=None,
            position_risk_amount=D(risk),
            unprotected_position_risk_amount=D(risk),
            gross_position_notional_amount=D(notional),
        ),
        PositionRiskUpdate(
            scope=RiskScope.STRATEGY,
            account_id="account-1",
            strategy_id=strategy_id,
            symbol=None,
            position_risk_amount=D(risk),
            unprotected_position_risk_amount=D(risk),
            gross_position_notional_amount=D(notional),
        ),
        PositionRiskUpdate(
            scope=RiskScope.SYMBOL,
            account_id="account-1",
            strategy_id=strategy_id,
            symbol="BTCUSDT",
            position_risk_amount=D(risk),
            unprotected_position_risk_amount=D(risk),
            gross_position_notional_amount=D(notional),
        ),
    )


def test_reserve_atomically_updates_account_strategy_symbol_and_order():
    snapshot = _source_snapshot()
    ledger = RiskLedger(snapshot)
    decision = _decision(snapshot, suffix="one")
    event = _reserve(ledger, decision, suffix="one")

    assert event.event_type is ReservationEventType.RESERVED
    assert event.decision == decision
    assert event.reservation_after.status is ReservationStatus.HELD
    assert ledger.ledger_sequence == 1
    for scope in (RiskScope.ACCOUNT, RiskScope.STRATEGY, RiskScope.SYMBOL):
        budget = _budget(
            ledger,
            scope,
            strategy_id="alpha" if scope is not RiskScope.ACCOUNT else None,
        )
        assert budget.reserved_risk_amount == D("60")
        assert budget.position_risk_amount == D("0")
        assert budget.unprotected_risk_amount == D("60")
        assert budget.gross_notional_amount == D("600")
    order_budget = _budget(
        ledger,
        RiskScope.ORDER,
        order_id="engine-one",
    )
    assert order_budget.reserved_risk_amount == D("60")
    assert order_budget.dynamic_risk_limit_amount == D("60")

    assert _reserve(ledger, decision, suffix="one") == event
    assert ledger.ledger_sequence == 1
    with pytest.raises(RiskLedgerConflict, match="event_id collision"):
        ledger.reserve(
            replace(decision, decision_id="decision-other"),
            engine_order_id="engine-one",
            event_id="event-reserve-one",
            occurred_at_ms=T0 + 2,
        )


def test_failed_budget_check_is_transactional():
    snapshot = _source_snapshot(baseline_position_risk="50")
    ledger = RiskLedger(snapshot)
    before = ledger.budget_snapshots()
    with pytest.raises(RiskBudgetExceeded, match="ACCOUNT risk budget exceeded"):
        _reserve(ledger, _decision(snapshot, suffix="too-large"), suffix="too-large")
    assert ledger.budget_snapshots() == before
    assert ledger.events() == ()
    assert ledger.reservations() == ()


def test_dynamic_reservation_requires_all_budget_limits():
    snapshot = _source_snapshot(strategy_limit=None)
    with pytest.raises(RiskLedgerError, match="STRATEGY budget"):
        _reserve(
            RiskLedger(snapshot),
            _decision(snapshot, suffix="missing-limit"),
            suffix="missing-limit",
        )


def test_guardrail_only_skips_dynamic_limit_but_remains_audited():
    snapshot = _source_snapshot(
        mode=RiskMode.GUARDRAIL_ONLY,
        account_limit="10",
        strategy_limit=None,
        symbol_limit=None,
    )
    ledger = RiskLedger(snapshot)
    decision = _decision(
        snapshot,
        suffix="guardrail",
        risk="60",
        mode=RiskMode.GUARDRAIL_ONLY,
    )
    _reserve(ledger, decision, suffix="guardrail")
    assert _budget(ledger, RiskScope.ACCOUNT).reserved_risk_amount == D("60")
    strategy = _budget(ledger, RiskScope.STRATEGY, strategy_id="alpha")
    assert strategy.dynamic_risk_limit_amount is None
    assert strategy.reserved_risk_amount == D("60")


def test_concurrent_reservations_cannot_double_spend_account_budget():
    snapshot = _source_snapshot()
    ledger = RiskLedger(snapshot)
    decisions = (
        _decision(snapshot, suffix="a"),
        _decision(snapshot, suffix="b"),
    )
    barrier = Barrier(2)

    def attempt(index: int):
        barrier.wait()
        try:
            return _reserve(
                ledger,
                decisions[index],
                suffix=("a" if index == 0 else "b"),
            )
        except RiskBudgetExceeded as exc:
            return exc

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = tuple(executor.map(attempt, (0, 1)))
    assert sum(isinstance(item, RiskBudgetExceeded) for item in outcomes) == 1
    assert sum(not isinstance(item, Exception) for item in outcomes) == 1
    assert len(ledger.reservations()) == 1
    assert _budget(ledger, RiskScope.ACCOUNT).reserved_risk_amount == D("60")


def test_partial_unknown_and_reconciled_cancel_preserve_conservation():
    snapshot = _source_snapshot()
    ledger = RiskLedger(snapshot)
    decision = _decision(
        snapshot,
        suffix="lifecycle",
        risk="80",
        quantity="8",
        notional="800",
    )
    _reserve(ledger, decision, suffix="lifecycle")
    acknowledged = ledger.record_order_state(
        reservation_id="reservation-lifecycle",
        event_id="event-ack",
        order_status=OrderLifecycleStatus.ACCEPTED,
        cumulative_filled_quantity=D("0"),
        occurred_at_ms=T0 + 3,
    )
    assert acknowledged.event_type is ReservationEventType.ACKNOWLEDGED

    partial = ledger.record_order_state(
        reservation_id="reservation-lifecycle",
        event_id="event-partial",
        order_status=OrderLifecycleStatus.PARTIALLY_FILLED,
        cumulative_filled_quantity=D("3"),
        occurred_at_ms=T0 + 4,
    )
    assert partial.reservation_after.held_risk_amount == D("50")
    assert partial.reservation_after.converted_risk_amount == D("30")
    account = _budget(ledger, RiskScope.ACCOUNT)
    assert account.reserved_risk_amount == D("50")
    assert account.position_risk_amount == D("30")
    assert account.unprotected_risk_amount == D("80")

    unknown = ledger.record_order_state(
        reservation_id="reservation-lifecycle",
        event_id="event-unknown",
        order_status=OrderLifecycleStatus.UNKNOWN,
        cumulative_filled_quantity=D("3"),
        occurred_at_ms=T0 + 5,
    )
    assert unknown.reservation_after.status is ReservationStatus.UNKNOWN
    assert unknown.reservation_after.held_risk_amount == D("50")
    assert _budget(ledger, RiskScope.ACCOUNT).reserved_risk_amount == D("50")

    reconciled = ledger.record_order_state(
        reservation_id="reservation-lifecycle",
        event_id="event-reconciled-cancel",
        order_status=OrderLifecycleStatus.CANCELED,
        cumulative_filled_quantity=D("3"),
        occurred_at_ms=T0 + 6,
    )
    assert reconciled.event_type is ReservationEventType.RECONCILED
    reservation = reconciled.reservation_after
    assert reservation.filled_quantity == D("3")
    assert reservation.released_quantity == D("5")
    assert reservation.held_risk_amount == D("0")
    assert reservation.converted_risk_amount == D("30")
    assert reservation.released_risk_amount == D("50")
    account = _budget(ledger, RiskScope.ACCOUNT)
    assert account.reserved_risk_amount == D("0")
    assert account.position_risk_amount == D("30")
    assert account.unprotected_risk_amount == D("30")
    assert account.gross_notional_amount == D("300")


def test_confirmed_cancel_releases_all_unfilled_risk():
    snapshot = _source_snapshot()
    ledger = RiskLedger(snapshot)
    _reserve(ledger, _decision(snapshot, suffix="cancel"), suffix="cancel")
    canceled = ledger.record_order_state(
        reservation_id="reservation-cancel",
        event_id="event-cancel",
        order_status=OrderLifecycleStatus.CANCELED,
        cumulative_filled_quantity=D("0"),
        occurred_at_ms=T0 + 3,
    )
    assert canceled.reservation_after.status is ReservationStatus.RELEASED
    assert _budget(ledger, RiskScope.ACCOUNT).used_risk_amount == D("0")
    assert _budget(ledger, RiskScope.ACCOUNT).gross_notional_amount == D("0")


def test_full_fill_converts_held_risk_to_position_risk():
    snapshot = _source_snapshot()
    ledger = RiskLedger(snapshot)
    _reserve(ledger, _decision(snapshot, suffix="fill"), suffix="fill")
    filled = ledger.record_order_state(
        reservation_id="reservation-fill",
        event_id="event-fill",
        order_status=OrderLifecycleStatus.FILLED,
        cumulative_filled_quantity=D("6"),
        occurred_at_ms=T0 + 3,
    )
    assert filled.reservation_after.status is ReservationStatus.CONVERTED
    account = _budget(ledger, RiskScope.ACCOUNT)
    assert account.reserved_risk_amount == D("0")
    assert account.position_risk_amount == D("60")
    assert account.used_risk_amount == D("60")


def test_confirmed_position_reconciliation_releases_closed_position_budget():
    snapshot = _source_snapshot()
    ledger = RiskLedger(snapshot)
    _reserve(ledger, _decision(snapshot, suffix="close"), suffix="close")
    ledger.record_order_state(
        reservation_id="reservation-close",
        event_id="event-fill-close",
        order_status=OrderLifecycleStatus.FILLED,
        cumulative_filled_quantity=D("6"),
        occurred_at_ms=T0 + 3,
    )
    event = ledger.reconcile_position_risk(
        event_id="event-position-closed",
        source_version="position-snapshot-2",
        updates=_position_updates(risk="0", notional="0"),
        occurred_at_ms=T0 + 4,
    )
    assert isinstance(event, PositionRiskReconciliationEvent)
    assert event == ledger.reconcile_position_risk(
        event_id="event-position-closed",
        source_version="position-snapshot-2",
        updates=_position_updates(risk="0", notional="0"),
        occurred_at_ms=T0 + 4,
    )
    for scope in (RiskScope.ACCOUNT, RiskScope.STRATEGY, RiskScope.SYMBOL):
        budget = _budget(
            ledger,
            scope,
            strategy_id="alpha" if scope is not RiskScope.ACCOUNT else None,
        )
        assert budget.position_risk_amount == D("0")
        assert budget.reserved_risk_amount == D("0")
        assert budget.unprotected_risk_amount == D("0")
        assert budget.gross_notional_amount == D("0")
    order_audit = _budget(ledger, RiskScope.ORDER, order_id="engine-close")
    assert order_audit.position_risk_amount == D("60")

    next_decision = _decision(snapshot, suffix="after-close")
    _reserve(ledger, next_decision, suffix="after-close", at_ms=T0 + 5)
    assert _budget(ledger, RiskScope.ACCOUNT).reserved_risk_amount == D("60")

    restored = loads_ledger_checkpoint(dumps_ledger_checkpoint(ledger))
    assert restored.events() == ledger.events()
    assert restored.budget_snapshots() == ledger.budget_snapshots()

    with pytest.raises(RiskLedgerConflict, match="source_version already applied"):
        ledger.reconcile_position_risk(
            event_id="event-position-closed-again",
            source_version="position-snapshot-2",
            updates=_position_updates(risk="0", notional="0"),
            occurred_at_ms=T0 + 6,
        )


def test_position_reconciliation_keeps_pending_order_risk_separate():
    snapshot = _source_snapshot()
    ledger = RiskLedger(snapshot)
    _reserve(ledger, _decision(snapshot, suffix="pending"), suffix="pending")
    ledger.record_order_state(
        reservation_id="reservation-pending",
        event_id="event-partial-pending",
        order_status=OrderLifecycleStatus.PARTIALLY_FILLED,
        cumulative_filled_quantity=D("2"),
        occurred_at_ms=T0 + 3,
    )
    ledger.reconcile_position_risk(
        event_id="event-position-partial",
        source_version="position-snapshot-partial",
        updates=_position_updates(risk="20", notional="200"),
        occurred_at_ms=T0 + 4,
    )
    account = _budget(ledger, RiskScope.ACCOUNT)
    assert account.position_risk_amount == D("20")
    assert account.reserved_risk_amount == D("40")
    assert account.unprotected_risk_amount == D("60")
    assert account.gross_notional_amount == D("600")


def test_protected_reservation_does_not_inflate_unprotected_balance():
    snapshot = _source_snapshot()
    ledger = RiskLedger(snapshot)
    protected = _decision(
        snapshot,
        suffix="protected",
        exposure_path=ExposurePath.PROTECTED,
    )
    _reserve(ledger, protected, suffix="protected")
    account = _budget(ledger, RiskScope.ACCOUNT)
    assert account.reserved_risk_amount == D("60")
    assert account.unprotected_risk_amount == D("0")


def test_regressive_or_conflicting_events_leave_ledger_unchanged():
    snapshot = _source_snapshot()
    ledger = RiskLedger(snapshot)
    _reserve(ledger, _decision(snapshot, suffix="fault"), suffix="fault")
    event = ledger.record_order_state(
        reservation_id="reservation-fault",
        event_id="event-partial-fault",
        order_status=OrderLifecycleStatus.PARTIALLY_FILLED,
        cumulative_filled_quantity=D("2"),
        occurred_at_ms=T0 + 3,
    )
    assert ledger.record_order_state(
        reservation_id="reservation-fault",
        event_id="event-partial-fault",
        order_status=OrderLifecycleStatus.PARTIALLY_FILLED,
        cumulative_filled_quantity=D("2"),
        occurred_at_ms=T0 + 3,
    ) == event
    before = dumps_ledger_checkpoint(ledger)
    with pytest.raises(RiskLedgerConflict, match="cannot move backward"):
        ledger.record_order_state(
            reservation_id="reservation-fault",
            event_id="event-regressive",
            order_status=OrderLifecycleStatus.PARTIALLY_FILLED,
            cumulative_filled_quantity=D("1"),
            occurred_at_ms=T0 + 4,
        )
    assert dumps_ledger_checkpoint(ledger) == before
    with pytest.raises(RiskLedgerConflict, match="event_id collision"):
        ledger.record_order_state(
            reservation_id="reservation-fault",
            event_id="event-partial-fault",
            order_status=OrderLifecycleStatus.UNKNOWN,
            cumulative_filled_quantity=D("2"),
            occurred_at_ms=T0 + 3,
        )


def test_unknown_reconciles_to_same_partial_fill_without_releasing():
    snapshot = _source_snapshot()
    ledger = RiskLedger(snapshot)
    _reserve(ledger, _decision(snapshot, suffix="same-partial"), suffix="same-partial")
    ledger.record_order_state(
        reservation_id="reservation-same-partial",
        event_id="event-partial-same",
        order_status=OrderLifecycleStatus.PARTIALLY_FILLED,
        cumulative_filled_quantity=D("2"),
        occurred_at_ms=T0 + 3,
    )
    ledger.record_order_state(
        reservation_id="reservation-same-partial",
        event_id="event-unknown-same",
        order_status=OrderLifecycleStatus.UNKNOWN,
        cumulative_filled_quantity=D("2"),
        occurred_at_ms=T0 + 4,
    )
    reconciled = ledger.record_order_state(
        reservation_id="reservation-same-partial",
        event_id="event-reconcile-same",
        order_status=OrderLifecycleStatus.PARTIALLY_FILLED,
        cumulative_filled_quantity=D("2"),
        occurred_at_ms=T0 + 5,
    )
    assert reconciled.event_type is ReservationEventType.RECONCILED
    assert reconciled.reservation_after.held_risk_amount == D("40")
    assert reconciled.reservation_after.reconciliation_required is False


def test_checkpoint_round_trip_replays_identical_ledger_and_idempotency():
    snapshot = _source_snapshot()
    ledger = RiskLedger(snapshot)
    decision = _decision(snapshot, suffix="checkpoint")
    _reserve(ledger, decision, suffix="checkpoint")
    ledger.record_order_state(
        reservation_id="reservation-checkpoint",
        event_id="event-checkpoint-partial",
        order_status=OrderLifecycleStatus.PARTIALLY_FILLED,
        cumulative_filled_quantity=D("2"),
        occurred_at_ms=T0 + 3,
    )
    ledger.record_order_state(
        reservation_id="reservation-checkpoint",
        event_id="event-checkpoint-unknown",
        order_status=OrderLifecycleStatus.UNKNOWN,
        cumulative_filled_quantity=D("2"),
        occurred_at_ms=T0 + 4,
    )
    checkpoint = dumps_ledger_checkpoint(ledger)
    restored = loads_ledger_checkpoint(checkpoint)
    assert restored.events() == ledger.events()
    assert restored.reservations() == ledger.reservations()
    assert restored.budget_snapshots() == ledger.budget_snapshots()
    assert dumps_ledger_checkpoint(restored) == checkpoint
    assert ledger_checkpoint_fingerprint(restored) == ledger_checkpoint_fingerprint(ledger)
    assert restored.record_order_state(
        reservation_id="reservation-checkpoint",
        event_id="event-checkpoint-unknown",
        order_status=OrderLifecycleStatus.UNKNOWN,
        cumulative_filled_quantity=D("2"),
        occurred_at_ms=T0 + 4,
    ) == restored.events()[-1]


def test_checkpoint_rejects_version_drift_extra_fields_and_broken_sequence():
    snapshot = _source_snapshot()
    ledger = RiskLedger(snapshot)
    _reserve(ledger, _decision(snapshot, suffix="strict"), suffix="strict")
    payload = json.loads(dumps_ledger_checkpoint(ledger))

    future = dict(payload)
    future["schema_version"] = 2
    with pytest.raises(RiskLedgerError, match="unsupported ledger checkpoint version"):
        loads_ledger_checkpoint(json.dumps(future))

    extra = dict(payload)
    extra["future"] = True
    with pytest.raises(RiskLedgerError, match=r"extra=\['future'\]"):
        loads_ledger_checkpoint(json.dumps(extra))

    broken = json.loads(dumps_ledger_checkpoint(ledger))
    broken["events"][0]["ledger_sequence"] = 2
    with pytest.raises(RiskLedgerConflict, match="sequence is not contiguous"):
        loads_ledger_checkpoint(json.dumps(broken))

    with pytest.raises(RiskLedgerError, match="duplicate ledger checkpoint field"):
        loads_ledger_checkpoint('{"schema":"a","schema":"b"}')


def test_multi_strategy_reservations_share_account_but_not_strategy_budget():
    snapshot = _source_snapshot(
        account_limit="200",
        strategies=("alpha", "beta"),
    )
    ledger = RiskLedger(snapshot)
    alpha = _decision(snapshot, suffix="alpha", strategy_id="alpha")
    beta = _decision(snapshot, suffix="beta", strategy_id="beta")
    _reserve(ledger, alpha, suffix="alpha")
    _reserve(ledger, beta, suffix="beta", at_ms=T0 + 3)
    assert _budget(ledger, RiskScope.ACCOUNT).reserved_risk_amount == D("120")
    assert _budget(
        ledger,
        RiskScope.STRATEGY,
        strategy_id="alpha",
    ).reserved_risk_amount == D("60")
    assert _budget(
        ledger,
        RiskScope.STRATEGY,
        strategy_id="beta",
    ).reserved_risk_amount == D("60")


def test_direct_ledger_enforces_hard_notional_atomically():
    snapshot = _source_snapshot(
        account_limit="1000",
        strategy_limit="1000",
        symbol_limit="1000",
        hard_notional_limit="1000",
    )
    ledger = RiskLedger(snapshot)
    decisions = (
        _decision(snapshot, suffix="hard-a"),
        _decision(snapshot, suffix="hard-b"),
    )
    barrier = Barrier(2)

    def attempt(index: int):
        barrier.wait()
        suffix = "hard-a" if index == 0 else "hard-b"
        try:
            return _reserve(ledger, decisions[index], suffix=suffix)
        except RiskBudgetExceeded as exc:
            return exc

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = tuple(executor.map(attempt, (0, 1)))
    assert sum(isinstance(item, RiskBudgetExceeded) for item in outcomes) == 1
    assert "hard notional limit exceeded" in str(
        next(item for item in outcomes if isinstance(item, RiskBudgetExceeded))
    )
    assert len(ledger.reservations()) == 1


def test_engine_order_id_is_globally_unique_within_the_ledger():
    snapshot = _source_snapshot(
        account_limit="1000",
        strategy_limit="1000",
        symbol_limit="1000",
    )
    ledger = RiskLedger(snapshot)
    first = _decision(snapshot, suffix="engine-a")
    second = _decision(snapshot, suffix="engine-b")
    ledger.reserve(
        first,
        engine_order_id="engine-shared",
        event_id="event-engine-a",
        occurred_at_ms=T0 + 2,
    )
    with pytest.raises(RiskLedgerConflict, match="engine_order_id already exists"):
        ledger.reserve(
            second,
            engine_order_id="engine-shared",
            event_id="event-engine-b",
            occurred_at_ms=T0 + 3,
        )


def test_shared_budget_timestamp_cannot_move_backward():
    snapshot = _source_snapshot(
        account_limit="1000",
        strategy_limit="1000",
        symbol_limit="1000",
    )
    ledger = RiskLedger(snapshot)
    _reserve(
        ledger,
        _decision(snapshot, suffix="time-a"),
        suffix="time-a",
        at_ms=T0 + 10,
    )
    with pytest.raises(RiskLedgerConflict, match="budget time backward"):
        _reserve(
            ledger,
            _decision(snapshot, suffix="time-b"),
            suffix="time-b",
            at_ms=T0 + 5,
        )


def test_decimal_context_never_hides_a_positive_risk_delta():
    snapshot = _source_snapshot(
        account_limit="1E+28",
        strategy_limit="1E+28",
        symbol_limit="1E+28",
        baseline_position_risk="1E+28",
    )
    ledger = RiskLedger(snapshot)
    with pytest.raises(RiskBudgetExceeded, match="ACCOUNT risk budget exceeded"):
        _reserve(
            ledger,
            _decision(
                snapshot,
                suffix="decimal-delta",
                risk="1",
                quantity="1",
                notional="1",
            ),
            suffix="decimal-delta",
        )


def test_position_reconciliation_requires_complete_conserving_scopes():
    multi = _source_snapshot(strategies=("alpha", "beta"))
    with pytest.raises(RiskLedgerError, match="cover every base budget"):
        RiskLedger(multi).reconcile_position_risk(
            event_id="event-partial-scope",
            source_version="position-partial-scope",
            updates=_position_updates(risk="60", notional="600"),
            occurred_at_ms=T0 + 2,
        )

    snapshot = _source_snapshot()
    inconsistent = _position_updates(risk="50", notional="500")
    inconsistent = (
        replace(
            inconsistent[0],
            position_risk_amount=D("60"),
            unprotected_position_risk_amount=D("60"),
            gross_position_notional_amount=D("600"),
        ),
        *inconsistent[1:],
    )
    with pytest.raises(RiskLedgerError, match="totals do not conserve"):
        RiskLedger(snapshot).reconcile_position_risk(
            event_id="event-inconsistent-scope",
            source_version="position-inconsistent-scope",
            updates=inconsistent,
            occurred_at_ms=T0 + 2,
        )


def test_checkpoint_view_is_one_immutable_ledger_read():
    snapshot = _source_snapshot()
    ledger = RiskLedger(snapshot)
    _reserve(ledger, _decision(snapshot, suffix="checkpoint-view"), suffix="checkpoint-view")
    source, sequence, events = ledger.checkpoint_view()
    assert source == snapshot
    assert sequence == len(events) == 1
    assert isinstance(events, tuple)


def test_decision_contract_rejects_quantity_amount_mismatch():
    snapshot = _source_snapshot()
    decision = _decision(snapshot, suffix="mismatch")
    with pytest.raises(ValueError, match="approved notional must scale"):
        replace(
            decision,
            approved_notional_amount=D("1"),
            approved_risk_amount=D("1"),
            reserved_risk_amount=D("1"),
        )


def test_checkpoint_has_a_fixed_byte_vector():
    snapshot = _source_snapshot()
    ledger = RiskLedger(snapshot)
    _reserve(ledger, _decision(snapshot, suffix="vector"), suffix="vector")
    digest = sha256(dumps_ledger_checkpoint(ledger).encode("utf-8")).hexdigest()
    assert digest == "f61930909e7d3c3f015bbddd7027699cf381164c45a793024c5a2d3f54fc5793"
