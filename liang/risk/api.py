"""Read-only FastAPI routes for staged R5 risk evidence."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Query

from .errors import RiskStrategyInputError
from .evidence import load_risk_report
from .product import build_risk_ai_context, build_risk_workspace


RISK_REPORTS_ROOT = Path(__file__).resolve().parents[2] / "reports" / "risk"

router = APIRouter(prefix="/api/risk", tags=["risk"])


@router.get("/workspace")
def risk_workspace() -> dict:
    reports, invalid_reports = _report_inventory()
    if not reports:
        return {**build_risk_workspace(None), "invalidReports": list(invalid_reports)}
    report = load_risk_report(_resolve_report(reports[0]["path"]))
    return {
        **build_risk_workspace(report),
        "invalidReports": list(invalid_reports),
    }


@router.get("/reports")
def risk_reports() -> dict:
    reports, invalid_reports = _report_inventory()
    return {
        "schemaVersion": 1,
        "reports": list(reports),
        "invalidReports": list(invalid_reports),
    }


@router.get("/report")
def risk_report(path: str = Query(..., min_length=1, max_length=240)) -> dict:
    return load_risk_report(_resolve_report(path))


@router.get("/ai-context")
def risk_ai_context(
    path: str = Query(..., min_length=1, max_length=240),
    decision_id: str | None = Query(
        default=None,
        alias="decisionId",
        min_length=1,
        max_length=240,
    ),
) -> dict:
    report = load_risk_report(_resolve_report(path))
    try:
        return build_risk_ai_context(report, decision_id=decision_id)
    except RiskStrategyInputError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _report_inventory() -> tuple[tuple[dict, ...], tuple[dict, ...]]:
    if not RISK_REPORTS_ROOT.exists():
        return (), ()
    reports: list[dict] = []
    invalid_reports: list[dict] = []
    for path in RISK_REPORTS_ROOT.glob("*.risk.json"):
        try:
            payload = load_risk_report(path)
        except RiskStrategyInputError as exc:
            invalid_reports.append({"path": path.name, "error": str(exc)})
            continue
        summary = payload["summary"]
        reports.append(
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
    return (
        tuple(sorted(reports, key=lambda item: (-item["generatedAtMs"], item["path"]))),
        tuple(sorted(invalid_reports, key=lambda item: item["path"])),
    )


def _resolve_report(path: str) -> Path:
    if type(path) is not str or not path or path != path.strip():
        raise HTTPException(status_code=400, detail="Invalid risk report path.")
    root = RISK_REPORTS_ROOT.resolve()
    candidate = (root / path).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid risk report path.") from exc
    if candidate.parent != root or not candidate.is_file():
        raise HTTPException(status_code=404, detail="Risk report not found.")
    return candidate


__all__ = ["RISK_REPORTS_ROOT", "router"]
