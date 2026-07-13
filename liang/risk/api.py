"""Read-only FastAPI routes for staged R5 risk evidence."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Query

from .errors import RiskStrategyInputError
from .evidence import list_risk_reports, load_risk_report
from .product import build_risk_ai_context, build_risk_workspace


RISK_REPORTS_ROOT = Path(__file__).resolve().parents[2] / "reports" / "risk"

router = APIRouter(prefix="/api/risk", tags=["risk"])


@router.get("/workspace")
def risk_workspace() -> dict:
    reports = _reports()
    if not reports:
        return build_risk_workspace(None)
    report = load_risk_report(_resolve_report(reports[0]["path"]))
    return build_risk_workspace(report)


@router.get("/reports")
def risk_reports() -> dict:
    return {
        "schemaVersion": 1,
        "reports": list(_reports()),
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


def _reports() -> tuple[dict, ...]:
    try:
        return list_risk_reports(RISK_REPORTS_ROOT)
    except RiskStrategyInputError as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Risk evidence is invalid: {exc}",
        ) from exc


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
