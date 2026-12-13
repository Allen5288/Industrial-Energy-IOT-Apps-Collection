"""Tests for Project 01: CSIP-AUS DER Telemetry & DOE Enforcer."""

from __future__ import annotations

from fastapi.testclient import TestClient

from gateway import main as gateway_main
from gateway import middleware
from gateway.loader import get_loaded_engine


def test_p01_status_and_lfdi_validation() -> None:
    middleware.reset_guardrails()
    p01_engine = get_loaded_engine("p01")
    assert p01_engine is not None
    p01_engine.clear_recent_evaluations()

    with TestClient(gateway_main.app) as client:
        st = client.get("/api/v1/p01/status")
        assert st.status_code == 200
        body = st.json()
        assert body["project"] == "01-csip-aus-doe-enforcer"
        valid_lfdi = body["sample_valid_lfdi"]
        assert len(valid_lfdi) == 40

        bad_resp = client.post(
            "/api/v1/p01/site/evaluate",
            json={
                "lfdi": "NOT-A-VALID-LFDI",
                "solar_gen_w": 6500,
                "site_load_w": 1000,
                "battery_power_w": 0,
            },
        )
        assert bad_resp.status_code == 422


def test_p01_clamping_backstop_and_failsafe() -> None:
    middleware.reset_guardrails()
    p01_engine = get_loaded_engine("p01")
    assert p01_engine is not None
    p01_engine.clear_recent_evaluations()
    valid_lfdi = p01_engine.SAMPLE_VALID_LFDI

    with TestClient(gateway_main.app) as client:
        # Compliant export below 5000 W limit
        comp = client.post(
            "/api/v1/p01/site/evaluate",
            json={
                "lfdi": valid_lfdi,
                "solar_gen_w": 4000,
                "site_load_w": 1200,
                "battery_power_w": 0,
            },
        )
        assert comp.status_code == 200
        c_data = comp.json()
        assert c_data["net_available_export_w"] == 2800.0
        assert c_data["clamped_export_w"] == 2800.0
        assert c_data["curtailed_w"] == 0.0
        assert c_data["compliance_status"] == "COMPLIANT"

        # Clamped export above 5000 W DOE limit
        clamped = client.post(
            "/api/v1/p01/site/evaluate",
            json={
                "lfdi": valid_lfdi,
                "solar_gen_w": 7400,
                "site_load_w": 1200,
                "battery_power_w": 0,
            },
        )
        assert clamped.status_code == 200
        cl_data = clamped.json()
        assert cl_data["net_available_export_w"] == 6200.0
        assert cl_data["clamped_export_w"] == 5000.0
        assert cl_data["curtailed_w"] == 1200.0
        assert cl_data["compliance_status"] == "CLAMPED"

        # Emergency backstop forces 0 W export
        backstop = client.post(
            "/api/v1/p01/site/evaluate",
            json={
                "lfdi": valid_lfdi,
                "solar_gen_w": 6000,
                "site_load_w": 500,
                "battery_power_w": 0,
                "emergency_backstop": True,
            },
        )
        assert backstop.status_code == 200
        bs_data = backstop.json()
        assert bs_data["clamped_export_w"] == 0.0
        assert bs_data["curtailed_w"] == 5500.0
        assert bs_data["compliance_status"] == "CURTAILED_BACKSTOP"

        # Verify evaluations recorded in ring buffer
        assert len(p01_engine.get_recent_evaluations()) == 3

        # Failsafe simulation: fresh vs expired heartbeat
        healthy = client.get("/api/v1/p01/site/failsafe-sim?heartbeat_age_sec=120")
        assert healthy.status_code == 200
        assert healthy.json()["comms_lost"] is False
        assert healthy.json()["applied_export_limit_w"] == 5000.0

        lost = client.get("/api/v1/p01/site/failsafe-sim?heartbeat_age_sec=420")
        assert lost.status_code == 200
        assert lost.json()["comms_lost"] is True
        assert lost.json()["applied_export_limit_w"] == 1500.0
        assert lost.json()["mode"] == "LOCAL_FAILSAFE_EXPORT_CAP"
