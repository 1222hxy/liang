"""Pure R1 risk-kernel orchestration.

This module reads frozen R0 contracts and returns frozen evidence.  It has no
runtime, adapter, network, account-ledger, or order-gateway dependency.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .contracts import RiskPolicy, RiskSnapshot, RiskState, RuleResult
from .errors import RiskKernelInputError
from .reasons import RISK_REASON_REGISTRY_VERSION, is_registered_reason_code
from .rules import evaluate_dynamic_rules, evaluate_hard_rules
from .serialization import contract_to_dict
from .state_machine import (
    RuleAggregation,
    aggregate_rule_results,
    transition_risk_state,
)


RISK_EVALUATION_SCHEMA = "liang.risk.evaluation"
RISK_EVALUATION_VERSION = 1


@dataclass(frozen=True, slots=True)
class RiskEvaluation:
    policy_id: str
    policy_version: str
    snapshot_id: str
    reason_registry_version: int
    manual_recovery_confirmed: bool
    dynamic_results: tuple[RuleResult, ...]
    hard_results: tuple[RuleResult, ...]
    dynamic_aggregation: RuleAggregation
    hard_aggregation: RuleAggregation
    combined_aggregation: RuleAggregation
    next_state: RiskState

    @property
    def all_results(self) -> tuple[RuleResult, ...]:
        return tuple(
            sorted(
                (*self.dynamic_results, *self.hard_results),
                key=lambda result: result.result_id,
            )
        )


def evaluate_risk(
    policy: RiskPolicy,
    snapshot: RiskSnapshot,
    *,
    manual_recovery_confirmed: bool = False,
) -> RiskEvaluation:
    """Evaluate every R1 rule and return deterministic state evidence."""
    _validate_inputs(policy, snapshot, manual_recovery_confirmed)
    dynamic_results = evaluate_dynamic_rules(policy, snapshot)
    hard_results = evaluate_hard_rules(policy, snapshot)
    dynamic_aggregation = aggregate_rule_results(dynamic_results)
    hard_aggregation = aggregate_rule_results(hard_results)
    combined_aggregation = aggregate_rule_results(
        tuple(
            sorted(
                (*dynamic_results, *hard_results),
                key=lambda result: result.result_id,
            )
        )
    )
    next_state = transition_risk_state(
        policy,
        snapshot,
        combined_aggregation,
        dynamic_results,
        manual_recovery_confirmed=manual_recovery_confirmed,
    )
    evaluation = RiskEvaluation(
        policy_id=policy.policy_id,
        policy_version=policy.policy_version,
        snapshot_id=snapshot.snapshot_id,
        reason_registry_version=RISK_REASON_REGISTRY_VERSION,
        manual_recovery_confirmed=manual_recovery_confirmed,
        dynamic_results=dynamic_results,
        hard_results=hard_results,
        dynamic_aggregation=dynamic_aggregation,
        hard_aggregation=hard_aggregation,
        combined_aggregation=combined_aggregation,
        next_state=next_state,
    )
    _validate_reason_registry(evaluation)
    return evaluation


def dumps_risk_evaluation(evaluation: RiskEvaluation) -> str:
    """Serialize public R0 evidence to a byte-stable R1 evaluation vector."""
    if not isinstance(evaluation, RiskEvaluation):
        raise RiskKernelInputError("evaluation must be RiskEvaluation")
    payload = {
        "schema": RISK_EVALUATION_SCHEMA,
        "schema_version": RISK_EVALUATION_VERSION,
        "policy_id": evaluation.policy_id,
        "policy_version": evaluation.policy_version,
        "snapshot_id": evaluation.snapshot_id,
        "reason_registry_version": evaluation.reason_registry_version,
        "manual_recovery_confirmed": evaluation.manual_recovery_confirmed,
        "dynamic_results": [
            contract_to_dict(result) for result in evaluation.dynamic_results
        ],
        "hard_results": [
            contract_to_dict(result) for result in evaluation.hard_results
        ],
        "next_state": contract_to_dict(evaluation.next_state),
    }
    return json.dumps(
        payload,
        allow_nan=False,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    )


def _validate_inputs(
    policy: RiskPolicy,
    snapshot: RiskSnapshot,
    manual_recovery_confirmed: bool,
) -> None:
    if not isinstance(policy, RiskPolicy):
        raise RiskKernelInputError("policy must be RiskPolicy")
    if not isinstance(snapshot, RiskSnapshot):
        raise RiskKernelInputError("snapshot must be RiskSnapshot")
    if type(manual_recovery_confirmed) is not bool:
        raise RiskKernelInputError("manual_recovery_confirmed must be bool")
    if policy.risk_currency != snapshot.risk_currency:
        raise RiskKernelInputError("policy and snapshot risk currencies differ")
    if policy.model_version != snapshot.model_version:
        raise RiskKernelInputError("policy and snapshot model versions differ")
    if not snapshot.strategies:
        raise RiskKernelInputError("risk snapshot must contain a stable strategy_id")
    for profile in snapshot.strategies:
        if (
            profile.policy_id != policy.policy_id
            or profile.policy_version != policy.policy_version
        ):
            raise RiskKernelInputError(
                "R1 requires every strategy in a snapshot to use one frozen policy"
            )
    if policy.created_at_ms > snapshot.generated_at_ms:
        raise RiskKernelInputError("risk policy cannot postdate its snapshot")
    try:
        ZoneInfo(policy.timezone)
    except ZoneInfoNotFoundError as exc:
        raise RiskKernelInputError(
            f"policy timezone is unavailable: {policy.timezone}"
        ) from exc
    timestamps = (
        ("account", snapshot.account.updated_at_ms),
        ("data quality", snapshot.data_quality.as_of_ms),
    )
    timestamps += tuple(
        (f"instrument {item.symbol}", item.updated_at_ms)
        for item in snapshot.instruments
    )
    timestamps += tuple(
        (f"order {item.engine_order_id}", item.updated_at_ms)
        for item in snapshot.orders
    )
    timestamps += tuple(
        ("budget", item.updated_at_ms) for item in snapshot.budgets
    )
    for label, timestamp in timestamps:
        if timestamp > snapshot.generated_at_ms:
            raise RiskKernelInputError(f"{label} snapshot timestamp is in the future")


def _validate_reason_registry(evaluation: RiskEvaluation) -> None:
    reasons = {
        reason
        for result in evaluation.all_results
        for reason in result.reason_codes
    } | set(evaluation.next_state.reason_codes)
    unknown = tuple(sorted(reason for reason in reasons if not is_registered_reason_code(reason)))
    if unknown:
        raise RiskKernelInputError(f"unregistered risk reason codes: {unknown}")


__all__ = [
    "RISK_EVALUATION_SCHEMA",
    "RISK_EVALUATION_VERSION",
    "RiskEvaluation",
    "dumps_risk_evaluation",
    "evaluate_risk",
]
