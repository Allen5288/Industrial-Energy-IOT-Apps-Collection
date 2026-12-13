"""Deterministic CSIP-AUS v1.2 LFDI validator, DOE clamping engine, and failsafe simulator."""

from __future__ import annotations

import re
from collections import deque
from datetime import UTC, datetime
from typing import Any

from .models import DoeEnvelope, FailsafeSimResponse, SiteEvaluateRequest, SiteEvaluateResponse

SAMPLE_VALID_LFDI = "A4F19C308E22B710D445018E99C77B1204A8E61F"
_LFDI_HEX_RE = re.compile(r"^[0-9A-Fa-f]{40}$")

DEFAULT_DOE = DoeEnvelope(
    feeder_id="SYD-NW-04",
    site_id="NSW-SITE-04",
    op_mod_exp_lim_w=5000.0,
    op_mod_imp_lim_w=10000.0,
    op_mod_gen_lim_w=8000.0,
    emergency_backstop=False,
    failsafe_exp_lim_w=1500.0,
    heartbeat_timeout_sec=300,
    issued_at="2026-12-13T04:30:00Z",
)

_RECENT_EVALUATIONS: deque[dict[str, Any]] = deque(maxlen=25)


def validate_lfdi(lfdi: str) -> bool:
    """Validate CSIP-AUS 160-bit (40 hex char) truncated SHA-256 device identifier."""
    return bool(_LFDI_HEX_RE.match(lfdi.strip()))


def evaluate_site(
    request: SiteEvaluateRequest,
    doe: DoeEnvelope = DEFAULT_DOE,
) -> SiteEvaluateResponse:
    """Compute strictly deterministic inverter export clamping under CSIP-AUS DOE rules."""
    if not validate_lfdi(request.lfdi):
        raise ValueError("Invalid LFDI: expected exact 40-character hexadecimal identifier.")

    if request.requested_export_w is not None:
        net_available = max(0.0, float(request.requested_export_w))
    else:
        net_available = max(
            0.0, request.solar_gen_w + request.battery_power_w - request.site_load_w
        )

    backstop = request.emergency_backstop or doe.emergency_backstop
    if backstop:
        active_limit = 0.0
    elif request.override_doe_exp_lim_w is not None:
        active_limit = float(request.override_doe_exp_lim_w)
    else:
        active_limit = float(doe.op_mod_exp_lim_w)

    clamped_export = min(net_available, active_limit)
    curtailed = max(0.0, net_available - clamped_export)

    if backstop:
        compliance_status = "CURTAILED_BACKSTOP"
    elif curtailed > 0.0:
        compliance_status = "CLAMPED"
    else:
        compliance_status = "COMPLIANT"

    evaluated_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    response = SiteEvaluateResponse(
        lfdi_valid=True,
        site_id=request.site_id,
        feeder_id=doe.feeder_id,
        net_available_export_w=round(net_available, 2),
        active_exp_limit_w=round(active_limit, 2),
        clamped_export_w=round(clamped_export, 2),
        curtailed_w=round(curtailed, 2),
        compliance_status=compliance_status,
        failsafe_active=False,
        standard="CSIP-AUS v1.2 (IEEE 2030.5 / TS5573:2025)",
        evaluated_at=evaluated_at,
    )
    _RECENT_EVALUATIONS.appendleft(response.model_dump())
    return response


def simulate_failsafe(
    heartbeat_age_sec: int,
    doe: DoeEnvelope = DEFAULT_DOE,
) -> FailsafeSimResponse:
    """Verify automatic local export cap fallback when DNSP heartbeat expires."""
    comms_lost = heartbeat_age_sec > doe.heartbeat_timeout_sec
    if comms_lost:
        return FailsafeSimResponse(
            site_id=doe.site_id,
            heartbeat_age_sec=heartbeat_age_sec,
            timeout_sec=doe.heartbeat_timeout_sec,
            comms_lost=True,
            applied_export_limit_w=doe.failsafe_exp_lim_w,
            mode="LOCAL_FAILSAFE_EXPORT_CAP",
            compliance_note=(
                f"DNSP heartbeat expired ({heartbeat_age_sec}s > {doe.heartbeat_timeout_sec}s); "
                f"local failsafe clamped export ceiling to {doe.failsafe_exp_lim_w:.0f} W."
            ),
        )
    return FailsafeSimResponse(
        site_id=doe.site_id,
        heartbeat_age_sec=heartbeat_age_sec,
        timeout_sec=doe.heartbeat_timeout_sec,
        comms_lost=False,
        applied_export_limit_w=doe.op_mod_exp_lim_w,
        mode="LIVE_DNSP_ENVELOPE",
        compliance_note=(
            f"DNSP heartbeat fresh ({heartbeat_age_sec}s <= {doe.heartbeat_timeout_sec}s); "
            f"operating under active DOE export limit {doe.op_mod_exp_lim_w:.0f} W."
        ),
    )


def get_recent_evaluations() -> list[dict[str, Any]]:
    """Return bounded list of recent deterministic evaluations (read-only)."""
    return list(_RECENT_EVALUATIONS)


def clear_recent_evaluations() -> None:
    """Clear in-memory evaluation buffer (test helper)."""
    _RECENT_EVALUATIONS.clear()
