"""FastAPI router for Project 03: SunSpec Modbus edge gateway.

Day 2 mounts the Day 1 codec on the shared gateway, the same way
Projects 01 and 02 are wired (``gateway/loader.py`` loads this
module from the numbered folder and ``gateway/main.py`` includes
``router``), and puts the edge safety interlock in front of every
write:

- ``GET /api/v1/p03/status`` — project, models, writable points.
- ``GET /api/v1/p03/registers`` — decoded holding registers (raw
  words, hex, scale factor and engineering value per point) plus
  the interlock policy.
- ``POST /api/v1/p03/registers/write`` — one write attempt through
  the interlock. A known point that breaks a rule returns 200 with
  ``accepted=false`` and the reasons, and nothing changes; an
  unknown point name is a 404; a malformed body is a 422.
- ``POST /api/v1/p03/registers/reset`` — restore the default
  simulated device (demo/test isolation; state is in-memory only).

State is one in-memory simulated device per gateway process, which
is the right size for a scale-to-zero demo: a cold start returns to
the default snapshot, and no write here can reach real plant. The
interlock itself is pure and deterministic (``engine.py``); this
router only holds the current snapshot and swaps it when, and only
when, a write is accepted. Nothing here touches the gateway's AI
provider or cost-cap settings. Store-and-forward on uplink loss is
Day 3; there is deliberately no uplink endpoint yet.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from .engine import (
    INTERLOCK_POLICY,
    build_register_map,
    decode_register_map,
    evaluate_register_write,
    writable_point_names,
)
from .models import (
    DeviceSnapshot,
    RegistersResponse,
    RegisterWriteRequest,
    WriteDecision,
)

router = APIRouter(prefix="/api/v1/p03", tags=["p03-sunspec-modbus"])

_snapshot = DeviceSnapshot()


def _registers_response() -> RegistersResponse:
    decoded = decode_register_map(build_register_map(_snapshot))
    return RegistersResponse(
        project="03-sunspec-modbus-edge-gateway",
        base_address=decoded.base_address,
        blocks=decoded.blocks,
        points=decoded.points,
        writable_points=writable_point_names(),
        interlock_policy=INTERLOCK_POLICY,
    )


@router.get("/status")
def get_p03_status() -> dict:
    """Return models, writable points, and the endpoint list."""
    return {
        "project": "03-sunspec-modbus-edge-gateway",
        "status": "live",
        "standard": "SunSpec Modbus integer models 101/103, 123, 124",
        "writable_points": writable_point_names(),
        "endpoints": [
            "GET /api/v1/p03/status",
            "GET /api/v1/p03/registers",
            "POST /api/v1/p03/registers/write",
            "POST /api/v1/p03/registers/reset",
        ],
    }


@router.get("/registers", response_model=RegistersResponse)
def get_registers() -> RegistersResponse:
    """Return the decoded register map and the interlock policy."""
    return _registers_response()


@router.post("/registers/write", response_model=WriteDecision)
def post_register_write(payload: RegisterWriteRequest) -> WriteDecision:
    """Attempt one register write through the safety interlock.

    Accepted writes update the simulated device and report the raw
    words actually encoded; rejected writes report every rule that
    fired and leave the device exactly as it was.
    """
    global _snapshot
    try:
        decision, updated = evaluate_register_write(
            _snapshot, payload.point, payload.value, payload.scale_factor
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if decision.accepted:
        _snapshot = updated
    return decision


@router.post("/registers/reset", response_model=RegistersResponse)
def post_registers_reset() -> RegistersResponse:
    """Restore the default simulated device and return its map."""
    global _snapshot
    _snapshot = DeviceSnapshot()
    return _registers_response()
