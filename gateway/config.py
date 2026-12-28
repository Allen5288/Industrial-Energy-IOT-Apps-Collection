"""Runtime configuration for the Industrial Energy & OT Cloud Run gateway."""

from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_ALLOWED_ORIGINS = (
    "https://allen5288.github.io,"
    "http://localhost:3000,"
    "http://localhost:8080,"
    "http://127.0.0.1:8080"
)


@dataclass(frozen=True)
class Settings:
    service_name: str
    version: str
    region: str
    allowed_origins: tuple[str, ...]
    max_body_bytes: int
    rate_limit_window_sec: int
    rate_limit_per_ip_max: int
    write_rate_limit_max: int
    rate_limit_global_max: int
    llm_provider: str
    ai_allow_live_calls: bool
    ai_daily_request_cap: int
    ai_max_output_tokens: int
    trust_forwarded_for: bool = True
    on_cloud_run: bool = False


def _parse_bool(raw: str | None, default: bool = False) -> bool:
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(raw: str | None, default: int, minimum: int = 1) -> int:
    if raw is None:
        return default
    try:
        return max(minimum, int(raw.strip()))
    except ValueError:
        return default


def load_settings() -> Settings:
    """Read immutable runtime settings from environment variables."""
    origins_raw = os.environ.get("ALLOWED_ORIGINS", DEFAULT_ALLOWED_ORIGINS)
    allowed = tuple(o.strip() for o in origins_raw.split(",") if o.strip())
    region = os.environ.get("GCP_REGION", "us-central1") if os.environ.get("K_SERVICE") else "local"

    return Settings(
        service_name="industrial-energy-iot-gateway",
        version="0.1.0",
        region=region,
        allowed_origins=allowed,
        max_body_bytes=_parse_int(os.environ.get("MAX_BODY_BYTES"), 64 * 1024, minimum=1024),
        rate_limit_window_sec=_parse_int(os.environ.get("RATE_LIMIT_WINDOW_SEC"), 60, minimum=1),
        rate_limit_per_ip_max=_parse_int(os.environ.get("RATE_LIMIT_PER_IP_MAX"), 60, minimum=1),
        write_rate_limit_max=_parse_int(os.environ.get("WRITE_RATE_LIMIT_MAX"), 20, minimum=1),
        rate_limit_global_max=_parse_int(os.environ.get("RATE_LIMIT_GLOBAL_MAX"), 240, minimum=1),
        trust_forwarded_for=_parse_bool(os.environ.get("TRUST_FORWARDED_FOR"), default=True),
        on_cloud_run=bool(os.environ.get("K_SERVICE")),
        llm_provider=os.environ.get("LLM_PROVIDER", "sample").strip().lower() or "sample",
        ai_allow_live_calls=_parse_bool(os.environ.get("AI_ALLOW_LIVE_CALLS"), default=False),
        ai_daily_request_cap=_parse_int(os.environ.get("AI_DAILY_REQUEST_CAP"), 100, minimum=0),
        ai_max_output_tokens=_parse_int(os.environ.get("AI_MAX_OUTPUT_TOKENS"), 384, minimum=64),
    )


settings = load_settings()
