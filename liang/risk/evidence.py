"""R5 immutable risk reports, summaries, and atomic JSON persistence."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import Enum
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Mapping
from uuid import uuid4

from .contracts import (
    DisasterState,
    DynamicRiskLevel,
    ExposurePath,
    GateDecision,
    ReservationStatus,
    RiskBudgetSnapshot,
    RiskDecision,
    RiskPolicy,
    RiskReservation,
    RiskScope,
    RiskSnapshot,
)
from .errors import RiskStrategyInputError
from .gate_types import GateReasonCode, RiskOrderIntent
from .ledger import RiskLedger, RiskLedgerRecord
from .ledger_events import RiskLedgerEvent
from .ledger_positions import PositionRiskReconciliationEvent
from .serialization import contract_from_dict, contract_to_dict
from .strategy_api import RiskDecisionNotice


RISK_REPORT_SCHEMA = "liang.risk.report"
RISK_REPORT_VERSION = 2


class RiskActivationStatus(str, Enum):
    STAGED = "staged"
    ACTIVE = "active"


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskReasonFrequency:
    reason_code: str
    count: int


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskContribution:
    key: str
    decisions: int
    requested_risk_amount: Decimal
    approved_risk_amount: Decimal
    reserved_risk_amount: Decimal


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskStateDuration:
    dynamic_level: DynamicRiskLevel
    disaster_state: DisasterState
    duration_ms: int


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskStateEvidence:
    sequence: int
    snapshot_id: str
    previous_dynamic_level: DynamicRiskLevel | None
    dynamic_level: DynamicRiskLevel
    previous_disaster_state: DisasterState | None
    disaster_state: DisasterState
    dynamic_multiplier: Decimal
    reason_codes: tuple[str, ...]
    occurred_at_ms: int


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskReportSummary:
    total_decisions: int
    pass_count: int
    clip_count: int
    reject_count: int
    decision_clip_ratio: Decimal
    approval_reduction_ratio: Decimal
    requested_quantity: Decimal
    approved_quantity: Decimal
    requested_risk_amount: Decimal
    approved_risk_amount: Decimal
    reserved_risk_amount: Decimal
    peak_reserved_risk_amount: Decimal
    peak_unprotected_risk_amount: Decimal
    current_open_risk_amount: Decimal
    current_remaining_risk_amount: Decimal | None
    active_reservations: int
    unknown_reservations: int
    protected_decisions: int
    unprotected_decisions: int
    invalid_protection_fallbacks: int
    protection_coverage_clips: int
    reason_frequencies: tuple[RiskReasonFrequency, ...]
    strategy_contributions: tuple[RiskContribution, ...]
    symbol_contributions: tuple[RiskContribution, ...]
    state_durations: tuple[RiskStateDuration, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskEvidenceReport:
    report_id: str
    run_id: str
    activation_status: RiskActivationStatus
    policy: RiskPolicy
    snapshots: tuple[RiskSnapshot, ...]
    notices: tuple[RiskDecisionNotice, ...]
    budget_snapshots: tuple[RiskBudgetSnapshot, ...]
    reservations: tuple[RiskReservation, ...]
    ledger_events: tuple[RiskLedgerRecord, ...]
    state_events: tuple[RiskStateEvidence, ...]
    summary: RiskReportSummary
    backend_approximations: tuple[str, ...]
    generated_at_ms: int

    def __post_init__(self) -> None:
        _require_id(self.report_id, "report_id")
        _require_id(self.run_id, "run_id")
        if not isinstance(self.activation_status, RiskActivationStatus):
            raise RiskStrategyInputError(
                "activation_status must be RiskActivationStatus"
            )
        if not isinstance(self.policy, RiskPolicy):
            raise RiskStrategyInputError("report policy must be RiskPolicy")
        if not self.snapshots or any(
            not isinstance(item, RiskSnapshot) for item in self.snapshots
        ):
            raise RiskStrategyInputError(
                "report snapshots must be a non-empty immutable tuple"
            )
        snapshot_ids = tuple(item.snapshot_id for item in self.snapshots)
        if len(set(snapshot_ids)) != len(snapshot_ids):
            raise RiskStrategyInputError("report snapshot IDs must be unique")
        if tuple(
            sorted(
                self.snapshots,
                key=lambda item: (item.event_time_ms, item.snapshot_id),
            )
        ) != self.snapshots:
            raise RiskStrategyInputError("report snapshots must be time ordered")
        if any(item.run_id != self.run_id for item in self.snapshots):
            raise RiskStrategyInputError("report snapshots must use one run_id")
        if any(item.model_version != self.policy.model_version for item in self.snapshots):
            raise RiskStrategyInputError("report snapshot model differs from policy")
        if not isinstance(self.notices, tuple) or any(
            not isinstance(notice, RiskDecisionNotice) for notice in self.notices
        ):
            raise RiskStrategyInputError(
                "report notices must be an immutable RiskDecisionNotice tuple"
            )
        if any(
            notice.decision.snapshot_id not in set(snapshot_ids)
            for notice in self.notices
        ):
            raise RiskStrategyInputError(
                "every report decision must reference an included snapshot"
            )
        expected_notice_sequences = tuple(range(1, len(self.notices) + 1))
        if tuple(item.sequence for item in self.notices) != expected_notice_sequences:
            raise RiskStrategyInputError("report notice sequence must be contiguous")
        typed_tuples = (
            (self.budget_snapshots, RiskBudgetSnapshot, "budget_snapshots"),
            (self.reservations, RiskReservation, "reservations"),
            (self.state_events, RiskStateEvidence, "state_events"),
        )
        for values, expected_type, label in typed_tuples:
            if not isinstance(values, tuple) or any(
                not isinstance(value, expected_type) for value in values
            ):
                raise RiskStrategyInputError(
                    f"{label} must be an immutable {expected_type.__name__} tuple"
                )
        if not isinstance(self.ledger_events, tuple) or any(
            not isinstance(item, (RiskLedgerEvent, PositionRiskReconciliationEvent))
            for item in self.ledger_events
        ):
            raise RiskStrategyInputError(
                "ledger_events must contain immutable ledger records"
            )
        if not isinstance(self.summary, RiskReportSummary):
            raise RiskStrategyInputError("summary must be RiskReportSummary")
        _require_sorted_strings(
            self.backend_approximations,
            "backend_approximations",
        )
        if type(self.generated_at_ms) is not int or self.generated_at_ms < 0:
            raise RiskStrategyInputError("generated_at_ms must be non-negative")
        if self.generated_at_ms < self.snapshots[-1].generated_at_ms:
            raise RiskStrategyInputError("report cannot predate its latest snapshot")


def build_risk_report(
    *,
    report_id: str,
    policy: RiskPolicy,
    snapshots: tuple[RiskSnapshot, ...],
    notices: tuple[RiskDecisionNotice, ...],
    ledger: RiskLedger,
    generated_at_ms: int,
    activation_status: RiskActivationStatus = RiskActivationStatus.STAGED,
    backend_approximations: tuple[str, ...] = (),
) -> RiskEvidenceReport:
    """Freeze an auditable report from one policy, run, journal, and ledger."""
    if not isinstance(policy, RiskPolicy):
        raise RiskStrategyInputError("policy must be RiskPolicy")
    if not isinstance(snapshots, tuple) or not snapshots:
        raise RiskStrategyInputError("snapshots must be a non-empty tuple")
    if not isinstance(notices, tuple):
        raise RiskStrategyInputError("notices must be a tuple")
    if not isinstance(ledger, RiskLedger):
        raise RiskStrategyInputError("ledger must be RiskLedger")
    ordered_snapshots = tuple(
        sorted(snapshots, key=lambda item: (item.event_time_ms, item.snapshot_id))
    )
    approximations = tuple(sorted(set(backend_approximations))) or _approximations(
        ordered_snapshots[0]
    )
    budgets = ledger.budget_snapshots()
    reservations = ledger.reservations()
    events = ledger.events()
    state_events = _state_events(ordered_snapshots)
    summary = _summary(
        ordered_snapshots,
        notices,
        budgets=budgets,
        reservations=reservations,
        generated_at_ms=generated_at_ms,
    )
    return RiskEvidenceReport(
        report_id=report_id,
        run_id=ordered_snapshots[0].run_id,
        activation_status=activation_status,
        policy=policy,
        snapshots=ordered_snapshots,
        notices=notices,
        budget_snapshots=budgets,
        reservations=reservations,
        ledger_events=events,
        state_events=state_events,
        summary=summary,
        backend_approximations=approximations,
        generated_at_ms=generated_at_ms,
    )


def risk_report_to_dict(report: RiskEvidenceReport) -> dict[str, Any]:
    if not isinstance(report, RiskEvidenceReport):
        raise RiskStrategyInputError("report must be RiskEvidenceReport")
    payload = {
        "schema": RISK_REPORT_SCHEMA,
        "schemaVersion": RISK_REPORT_VERSION,
        "reportId": report.report_id,
        "runId": report.run_id,
        "activationStatus": report.activation_status.value,
        "generatedAtMs": report.generated_at_ms,
        "policySnapshot": contract_to_dict(report.policy),
        "riskSnapshots": [contract_to_dict(item) for item in report.snapshots],
        "decisions": [_notice_payload(item) for item in report.notices],
        "budgetSnapshots": [
            _budget_payload(item) for item in report.budget_snapshots
        ],
        "reservations": [
            contract_to_dict(item) for item in report.reservations
        ],
        "ledgerEvents": [
            _ledger_event_payload(item) for item in report.ledger_events
        ],
        "stateEvents": [_state_event_payload(item) for item in report.state_events],
        "summary": _summary_payload(report.summary),
        "backendApproximations": list(report.backend_approximations),
    }
    payload["integritySha256"] = _report_integrity(payload)
    return payload


def dumps_risk_report(report: RiskEvidenceReport) -> str:
    return json.dumps(
        risk_report_to_dict(report),
        allow_nan=False,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    )


def write_risk_report(path: Path, report: RiskEvidenceReport) -> None:
    """Atomically persist one immutable canonical report."""
    if not isinstance(path, Path):
        raise RiskStrategyInputError("risk report path must be Path")
    payload = dumps_risk_report(report)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        temporary.write_text(payload, encoding="utf-8", newline="\n")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def load_risk_report(path: Path) -> dict[str, Any]:
    if not isinstance(path, Path):
        raise RiskStrategyInputError("risk report path must be Path")
    try:
        payload = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except (OSError, json.JSONDecodeError) as exc:
        raise RiskStrategyInputError(f"invalid risk report JSON: {exc}") from exc
    try:
        _validate_report_payload(payload)
    except RiskStrategyInputError:
        raise
    except (TypeError, ValueError) as exc:
        raise RiskStrategyInputError(
            f"invalid risk report contract: {exc}"
        ) from exc
    return payload


def list_risk_reports(root: Path) -> tuple[dict[str, Any], ...]:
    if not isinstance(root, Path):
        raise RiskStrategyInputError("risk report root must be Path")
    if not root.exists():
        return ()
    items: list[dict[str, Any]] = []
    for path in root.glob("*.risk.json"):
        payload = load_risk_report(path)
        summary = payload["summary"]
        items.append(
            {
                "reportId": payload["reportId"],
                "runId": payload["runId"],
                "activationStatus": payload["activationStatus"],
                "generatedAtMs": payload["generatedAtMs"],
                "path": path.name,
                "totalDecisions": summary["totalDecisions"],
                "clipCount": summary["clipCount"],
                "rejectCount": summary["rejectCount"],
            }
        )
    return tuple(
        sorted(items, key=lambda item: (-item["generatedAtMs"], item["path"]))
    )


def validate_risk_report_payload(value: Mapping[str, Any]) -> None:
    """Strictly validate an in-memory canonical evidence payload."""
    try:
        _validate_report_payload(value)
    except RiskStrategyInputError:
        raise
    except (TypeError, ValueError) as exc:
        raise RiskStrategyInputError(
            f"invalid risk report contract: {exc}"
        ) from exc


def _summary(
    snapshots: tuple[RiskSnapshot, ...],
    notices: tuple[RiskDecisionNotice, ...],
    *,
    budgets: tuple[RiskBudgetSnapshot, ...],
    reservations: tuple[RiskReservation, ...],
    generated_at_ms: int,
) -> RiskReportSummary:
    decisions = tuple(item.decision for item in notices)
    outcome_counts = Counter(item.outcome for item in decisions)
    requested_quantity = sum(
        (item.requested_quantity for item in decisions),
        Decimal(0),
    )
    approved_quantity = sum(
        (item.approved_quantity for item in decisions),
        Decimal(0),
    )
    requested_risk = sum(
        (item.requested_risk_amount for item in decisions),
        Decimal(0),
    )
    approved_risk = sum(
        (item.approved_risk_amount for item in decisions),
        Decimal(0),
    )
    reserved_risk = sum(
        (item.reserved_risk_amount for item in decisions),
        Decimal(0),
    )
    reasons = Counter(
        reason for item in decisions for reason in item.reason_codes
    )
    account_budgets = tuple(
        budget
        for snapshot in snapshots
        for budget in snapshot.budgets
        if budget.scope is RiskScope.ACCOUNT
    ) + tuple(item for item in budgets if item.scope is RiskScope.ACCOUNT)
    current_account = next(
        (item for item in budgets if item.scope is RiskScope.ACCOUNT),
        None,
    )
    invalid_fallback = GateReasonCode.PROTECTION_INVALID_FALLBACK.value
    coverage_clip = GateReasonCode.PROTECTION_COVERAGE.value
    active_statuses = {
        ReservationStatus.HELD,
        ReservationStatus.PARTIALLY_CONVERTED,
        ReservationStatus.UNKNOWN,
    }
    return RiskReportSummary(
        total_decisions=len(decisions),
        pass_count=outcome_counts[GateDecision.PASS],
        clip_count=outcome_counts[GateDecision.CLIP],
        reject_count=outcome_counts[GateDecision.REJECT],
        decision_clip_ratio=_ratio(
            Decimal(outcome_counts[GateDecision.CLIP]),
            Decimal(len(decisions)),
        ),
        approval_reduction_ratio=(
            Decimal(0)
            if requested_quantity == 0
            else Decimal(1) - _ratio(approved_quantity, requested_quantity)
        ),
        requested_quantity=requested_quantity,
        approved_quantity=approved_quantity,
        requested_risk_amount=requested_risk,
        approved_risk_amount=approved_risk,
        reserved_risk_amount=reserved_risk,
        peak_reserved_risk_amount=max(
            (item.reserved_risk_amount for item in account_budgets),
            default=Decimal(0),
        ),
        peak_unprotected_risk_amount=max(
            (item.unprotected_risk_amount for item in account_budgets),
            default=Decimal(0),
        ),
        current_open_risk_amount=(
            current_account.used_risk_amount
            if current_account is not None
            else Decimal(0)
        ),
        current_remaining_risk_amount=(
            current_account.remaining_risk_amount
            if current_account is not None
            else None
        ),
        active_reservations=sum(
            item.status in active_statuses for item in reservations
        ),
        unknown_reservations=sum(
            item.status is ReservationStatus.UNKNOWN for item in reservations
        ),
        protected_decisions=sum(
            item.exposure_path is ExposurePath.PROTECTED for item in decisions
        ),
        unprotected_decisions=sum(
            item.exposure_path is ExposurePath.UNPROTECTED for item in decisions
        ),
        invalid_protection_fallbacks=reasons[invalid_fallback],
        protection_coverage_clips=reasons[coverage_clip],
        reason_frequencies=tuple(
            RiskReasonFrequency(reason_code=key, count=value)
            for key, value in sorted(reasons.items())
        ),
        strategy_contributions=_contributions(
            decisions,
            key=lambda item: item.strategy_id,
        ),
        symbol_contributions=_contributions(
            decisions,
            key=lambda item: item.symbol,
        ),
        state_durations=_state_durations(
            snapshots,
            generated_at_ms=generated_at_ms,
        ),
    )


def _contributions(decisions, *, key) -> tuple[RiskContribution, ...]:
    grouped: dict[str, list[Any]] = defaultdict(list)
    for decision in decisions:
        grouped[key(decision)].append(decision)
    return tuple(
        RiskContribution(
            key=group_key,
            decisions=len(values),
            requested_risk_amount=sum(
                (item.requested_risk_amount for item in values),
                Decimal(0),
            ),
            approved_risk_amount=sum(
                (item.approved_risk_amount for item in values),
                Decimal(0),
            ),
            reserved_risk_amount=sum(
                (item.reserved_risk_amount for item in values),
                Decimal(0),
            ),
        )
        for group_key, values in sorted(grouped.items())
    )


def _state_events(
    snapshots: tuple[RiskSnapshot, ...],
) -> tuple[RiskStateEvidence, ...]:
    events: list[RiskStateEvidence] = []
    previous = None
    for snapshot in snapshots:
        state = snapshot.state
        signature = (
            state.dynamic_level,
            state.disaster_state,
            state.dynamic_multiplier,
            state.reason_codes,
        )
        previous_signature = (
            (
                previous.state.dynamic_level,
                previous.state.disaster_state,
                previous.state.dynamic_multiplier,
                previous.state.reason_codes,
            )
            if previous is not None
            else None
        )
        if previous_signature != signature:
            events.append(
                RiskStateEvidence(
                    sequence=len(events) + 1,
                    snapshot_id=snapshot.snapshot_id,
                    previous_dynamic_level=(
                        previous.state.dynamic_level
                        if previous is not None
                        else None
                    ),
                    dynamic_level=state.dynamic_level,
                    previous_disaster_state=(
                        previous.state.disaster_state
                        if previous is not None
                        else None
                    ),
                    disaster_state=state.disaster_state,
                    dynamic_multiplier=state.dynamic_multiplier,
                    reason_codes=state.reason_codes,
                    occurred_at_ms=snapshot.event_time_ms,
                )
            )
        previous = snapshot
    return tuple(events)


def _state_durations(
    snapshots: tuple[RiskSnapshot, ...],
    *,
    generated_at_ms: int,
) -> tuple[RiskStateDuration, ...]:
    totals: dict[tuple[DynamicRiskLevel, DisasterState], int] = defaultdict(int)
    for index, snapshot in enumerate(snapshots):
        end = (
            snapshots[index + 1].event_time_ms
            if index + 1 < len(snapshots)
            else generated_at_ms
        )
        key = (snapshot.state.dynamic_level, snapshot.state.disaster_state)
        totals[key] += max(end - snapshot.event_time_ms, 0)
    return tuple(
        RiskStateDuration(
            dynamic_level=dynamic_level,
            disaster_state=disaster_state,
            duration_ms=duration,
        )
        for (dynamic_level, disaster_state), duration in sorted(
            totals.items(),
            key=lambda item: (item[0][0].value, item[0][1].value),
        )
    )


def _notice_payload(notice: RiskDecisionNotice) -> dict[str, Any]:
    return {
        "sequence": notice.sequence,
        "intent": _intent_payload(notice.intent),
        "decision": contract_to_dict(notice.decision),
        "reservationEventId": notice.reservation_event_id,
        "publishedAtMs": notice.published_at_ms,
    }


def _intent_payload(intent: RiskOrderIntent) -> dict[str, Any]:
    return {
        "intentId": intent.intent_id,
        "engineOrderId": intent.engine_order_id,
        "reservationId": intent.reservation_id,
        "accountId": intent.account_id,
        "strategyId": intent.strategy_id,
        "symbol": intent.symbol,
        "side": intent.side.value,
        "positionSide": intent.position_side.value,
        "quantity": _decimal_text(intent.quantity),
        "referencePrice": _decimal_text(intent.reference_price),
        "leverageMultiple": _decimal_text(intent.leverage_multiple),
        "reduceOnly": intent.reduce_only,
        "riskMode": intent.risk_mode.value,
        "clipPolicy": intent.clip_policy.value,
        "liquidityQuantityLimit": _decimal_text(
            intent.liquidity_quantity_limit
        ),
        "protectionPlan": (
            contract_to_dict(intent.protection_plan)
            if intent.protection_plan is not None
            else None
        ),
        "auditReason": intent.audit_reason,
        "submittedAtMs": intent.submitted_at_ms,
    }


def _budget_payload(budget: RiskBudgetSnapshot) -> dict[str, Any]:
    return {
        "scope": budget.scope.value,
        "accountId": budget.account_id,
        "strategyId": budget.strategy_id,
        "symbol": budget.symbol,
        "orderId": budget.order_id,
        "positionRiskAmount": _decimal_text(budget.position_risk_amount),
        "reservedRiskAmount": _decimal_text(budget.reserved_risk_amount),
        "unprotectedRiskAmount": _decimal_text(budget.unprotected_risk_amount),
        "grossNotionalAmount": _decimal_text(budget.gross_notional_amount),
        "usedRiskAmount": _decimal_text(budget.used_risk_amount),
        "remainingRiskAmount": (
            _decimal_text(budget.remaining_risk_amount)
            if budget.remaining_risk_amount is not None
            else None
        ),
        "dynamicRiskLimitAmount": (
            _decimal_text(budget.dynamic_risk_limit_amount)
            if budget.dynamic_risk_limit_amount is not None
            else None
        ),
        "hardNotionalLimitAmount": (
            _decimal_text(budget.hard_notional_limit_amount)
            if budget.hard_notional_limit_amount is not None
            else None
        ),
        "dataVersion": budget.data_version,
        "updatedAtMs": budget.updated_at_ms,
    }


def _ledger_event_payload(event: RiskLedgerRecord) -> dict[str, Any]:
    if isinstance(event, PositionRiskReconciliationEvent):
        return {
            "recordType": "position_reconciliation",
            "eventId": event.event_id,
            "ledgerSequence": event.ledger_sequence,
            "sourceVersion": event.source_version,
            "updates": [
                {
                    "scope": item.scope.value,
                    "accountId": item.account_id,
                    "strategyId": item.strategy_id,
                    "symbol": item.symbol,
                    "positionRiskAmount": _decimal_text(
                        item.position_risk_amount
                    ),
                    "unprotectedPositionRiskAmount": _decimal_text(
                        item.unprotected_position_risk_amount
                    ),
                    "grossPositionNotionalAmount": _decimal_text(
                        item.gross_position_notional_amount
                    ),
                }
                for item in event.updates
            ],
            "occurredAtMs": event.occurred_at_ms,
        }
    return {
        "recordType": "reservation",
        "eventId": event.event_id,
        "ledgerSequence": event.ledger_sequence,
        "eventType": event.event_type.value,
        "reservationBeforeVersion": event.reservation_before_version,
        "reservationAfter": contract_to_dict(event.reservation_after),
        "decision": (
            contract_to_dict(event.decision)
            if event.decision is not None
            else None
        ),
        "occurredAtMs": event.occurred_at_ms,
    }


def _state_event_payload(event: RiskStateEvidence) -> dict[str, Any]:
    return {
        "sequence": event.sequence,
        "snapshotId": event.snapshot_id,
        "previousDynamicLevel": (
            event.previous_dynamic_level.value
            if event.previous_dynamic_level is not None
            else None
        ),
        "dynamicLevel": event.dynamic_level.value,
        "previousDisasterState": (
            event.previous_disaster_state.value
            if event.previous_disaster_state is not None
            else None
        ),
        "disasterState": event.disaster_state.value,
        "dynamicMultiplier": _decimal_text(event.dynamic_multiplier),
        "reasonCodes": list(event.reason_codes),
        "occurredAtMs": event.occurred_at_ms,
    }


def _summary_payload(summary: RiskReportSummary) -> dict[str, Any]:
    return {
        "totalDecisions": summary.total_decisions,
        "passCount": summary.pass_count,
        "clipCount": summary.clip_count,
        "rejectCount": summary.reject_count,
        "decisionClipRatio": _decimal_text(summary.decision_clip_ratio),
        "approvalReductionRatio": _decimal_text(
            summary.approval_reduction_ratio
        ),
        "requestedQuantity": _decimal_text(summary.requested_quantity),
        "approvedQuantity": _decimal_text(summary.approved_quantity),
        "requestedRiskAmount": _decimal_text(summary.requested_risk_amount),
        "approvedRiskAmount": _decimal_text(summary.approved_risk_amount),
        "reservedRiskAmount": _decimal_text(summary.reserved_risk_amount),
        "peakReservedRiskAmount": _decimal_text(
            summary.peak_reserved_risk_amount
        ),
        "peakUnprotectedRiskAmount": _decimal_text(
            summary.peak_unprotected_risk_amount
        ),
        "currentOpenRiskAmount": _decimal_text(
            summary.current_open_risk_amount
        ),
        "currentRemainingRiskAmount": (
            _decimal_text(summary.current_remaining_risk_amount)
            if summary.current_remaining_risk_amount is not None
            else None
        ),
        "activeReservations": summary.active_reservations,
        "unknownReservations": summary.unknown_reservations,
        "protectedDecisions": summary.protected_decisions,
        "unprotectedDecisions": summary.unprotected_decisions,
        "invalidProtectionFallbacks": summary.invalid_protection_fallbacks,
        "protectionCoverageClips": summary.protection_coverage_clips,
        "reasonFrequencies": [
            {"reasonCode": item.reason_code, "count": item.count}
            for item in summary.reason_frequencies
        ],
        "strategyContributions": [
            _contribution_payload(item) for item in summary.strategy_contributions
        ],
        "symbolContributions": [
            _contribution_payload(item) for item in summary.symbol_contributions
        ],
        "stateDurations": [
            {
                "dynamicLevel": item.dynamic_level.value,
                "disasterState": item.disaster_state.value,
                "durationMs": item.duration_ms,
            }
            for item in summary.state_durations
        ],
    }


def _contribution_payload(item: RiskContribution) -> dict[str, Any]:
    return {
        "key": item.key,
        "decisions": item.decisions,
        "requestedRiskAmount": _decimal_text(item.requested_risk_amount),
        "approvedRiskAmount": _decimal_text(item.approved_risk_amount),
        "reservedRiskAmount": _decimal_text(item.reserved_risk_amount),
    }


def _validate_report_payload(value: Any) -> None:
    if not isinstance(value, Mapping):
        raise RiskStrategyInputError("risk report must be an object")
    expected = {
        "schema",
        "schemaVersion",
        "reportId",
        "runId",
        "activationStatus",
        "generatedAtMs",
        "policySnapshot",
        "riskSnapshots",
        "decisions",
        "budgetSnapshots",
        "reservations",
        "ledgerEvents",
        "stateEvents",
        "summary",
        "backendApproximations",
        "integritySha256",
    }
    _require_exact_keys(value, expected, "risk report")
    if value["schema"] != RISK_REPORT_SCHEMA:
        raise RiskStrategyInputError("unsupported risk report schema")
    if type(value["schemaVersion"]) is not int:
        raise RiskStrategyInputError("risk report schemaVersion must be integer")
    if value["schemaVersion"] != RISK_REPORT_VERSION:
        raise RiskStrategyInputError("unsupported risk report version")
    integrity = value["integritySha256"]
    if (
        type(integrity) is not str
        or len(integrity) != 64
        or any(item not in "0123456789abcdef" for item in integrity)
    ):
        raise RiskStrategyInputError("risk report integritySha256 is invalid")
    unsigned = dict(value)
    unsigned.pop("integritySha256", None)
    if _report_integrity(unsigned) != integrity:
        raise RiskStrategyInputError("risk report integrity verification failed")
    _require_id(value["reportId"], "reportId")
    _require_id(value["runId"], "runId")
    if value["activationStatus"] not in {
        item.value for item in RiskActivationStatus
    }:
        raise RiskStrategyInputError("unknown risk activation status")
    if type(value["generatedAtMs"]) is not int or value["generatedAtMs"] < 0:
        raise RiskStrategyInputError("generatedAtMs must be non-negative integer")
    for field in (
        "riskSnapshots",
        "decisions",
        "budgetSnapshots",
        "reservations",
        "ledgerEvents",
        "stateEvents",
        "backendApproximations",
    ):
        if not isinstance(value[field], list):
            raise RiskStrategyInputError(f"{field} must be an array")
    if not isinstance(value["policySnapshot"], Mapping):
        raise RiskStrategyInputError("policySnapshot must be an object")
    if not isinstance(value["summary"], Mapping):
        raise RiskStrategyInputError("summary must be an object")
    policy = contract_from_dict(value["policySnapshot"], RiskPolicy)
    snapshots = tuple(
        contract_from_dict(item, RiskSnapshot)
        for item in value["riskSnapshots"]
    )
    if not snapshots:
        raise RiskStrategyInputError("risk report requires at least one snapshot")
    assert isinstance(policy, RiskPolicy)
    if any(not isinstance(item, RiskSnapshot) for item in snapshots):
        raise RiskStrategyInputError("risk report contains an invalid snapshot")
    if any(item.run_id != value["runId"] for item in snapshots):
        raise RiskStrategyInputError("risk report runId differs from its snapshots")
    if any(item.model_version != policy.model_version for item in snapshots):
        raise RiskStrategyInputError("risk report policy and snapshot models differ")
    snapshot_ids = {item.snapshot_id for item in snapshots}
    _validate_decision_payloads(value["decisions"], snapshot_ids=snapshot_ids)
    _validate_budget_payloads(value["budgetSnapshots"])
    for item in value["reservations"]:
        contract_from_dict(item, RiskReservation)
    _validate_ledger_event_payloads(value["ledgerEvents"])
    _validate_state_event_payloads(value["stateEvents"], snapshot_ids=snapshot_ids)
    _require_string_array(
        value["backendApproximations"],
        "backendApproximations",
    )
    summary_fields = {
        "totalDecisions",
        "passCount",
        "clipCount",
        "rejectCount",
        "decisionClipRatio",
        "approvalReductionRatio",
        "requestedQuantity",
        "approvedQuantity",
        "requestedRiskAmount",
        "approvedRiskAmount",
        "reservedRiskAmount",
        "peakReservedRiskAmount",
        "peakUnprotectedRiskAmount",
        "currentOpenRiskAmount",
        "currentRemainingRiskAmount",
        "activeReservations",
        "unknownReservations",
        "protectedDecisions",
        "unprotectedDecisions",
        "invalidProtectionFallbacks",
        "protectionCoverageClips",
        "reasonFrequencies",
        "strategyContributions",
        "symbolContributions",
        "stateDurations",
    }
    _require_exact_keys(value["summary"], summary_fields, "risk report summary")
    _validate_summary_payload(value["summary"], decision_count=len(value["decisions"]))


def _validate_decision_payloads(
    values: list[Any],
    *,
    snapshot_ids: set[str],
) -> None:
    expected = {
        "sequence",
        "intent",
        "decision",
        "reservationEventId",
        "publishedAtMs",
    }
    sequences: list[int] = []
    for value in values:
        if not isinstance(value, Mapping):
            raise RiskStrategyInputError("risk decision evidence must be an object")
        _require_exact_keys(value, expected, "risk decision evidence")
        sequence = value["sequence"]
        if type(sequence) is not int or sequence <= 0:
            raise RiskStrategyInputError("risk decision sequence must be positive")
        sequences.append(sequence)
        _validate_intent_payload(value["intent"])
        decision = contract_from_dict(value["decision"], RiskDecision)
        assert isinstance(decision, RiskDecision)
        if decision.intent_id != value["intent"]["intentId"]:
            raise RiskStrategyInputError("risk report intent and decision differ")
        if decision.snapshot_id not in snapshot_ids:
            raise RiskStrategyInputError(
                "risk report decision references an absent snapshot"
            )
        event_id = value["reservationEventId"]
        if event_id is not None:
            _require_id(event_id, "reservationEventId")
        if type(value["publishedAtMs"]) is not int or value["publishedAtMs"] < 0:
            raise RiskStrategyInputError("publishedAtMs must be non-negative")
    if sequences != list(range(1, len(values) + 1)):
        raise RiskStrategyInputError("risk decision sequences must be contiguous")


def _validate_intent_payload(value: Any) -> None:
    if not isinstance(value, Mapping):
        raise RiskStrategyInputError("risk intent evidence must be an object")
    expected = {
        "intentId",
        "engineOrderId",
        "reservationId",
        "accountId",
        "strategyId",
        "symbol",
        "side",
        "positionSide",
        "quantity",
        "referencePrice",
        "leverageMultiple",
        "reduceOnly",
        "riskMode",
        "clipPolicy",
        "liquidityQuantityLimit",
        "protectionPlan",
        "auditReason",
        "submittedAtMs",
    }
    _require_exact_keys(value, expected, "risk intent evidence")
    for field in (
        "intentId",
        "engineOrderId",
        "reservationId",
        "accountId",
        "strategyId",
        "symbol",
        "auditReason",
    ):
        _require_id(value[field], field)
    for field in (
        "quantity",
        "referencePrice",
        "leverageMultiple",
        "liquidityQuantityLimit",
    ):
        _require_decimal_text(value[field], field)
    if value["side"] not in {"BUY", "SELL"}:
        raise RiskStrategyInputError("unknown risk intent side")
    if value["positionSide"] not in {"LONG", "SHORT", "BOTH"}:
        raise RiskStrategyInputError("unknown risk intent positionSide")
    if value["riskMode"] not in {"dynamic", "guardrail_only"}:
        raise RiskStrategyInputError("unknown risk intent riskMode")
    if value["clipPolicy"] not in {"auto", "all_or_none"}:
        raise RiskStrategyInputError("unknown risk intent clipPolicy")
    if type(value["reduceOnly"]) is not bool:
        raise RiskStrategyInputError("risk intent reduceOnly must be bool")
    if value["protectionPlan"] is not None:
        from .contracts import ProtectionPlan

        contract_from_dict(value["protectionPlan"], ProtectionPlan)
    if type(value["submittedAtMs"]) is not int or value["submittedAtMs"] < 0:
        raise RiskStrategyInputError("risk intent submittedAtMs must be non-negative")


def _validate_budget_payloads(values: list[Any]) -> None:
    expected = {
        "scope",
        "accountId",
        "strategyId",
        "symbol",
        "orderId",
        "positionRiskAmount",
        "reservedRiskAmount",
        "unprotectedRiskAmount",
        "grossNotionalAmount",
        "usedRiskAmount",
        "remainingRiskAmount",
        "dynamicRiskLimitAmount",
        "hardNotionalLimitAmount",
        "dataVersion",
        "updatedAtMs",
    }
    for value in values:
        if not isinstance(value, Mapping):
            raise RiskStrategyInputError("risk budget evidence must be an object")
        _require_exact_keys(value, expected, "risk budget evidence")
        if value["scope"] not in {item.value for item in RiskScope}:
            raise RiskStrategyInputError("unknown risk budget scope")
        for field in (
            "positionRiskAmount",
            "reservedRiskAmount",
            "unprotectedRiskAmount",
            "grossNotionalAmount",
            "usedRiskAmount",
        ):
            _require_decimal_text(value[field], field)
        for field in (
            "remainingRiskAmount",
            "dynamicRiskLimitAmount",
            "hardNotionalLimitAmount",
        ):
            if value[field] is not None:
                _require_decimal_text(value[field], field)


def _validate_ledger_event_payloads(values: list[Any]) -> None:
    sequences: list[int] = []
    for value in values:
        if not isinstance(value, Mapping):
            raise RiskStrategyInputError("risk ledger evidence must be an object")
        if value.get("recordType") == "reservation":
            expected = {
                "recordType",
                "eventId",
                "ledgerSequence",
                "eventType",
                "reservationBeforeVersion",
                "reservationAfter",
                "decision",
                "occurredAtMs",
            }
            _require_exact_keys(value, expected, "reservation ledger evidence")
            contract_from_dict(value["reservationAfter"], RiskReservation)
            if value["decision"] is not None:
                contract_from_dict(value["decision"], RiskDecision)
        elif value.get("recordType") == "position_reconciliation":
            expected = {
                "recordType",
                "eventId",
                "ledgerSequence",
                "sourceVersion",
                "updates",
                "occurredAtMs",
            }
            _require_exact_keys(value, expected, "position ledger evidence")
            if not isinstance(value["updates"], list):
                raise RiskStrategyInputError(
                    "position ledger updates must be an array"
                )
        else:
            raise RiskStrategyInputError("unknown risk ledger recordType")
        sequence = value["ledgerSequence"]
        if type(sequence) is not int or sequence <= 0:
            raise RiskStrategyInputError("ledgerSequence must be positive")
        sequences.append(sequence)
    if sequences != list(range(1, len(values) + 1)):
        raise RiskStrategyInputError("risk ledger sequences must be contiguous")


def _validate_state_event_payloads(
    values: list[Any],
    *,
    snapshot_ids: set[str],
) -> None:
    expected = {
        "sequence",
        "snapshotId",
        "previousDynamicLevel",
        "dynamicLevel",
        "previousDisasterState",
        "disasterState",
        "dynamicMultiplier",
        "reasonCodes",
        "occurredAtMs",
    }
    for index, value in enumerate(values, start=1):
        if not isinstance(value, Mapping):
            raise RiskStrategyInputError("risk state evidence must be an object")
        _require_exact_keys(value, expected, "risk state evidence")
        if value["sequence"] != index:
            raise RiskStrategyInputError("risk state sequences must be contiguous")
        if value["snapshotId"] not in snapshot_ids:
            raise RiskStrategyInputError(
                "risk state event references an absent snapshot"
            )
        if value["dynamicLevel"] not in {item.value for item in DynamicRiskLevel}:
            raise RiskStrategyInputError("unknown dynamic risk level")
        if value["disasterState"] not in {item.value for item in DisasterState}:
            raise RiskStrategyInputError("unknown disaster state")
        _require_decimal_text(value["dynamicMultiplier"], "dynamicMultiplier")
        _require_string_array(value["reasonCodes"], "reasonCodes")


def _validate_summary_payload(
    value: Mapping[str, Any],
    *,
    decision_count: int,
) -> None:
    count_fields = (
        "totalDecisions",
        "passCount",
        "clipCount",
        "rejectCount",
        "activeReservations",
        "unknownReservations",
        "protectedDecisions",
        "unprotectedDecisions",
        "invalidProtectionFallbacks",
        "protectionCoverageClips",
    )
    for field in count_fields:
        if type(value[field]) is not int or value[field] < 0:
            raise RiskStrategyInputError(f"summary {field} must be non-negative")
    if value["totalDecisions"] != decision_count:
        raise RiskStrategyInputError("summary totalDecisions does not conserve evidence")
    if (
        value["passCount"] + value["clipCount"] + value["rejectCount"]
        != decision_count
    ):
        raise RiskStrategyInputError("summary outcome counts do not conserve decisions")
    decimal_fields = (
        "decisionClipRatio",
        "approvalReductionRatio",
        "requestedQuantity",
        "approvedQuantity",
        "requestedRiskAmount",
        "approvedRiskAmount",
        "reservedRiskAmount",
        "peakReservedRiskAmount",
        "peakUnprotectedRiskAmount",
        "currentOpenRiskAmount",
    )
    for field in decimal_fields:
        _require_decimal_text(value[field], field)
    if value["currentRemainingRiskAmount"] is not None:
        _require_decimal_text(
            value["currentRemainingRiskAmount"],
            "currentRemainingRiskAmount",
        )
    for field in (
        "reasonFrequencies",
        "strategyContributions",
        "symbolContributions",
        "stateDurations",
    ):
        if not isinstance(value[field], list):
            raise RiskStrategyInputError(f"summary {field} must be an array")


def _approximations(snapshot: RiskSnapshot) -> tuple[str, ...]:
    if snapshot.backend.value == "BAR":
        return ("bar_intrabar_path_modeled", "bar_liquidity_modeled")
    if snapshot.backend.value == "L1":
        return ("l1_queue_and_depth_modeled",)
    if snapshot.backend.value == "DEMO":
        return ("demo_liquidity_not_equivalent_to_live",)
    return ("live_requires_explicit_enable_and_operational_evidence",)


def _report_integrity(value: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        value,
        allow_nan=False,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _ratio(numerator: Decimal, denominator: Decimal) -> Decimal:
    if denominator == 0:
        return Decimal(0)
    return numerator / denominator


def _decimal_text(value: Decimal) -> str:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise RiskStrategyInputError("risk report Decimal must be finite")
    if value == 0:
        return "0"
    rendered = format(value, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered


def _require_decimal_text(value: Any, label: str) -> None:
    if type(value) is not str:
        raise RiskStrategyInputError(f"{label} must be a Decimal string")
    try:
        parsed = Decimal(value)
    except InvalidOperation as exc:
        raise RiskStrategyInputError(f"{label} is not a Decimal") from exc
    if not parsed.is_finite() or _decimal_text(parsed) != value:
        raise RiskStrategyInputError(f"{label} is not canonical finite Decimal text")


def _require_string_array(value: Any, label: str) -> None:
    if not isinstance(value, list) or any(
        type(item) is not str or not item or item != item.strip()
        for item in value
    ):
        raise RiskStrategyInputError(
            f"{label} must be an array of non-empty strings"
        )


def _require_id(value: str, label: str) -> None:
    if type(value) is not str or not value or value != value.strip():
        raise RiskStrategyInputError(f"{label} must be a non-empty trimmed string")


def _require_sorted_strings(value: tuple[str, ...], label: str) -> None:
    if not isinstance(value, tuple) or any(
        type(item) is not str or not item or item != item.strip()
        for item in value
    ):
        raise RiskStrategyInputError(f"{label} must contain non-empty strings")
    if tuple(sorted(set(value))) != value:
        raise RiskStrategyInputError(f"{label} must be sorted and unique")


def _require_exact_keys(
    value: Mapping[str, Any],
    expected: set[str],
    label: str,
) -> None:
    actual = set(value)
    if actual != expected:
        raise RiskStrategyInputError(
            f"{label} fields differ: "
            f"missing={sorted(expected - actual)}, extra={sorted(actual - expected)}"
        )


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise RiskStrategyInputError(f"duplicate risk report field: {key}")
        value[key] = item
    return value


def _reject_non_finite(value: str) -> None:
    raise RiskStrategyInputError(f"non-finite risk report number: {value}")


__all__ = [
    "RISK_REPORT_SCHEMA",
    "RISK_REPORT_VERSION",
    "RiskActivationStatus",
    "RiskContribution",
    "RiskEvidenceReport",
    "RiskReasonFrequency",
    "RiskReportSummary",
    "RiskStateDuration",
    "RiskStateEvidence",
    "build_risk_report",
    "dumps_risk_report",
    "list_risk_reports",
    "load_risk_report",
    "risk_report_to_dict",
    "validate_risk_report_payload",
    "write_risk_report",
]
