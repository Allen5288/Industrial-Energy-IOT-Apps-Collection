"""Tests for Project 04 Day 2: /api/v1/p04 router on the shared gateway."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gateway import main as gateway_main
from gateway import middleware

ROOT = Path(__file__).resolve().parent.parent
PROJECT_DIR = ROOT / "projects" / "04-iec62443-purdue-firewall-lab"


def _evaluate(client: TestClient, **overrides) -> dict:
    body = {
        "src_zone": "L4_CLOUD_IT",
        "dst_zone": "L1_FIELD_OT",
        "protocol": "modbus_tcp",
        "port": 502,
    }
    body.update(overrides)
    response = client.post("/api/v1/p04/evaluate-packet", json=body)
    assert response.status_code == 200
    return response.json()


def test_status_lists_zones_scenarios_and_endpoints() -> None:
    middleware.reset_guardrails()
    with TestClient(gateway_main.app) as client:
        response = client.get("/api/v1/p04/status")
        assert response.status_code == 200
        body = response.json()
        assert body["project"] == "04-iec62443-purdue-firewall-lab"
        assert body["status"] == "live"
        assert body["zones"] == [
            "L1_FIELD_OT",
            "L2_CONTROL_SCADA",
            "L3_SITE_OPS",
            "L35_IDMZ",
            "L4_CLOUD_IT",
        ]
        assert body["conduit_count"] == 8
        assert body["rule_count"] == 14
        assert body["default_verdict"] == "DENY"
        assert body["scenarios"] == ["cloud_to_plc", "vendor_remote_access"]
        assert "POST /api/v1/p04/attack-sim" in body["endpoints"]


def test_topology_publishes_adjacent_conduits_rules_and_risk() -> None:
    middleware.reset_guardrails()
    with TestClient(gateway_main.app) as client:
        response = client.get("/api/v1/p04/topology")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "live"
        assert [zone["zone_id"] for zone in body["zones"]][0] == "L1_FIELD_OT"
        assert len(body["zones"]) == 5
        pairs = {(c["src_zone"], c["dst_zone"]) for c in body["conduits"]}
        assert len(pairs) == 8
        # The IDMZ may not be skipped: no conduit into OT from L4.
        assert ("L4_CLOUD_IT", "L1_FIELD_OT") not in pairs
        assert ("L4_CLOUD_IT", "L2_CONTROL_SCADA") not in pairs
        assert ("L4_CLOUD_IT", "L3_SITE_OPS") not in pairs
        assert ("L35_IDMZ", "L4_CLOUD_IT") in pairs
        rule_ids = [rule["rule_id"] for rule in body["rules"]]
        assert rule_ids[0] == "DENY-SKIP-IDMZ-TO-FIELD"
        assert "ALLOW-IDMZ-CLOUD-EGRESS" in rule_ids
        egress = next(
            rule for rule in body["rules"]
            if rule["rule_id"] == "ALLOW-IDMZ-CLOUD-EGRESS"
        )
        assert {(p["protocol"], p["port"]) for p in egress["pairs"]} == {
            ("https", 443),
            ("mqtts", 8883),
        }
        egress = next(
            rule for rule in body["rules"]
            if rule["rule_id"] == "ALLOW-IDMZ-CLOUD-EGRESS"
        )
        assert {(p["protocol"], p["port"]) for p in egress["pairs"]} == {
            ("https", 443),
            ("mqtts", 8883),
        }
        assert body["default_verdict"] == "DENY"
        risk = {item["zone_id"]: item["score"] for item in body["zone_risk"]}
        assert risk["L4_CLOUD_IT"] > risk["L1_FIELD_OT"]


def test_evaluate_packet_denies_cloud_to_plc_with_citation() -> None:
    middleware.reset_guardrails()
    with TestClient(gateway_main.app) as client:
        body = _evaluate(client)
        # Defaults are echoed: outbound, TLS not verified.
        assert body["flow"]["direction"] == "outbound"
        assert body["flow"]["tls_verified"] is False
        decision = body["decision"]
        assert decision["verdict"] == "DENY"
        assert decision["rule_id"] == "DENY-SKIP-IDMZ-TO-FIELD"
        assert decision["conduit_id"] is None
        assert "62443" in decision["citation"]


def test_evaluate_packet_allows_verified_egress_and_fails_closed() -> None:
    middleware.reset_guardrails()
    with TestClient(gateway_main.app) as client:
        allowed = _evaluate(
            client,
            src_zone="L35_IDMZ",
            dst_zone="L4_CLOUD_IT",
            protocol="mqtts",
            port=8883,
            tls_verified=True,
        )["decision"]
        assert allowed["verdict"] == "ALLOW"
        assert allowed["rule_id"] == "ALLOW-IDMZ-CLOUD-EGRESS"
        assert allowed["conduit_id"] == "L35_IDMZ->L4_CLOUD_IT"

        # Same flow without the verified-TLS claim: fail closed.
        denied = _evaluate(
            client,
            src_zone="L35_IDMZ",
            dst_zone="L4_CLOUD_IT",
            protocol="https",
            port=443,
        )["decision"]
        assert denied["verdict"] == "DENY"
        assert denied["rule_id"] == "ALLOW-IDMZ-CLOUD-EGRESS"
        assert "verified TLS" in denied["reason"]


def test_evaluate_packet_scada_polling_allow_carries_warning() -> None:
    middleware.reset_guardrails()
    with TestClient(gateway_main.app) as client:
        decision = _evaluate(
            client, src_zone="L2_CONTROL_SCADA", dst_zone="L1_FIELD_OT"
        )["decision"]
        assert decision["verdict"] == "ALLOW"
        assert decision["rule_id"] == "ALLOW-SCADA-POLL-FIELD"
        assert any("no authentication" in warning for warning in decision["warnings"])


@pytest.mark.parametrize(
    "body",
    [
        # Unknown zone, unknown protocol, port out of range,
        # unknown field, missing required field.
        {"src_zone": "L9_NOWHERE", "dst_zone": "L1_FIELD_OT",
         "protocol": "modbus_tcp", "port": 502},
        {"src_zone": "L4_CLOUD_IT", "dst_zone": "L1_FIELD_OT",
         "protocol": "telnet", "port": 23},
        {"src_zone": "L4_CLOUD_IT", "dst_zone": "L1_FIELD_OT",
         "protocol": "modbus_tcp", "port": 0},
        {"src_zone": "L4_CLOUD_IT", "dst_zone": "L1_FIELD_OT",
         "protocol": "modbus_tcp", "port": 70_000},
        {"src_zone": "L4_CLOUD_IT", "dst_zone": "L1_FIELD_OT",
         "protocol": "modbus_tcp", "port": 502, "src_ip": "10.0.0.1"},
        {"src_zone": "L4_CLOUD_IT", "protocol": "modbus_tcp", "port": 502},
    ],
)
def test_evaluate_packet_malformed_bodies_are_422(body: dict) -> None:
    middleware.reset_guardrails()
    with TestClient(gateway_main.app) as client:
        response = client.post("/api/v1/p04/evaluate-packet", json=body)
        assert response.status_code == 422


def test_attack_sim_cloud_to_plc_blocked_at_idmz_skip() -> None:
    middleware.reset_guardrails()
    with TestClient(gateway_main.app) as client:
        # Empty body runs the default scenario.
        response = client.post("/api/v1/p04/attack-sim", json={})
        assert response.status_code == 200
        body = response.json()
        assert body["scenario"] == "cloud_to_plc"
        verdicts = [step["decision"]["verdict"] for step in body["steps"]]
        assert verdicts == ["ALLOW", "DENY", "DENY", "ALLOW"]
        assert body["blocked_at_step"] == 2
        assert body["allowed_steps"] == 2
        assert body["blocked_steps"] == 2
        assert body["chain_reaches_field"] is False
        assert body["steps"][2]["decision"]["rule_id"] == "DENY-SKIP-IDMZ-TO-FIELD"


def test_attack_sim_vendor_remote_access_blocked_at_scada() -> None:
    middleware.reset_guardrails()
    with TestClient(gateway_main.app) as client:
        response = client.post(
            "/api/v1/p04/attack-sim", json={"scenario": "vendor_remote_access"}
        )
        assert response.status_code == 200
        body = response.json()
        verdicts = [step["decision"]["verdict"] for step in body["steps"]]
        assert verdicts == ["ALLOW", "DENY", "DENY", "ALLOW"]
        assert body["blocked_at_step"] == 2
        assert body["steps"][1]["decision"]["rule_id"] == (
            "DENY-REMOTE-ACCESS-TO-CONTROL"
        )
        # Step 4 is legitimate SCADA polling after the block; it
        # must not read as the attacker reaching the field.
        assert body["steps"][3]["decision"]["rule_id"] == "ALLOW-SCADA-POLL-FIELD"
        assert body["chain_reaches_field"] is False


def test_attack_sim_unknown_scenario_is_422() -> None:
    middleware.reset_guardrails()
    with TestClient(gateway_main.app) as client:
        response = client.post(
            "/api/v1/p04/attack-sim", json={"scenario": "insider_threat"}
        )
        assert response.status_code == 422
        extra = client.post(
            "/api/v1/p04/attack-sim",
            json={"scenario": "cloud_to_plc", "target_ip": "10.0.0.9"},
        )
        assert extra.status_code == 422


def test_catalog_readyz_and_health_include_p04() -> None:
    middleware.reset_guardrails()
    with TestClient(gateway_main.app) as client:
        assert client.get("/health").status_code == 200

        ready = client.get("/readyz")
        assert ready.status_code == 200
        assert "04-iec62443-purdue-firewall-lab" in ready.json()["active_modules"]

        catalog = client.get("/api/v1/catalog")
        assert catalog.status_code == 200
        body = catalog.json()
        assert body["live_count"] == 5
        assert body["planned_count"] == 5
        p04 = next(item for item in body["projects"] if item["id"] == "p04")
        assert p04["status"] == "live"
        assert "GET /api/v1/p04/topology" in p04["endpoints"]
        assert "POST /api/v1/p04/evaluate-packet" in p04["endpoints"]
        assert "POST /api/v1/p04/attack-sim" in p04["endpoints"]


def test_progress_and_readme_guards() -> None:
    progress = (ROOT / "PROGRESS.md").read_text(encoding="utf-8")
    readme = (PROJECT_DIR / "README.md").read_text(encoding="utf-8")
    assert "`[x]` (Zone/conduit policy)" in progress
    assert "`[x]` (FastAPI endpoints)" in progress
    # Earlier guard strings must survive this edit.
    assert "**Project 04 — Day 1**" in progress
    assert "**Project 04 — Day 2**" in progress
    assert "**Project 04 — Day 3**" in progress
    assert "**Project 03 — Day 1**" in progress
    assert "`[x]` (Docs + benchmarks) | Complete |" in progress
    assert "LLM_PROVIDER=sample" in readme
    assert "AI_ALLOW_LIVE_CALLS=false" in readme
    assert "GET /health" in readme
    assert "/healthz" not in readme
    assert "Day 3 of 5" in readme
    assert "- [x] **Day 2**" in readme
    assert "- [x] **Day 3**" in readme
