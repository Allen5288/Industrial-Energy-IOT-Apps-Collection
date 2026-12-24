"""Tests for Project 03 Day 3: store-and-forward + invalid writes.

Buffer contract: bounded, FIFO by sequence, dedupe by message_id
(including after flush), TTL expiry drops instead of delivering,
telemetry yields before commands at capacity, and every drop or
refusal is counted. Router contract: offline messages buffer,
reconnect flushes in order, an accepted write while offline is
buffered as a command and a rejected write buffers nothing and
changes nothing (proven by reading the register map back).
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gateway import main as gateway_main
from gateway import middleware

ROOT = Path(__file__).resolve().parent.parent
PROJECT_DIR = ROOT / "projects" / "03-sunspec-modbus-edge-gateway"


def _load_buffer():
    spec = importlib.util.spec_from_file_location(
        "p03_buffer", PROJECT_DIR / "buffer.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


buffer_mod = _load_buffer()
StoreForwardBuffer = buffer_mod.StoreForwardBuffer


def _client() -> TestClient:
    middleware.reset_guardrails()
    client = TestClient(gateway_main.app)
    assert client.post("/api/v1/p03/registers/reset").status_code == 200
    return client


def _point(client: TestClient, name: str) -> dict:
    body = client.get("/api/v1/p03/registers").json()
    return next(point for point in body["points"] if point["name"] == name)


# --- buffer unit tests (injected clock, no sleeping) ---


def test_flush_delivers_in_enqueue_order() -> None:
    buf = StoreForwardBuffer(capacity=8)
    for i in range(3):
        d = buf.enqueue(f"m{i}", "telemetry", {"w": i}, now=100.0 + i)
        assert d.accepted and d.sequence == i + 1
    result = buf.flush(now=200.0)
    assert [m.message_id for m in result.delivered] == ["m0", "m1", "m2"]
    assert result.expired_dropped == 0
    assert buf.depth == 0


def test_duplicate_rejected_before_and_after_flush() -> None:
    buf = StoreForwardBuffer(capacity=8)
    assert buf.enqueue("a", "command", {}, now=0.0).accepted
    dup = buf.enqueue("a", "command", {}, now=1.0)
    assert not dup.accepted and "duplicate" in dup.reason
    buf.flush(now=2.0)
    # Replay after delivery is still a duplicate, never a re-delivery.
    assert not buf.enqueue("a", "command", {}, now=3.0).accepted
    assert buf.stats(now=3.0)["duplicates_rejected"] == 2


def test_expired_messages_drop_instead_of_delivering() -> None:
    buf = StoreForwardBuffer(capacity=8)
    buf.enqueue("stale-cmd", "command", {}, now=0.0, ttl_seconds=10.0)
    buf.enqueue("fresh", "telemetry", {}, now=0.0, ttl_seconds=1000.0)
    result = buf.flush(now=100.0)
    assert [m.message_id for m in result.delivered] == ["fresh"]
    assert result.expired_dropped == 1
    assert buf.stats(now=100.0)["expired_dropped"] == 1


def test_command_default_ttl_is_far_shorter_than_telemetry() -> None:
    buf = StoreForwardBuffer(capacity=8)
    buf.enqueue("c", "command", {}, now=0.0)
    buf.enqueue("t", "telemetry", {}, now=0.0)
    msgs = {m.message_id: m for m in buf.peek(now=0.0)}
    assert msgs["c"].expires_at == pytest.approx(300.0)
    assert msgs["t"].expires_at == pytest.approx(3600.0)


def test_overflow_drops_oldest_telemetry_never_a_command() -> None:
    buf = StoreForwardBuffer(capacity=3)
    buf.enqueue("cmd", "command", {}, now=0.0)
    buf.enqueue("t1", "telemetry", {}, now=1.0)
    buf.enqueue("t2", "telemetry", {}, now=2.0)
    assert buf.enqueue("t3", "telemetry", {}, now=3.0).accepted
    assert [m.message_id for m in buf.peek(now=3.0)] == ["cmd", "t2", "t3"]
    assert buf.stats(now=3.0)["overflow_dropped"] == 1


def test_full_of_commands_refuses_new_arrival_visibly() -> None:
    buf = StoreForwardBuffer(capacity=2)
    buf.enqueue("c1", "command", {}, now=0.0)
    buf.enqueue("c2", "command", {}, now=1.0)
    refused = buf.enqueue("c3", "command", {}, now=2.0)
    assert not refused.accepted and "full of commands" in refused.reason
    assert [m.message_id for m in buf.peek(now=2.0)] == ["c1", "c2"]
    assert buf.stats(now=2.0)["overflow_rejected"] == 1


def test_expiry_is_pruned_before_overflow_evicts() -> None:
    buf = StoreForwardBuffer(capacity=2)
    buf.enqueue("old", "telemetry", {}, now=0.0, ttl_seconds=5.0)
    buf.enqueue("keep", "telemetry", {}, now=0.0, ttl_seconds=1000.0)
    # At now=10 "old" is expired: room comes from expiry, not eviction.
    assert buf.enqueue("new", "telemetry", {}, now=10.0).accepted
    stats = buf.stats(now=10.0)
    assert stats["expired_dropped"] == 1
    assert stats["overflow_dropped"] == 0
    assert [m.message_id for m in buf.peek(now=10.0)] == ["keep", "new"]


def test_buffer_rejects_bad_construction_and_ttl() -> None:
    with pytest.raises(ValueError):
        StoreForwardBuffer(capacity=0)
    buf = StoreForwardBuffer(capacity=2)
    with pytest.raises(ValueError):
        buf.enqueue("", "telemetry", {}, now=0.0)
    with pytest.raises(ValueError):
        buf.enqueue("x", "telemetry", {}, now=0.0, ttl_seconds=0.0)


# --- router tests ---


def test_offline_messages_buffer_then_flush_in_order() -> None:
    with _client() as client:
        off = client.post("/api/v1/p03/uplink/toggle", json={"online": False})
        assert off.status_code == 200 and off.json()["online"] is False
        for i in range(2):
            r = client.post(
                "/api/v1/p03/uplink/messages",
                json={"message_id": f"t{i}", "payload": {"W": 4000 + i}},
            ).json()
            assert r["accepted"] and not r["delivered_immediately"]
            assert r["depth"] == i + 1
        dup = client.post(
            "/api/v1/p03/uplink/messages", json={"message_id": "t0"}
        ).json()
        assert not dup["accepted"] and "duplicate" in dup["reason"]
        on = client.post("/api/v1/p03/uplink/toggle", json={"online": True}).json()
        assert on["online"] is True
        assert [m["message_id"] for m in on["flushed"]] == ["t0", "t1"]
        assert on["stats"]["depth"] == 0
        assert on["stats"]["duplicates_rejected"] == 1


def test_online_message_delivers_immediately_and_dedupes_retry() -> None:
    with _client() as client:
        r = client.post(
            "/api/v1/p03/uplink/messages", json={"message_id": "live-1"}
        ).json()
        assert r["accepted"] and r["delivered_immediately"] and r["depth"] == 0
        retry = client.post(
            "/api/v1/p03/uplink/messages", json={"message_id": "live-1"}
        ).json()
        assert not retry["accepted"]


def test_accepted_write_offline_buffers_command_rejected_buffers_nothing() -> None:
    with _client() as client:
        client.post("/api/v1/p03/uplink/toggle", json={"online": False})
        ok = client.post(
            "/api/v1/p03/registers/write",
            json={"point": "WMaxLimPct", "value": 80.0},
        ).json()
        assert ok["accepted"] is True
        assert client.get("/api/v1/p03/uplink").json()["stats"]["depth"] == 1
        bad = client.post(
            "/api/v1/p03/registers/write",
            json={"point": "WMaxLimPct", "value": 150.0},
        ).json()
        assert bad["accepted"] is False
        assert client.get("/api/v1/p03/uplink").json()["stats"]["depth"] == 1
        on = client.post("/api/v1/p03/uplink/toggle", json={"online": True}).json()
        assert len(on["flushed"]) == 1
        assert on["flushed"][0]["kind"] == "command"
        assert on["flushed"][0]["payload"]["point"] == "WMaxLimPct"


@pytest.mark.parametrize(
    "payload",
    [
        {"point": "W", "value": 100.0},  # telemetry is read-only
        {"point": "WMaxLimPct_SF", "value": 0.0},  # SF register read-only
        {"point": "WMaxLimPct", "value": 80.0, "scale_factor": -1},  # SF mismatch
        {"point": "OutPFSet", "value": 0.0},  # PF never zero / below floor
        {"point": "OutPFSet", "value": 0.5},  # below 0.8 magnitude floor
        {"point": "WChaMax", "value": 6000.0},  # above 5000 W rating
        {"point": "MinRsvPct", "value": 5.0},  # below reserve floor
        {"point": "MinRsvPct", "value": 95.0},  # above safe band
        {"point": "WMaxLim_Ena", "value": 2.0},  # enable exactly 0/1
        {"point": "WMaxLimPct", "value": -1.0},
    ],
)
def test_invalid_writes_rejected_and_change_nothing(payload: dict) -> None:
    with _client() as client:
        before = {
            p["name"]: p["value"]
            for p in client.get("/api/v1/p03/registers").json()["points"]
        }
        decision = client.post("/api/v1/p03/registers/write", json=payload).json()
        assert decision["accepted"] is False
        assert decision["reasons"]
        after = {
            p["name"]: p["value"]
            for p in client.get("/api/v1/p03/registers").json()["points"]
        }
        assert after == before


def test_malformed_uplink_and_message_bodies_are_422() -> None:
    with _client() as client:
        assert (
            client.post(
                "/api/v1/p03/uplink/toggle", json={"online": "yes-please"}
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/v1/p03/uplink/messages",
                json={"message_id": "x", "kind": "alarm"},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/v1/p03/uplink/messages",
                json={"message_id": "x", "ttl_seconds": -5},
            ).status_code
            == 422
        )
        assert _point(client, "WMaxLimPct")["value"] == pytest.approx(100.0)


def test_progress_and_readme_record_day_3_and_guardrails() -> None:
    progress = (ROOT / "PROGRESS.md").read_text(encoding="utf-8")
    assert "`[x]` (Store-and-forward)" in progress
    assert "**Project 03 — Day 4**" in progress
    # Older guard strings other test files assert must survive.
    assert "**Project 03 — Day 1**" in progress
    assert "Project 03 — Day 2" in progress
    assert "**Project 03 — Day 3**" in progress
    readme = (PROJECT_DIR / "README.md").read_text(encoding="utf-8")
    assert "Day 3" in readme
    assert "POST /api/v1/p03/uplink/toggle" in readme
    assert "LLM_PROVIDER=sample" in readme
    assert "AI_ALLOW_LIVE_CALLS=false" in readme
    assert "GET /health" in readme
