"""Read-only R5 projections for the risk workspace and AI Context."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Mapping

from .errors import RiskStrategyInputError


RISK_WORKSPACE_SCHEMA_VERSION = 1
RISK_AI_CONTEXT_SCHEMA_VERSION = 1


def build_risk_workspace(
    report: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Project one validated report into frontend-ready server facts."""
    if report is None:
        return {
            "schemaVersion": RISK_WORKSPACE_SCHEMA_VERSION,
            "activationStatus": "staged",
            "available": False,
            "report": None,
        }
    _require_report_shape(report)
    policy = report["policySnapshot"]["payload"]
    latest_snapshot = report["riskSnapshots"][-1]["payload"]
    state_events = report["stateEvents"]
    latest_state = state_events[-1] if state_events else None
    decisions = tuple(
        _decision_projection(item) for item in reversed(report["decisions"])
    )
    return {
        "schemaVersion": RISK_WORKSPACE_SCHEMA_VERSION,
        "activationStatus": report["activationStatus"],
        "available": True,
        "report": {
            "reportId": report["reportId"],
            "runId": report["runId"],
            "generatedAtMs": report["generatedAtMs"],
            "policy": {
                "policyId": policy["policy_id"],
                "policyVersion": policy["policy_version"],
                "modelVersion": policy["model_version"],
                "riskCurrency": policy["risk_currency"],
            },
            "latestSnapshotId": latest_snapshot["snapshot_id"],
            "backend": latest_snapshot["backend"],
            "strategies": [
                {
                    "strategyId": item["strategy_id"],
                    "riskMode": item["risk_mode"],
                    "clipPolicy": item["clip_policy"],
                    "dynamicRiskBudgetAmount": item[
                        "dynamic_risk_budget_amount"
                    ],
                }
                for item in latest_snapshot["strategies"]
            ],
            "state": latest_state,
            "summary": report["summary"],
            "budgets": report["budgetSnapshots"],
            "decisions": list(decisions),
            "stateEvents": state_events,
            "backendApproximations": report["backendApproximations"],
        },
    }


def build_risk_ai_context(
    report: Mapping[str, Any],
    *,
    decision_id: str | None = None,
) -> dict[str, Any]:
    """Return explain/compare facts with explicit non-authority constraints."""
    _require_report_shape(report)
    if decision_id is not None and (
        type(decision_id) is not str
        or not decision_id
        or decision_id != decision_id.strip()
    ):
        raise RiskStrategyInputError(
            "decision_id must be a non-empty trimmed string"
        )
    decisions = [
        _decision_ai_projection(item, report["budgetSnapshots"])
        for item in report["decisions"]
        if decision_id is None
        or item["decision"]["payload"]["decision_id"] == decision_id
    ]
    if decision_id is not None and not decisions:
        raise RiskStrategyInputError(f"risk decision not found: {decision_id}")
    state_events = report["stateEvents"]
    return {
        "schemaVersion": RISK_AI_CONTEXT_SCHEMA_VERSION,
        "reportId": report["reportId"],
        "runId": report["runId"],
        "activationStatus": report["activationStatus"],
        "readOnlyCapabilities": {
            "explainDecisions": True,
            "compareContributions": True,
            "modifyPolicy": False,
            "releaseReservations": False,
            "changeRiskState": False,
            "enableLive": False,
            "confirmRealTrading": False,
        },
        "currentState": state_events[-1] if state_events else None,
        "summary": report["summary"],
        "budgets": report["budgetSnapshots"],
        "decisionFacts": decisions,
        "comparisons": {
            "strategies": report["summary"]["strategyContributions"],
            "symbols": report["summary"]["symbolContributions"],
        },
        "backendApproximations": report["backendApproximations"],
    }


def _decision_projection(item: Mapping[str, Any]) -> dict[str, Any]:
    intent = item["intent"]
    decision = item["decision"]["payload"]
    return {
        "sequence": item["sequence"],
        "decisionId": decision["decision_id"],
        "intentId": decision["intent_id"],
        "strategyId": decision["strategy_id"],
        "symbol": decision["symbol"],
        "outcome": decision["outcome"],
        "exposurePath": decision["exposure_path"],
        "riskMode": decision["risk_mode"],
        "clipPolicy": decision["clip_policy"],
        "requestedQuantity": decision["requested_quantity"],
        "approvedQuantity": decision["approved_quantity"],
        "requestedRiskAmount": decision["requested_risk_amount"],
        "approvedRiskAmount": decision["approved_risk_amount"],
        "reservedRiskAmount": decision["reserved_risk_amount"],
        "reasonCodes": decision["reason_codes"],
        "decisiveRuleId": decision["decisive_rule_id"],
        "auditReason": intent["auditReason"],
        "protectionPlanId": decision["protection_plan_id"],
        "reservationId": decision["reservation_id"],
        "snapshotId": decision["snapshot_id"],
        "decidedAtMs": decision["decided_at_ms"],
    }


def _decision_ai_projection(
    item: Mapping[str, Any],
    budgets: list[Mapping[str, Any]],
) -> dict[str, Any]:
    projection = _decision_projection(item)
    reasons = projection["reasonCodes"]
    layers = tuple(sorted({_reason_layer(reason) for reason in reasons}))
    applicable_budgets = [
        budget
        for budget in budgets
        if budget["accountId"]
        == item["decision"]["payload"]["account_id"]
        and budget["strategyId"] in {None, projection["strategyId"]}
        and budget["symbol"] in {None, projection["symbol"]}
    ]
    requested = _decimal(projection["requestedQuantity"])
    approved = _decimal(projection["approvedQuantity"])
    return {
        **projection,
        "constraintLayers": list(layers),
        "primaryConstraintLayer": (
            _rule_layer(projection["decisiveRuleId"])
            if projection["decisiveRuleId"] is not None
            else (layers[0] if layers else None)
        ),
        "approvedQuantityRatio": (
            "0"
            if requested == 0
            else _decimal_text(approved / requested)
        ),
        "remainingRisk": [
            {
                "scope": budget["scope"],
                "strategyId": budget["strategyId"],
                "symbol": budget["symbol"],
                "remainingRiskAmount": budget["remainingRiskAmount"],
            }
            for budget in applicable_budgets
        ],
    }


def _reason_layer(reason: str) -> str:
    suffix = reason.rsplit(".", 1)[-1]
    if suffix in {
        "dynamic_state_limit",
        "dynamic_budget_limit",
        "unprotected_budget_limit",
    }:
        return "dynamic_model"
    if suffix in {"protection_coverage", "protection_invalid_fallback"}:
        return "protection"
    if suffix in {
        "quantity_step",
        "min_quantity",
        "min_notional",
        "reduce_clamp",
        "reversal_clamp",
        "no_reducible_position",
    }:
        return "trading_rules"
    return "hard_gate"


def _rule_layer(rule_id: str) -> str:
    if rule_id.startswith("gate.dynamic"):
        return "dynamic_model"
    if rule_id.startswith("gate.protection"):
        return "protection"
    if any(
        marker in rule_id
        for marker in (
            "quantity-step",
            "min-quantity",
            "min-notional",
            "reduce",
            "reversal",
        )
    ):
        return "trading_rules"
    return "hard_gate"


def _require_report_shape(report: Mapping[str, Any]) -> None:
    if not isinstance(report, Mapping):
        raise RiskStrategyInputError("risk report projection requires an object")
    required = {
        "policySnapshot",
        "riskSnapshots",
        "decisions",
        "budgetSnapshots",
        "stateEvents",
        "summary",
        "backendApproximations",
        "reportId",
        "runId",
        "activationStatus",
        "generatedAtMs",
    }
    missing = required - set(report)
    if missing:
        raise RiskStrategyInputError(
            f"risk report projection missing fields: {sorted(missing)}"
        )
    if not report["riskSnapshots"]:
        raise RiskStrategyInputError("risk report projection requires snapshots")


def _decimal(value: Any) -> Decimal:
    if type(value) is not str:
        raise RiskStrategyInputError("risk projection Decimal must be text")
    try:
        parsed = Decimal(value)
    except InvalidOperation as exc:
        raise RiskStrategyInputError("invalid risk projection Decimal") from exc
    if not parsed.is_finite():
        raise RiskStrategyInputError("risk projection Decimal must be finite")
    return parsed


def _decimal_text(value: Decimal) -> str:
    if value == 0:
        return "0"
    rendered = format(value, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered


__all__ = [
    "RISK_AI_CONTEXT_SCHEMA_VERSION",
    "RISK_WORKSPACE_SCHEMA_VERSION",
    "build_risk_ai_context",
    "build_risk_workspace",
]
