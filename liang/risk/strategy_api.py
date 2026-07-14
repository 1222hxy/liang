"""R4 staged, read-only strategy interface for the independent risk Gate."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from threading import RLock

from .contracts import (
    ClipPolicy,
    DisasterState,
    DynamicRiskLevel,
    HardRiskLimits,
    RiskBudgetSnapshot,
    RiskDecision,
    RiskMode,
    RiskPolicy,
    RiskSnapshot,
    RiskState,
    StrategyRiskProfile,
)
from .errors import RiskStrategyInputError
from .gate import RiskGate
from .gate_types import (
    InstrumentTradingRules,
    RiskGatePlacement,
    RiskGateRequest,
    RiskOrderIntent,
    RiskPreflight,
)
from .kernel import RiskEvaluation, evaluate_risk
from .serialization import contract_from_dict, contract_to_dict


SnapshotProvider = Callable[[], RiskSnapshot]
TradingRulesProvider = Callable[
    [RiskOrderIntent, RiskSnapshot],
    InstrumentTradingRules,
]


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskLimitsView:
    """Frozen policy, state, and budget facts visible to one strategy."""

    snapshot_id: str
    policy_id: str
    policy_version: str
    strategy_id: str
    risk_currency: str
    risk_mode: RiskMode
    clip_policy: ClipPolicy
    dynamic_level: DynamicRiskLevel
    dynamic_multiplier: Decimal
    disaster_state: DisasterState
    hard_limits: HardRiskLimits
    budgets: tuple[RiskBudgetSnapshot, ...]
    hard_blocked: bool
    dynamic_blocked: bool
    halted: bool
    reason_codes: tuple[str, ...]

    def __post_init__(self) -> None:
        for label, value in (
            ("snapshot_id", self.snapshot_id),
            ("policy_id", self.policy_id),
            ("policy_version", self.policy_version),
            ("strategy_id", self.strategy_id),
            ("risk_currency", self.risk_currency),
        ):
            _require_id(value, label)
        if not isinstance(self.risk_mode, RiskMode):
            raise RiskStrategyInputError("risk_mode must be RiskMode")
        if not isinstance(self.clip_policy, ClipPolicy):
            raise RiskStrategyInputError("clip_policy must be ClipPolicy")
        if not isinstance(self.dynamic_level, DynamicRiskLevel):
            raise RiskStrategyInputError("dynamic_level must be DynamicRiskLevel")
        if (
            not isinstance(self.dynamic_multiplier, Decimal)
            or not self.dynamic_multiplier.is_finite()
            or self.dynamic_multiplier < 0
        ):
            raise RiskStrategyInputError(
                "dynamic_multiplier must be a non-negative finite Decimal"
            )
        if not isinstance(self.disaster_state, DisasterState):
            raise RiskStrategyInputError("disaster_state must be DisasterState")
        if not isinstance(self.hard_limits, HardRiskLimits):
            raise RiskStrategyInputError("hard_limits must be HardRiskLimits")
        if not isinstance(self.budgets, tuple) or any(
            not isinstance(item, RiskBudgetSnapshot) for item in self.budgets
        ):
            raise RiskStrategyInputError(
                "budgets must be an immutable RiskBudgetSnapshot tuple"
            )
        for label, value in (
            ("hard_blocked", self.hard_blocked),
            ("dynamic_blocked", self.dynamic_blocked),
            ("halted", self.halted),
        ):
            if type(value) is not bool:
                raise RiskStrategyInputError(f"{label} must be bool")
        _require_reason_codes(self.reason_codes)


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskContextRead:
    """One internally consistent read of the strategy-facing risk surface."""

    policy: RiskPolicy
    snapshot: RiskSnapshot
    profile: StrategyRiskProfile
    evaluation: RiskEvaluation
    limits: RiskLimitsView

    def __post_init__(self) -> None:
        if not isinstance(self.policy, RiskPolicy):
            raise RiskStrategyInputError("policy must be RiskPolicy")
        if not isinstance(self.snapshot, RiskSnapshot):
            raise RiskStrategyInputError("snapshot must be RiskSnapshot")
        if not isinstance(self.profile, StrategyRiskProfile):
            raise RiskStrategyInputError("profile must be StrategyRiskProfile")
        if not isinstance(self.evaluation, RiskEvaluation):
            raise RiskStrategyInputError("evaluation must be RiskEvaluation")
        if not isinstance(self.limits, RiskLimitsView):
            raise RiskStrategyInputError("limits must be RiskLimitsView")
        if self.snapshot.snapshot_id != self.evaluation.snapshot_id:
            raise RiskStrategyInputError("context evaluation snapshot mismatch")
        if self.profile.strategy_id != self.limits.strategy_id:
            raise RiskStrategyInputError("context strategy profile mismatch")


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskDecisionNotice:
    sequence: int
    intent: RiskOrderIntent
    decision: RiskDecision
    reservation_event_id: str | None
    published_at_ms: int

    def __post_init__(self) -> None:
        if type(self.sequence) is not int or self.sequence <= 0:
            raise RiskStrategyInputError("notice sequence must be a positive integer")
        if not isinstance(self.intent, RiskOrderIntent):
            raise RiskStrategyInputError("notice intent must be RiskOrderIntent")
        if not isinstance(self.decision, RiskDecision):
            raise RiskStrategyInputError("notice decision must be RiskDecision")
        if self.intent.intent_id != self.decision.intent_id:
            raise RiskStrategyInputError("notice intent and decision differ")
        if self.reservation_event_id is not None:
            _require_id(self.reservation_event_id, "reservation_event_id")
        if type(self.published_at_ms) is not int or self.published_at_ms < 0:
            raise RiskStrategyInputError(
                "published_at_ms must be a non-negative UTC epoch millisecond"
            )


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskCallbackFailure:
    notice_sequence: int
    callback_index: int
    callback_name: str
    error_type: str
    message: str

    def __post_init__(self) -> None:
        if type(self.notice_sequence) is not int or self.notice_sequence <= 0:
            raise RiskStrategyInputError("notice_sequence must be positive")
        if type(self.callback_index) is not int or self.callback_index < 0:
            raise RiskStrategyInputError("callback_index must be non-negative")
        _require_id(self.callback_name, "callback_name")
        _require_id(self.error_type, "error_type")
        if type(self.message) is not str:
            raise RiskStrategyInputError("callback failure message must be str")


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskStrategyPlacement:
    placement: RiskGatePlacement
    notice: RiskDecisionNotice
    callback_failures: tuple[RiskCallbackFailure, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.placement, RiskGatePlacement):
            raise RiskStrategyInputError("placement must be RiskGatePlacement")
        if not isinstance(self.notice, RiskDecisionNotice):
            raise RiskStrategyInputError("notice must be RiskDecisionNotice")
        if self.notice.decision != self.placement.decision:
            raise RiskStrategyInputError("notice and placement decisions differ")
        if not isinstance(self.callback_failures, tuple) or any(
            not isinstance(item, RiskCallbackFailure)
            for item in self.callback_failures
        ):
            raise RiskStrategyInputError(
                "callback_failures must be an immutable RiskCallbackFailure tuple"
            )


RiskDecisionCallback = Callable[[RiskDecisionNotice], None]


class RiskDecisionJournal:
    """Append-only decision query and callback surface for one staged session."""

    def __init__(self) -> None:
        self._lock = RLock()
        self._notices: list[RiskDecisionNotice] = []
        self._by_decision_id: dict[str, RiskDecisionNotice] = {}
        self._callbacks: list[RiskDecisionCallback] = []
        self._callback_failures: list[RiskCallbackFailure] = []

    def subscribe(self, callback: RiskDecisionCallback) -> None:
        if not callable(callback):
            raise RiskStrategyInputError("risk decision callback must be callable")
        with self._lock:
            self._callbacks.append(callback)

    def notices(self) -> tuple[RiskDecisionNotice, ...]:
        with self._lock:
            return tuple(self._notices)

    def callback_failures(self) -> tuple[RiskCallbackFailure, ...]:
        with self._lock:
            return tuple(self._callback_failures)

    def checkpoint(self) -> dict[str, object]:
        with self._lock:
            return {
                "version": 1,
                "notices": [
                    {
                        "sequence": item.sequence,
                        "intent": contract_to_dict(item.intent),
                        "decision": contract_to_dict(item.decision),
                        "reservationEventId": item.reservation_event_id,
                        "publishedAtMs": item.published_at_ms,
                    }
                    for item in self._notices
                ],
                "callbackFailures": [
                    {
                        "noticeSequence": item.notice_sequence,
                        "callbackIndex": item.callback_index,
                        "callbackName": item.callback_name,
                        "errorType": item.error_type,
                        "message": item.message,
                    }
                    for item in self._callback_failures
                ],
            }

    def restore(self, value: Mapping[str, object]) -> None:
        if value.get("version") != 1:
            raise RiskStrategyInputError("unsupported risk journal checkpoint")
        raw_notices = value.get("notices")
        raw_failures = value.get("callbackFailures")
        if not isinstance(raw_notices, list) or not isinstance(raw_failures, list):
            raise RiskStrategyInputError("invalid risk journal checkpoint")
        notices: list[RiskDecisionNotice] = []
        for row_value in raw_notices:
            if not isinstance(row_value, Mapping):
                raise RiskStrategyInputError("invalid risk journal notice")
            intent = contract_from_dict(row_value["intent"], RiskOrderIntent)
            decision = contract_from_dict(row_value["decision"], RiskDecision)
            assert isinstance(intent, RiskOrderIntent)
            assert isinstance(decision, RiskDecision)
            notices.append(RiskDecisionNotice(
                sequence=int(row_value["sequence"]),
                intent=intent,
                decision=decision,
                reservation_event_id=(
                    None
                    if row_value.get("reservationEventId") is None
                    else str(row_value["reservationEventId"])
                ),
                published_at_ms=int(row_value["publishedAtMs"]),
            ))
        if [item.sequence for item in notices] != list(range(1, len(notices) + 1)):
            raise RiskStrategyInputError("risk journal sequences are not contiguous")
        failures = []
        for row_value in raw_failures:
            if not isinstance(row_value, Mapping):
                raise RiskStrategyInputError("invalid risk callback failure checkpoint")
            failures.append(RiskCallbackFailure(
                notice_sequence=int(row_value["noticeSequence"]),
                callback_index=int(row_value["callbackIndex"]),
                callback_name=str(row_value["callbackName"]),
                error_type=str(row_value["errorType"]),
                message=str(row_value["message"]),
            ))
        with self._lock:
            self._notices = notices
            self._by_decision_id = {
                item.decision.decision_id: item for item in notices
            }
            if len(self._by_decision_id) != len(notices):
                raise RiskStrategyInputError(
                    "risk journal checkpoint contains duplicate decisions"
                )
            self._callback_failures = failures

    def get(self, decision_id: str) -> RiskDecisionNotice | None:
        _require_id(decision_id, "decision_id")
        with self._lock:
            return self._by_decision_id.get(decision_id)

    def latest(self, *, intent_id: str | None = None) -> RiskDecisionNotice | None:
        if intent_id is not None:
            _require_id(intent_id, "intent_id")
        with self._lock:
            for notice in reversed(self._notices):
                if intent_id is None or notice.decision.intent_id == intent_id:
                    return notice
        return None

    def publish(
        self,
        placement: RiskGatePlacement,
        *,
        intent: RiskOrderIntent,
    ) -> tuple[RiskDecisionNotice, tuple[RiskCallbackFailure, ...]]:
        if not isinstance(placement, RiskGatePlacement):
            raise RiskStrategyInputError("journal placement must be RiskGatePlacement")
        decision = placement.decision
        if not isinstance(intent, RiskOrderIntent):
            raise RiskStrategyInputError("journal intent must be RiskOrderIntent")
        if intent.intent_id != decision.intent_id:
            raise RiskStrategyInputError("journal intent and decision differ")
        event_id = (
            placement.reservation_event.event_id
            if placement.reservation_event is not None
            else None
        )
        with self._lock:
            existing = self._by_decision_id.get(decision.decision_id)
            if existing is not None:
                if (
                    existing.intent != intent
                    or existing.decision != decision
                    or existing.reservation_event_id != event_id
                ):
                    raise RiskStrategyInputError(
                        "decision_id already identifies different immutable evidence"
                    )
                return existing, ()
            notice = RiskDecisionNotice(
                sequence=len(self._notices) + 1,
                intent=intent,
                decision=decision,
                reservation_event_id=event_id,
                published_at_ms=decision.decided_at_ms,
            )
            self._notices.append(notice)
            self._by_decision_id[decision.decision_id] = notice
            callbacks = tuple(self._callbacks)

        failures: list[RiskCallbackFailure] = []
        for index, callback in enumerate(callbacks):
            try:
                callback(notice)
            except Exception as exc:  # callbacks are observational; Gate evidence is final
                failures.append(
                    RiskCallbackFailure(
                        notice_sequence=notice.sequence,
                        callback_index=index,
                        callback_name=_callback_name(callback),
                        error_type=type(exc).__name__,
                        message=str(exc),
                    )
                )
        if failures:
            with self._lock:
                self._callback_failures.extend(failures)
        return notice, tuple(failures)


class RiskContext:
    """The only surface intended to become ``ctx.risk`` at the R7 cutover."""

    __slots__ = ("_read", "_preflight", "_journal")

    def __init__(
        self,
        *,
        read: Callable[[], RiskContextRead],
        preflight: Callable[[RiskOrderIntent], RiskPreflight],
        journal: RiskDecisionJournal,
    ) -> None:
        self._read = read
        self._preflight = preflight
        self._journal = journal

    def read(self) -> RiskContextRead:
        return self._read()

    @property
    def snapshot(self) -> RiskSnapshot:
        return self.read().snapshot

    @property
    def state(self) -> RiskState:
        return self.read().evaluation.next_state

    @property
    def limits(self) -> RiskLimitsView:
        return self.read().limits

    @property
    def risk_mode(self) -> RiskMode:
        return self.read().profile.risk_mode

    @property
    def clip_policy(self) -> ClipPolicy:
        return self.read().profile.clip_policy

    def preflight(self, intent: RiskOrderIntent) -> RiskPreflight:
        """Estimate from a fresh snapshot without granting permission or reserving."""
        return self._preflight(intent)

    def on_decision(self, callback: RiskDecisionCallback) -> None:
        self._journal.subscribe(callback)

    def decisions(self) -> tuple[RiskDecisionNotice, ...]:
        return self._journal.notices()

    def decision(self, decision_id: str) -> RiskDecisionNotice | None:
        return self._journal.get(decision_id)

    def latest_decision(
        self,
        *,
        intent_id: str | None = None,
    ) -> RiskDecisionNotice | None:
        return self._journal.latest(intent_id=intent_id)

    def callback_failures(self) -> tuple[RiskCallbackFailure, ...]:
        return self._journal.callback_failures()


class RiskStrategySession:
    """Offline R4 assembly point for future ``ctx.risk`` and order placement."""

    def __init__(
        self,
        *,
        gate: RiskGate,
        strategy_id: str,
        snapshot_provider: SnapshotProvider,
        trading_rules_provider: TradingRulesProvider,
        journal: RiskDecisionJournal | None = None,
    ) -> None:
        if not isinstance(gate, RiskGate):
            raise RiskStrategyInputError("gate must be RiskGate")
        _require_id(strategy_id, "strategy_id")
        if not callable(snapshot_provider):
            raise RiskStrategyInputError("snapshot_provider must be callable")
        if not callable(trading_rules_provider):
            raise RiskStrategyInputError("trading_rules_provider must be callable")
        if journal is not None and not isinstance(journal, RiskDecisionJournal):
            raise RiskStrategyInputError("journal must be RiskDecisionJournal")
        self._gate = gate
        self._strategy_id = strategy_id
        self._snapshot_provider = snapshot_provider
        self._trading_rules_provider = trading_rules_provider
        self._journal = journal or RiskDecisionJournal()
        self._context = RiskContext(
            read=self.read,
            preflight=self.preflight,
            journal=self._journal,
        )

    @property
    def context(self) -> RiskContext:
        return self._context

    def read(self) -> RiskContextRead:
        snapshot, profile, evaluation = self._latest_facts()
        limits = _limits_view(
            self._gate.policy,
            snapshot,
            profile,
            evaluation,
            budgets=self._gate.budget_snapshots(),
        )
        return RiskContextRead(
            policy=self._gate.policy,
            snapshot=snapshot,
            profile=profile,
            evaluation=evaluation,
            limits=limits,
        )

    def preflight(self, intent: RiskOrderIntent) -> RiskPreflight:
        """Build a fresh request and return a side-effect-free estimate."""
        return self._gate.preflight(self._request_for(intent))

    def place(
        self,
        intent: RiskOrderIntent,
        *,
        decision_id: str,
        reservation_event_id: str,
    ) -> RiskStrategyPlacement:
        """Rebuild from latest facts, reserve atomically, then publish evidence."""
        placement = self._gate.evaluate_and_reserve(
            self._request_for(intent),
            decision_id=decision_id,
            reservation_event_id=reservation_event_id,
        )
        notice, failures = self._journal.publish(placement, intent=intent)
        return RiskStrategyPlacement(
            placement=placement,
            notice=notice,
            callback_failures=failures,
        )

    def _request_for(self, intent: RiskOrderIntent) -> RiskGateRequest:
        if not isinstance(intent, RiskOrderIntent):
            raise RiskStrategyInputError("intent must be RiskOrderIntent")
        if intent.strategy_id != self._strategy_id:
            raise RiskStrategyInputError("intent strategy differs from session strategy")
        snapshot, _, evaluation = self._latest_facts()
        trading_rules = self._trading_rules_provider(intent, snapshot)
        if not isinstance(trading_rules, InstrumentTradingRules):
            raise RiskStrategyInputError(
                "trading_rules_provider must return InstrumentTradingRules"
            )
        return RiskGateRequest(
            snapshot=snapshot,
            evaluation=evaluation,
            intent=intent,
            trading_rules=trading_rules,
        )

    def _latest_facts(
        self,
    ) -> tuple[RiskSnapshot, StrategyRiskProfile, RiskEvaluation]:
        snapshot = self._snapshot_provider()
        if not isinstance(snapshot, RiskSnapshot):
            raise RiskStrategyInputError(
                "snapshot_provider must return RiskSnapshot"
            )
        profile = next(
            (
                item
                for item in snapshot.strategies
                if item.strategy_id == self._strategy_id
            ),
            None,
        )
        if profile is None:
            raise RiskStrategyInputError(
                "strategy_id is absent from the latest risk snapshot"
            )
        evaluation = evaluate_risk(self._gate.policy, snapshot)
        return snapshot, profile, evaluation


def _limits_view(
    policy: RiskPolicy,
    snapshot: RiskSnapshot,
    profile: StrategyRiskProfile,
    evaluation: RiskEvaluation,
    *,
    budgets: tuple[RiskBudgetSnapshot, ...],
) -> RiskLimitsView:
    visible_budgets = tuple(
        item
        for item in budgets
        if item.account_id == snapshot.account.account_id
        and item.strategy_id in {None, profile.strategy_id}
    )
    next_state = evaluation.next_state
    hard_blocked = evaluation.hard_aggregation.reject
    halted = (
        evaluation.hard_aggregation.halt
        or next_state.disaster_state is DisasterState.HALTED
    )
    dynamic_blocked = (
        profile.risk_mode is RiskMode.DYNAMIC
        and next_state.dynamic_level is DynamicRiskLevel.LOCKED
    )
    reasons = set(evaluation.hard_aggregation.reason_codes)
    if profile.risk_mode is RiskMode.DYNAMIC:
        reasons.update(evaluation.dynamic_aggregation.reason_codes)
    if halted or dynamic_blocked:
        reasons.update(next_state.reason_codes)
    return RiskLimitsView(
        snapshot_id=snapshot.snapshot_id,
        policy_id=policy.policy_id,
        policy_version=policy.policy_version,
        strategy_id=profile.strategy_id,
        risk_currency=policy.risk_currency,
        risk_mode=profile.risk_mode,
        clip_policy=profile.clip_policy,
        dynamic_level=next_state.dynamic_level,
        dynamic_multiplier=next_state.dynamic_multiplier,
        disaster_state=next_state.disaster_state,
        hard_limits=policy.hard_limits,
        budgets=visible_budgets,
        hard_blocked=hard_blocked,
        dynamic_blocked=dynamic_blocked,
        halted=halted,
        reason_codes=tuple(sorted(reasons)),
    )


def _callback_name(callback: RiskDecisionCallback) -> str:
    name = getattr(callback, "__qualname__", None) or getattr(
        callback,
        "__name__",
        None,
    )
    return str(name or type(callback).__name__)


def _require_id(value: str, label: str) -> None:
    if type(value) is not str or not value or value != value.strip():
        raise RiskStrategyInputError(f"{label} must be a non-empty trimmed string")


def _require_reason_codes(value: tuple[str, ...]) -> None:
    if not isinstance(value, tuple) or any(
        type(item) is not str or not item or item != item.strip()
        for item in value
    ):
        raise RiskStrategyInputError(
            "reason_codes must be an immutable tuple of non-empty strings"
        )
    if tuple(sorted(set(value))) != value:
        raise RiskStrategyInputError("reason_codes must be sorted and unique")


__all__ = [
    "RiskCallbackFailure",
    "RiskContext",
    "RiskContextRead",
    "RiskDecisionCallback",
    "RiskDecisionJournal",
    "RiskDecisionNotice",
    "RiskLimitsView",
    "RiskStrategyPlacement",
    "RiskStrategySession",
    "SnapshotProvider",
    "TradingRulesProvider",
]
