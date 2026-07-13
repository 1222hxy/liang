"""R4 strategy-facing risk context, placement, and explanation tests."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from liang.risk import (
    ClipPolicy,
    GateDecision,
    GateReasonCode,
    RiskMode,
    RiskStrategySession,
)
from risk_testkit import (
    D,
    T0,
    make_gate,
    make_intent,
    make_policy,
    make_snapshot,
    make_trading_rules,
)


def _session(policy, snapshot, *, provider=None):
    gate, ledger = make_gate(policy, snapshot)
    session = RiskStrategySession(
        gate=gate,
        strategy_id="alpha",
        snapshot_provider=provider or (lambda: snapshot),
        trading_rules_provider=lambda _intent, _snapshot: make_trading_rules(),
    )
    return session, ledger


def test_context_read_is_consistent_frozen_and_does_not_expose_mutators():
    policy = make_policy()
    snapshot = make_snapshot()
    session, _ = _session(policy, snapshot)

    read = session.context.read()
    assert read.snapshot.snapshot_id == read.evaluation.snapshot_id
    assert read.profile.strategy_id == "alpha"
    assert read.limits.risk_mode is RiskMode.DYNAMIC
    assert read.limits.clip_policy is ClipPolicy.AUTO
    assert len(read.limits.budgets) == 3
    assert not hasattr(session.context, "ledger")
    assert not hasattr(session.context, "reserve")

    with pytest.raises(FrozenInstanceError):
        read.profile.risk_mode = RiskMode.GUARDRAIL_ONLY
    with pytest.raises(FrozenInstanceError):
        read.limits.hard_limits.max_leverage_multiple = D("100")


def test_context_preflight_is_pure_and_is_not_a_placement_permission():
    policy = make_policy(max_order_notional="1000")
    snapshot = make_snapshot()
    session, ledger = _session(policy, snapshot)
    intent = make_intent(snapshot, suffix="preflight", quantity="15")

    estimate = session.context.preflight(intent)
    assert estimate.outcome is GateDecision.CLIP
    assert estimate.approved_quantity == D("10")
    assert ledger.events() == ()
    assert session.context.decisions() == ()


def test_strategy_can_ignore_context_and_gate_still_clips_and_reserves():
    policy = make_policy(max_order_notional="1000")
    snapshot = make_snapshot()
    session, ledger = _session(policy, snapshot)
    intent = make_intent(snapshot, suffix="no-context", quantity="15")

    result = session.place(
        intent,
        decision_id="decision-no-context",
        reservation_event_id="event-no-context",
    )

    assert result.placement.decision.outcome is GateDecision.CLIP
    assert result.placement.decision.approved_quantity == D("10")
    assert ledger.get_reservation("reservation-no-context") is not None
    assert result.notice.intent.audit_reason == "strategy-signal"


def test_place_discards_preflight_authority_and_uses_the_latest_snapshot():
    policy = make_policy(max_account_gross="10000")
    old = make_snapshot(snapshot_id="snapshot-old")
    latest = make_snapshot(
        snapshot_id="snapshot-latest",
        generated_at_ms=T0 + 1,
        gross_notional="9500",
    )
    snapshots = iter((old, latest))
    session, ledger = _session(policy, old, provider=lambda: next(snapshots))
    intent = make_intent(latest, suffix="latest", quantity="10")

    estimate = session.context.preflight(intent)
    assert estimate.outcome is GateDecision.PASS
    result = session.place(
        intent,
        decision_id="decision-latest",
        reservation_event_id="event-latest",
    )

    assert result.placement.decision.outcome is GateDecision.CLIP
    assert result.placement.decision.approved_quantity == D("5")
    assert result.placement.decision.snapshot_id == "snapshot-latest"
    assert ledger.get_reservation("reservation-latest").approved_quantity == D("5")


def test_guardrail_only_skips_dynamic_budget_but_keeps_hard_limits():
    policy = make_policy(max_order_notional="1000")
    snapshot = make_snapshot(
        mode=RiskMode.GUARDRAIL_ONLY,
        budget_limit=None,
    )
    session, _ = _session(policy, snapshot)
    intent = make_intent(snapshot, suffix="guardrail", quantity="15")

    result = session.place(
        intent,
        decision_id="decision-guardrail-r4",
        reservation_event_id="event-guardrail-r4",
    )
    decision = result.placement.decision
    assert session.context.risk_mode is RiskMode.GUARDRAIL_ONLY
    assert decision.outcome is GateDecision.CLIP
    assert GateReasonCode.MAX_ORDER_NOTIONAL.value in decision.reason_codes
    assert GateReasonCode.DYNAMIC_BUDGET_LIMIT.value not in decision.reason_codes
    assert GateReasonCode.UNPROTECTED_BUDGET_LIMIT.value not in decision.reason_codes


def test_callbacks_run_after_reservation_in_registration_order_and_are_isolated():
    policy = make_policy()
    snapshot = make_snapshot()
    session, ledger = _session(policy, snapshot)
    intent = make_intent(snapshot, suffix="callbacks")
    observed: list[str] = []

    def first(notice):
        assert ledger.get_reservation(notice.decision.reservation_id) is not None
        observed.append("first")

    def failing(_notice):
        observed.append("failing")
        raise RuntimeError("observer failed")

    def last(_notice):
        observed.append("last")

    session.context.on_decision(first)
    session.context.on_decision(failing)
    session.context.on_decision(last)
    result = session.place(
        intent,
        decision_id="decision-callbacks",
        reservation_event_id="event-callbacks",
    )

    assert observed == ["first", "failing", "last"]
    assert len(result.callback_failures) == 1
    assert result.callback_failures[0].error_type == "RuntimeError"
    assert session.context.decision("decision-callbacks") == result.notice
    assert session.context.latest_decision(intent_id=intent.intent_id) == result.notice
    assert session.context.callback_failures() == result.callback_failures


def test_decision_queries_are_immutable_snapshots_not_internal_lists():
    policy = make_policy()
    snapshot = make_snapshot()
    session, _ = _session(policy, snapshot)
    intent = make_intent(snapshot, suffix="query")
    result = session.place(
        intent,
        decision_id="decision-query",
        reservation_event_id="event-query",
    )

    notices = session.context.decisions()
    assert notices == (result.notice,)
    assert isinstance(notices, tuple)
    with pytest.raises(FrozenInstanceError):
        result.notice.sequence = 2
