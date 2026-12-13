"""Pydantic contracts for Project 01: CSIP-AUS DER Telemetry & DOE Enforcer."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator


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


class MirrorUsagePoint(BaseModel):
    """CSIP-AUS MirrorUsagePoint identity block for a publishing device.

    The LFDI binds the envelope to a registered device certificate;
    the mRID is the 128-bit (32 hex char) IEEE 2030.5 resource id.
    Validation of the hex shapes happens in the engine so the API
    returns one consistent 422 message for either field.
    """

    lfdi: str = Field(..., min_length=1, description="40-hex device LFDI")
    mrid: str = Field(..., min_length=1, description="32-hex IEEE 2030.5 mRID")
    description: str = Field(default="", max_length=128)


class DoePublishRequest(BaseModel):
    """A DNSP-published dynamic operating envelope for one site."""

    feeder_id: str = Field(..., min_length=1, max_length=64, examples=["SYD-NW-04"])
    site_id: str = Field(..., min_length=1, max_length=64, examples=["NSW-SITE-04"])
    op_mod_exp_lim_w: float = Field(..., ge=0.0, le=5_000_000.0)
    op_mod_imp_lim_w: float = Field(..., ge=0.0, le=5_000_000.0)
    op_mod_gen_lim_w: float = Field(..., ge=0.0, le=5_000_000.0)
    emergency_backstop: bool = Field(default=False)
    failsafe_exp_lim_w: float = Field(default=1500.0, ge=0.0, le=5_000_000.0)
    heartbeat_timeout_sec: int = Field(default=300, ge=1, le=86400)
    valid_from: str = Field(..., description="ISO 8601 start of the envelope window")
    valid_until: str = Field(..., description="ISO 8601 end of the envelope window")
    mirror_usage_point: MirrorUsagePoint

    @model_validator(mode="after")
    def _export_within_generation(self) -> DoePublishRequest:
        # An export limit above the generation limit can never bind;
        # publishing one is a DNSP-side configuration error, and
        # accepting it silently would hide that error from the site.
        if self.op_mod_exp_lim_w > self.op_mod_gen_lim_w:
            raise ValueError("op_mod_exp_lim_w must not exceed op_mod_gen_lim_w")
        return self


class DoePublishResponse(BaseModel):
    envelope_id: str
    feeder_id: str
    site_id: str
    op_mod_exp_lim_w: float
    op_mod_imp_lim_w: float
    op_mod_gen_lim_w: float
    emergency_backstop: bool
    valid_from: str
    valid_until: str
    mirror_usage_point: MirrorUsagePoint
    superseded_previous: bool
    stored_envelope_count: int
    standard: str
    published_at: str
