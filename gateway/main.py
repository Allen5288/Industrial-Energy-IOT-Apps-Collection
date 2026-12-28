"""Unified FastAPI Cloud Run entrypoint for Industrial-Energy-IOT-Apps-Collection."""

from __future__ import annotations

import math

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from gateway.ai.router import router as ai_router
from gateway.catalog import get_catalog_payload
from gateway.config import settings
from gateway.loader import load_project_router
from gateway.middleware import SecurityAndGuardrailMiddleware, SecurityHeadersMiddleware

p01_router = load_project_router("p01", "01-csip-aus-doe-enforcer")
p02_router = load_project_router("p02", "02-aemo-nsw1-battery-optimizer")
p03_router = load_project_router("p03", "03-sunspec-modbus-edge-gateway")
p04_router = load_project_router("p04", "04-iec62443-purdue-firewall-lab")

ACTIVE_PROJECT_MODULES = [
    "01-csip-aus-doe-enforcer",
    "02-aemo-nsw1-battery-optimizer",
    "03-sunspec-modbus-edge-gateway",
    "04-iec62443-purdue-firewall-lab",
    "10-guarded-ai-ot-copilot",
]

app = FastAPI(
    title="Industrial Energy & OT Apps Gateway",
    description=(
        "Scale-to-zero Cloud Run FastAPI gateway hosting deterministic OT/energy simulators "
        "and a cost-controlled, read-only AI Operations Copilot."
    ),
    version=settings.version,
)

# Onion order (last added = outermost):
# SecurityHeadersMiddleware -> CORSMiddleware -> SecurityAndGuardrailMiddleware -> Router
app.add_middleware(SecurityAndGuardrailMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.allowed_origins),
    # Loopback origins are a local-dev convenience only; never wildcard them in production.
    allow_origin_regex=(
        None if settings.on_cloud_run else r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$"
    ),
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "X-Request-Id", "Authorization", "X-API-Key"],
    expose_headers=["X-Request-Id", "Retry-After", "X-AI-Provider", "X-AI-Cost-USD"],
)
app.add_middleware(SecurityHeadersMiddleware)


def _json_safe(value):
    """Replace non-finite floats so an error body can always be encoded.

    The default validation handler echoes the offending input; a raw
    NaN/Infinity in the request body then crashes JSON encoding and a
    client error becomes a 500. Faults must stay faults: 422, always.
    """
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


@app.exception_handler(RequestValidationError)
async def validation_error_handler(
    request: Request, exc: RequestValidationError
):
    return JSONResponse(
        status_code=422,
        content={"detail": _json_safe(jsonable_encoder(exc.errors()))},
    )


app.include_router(p01_router)
app.include_router(p02_router)
app.include_router(p03_router)
app.include_router(p04_router)
app.include_router(ai_router)


@app.get("/")
def root() -> dict:
    return {
        "service": settings.service_name,
        "version": settings.version,
        "health": "/healthz",
        "ready": "/readyz",
        "catalog": "/api/v1/catalog",
        "ai_status": "/api/v1/ai/status",
    }


@app.get("/healthz")
def healthz() -> dict:
    return {
        "status": "ok",
        "service": settings.service_name,
        "version": settings.version,
        "region": settings.region,
    }


@app.get("/health")
def health_alias() -> dict:
    return healthz()


@app.get("/readyz")
def readyz() -> dict:
    return {
        "status": "ready",
        "service": settings.service_name,
        "active_modules": ACTIVE_PROJECT_MODULES,
        "ai_provider": settings.llm_provider,
        "live_ai_enabled": settings.ai_allow_live_calls,
    }


@app.get("/api/v1/catalog")
def catalog() -> dict:
    return get_catalog_payload(settings.service_name, settings.version)
