"""FastAPI router for Project 01: CSIP-AUS DER Telemetry & DOE Enforcer."""

from __future__ import annotations

import hmac
import os

from fastapi import APIRouter, Header, HTTPException, Query

from .engine import (
    SAMPLE_VALID_LFDI,
    describe_active_doe,
    evaluate_site,
    get_active_doe,
    get_recent_evaluations,
    publish_doe,
    simulate_failsafe,
)
from .models import (
    DoePublishRequest,
    DoePublishResponse,
    FailsafeSimResponse,
    SiteEvaluateRequest,
    SiteEvaluateResponse,
)

router = APIRouter(prefix="/api/v1/p01", tags=["p01-csip-aus-doe"])


def _publish_auth_required() -> bool:
    return bool(os.environ.get("DOE_PUBLISH_API_KEY", "").strip())


def _require_publish_auth(api_key: str | None, authorization: str | None) -> None:
    """Gate POST /doe/publish when DOE_PUBLISH_API_KEY is configured.

    Publishing an envelope is a DNSP control-plane action: whoever
    can publish can curtail (or loosen) a site, so Day 3 adds an
    API-key check with a constant-time comparison, accepting either
    ``X-API-Key`` or ``Authorization: Bearer <key>``. When the
    variable is unset the endpoint stays open so the public
    showcase demo keeps working — that is a deliberate demo
    trade-off, and /status reports ``publish_auth_required`` so it
    is never a silent one. Set the variable (Cloud Run env / Secret
    Manager) to enforce it. A rejected publish changes nothing:
    the previously active envelope keeps governing.
    """
    expected = os.environ.get("DOE_PUBLISH_API_KEY", "").strip()
    if not expected:
        return
    presented = (api_key or "").strip()
    if not presented and authorization:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() == "bearer":
            presented = token.strip()
    if not presented or not hmac.compare_digest(presented, expected):
        raise HTTPException(
            status_code=401,
            detail="Valid DOE publish API key required.",
            headers={"WWW-Authenticate": "Bearer"},
        )


@router.get("/status")
def get_p01_status() -> dict:
    """Return active NSW DNSP DOE envelope, sample valid LFDI, and recent telemetry count."""
    return {
        "project": "01-csip-aus-doe-enforcer",
        "status": "live-stub",
        "standard": "CSIP-AUS v1.2 (IEEE 2030.5 / TS5573:2025)",
        "active_doe": get_active_doe().model_dump(),
        "sample_valid_lfdi": SAMPLE_VALID_LFDI,
        "recent_evaluation_count": len(get_recent_evaluations()),
        "publish_auth_required": _publish_auth_required(),
    }


@router.post("/site/evaluate", response_model=SiteEvaluateResponse)
def post_site_evaluate(payload: SiteEvaluateRequest) -> SiteEvaluateResponse:
    """Validate device LFDI and clamp DER export power deterministically."""
    try:
        return evaluate_site(payload, get_active_doe(site_id=payload.site_id))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/site/failsafe-sim", response_model=FailsafeSimResponse)
def get_failsafe_sim(
    heartbeat_age_sec: int = Query(default=420, ge=0, le=86400),
) -> FailsafeSimResponse:
    """Simulate DNSP utility comms loss and verify local failsafe fallback."""
    try:
        return simulate_failsafe(heartbeat_age_sec=heartbeat_age_sec, doe=get_active_doe())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/doe/publish", response_model=DoePublishResponse, status_code=201)
def post_doe_publish(
    payload: DoePublishRequest,
    x_api_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> DoePublishResponse:
    """Publish a dynamic DNSP envelope; it becomes the active limit.

    The published envelope immediately governs /site/evaluate and
    /site/failsafe-sim for that feeder/site, replacing any envelope
    published earlier. An emergency-backstop envelope therefore
    curtails export to 0 W from the next evaluation, with no
    restart and no code change — that is the point of a dynamic
    operating envelope. When DOE_PUBLISH_API_KEY is set, the
    caller must present it (X-API-Key or Bearer) or the publish
    is rejected with 401 and the active envelope is unchanged.
    """
    _require_publish_auth(x_api_key, authorization)
    try:
        return publish_doe(payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/doe/active")
def get_doe_active(
    feeder_id: str = Query(default="SYD-NW-04", min_length=1, max_length=64),
    site_id: str = Query(default="NSW-SITE-04", min_length=1, max_length=64),
) -> dict:
    """Return the envelope currently governing a feeder/site.

    Includes ``window_status`` (DEFAULT / ACTIVE /
    NOT_YET_VALID_FAILSAFE / EXPIRED_FAILSAFE) so an operator can
    see when the failsafe cap, not the published limit, is what
    is actually governing.
    """
    return describe_active_doe(feeder_id, site_id)
