"""R5 report, persistence, API, workspace, and AI Context evidence tests."""

from __future__ import annotations

from hashlib import sha256
import json

from fastapi.testclient import TestClient
import pytest

from liang.api import app
from liang.risk import (
    GateDecision,
    RiskActivationStatus,
    RiskStrategyInputError,
    RiskStrategySession,
    build_risk_ai_context,
    build_risk_report,
    build_risk_workspace,
    dumps_risk_report,
    list_risk_reports,
    load_risk_report,
    risk_report_to_dict,
    write_risk_report,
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


def _report():
    policy = make_policy(max_order_notional="1000")
    snapshot = make_snapshot()
    gate, ledger = make_gate(policy, snapshot)
    session = RiskStrategySession(
        gate=gate,
        strategy_id="alpha",
        snapshot_provider=lambda: snapshot,
        trading_rules_provider=lambda _intent, _snapshot: make_trading_rules(),
    )
    requests = (
        ("pass", "4"),
        ("clip", "10"),
        ("reject", "1"),
    )
    placements = tuple(
        session.place(
            make_intent(snapshot, suffix=suffix, quantity=quantity),
            decision_id=f"decision-{suffix}",
            reservation_event_id=f"event-{suffix}",
        )
        for suffix, quantity in requests
    )
    report = build_risk_report(
        report_id="risk-report-fixture",
        policy=policy,
        snapshots=(snapshot,),
        notices=session.context.decisions(),
        ledger=ledger,
        generated_at_ms=T0 + 100,
        activation_status=RiskActivationStatus.STAGED,
    )
    return report, placements


def test_report_summarizes_all_outcomes_risk_usage_and_state_time():
    report, placements = _report()
    assert tuple(
        item.placement.decision.outcome for item in placements
    ) == (
        GateDecision.PASS,
        GateDecision.CLIP,
        GateDecision.REJECT,
    )
    summary = report.summary
    assert summary.total_decisions == 3
    assert (summary.pass_count, summary.clip_count, summary.reject_count) == (1, 1, 1)
    assert summary.decision_clip_ratio == D("1") / D("3")
    assert summary.requested_quantity == D("15")
    assert summary.approved_quantity == D("10")
    assert summary.approval_reduction_ratio == D("1") / D("3")
    assert summary.peak_reserved_risk_amount == D("1000")
    assert summary.current_open_risk_amount == D("1000")
    assert summary.current_remaining_risk_amount == D("0")
    assert summary.active_reservations == 2
    assert summary.unprotected_decisions == 3
    assert summary.state_durations[0].duration_ms == 100
    assert report.backend_approximations == (
        "bar_intrabar_path_modeled",
        "bar_liquidity_modeled",
    )


def test_report_retains_intent_decision_snapshot_and_ledger_evidence():
    report, _ = _report()
    payload = risk_report_to_dict(report)
    clipped = payload["decisions"][1]
    assert clipped["intent"]["auditReason"] == "strategy-signal"
    assert clipped["decision"]["contract_type"] == "RiskDecision"
    assert clipped["decision"]["payload"]["outcome"] == "CLIP"
    assert payload["policySnapshot"]["contract_type"] == "RiskPolicy"
    assert payload["riskSnapshots"][0]["contract_type"] == "RiskSnapshot"
    assert len(payload["ledgerEvents"]) == 2
    assert len(payload["reservations"]) == 2


def test_report_has_a_fixed_canonical_contract_vector():
    report, _ = _report()
    digest = sha256(dumps_risk_report(report).encode("utf-8")).hexdigest()
    assert digest == "539c4feac7d76d7c1669d727b4b1584b2200b634a79c18edcda4ab19c59334c9"


def test_atomic_persistence_listing_and_strict_schema_validation(tmp_path):
    report, _ = _report()
    path = tmp_path / "fixture.risk.json"
    write_risk_report(path, report)
    loaded = load_risk_report(path)
    assert loaded == risk_report_to_dict(report)
    assert not tuple(tmp_path.glob("*.tmp"))

    listed = list_risk_reports(tmp_path)
    assert listed[0]["path"] == "fixture.risk.json"
    assert listed[0]["totalDecisions"] == 3

    invalid = dict(loaded)
    invalid["futureField"] = True
    path.write_text(json.dumps(invalid), encoding="utf-8")
    with pytest.raises(RiskStrategyInputError, match="extra=.*futureField"):
        load_risk_report(path)


def test_workspace_and_ai_context_are_read_only_projections_of_report_facts():
    report, _ = _report()
    payload = risk_report_to_dict(report)
    workspace = build_risk_workspace(payload)
    assert workspace["available"] is True
    assert workspace["activationStatus"] == "staged"
    assert workspace["report"]["summary"]["clipCount"] == 1
    assert workspace["report"]["decisions"][0]["outcome"] == "REJECT"

    context = build_risk_ai_context(payload, decision_id="decision-clip")
    capabilities = context["readOnlyCapabilities"]
    assert capabilities["explainDecisions"] is True
    assert capabilities["modifyPolicy"] is False
    assert capabilities["releaseReservations"] is False
    assert capabilities["changeRiskState"] is False
    assert capabilities["enableLive"] is False
    facts = context["decisionFacts"][0]
    assert facts["outcome"] == "CLIP"
    assert facts["primaryConstraintLayer"] == "dynamic_model"
    assert "dynamic_model" in facts["constraintLayers"]
    assert facts["remainingRisk"][0]["remainingRiskAmount"] == "0"


def test_read_only_api_serves_empty_and_persisted_workspaces(monkeypatch, tmp_path):
    from liang.risk import api as risk_api

    monkeypatch.setattr(risk_api, "RISK_REPORTS_ROOT", tmp_path)
    client = TestClient(app)
    empty = client.get("/api/risk/workspace")
    assert empty.status_code == 200
    assert empty.json() == {
        "schemaVersion": 1,
        "activationStatus": "staged",
        "available": False,
        "report": None,
        "invalidReports": [],
    }

    report, _ = _report()
    path = tmp_path / "fixture.risk.json"
    write_risk_report(path, report)
    workspace = client.get("/api/risk/workspace")
    assert workspace.status_code == 200
    assert workspace.json()["report"]["reportId"] == "risk-report-fixture"
    listing = client.get("/api/risk/reports")
    assert listing.json()["reports"][0]["path"] == "fixture.risk.json"
    loaded = client.get("/api/risk/report", params={"path": path.name})
    assert loaded.status_code == 200
    ai_context = client.get(
        "/api/risk/ai-context",
        params={"path": path.name, "decisionId": "decision-clip"},
    )
    assert ai_context.status_code == 200
    assert ai_context.json()["decisionFacts"][0]["decisionId"] == "decision-clip"
    assert client.get(
        "/api/risk/report",
        params={"path": "../fixture.risk.json"},
    ).status_code in {400, 404}

    risk_routes = [
        route
        for route in app.routes
        if getattr(route, "path", "").startswith("/api/risk")
    ]
    assert risk_routes
    assert all(route.methods == {"GET"} for route in risk_routes)


def test_risk_workspace_skips_legacy_unsigned_reports(monkeypatch, tmp_path):
    from liang.risk import api as risk_api

    monkeypatch.setattr(risk_api, "RISK_REPORTS_ROOT", tmp_path)
    report, _ = _report()
    valid_path = tmp_path / "valid.risk.json"
    write_risk_report(valid_path, report)
    legacy = json.loads(valid_path.read_text(encoding="utf-8"))
    legacy.pop("integritySha256")
    (tmp_path / "legacy.risk.json").write_text(
        json.dumps(legacy), encoding="utf-8"
    )

    client = TestClient(app)
    workspace = client.get("/api/risk/workspace")
    listing = client.get("/api/risk/reports")

    assert workspace.status_code == 200
    assert workspace.json()["report"]["reportId"] == "risk-report-fixture"
    assert [item["path"] for item in listing.json()["reports"]] == [
        "valid.risk.json"
    ]
    assert listing.json()["invalidReports"] == [
        {
            "path": "legacy.risk.json",
            "error": "risk report fields differ: missing=['integritySha256'], extra=[]",
        }
    ]
