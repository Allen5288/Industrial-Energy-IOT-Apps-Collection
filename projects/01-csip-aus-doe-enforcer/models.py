"""Pydantic contracts for Project 01: CSIP-AUS DER Telemetry & DOE Enforcer."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class DoeEnvelope(BaseModel):
    feeder_id: str = Field(..., examples=["SYD-NW-04"])
    site_id: str = Field(..., examples=["NSW-SITE-04"])
    op_mod_exp_lim_w: float = Field(..., ge=0.0, description="Max export power in Watts")
    op_mod_imp_lim_w: float = Field(..., ge=0.0, description="Max import power in Watts")
    op_mod_gen_lim_w: float = Field(..., ge=0.0, description="Max generation power in Watts")
    emergency_backstop: bool = Field(default=False)
    failsafe_exp_lim_w: float = Field(default=1500.0, ge=0.0)
    heartbeat_timeout_sec: int = Field(default=300, ge=1)
    issued_at: str


class SiteEvaluateRequest(BaseModel):
    lfdi: str = Field(..., min_length=1, description="40-hex CSIP-AUS Long Form Device Identifier")
    site_id: str = Field(default="NSW-SITE-04", min_length=1, max_length=64)
    solar_gen_w: float = Field(..., ge=0.0, le=5_000_000.0)
    site_load_w: float = Field(..., ge=0.0, le=5_000_000.0)
    battery_power_w: float = Field(
        default=0.0,
        ge=-5_000_000.0,
        le=5_000_000.0,
        description="Positive = discharging to site/grid, negative = charging",
    )
    requested_export_w: float | None = Field(default=None, ge=0.0, le=5_000_000.0)
    override_doe_exp_lim_w: float | None = Field(default=None, ge=0.0, le=5_000_000.0)
    emergency_backstop: bool = Field(default=False)


class SiteEvaluateResponse(BaseModel):
    lfdi_valid: bool
    site_id: str
    feeder_id: str
    net_available_export_w: float
    active_exp_limit_w: float
    clamped_export_w: float
    curtailed_w: float
    compliance_status: Literal["COMPLIANT", "CLAMPED", "CURTAILED_BACKSTOP"]
    failsafe_active: bool
    standard: str
    evaluated_at: str


class FailsafeSimResponse(BaseModel):
    site_id: str
    heartbeat_age_sec: int
    timeout_sec: int
    comms_lost: bool
    applied_export_limit_w: float
    mode: Literal["LIVE_DNSP_ENVELOPE", "LOCAL_FAILSAFE_EXPORT_CAP"]
    compliance_note: str
