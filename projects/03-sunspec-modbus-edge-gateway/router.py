"""FastAPI router for Project 03: SunSpec Modbus edge gateway.

Day 2 mounts the Day 1 codec on the shared gateway, the same way
Projects 01 and 02 are wired (``gateway/loader.py`` loads this
module from the numbered folder and ``gateway/main.py`` includes
``router``), and puts the edge safety interlock in front of every
write. Day 3 adds the offline store-and-forward buffer
(``buffer.py``) behind a simulated cloud uplink:

- ``GET /api/v1/p03/status`` — project, models, writable points.
- ``GET /api/v1/p03/registers`` — decoded holding registers (raw
  words, hex, scale factor and engineering value per point) plus
  the interlock policy.
- ``POST /api/v1/p03/registers/write`` — one write attempt through
  the interlock. A known point that breaks a rule returns 200 with
  ``accepted=false`` and the reasons, and nothing changes; an
  unknown point name is a 404; a malformed body is a 422. While the
  uplink is down, an accepted write is also buffered as a command
  message for replay accounting; a rejected write buffers nothing.
- ``POST /api/v1/p03/registers/reset`` — restore the default
  simulated device, uplink up, buffer empty (demo/test isolation).
- ``GET /api/v1/p03/uplink`` — uplink state and buffer counters.
- ``POST /api/v1/p03/uplink/toggle`` — ``{"online": false}``
  simulates an outage; ``{"online": true}`` restores it and flushes
  buffered messages in enqueue order, dropping expired ones.
- ``POST /api/v1/p03/uplink/messages`` — offer one telemetry or
  command message. Online it is delivered immediately; offline it
  is buffered under the buffer policy (dedupe by ``message_id``,
  TTL expiry, bounded capacity, telemetry yields before commands).

State is one in-memory simulated device plus one in-memory buffer
per gateway process, which is the right size for a scale-to-zero
demo: a cold start resets both, and no write here can reach real
plant. The interlock and buffer are pure and deterministic
(``engine.py``, ``buffer.py``); this router only holds current
state and the wall clock. Nothing here touches the gateway's AI
provider or cost-cap settings.
"""

from __future__ import annotations

import time
import uuid

from fastapi import APIRouter, HTTPException

from .buffer import StoreForwardBuffer
from .engine import (
    INTERLOCK_POLICY,
    build_register_map,
    decode_register_map,
    evaluate_register_write,
    writable_point_names,
)
from .models import (
    BufferedMessageOut,
    DeviceSnapshot,
    EnqueueResponse,
    RegistersResponse,
    RegisterWriteRequest,
    TelemetryEnqueueRequest,
    UplinkStatusResponse,
    UplinkToggleRequest,
    WriteDecision,
)

router = APIRouter(prefix="/api/v1/p03", tags=["p03-sunspec-modbus"])

_snapshot = DeviceSnapshot()
_buffer = StoreForwardBuffer()
_online = True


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


def _uplink_response(
    flushed: list[BufferedMessageOut] | None = None,
    expired_dropped_on_flush: int = 0,
) -> UplinkStatusResponse:
    return UplinkStatusResponse(
        online=_online,
        stats=_buffer.stats(now=time.time()),
        flushed=flushed or [],
        expired_dropped_on_flush=expired_dropped_on_flush,
    )


@router.get("/status")
def get_p03_status() -> dict:
    """Return models, writable points, and the endpoint list."""
    return {
        "project": "03-sunspec-modbus-edge-gateway",
        "status": "live",
        "standard": "SunSpec Modbus integer models 101/103, 123, 124",
        "writable_points": writable_point_names(),
        "uplink_online": _online,
        "endpoints": [
            "GET /api/v1/p03/status",
            "GET /api/v1/p03/registers",
            "POST /api/v1/p03/registers/write",
            "POST /api/v1/p03/registers/reset",
            "GET /api/v1/p03/uplink",
            "POST /api/v1/p03/uplink/toggle",
            "POST /api/v1/p03/uplink/messages",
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
    fired and leave the device exactly as it was. While the uplink
    is down an accepted write is buffered as a command message so
    the outage record shows what the edge applied locally; a
    rejected write is never buffered.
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
        if not _online:
            _buffer.enqueue(
                f"cmd-{uuid.uuid4().hex}",
                "command",
                {"point": payload.point, "value": payload.value},
                now=time.time(),
            )
    return decision


@router.post("/registers/reset", response_model=RegistersResponse)
def post_registers_reset() -> RegistersResponse:
    """Restore the default device, uplink up, and an empty buffer."""
    global _snapshot, _buffer, _online
    _snapshot = DeviceSnapshot()
    _buffer = StoreForwardBuffer()
    _online = True
    return _registers_response()


@router.get("/uplink", response_model=UplinkStatusResponse)
def get_uplink() -> UplinkStatusResponse:
    """Return uplink state and store-and-forward counters."""
    return _uplink_response()


@router.post("/uplink/toggle", response_model=UplinkStatusResponse)
def post_uplink_toggle(payload: UplinkToggleRequest) -> UplinkStatusResponse:
    """Simulate an outage, or restore the uplink and flush.

    Restoring flushes buffered messages in enqueue order and drops
    (counted, never delivered) any whose TTL expired during the
    outage — stale commands must not actuate on reconnect.
    """
    global _online
    flushed: list[BufferedMessageOut] = []
    expired = 0
    if payload.online and not _online:
        result = _buffer.flush(now=time.time())
        expired = result.expired_dropped
        flushed = [
            BufferedMessageOut(
                message_id=m.message_id,
                kind=m.kind,
                sequence=m.sequence,
                enqueued_at=m.enqueued_at,
                expires_at=m.expires_at,
                payload=m.payload,
            )
            for m in result.delivered
        ]
    _online = payload.online
    return _uplink_response(flushed, expired)


@router.post("/uplink/messages", response_model=EnqueueResponse)
def post_uplink_message(payload: TelemetryEnqueueRequest) -> EnqueueResponse:
    """Offer one message to the uplink: deliver or buffer it.

    Online, the message is delivered immediately and still recorded
    against its ``message_id`` so a retry is a duplicate, not a
    second delivery. Offline, the buffer policy decides and the
    response says exactly what happened.
    """
    now = time.time()
    if _online:
        # Record-then-flush keeps one dedupe ledger for both paths.
        decision = _buffer.enqueue(
            payload.message_id,
            payload.kind,  # type: ignore[arg-type]
            dict(payload.payload),
            now=now,
            ttl_seconds=payload.ttl_seconds,
        )
        if decision.accepted:
            _buffer.flush(now=now)
            return EnqueueResponse(
                message_id=payload.message_id,
                accepted=True,
                delivered_immediately=True,
                sequence=decision.sequence,
                depth=_buffer.depth,
                reason="delivered",
            )
        return EnqueueResponse(
            message_id=payload.message_id,
            accepted=False,
            delivered_immediately=False,
            sequence=None,
            depth=decision.depth,
            reason=decision.reason,
        )
    decision = _buffer.enqueue(
        payload.message_id,
        payload.kind,  # type: ignore[arg-type]
        dict(payload.payload),
        now=now,
        ttl_seconds=payload.ttl_seconds,
    )
    return EnqueueResponse(
        message_id=payload.message_id,
        accepted=decision.accepted,
        delivered_immediately=False,
        sequence=decision.sequence,
        depth=decision.depth,
        reason=decision.reason,
    )
