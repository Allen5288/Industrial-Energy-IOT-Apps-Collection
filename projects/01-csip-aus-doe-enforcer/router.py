"""FastAPI router for Project 01: CSIP-AUS DER Telemetry & DOE Enforcer."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from .engine import (
    DEFAULT_DOE,
    SAMPLE_VALID_LFDI,
    evaluate_site,
    get_recent_evaluations,
    simulate_failsafe,
)
from .models import FailsafeSimResponse, SiteEvaluateRequest, SiteEvaluateResponse

router = APIRouter(prefix="/api/v1/p01", tags=["p01-csip-aus-doe"])


@router.get("/status")
def get_p01_status() -> dict:
    """Return active NSW DNSP DOE envelope, sample valid LFDI, and recent telemetry count."""
    return {
        "project": "01-csip-aus-doe-enforcer",
        "status": "live-stub",
        "standard": "CSIP-AUS v1.2 (IEEE 2030.5 / TS5573:2025)",
        "active_doe": DEFAULT_DOE.model_dump(),
        "sample_valid_lfdi": SAMPLE_VALID_LFDI,
        "recent_evaluation_count": len(get_recent_evaluations()),
    }


@router.post("/site/evaluate", response_model=SiteEvaluateResponse)
def post_site_evaluate(payload: SiteEvaluateRequest) -> SiteEvaluateResponse:
    """Validate device LFDI and clamp DER export power deterministically."""
    try:
        return evaluate_site(payload, DEFAULT_DOE)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/site/failsafe-sim", response_model=FailsafeSimResponse)
def get_failsafe_sim(
    heartbeat_age_sec: int = Query(default=420, ge=0, le=86400),
) -> FailsafeSimResponse:
    """Simulate DNSP utility comms loss and verify local failsafe fallback."""
    return simulate_failsafe(heartbeat_age_sec=heartbeat_age_sec, doe=DEFAULT_DOE)
