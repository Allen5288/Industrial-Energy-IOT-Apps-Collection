"""Unified FastAPI Cloud Run entrypoint for Industrial-Energy-IOT-Apps-Collection."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from gateway.ai.router import router as ai_router
from gateway.catalog import get_catalog_payload
from gateway.config import settings
from gateway.loader import load_project_router
from gateway.middleware import SecurityAndGuardrailMiddleware, SecurityHeadersMiddleware

p01_router = load_project_router("p01", "01-csip-aus-doe-enforcer")
p02_router = load_project_router("p02", "02-aemo-nsw1-battery-optimizer")
ACTIVE_PROJECT_MODULES = [
    "01-csip-aus-doe-enforcer",
    "02-aemo-nsw1-battery-optimizer",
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
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "X-Request-Id", "Authorization", "X-API-Key"],
    expose_headers=["X-Request-Id", "Retry-After", "X-AI-Provider", "X-AI-Cost-USD"],
)
app.add_middleware(SecurityHeadersMiddleware)

app.include_router(p01_router)
app.include_router(p02_router)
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
