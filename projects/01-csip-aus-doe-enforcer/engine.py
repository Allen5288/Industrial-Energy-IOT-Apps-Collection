"""Deterministic CSIP-AUS v1.2 LFDI validator, DOE clamping engine, and failsafe simulator."""

from __future__ import annotations

import hashlib
import re
from collections import deque
from datetime import UTC, datetime
from typing import Any

from .models import (
    DoeEnvelope,
    DoePublishRequest,
    DoePublishResponse,
    FailsafeSimResponse,
    SiteEvaluateRequest,
    SiteEvaluateResponse,
)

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


_MRID_HEX_RE = re.compile(r"^[0-9A-Fa-f]{32}$")

# Dynamic DNSP envelope store, keyed by (feeder_id, site_id). One
# active envelope per site: publishing replaces the previous one,
# which is how a DNSP tightens or relaxes a limit intraday. The
# store is in-memory on purpose — the gateway is scale-to-zero and
# a restart falls back to DEFAULT_DOE rather than to no limit.
_PUBLISHED_ENVELOPES: dict[tuple[str, str], DoeEnvelope] = {}


def _parse_iso8601(value: str, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} must be ISO 8601, got {value!r}.") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{field} must carry a timezone offset, got {value!r}.")
    return parsed.astimezone(UTC)


def publish_doe(request: DoePublishRequest) -> DoePublishResponse:
    """Validate and store a DNSP-published dynamic envelope.

    Rejects (ValueError -> HTTP 422): a malformed LFDI or mRID in
    the MirrorUsagePoint block, an unparseable or timezone-naive
    validity window, and a window that ends before it starts.
    """
    mup = request.mirror_usage_point
    if not validate_lfdi(mup.lfdi):
        raise ValueError(
            "Invalid MirrorUsagePoint LFDI: expected exact 40-character "
            "hexadecimal identifier."
        )
    if not _MRID_HEX_RE.match(mup.mrid.strip()):
        raise ValueError(
            "Invalid MirrorUsagePoint mRID: expected exact 32-character "
            "hexadecimal identifier."
        )
    valid_from = _parse_iso8601(request.valid_from, "valid_from")
    valid_until = _parse_iso8601(request.valid_until, "valid_until")
    if valid_until <= valid_from:
        raise ValueError("valid_until must be after valid_from.")

    envelope = DoeEnvelope(
        feeder_id=request.feeder_id,
        site_id=request.site_id,
        op_mod_exp_lim_w=request.op_mod_exp_lim_w,
        op_mod_imp_lim_w=request.op_mod_imp_lim_w,
        op_mod_gen_lim_w=request.op_mod_gen_lim_w,
        emergency_backstop=request.emergency_backstop,
        failsafe_exp_lim_w=request.failsafe_exp_lim_w,
        heartbeat_timeout_sec=request.heartbeat_timeout_sec,
        issued_at=request.valid_from,
    )
    key = (request.feeder_id, request.site_id)
    superseded = key in _PUBLISHED_ENVELOPES
    _PUBLISHED_ENVELOPES[key] = envelope

    # Deterministic id: the same publish payload always names the
    # same envelope, so a DNSP retry is recognisable as a retry.
    digest_src = "|".join(
        [
            request.feeder_id,
            request.site_id,
            str(request.op_mod_exp_lim_w),
            str(request.op_mod_imp_lim_w),
            str(request.op_mod_gen_lim_w),
            str(request.emergency_backstop),
            request.valid_from,
            request.valid_until,
            mup.lfdi.upper(),
            mup.mrid.upper(),
        ]
    )
    envelope_id = hashlib.sha256(digest_src.encode()).hexdigest()[:16]
    return DoePublishResponse(
        envelope_id=envelope_id,
        feeder_id=request.feeder_id,
        site_id=request.site_id,
        op_mod_exp_lim_w=request.op_mod_exp_lim_w,
        op_mod_imp_lim_w=request.op_mod_imp_lim_w,
        op_mod_gen_lim_w=request.op_mod_gen_lim_w,
        emergency_backstop=request.emergency_backstop,
        valid_from=request.valid_from,
        valid_until=request.valid_until,
        mirror_usage_point=mup,
        superseded_previous=superseded,
        stored_envelope_count=len(_PUBLISHED_ENVELOPES),
        standard="CSIP-AUS v1.2 (IEEE 2030.5 / TS5573:2025)",
        published_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    )


def get_active_doe(
    feeder_id: str = DEFAULT_DOE.feeder_id, site_id: str = DEFAULT_DOE.site_id
) -> DoeEnvelope:
    """Return the published envelope for a site, else the default."""
    return _PUBLISHED_ENVELOPES.get((feeder_id, site_id), DEFAULT_DOE)


def clear_published_envelopes() -> None:
    """Drop all published envelopes (test helper / restart analogue)."""
    _PUBLISHED_ENVELOPES.clear()
