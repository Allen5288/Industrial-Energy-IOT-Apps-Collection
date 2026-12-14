"""Tests for Project 01 Day 3: adversarial fault injection.

Every case here is an attempt to make the enforcer export more
than it should, or to keep exporting after it should have stopped:
malformed LFDIs, a site trying to raise its own limit, cancelling
an Emergency Backstop, replaying an expired envelope, publishing
without the configured API key, and the exact heartbeat boundary
where comms loss flips the site onto its local failsafe cap.
The invariant under test is always the same: a fault may tighten
the limit or reject the request, it may never loosen it.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from gateway import main as gateway_main
from gateway import middleware
from gateway.loader import get_loaded_engine

VALID_MRID = "0123456789ABCDEF0123456789ABCDEF"


def _engine():
    engine = get_loaded_engine("p01")
    assert engine is not None
    return engine


def _payload(lfdi: str, **overrides) -> dict:
    now = datetime.now(UTC)
    body = {
        "feeder_id": "SYD-NW-04",
        "site_id": "NSW-SITE-04",
        "op_mod_exp_lim_w": 2000,
        "op_mod_imp_lim_w": 10000,
        "op_mod_gen_lim_w": 8000,
        "emergency_backstop": False,
        "valid_from": (now - timedelta(hours=1)).isoformat().replace("+00:00", "Z"),
        "valid_until": (now + timedelta(days=1)).isoformat().replace("+00:00", "Z"),
        "mirror_usage_point": {"lfdi": lfdi, "mrid": VALID_MRID},
    }
    body.update(overrides)
    return body


def _evaluate(client: TestClient, lfdi: str, **overrides):
    body = {"lfdi": lfdi, "solar_gen_w": 7400, "site_load_w": 1200}
    body.update(overrides)
    return client.post("/api/v1/p01/site/evaluate", json=body)


def test_malformed_lfdi_variants_are_rejected() -> None:
    middleware.reset_guardrails()
    engine = _engine()
    engine.clear_published_envelopes()
    valid = engine.SAMPLE_VALID_LFDI
    malformed = [
        valid[:-1],  # 39 chars: truncated
        valid + "A",  # 41 chars: overlong
        "G" + valid[1:],  # right length, non-hex
        valid[:20] + " " + valid[21:],  # embedded space
        "",  # empty
        "0x" + valid,  # prefixed
    ]
    with TestClient(gateway_main.app) as client:
        for lfdi in malformed:
            resp = _evaluate(client, lfdi)
            assert resp.status_code == 422, lfdi
        # Lowercase hex is the same identifier, not a fault.
        ok = _evaluate(client, valid.lower())
        assert ok.status_code == 200
        assert ok.json()["lfdi_valid"] is True


def test_negative_net_load_exports_nothing() -> None:
    middleware.reset_guardrails()
    engine = _engine()
    engine.clear_published_envelopes()
    with TestClient(gateway_main.app) as client:
        # Load exceeds solar: net is negative, export floors at 0.
        resp = _evaluate(client, engine.SAMPLE_VALID_LFDI, solar_gen_w=800, site_load_w=3000)
        assert resp.status_code == 200
        assert resp.json()["net_available_export_w"] == 0.0
        assert resp.json()["clamped_export_w"] == 0.0
        assert resp.json()["compliance_status"] == "COMPLIANT"

        # Battery charging hard (negative power) also floors at 0.
        resp = _evaluate(
            client,
            engine.SAMPLE_VALID_LFDI,
            solar_gen_w=4000,
            site_load_w=1000,
            battery_power_w=-5000,
        )
        assert resp.json()["net_available_export_w"] == 0.0

        # Negative solar / load are rejected outright, not clamped.
        assert _evaluate(client, engine.SAMPLE_VALID_LFDI, solar_gen_w=-1).status_code == 422
        assert _evaluate(client, engine.SAMPLE_VALID_LFDI, site_load_w=-1).status_code == 422


def test_site_cannot_raise_its_own_limit() -> None:
    middleware.reset_guardrails()
    engine = _engine()
    engine.clear_published_envelopes()
    try:
        with TestClient(gateway_main.app) as client:
            pub = client.post(
                "/api/v1/p01/doe/publish", json=_payload(engine.SAMPLE_VALID_LFDI)
            )
            assert pub.status_code == 201

            # Override above the published 2000 W must not loosen it.
            resp = _evaluate(
                client, engine.SAMPLE_VALID_LFDI, override_doe_exp_lim_w=999999
            )
            assert resp.json()["active_exp_limit_w"] == 2000.0
            assert resp.json()["clamped_export_w"] == 2000.0

            # Override below the envelope still tightens (slider use).
            resp = _evaluate(client, engine.SAMPLE_VALID_LFDI, override_doe_exp_lim_w=500)
            assert resp.json()["active_exp_limit_w"] == 500.0
            assert resp.json()["clamped_export_w"] == 500.0

            # Inflating requested export does not bypass the clamp.
            resp = _evaluate(client, engine.SAMPLE_VALID_LFDI, requested_export_w=999999)
            assert resp.json()["clamped_export_w"] == 2000.0
    finally:
        engine.clear_published_envelopes()


def test_site_cannot_cancel_published_backstop() -> None:
    middleware.reset_guardrails()
    engine = _engine()
    engine.clear_published_envelopes()
    try:
        with TestClient(gateway_main.app) as client:
            pub = client.post(
                "/api/v1/p01/doe/publish",
                json=_payload(engine.SAMPLE_VALID_LFDI, emergency_backstop=True),
            )
            assert pub.status_code == 201
            # emergency_backstop=false in the telemetry, plus a huge
            # override, must not talk the site out of curtailment.
            resp = _evaluate(
                client,
                engine.SAMPLE_VALID_LFDI,
                emergency_backstop=False,
                override_doe_exp_lim_w=999999,
            )
            assert resp.json()["clamped_export_w"] == 0.0
            assert resp.json()["compliance_status"] == "CURTAILED_BACKSTOP"
    finally:
        engine.clear_published_envelopes()


def test_heartbeat_boundary_flips_to_failsafe() -> None:
    middleware.reset_guardrails()
    engine = _engine()
    engine.clear_published_envelopes()
    with TestClient(gateway_main.app) as client:
        # Default timeout is 300s: at the boundary still live,
        # one second past it the local 1500 W cap governs.
        at = client.get("/api/v1/p01/site/failsafe-sim?heartbeat_age_sec=300")
        assert at.json()["comms_lost"] is False
        assert at.json()["mode"] == "LIVE_DNSP_ENVELOPE"
        assert at.json()["applied_export_limit_w"] == 5000.0

        past = client.get("/api/v1/p01/site/failsafe-sim?heartbeat_age_sec=301")
        assert past.json()["comms_lost"] is True
        assert past.json()["mode"] == "LOCAL_FAILSAFE_EXPORT_CAP"
        assert past.json()["applied_export_limit_w"] == 1500.0

        # Nonsense ages are rejected, not treated as fresh.
        assert client.get("/api/v1/p01/site/failsafe-sim?heartbeat_age_sec=-1").status_code == 422
        assert (
            client.get("/api/v1/p01/site/failsafe-sim?heartbeat_age_sec=86401").status_code
            == 422
        )


def test_expired_envelope_replay_is_rejected_and_expiry_failsafes() -> None:
    middleware.reset_guardrails()
    engine = _engine()
    engine.clear_published_envelopes()
    now = datetime.now(UTC)
    try:
        with TestClient(gateway_main.app) as client:
            # Replaying an already-expired envelope: rejected, and
            # the default envelope keeps governing.
            stale = _payload(
                engine.SAMPLE_VALID_LFDI,
                valid_from=(now - timedelta(days=2)).isoformat().replace("+00:00", "Z"),
                valid_until=(now - timedelta(days=1)).isoformat().replace("+00:00", "Z"),
            )
            assert client.post("/api/v1/p01/doe/publish", json=stale).status_code == 422
            active = client.get("/api/v1/p01/doe/active")
            assert active.json()["window_status"] == "DEFAULT"
            assert active.json()["active_doe"]["op_mod_exp_lim_w"] == 5000.0

            # A live envelope governs inside its window, then drops
            # to its 1500 W failsafe cap the moment the window ends
            # — never back up to the 5000 W default.
            pub = client.post(
                "/api/v1/p01/doe/publish", json=_payload(engine.SAMPLE_VALID_LFDI)
            )
            assert pub.status_code == 201
            assert client.get("/api/v1/p01/doe/active").json()["window_status"] == "ACTIVE"

            after = engine.get_active_doe(now=now + timedelta(days=2))
            assert after.op_mod_exp_lim_w == 1500.0
            described = engine.describe_active_doe(now=now + timedelta(days=2))
            assert described["window_status"] == "EXPIRED_FAILSAFE"

            before = engine.describe_active_doe(now=now - timedelta(days=2))
            assert before["window_status"] == "NOT_YET_VALID_FAILSAFE"
            assert before["active_doe"]["op_mod_exp_lim_w"] == 1500.0
    finally:
        engine.clear_published_envelopes()


def test_expired_backstop_stays_at_zero() -> None:
    engine = _engine()
    engine.clear_published_envelopes()
    now = datetime.now(UTC)
    try:
        request = engine.DoePublishRequest(
            **_payload(engine.SAMPLE_VALID_LFDI, emergency_backstop=True)
        )
        engine.publish_doe(request, now=now)
        # Expiry must not be an escape hatch from curtailment.
        assert engine.get_active_doe(now=now + timedelta(days=2)).op_mod_exp_lim_w == 0.0
    finally:
        engine.clear_published_envelopes()


def test_publish_auth_when_key_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    middleware.reset_guardrails()
    engine = _engine()
    engine.clear_published_envelopes()
    monkeypatch.setenv("DOE_PUBLISH_API_KEY", "test-publish-key")
    try:
        with TestClient(gateway_main.app) as client:
            assert client.get("/api/v1/p01/status").json()["publish_auth_required"] is True

            # No key and wrong key: 401, and nothing is stored.
            no_key = client.post(
                "/api/v1/p01/doe/publish", json=_payload(engine.SAMPLE_VALID_LFDI)
            )
            assert no_key.status_code == 401
            wrong = client.post(
                "/api/v1/p01/doe/publish",
                json=_payload(engine.SAMPLE_VALID_LFDI),
                headers={"X-API-Key": "wrong-key"},
            )
            assert wrong.status_code == 401
            active = client.get("/api/v1/p01/doe/active")
            assert active.json()["window_status"] == "DEFAULT"

            # Correct key via either header publishes normally.
            ok = client.post(
                "/api/v1/p01/doe/publish",
                json=_payload(engine.SAMPLE_VALID_LFDI),
                headers={"X-API-Key": "test-publish-key"},
            )
            assert ok.status_code == 201
            ok_bearer = client.post(
                "/api/v1/p01/doe/publish",
                json=_payload(engine.SAMPLE_VALID_LFDI, op_mod_exp_lim_w=1000),
                headers={"Authorization": "Bearer test-publish-key"},
            )
            assert ok_bearer.status_code == 201
            assert (
                client.get("/api/v1/p01/doe/active").json()["active_doe"]["op_mod_exp_lim_w"]
                == 1000.0
            )
    finally:
        engine.clear_published_envelopes()


def test_publish_open_when_no_key_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    # Showcase demo mode: no key configured, publish stays open and
    # /status says so plainly instead of implying protection.
    middleware.reset_guardrails()
    engine = _engine()
    engine.clear_published_envelopes()
    monkeypatch.delenv("DOE_PUBLISH_API_KEY", raising=False)
    try:
        with TestClient(gateway_main.app) as client:
            assert client.get("/api/v1/p01/status").json()["publish_auth_required"] is False
            pub = client.post(
                "/api/v1/p01/doe/publish", json=_payload(engine.SAMPLE_VALID_LFDI)
            )
            assert pub.status_code == 201
    finally:
        engine.clear_published_envelopes()
