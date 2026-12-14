"""Tests for Project 01 Day 2: POST /doe/publish dynamic envelopes."""

from __future__ import annotations

from fastapi.testclient import TestClient

from gateway import main as gateway_main
from gateway import middleware
from gateway.loader import get_loaded_engine

VALID_MRID = "0123456789ABCDEF0123456789ABCDEF"


def _payload(lfdi: str, **overrides) -> dict:
    body = {
        "feeder_id": "SYD-NW-04",
        "site_id": "NSW-SITE-04",
        "op_mod_exp_lim_w": 2000,
        "op_mod_imp_lim_w": 10000,
        "op_mod_gen_lim_w": 8000,
        "emergency_backstop": False,
        "valid_from": "2026-12-14T00:00:00Z",
        "valid_until": "2027-12-14T00:00:00Z",
        "mirror_usage_point": {"lfdi": lfdi, "mrid": VALID_MRID},
    }
    body.update(overrides)
    return body


def test_publish_then_evaluate_uses_new_limit() -> None:
    middleware.reset_guardrails()
    engine = get_loaded_engine("p01")
    assert engine is not None
    engine.clear_published_envelopes()
    engine.clear_recent_evaluations()
    try:
        with TestClient(gateway_main.app) as client:
            pub = client.post("/api/v1/p01/doe/publish", json=_payload(engine.SAMPLE_VALID_LFDI))
            assert pub.status_code == 201
            data = pub.json()
            assert data["op_mod_exp_lim_w"] == 2000.0
            assert data["superseded_previous"] is False
            assert len(data["envelope_id"]) == 16

            # Same publish again: deterministic id, now superseding.
            again = client.post(
                "/api/v1/p01/doe/publish", json=_payload(engine.SAMPLE_VALID_LFDI)
            )
            assert again.json()["envelope_id"] == data["envelope_id"]
            assert again.json()["superseded_previous"] is True

            active = client.get("/api/v1/p01/doe/active")
            assert active.json()["active_doe"]["op_mod_exp_lim_w"] == 2000.0

            # 2800 W available now clamps at the published 2000 W,
            # not the 5000 W default.
            ev = client.post(
                "/api/v1/p01/site/evaluate",
                json={
                    "lfdi": engine.SAMPLE_VALID_LFDI,
                    "solar_gen_w": 4000,
                    "site_load_w": 1200,
                },
            )
            assert ev.json()["active_exp_limit_w"] == 2000.0
            assert ev.json()["clamped_export_w"] == 2000.0
            assert ev.json()["compliance_status"] == "CLAMPED"
    finally:
        engine.clear_published_envelopes()


def test_publish_backstop_curtails_to_zero() -> None:
    middleware.reset_guardrails()
    engine = get_loaded_engine("p01")
    assert engine is not None
    engine.clear_published_envelopes()
    try:
        with TestClient(gateway_main.app) as client:
            pub = client.post(
                "/api/v1/p01/doe/publish",
                json=_payload(engine.SAMPLE_VALID_LFDI, emergency_backstop=True),
            )
            assert pub.status_code == 201
            ev = client.post(
                "/api/v1/p01/site/evaluate",
                json={
                    "lfdi": engine.SAMPLE_VALID_LFDI,
                    "solar_gen_w": 4000,
                    "site_load_w": 500,
                },
            )
            assert ev.json()["clamped_export_w"] == 0.0
            assert ev.json()["compliance_status"] == "CURTAILED_BACKSTOP"
    finally:
        engine.clear_published_envelopes()


def test_publish_rejects_bad_mirror_usage_point_and_window() -> None:
    middleware.reset_guardrails()
    engine = get_loaded_engine("p01")
    assert engine is not None
    engine.clear_published_envelopes()
    with TestClient(gateway_main.app) as client:
        bad_lfdi = client.post(
            "/api/v1/p01/doe/publish",
            json=_payload(
                engine.SAMPLE_VALID_LFDI,
                mirror_usage_point={"lfdi": "NOPE", "mrid": VALID_MRID},
            ),
        )
        assert bad_lfdi.status_code == 422

        bad_mrid = client.post(
            "/api/v1/p01/doe/publish",
            json=_payload(
                engine.SAMPLE_VALID_LFDI,
                mirror_usage_point={"lfdi": engine.SAMPLE_VALID_LFDI, "mrid": "XYZ"},
            ),
        )
        assert bad_mrid.status_code == 422

        bad_window = client.post(
            "/api/v1/p01/doe/publish",
            json=_payload(
                engine.SAMPLE_VALID_LFDI,
                valid_from="2027-12-15T00:00:00Z",
                valid_until="2027-12-14T00:00:00Z",
            ),
        )
        assert bad_window.status_code == 422

        naive_window = client.post(
            "/api/v1/p01/doe/publish",
            json=_payload(engine.SAMPLE_VALID_LFDI, valid_from="2026-12-14T00:00:00"),
        )
        assert naive_window.status_code == 422

        exp_over_gen = client.post(
            "/api/v1/p01/doe/publish",
            json=_payload(engine.SAMPLE_VALID_LFDI, op_mod_exp_lim_w=9000),
        )
        assert exp_over_gen.status_code == 422
