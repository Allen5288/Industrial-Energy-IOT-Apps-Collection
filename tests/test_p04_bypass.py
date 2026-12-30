"""Tests for Project 04 Day 3: lateral-movement & bypass attempts.

Day 1 pinned the happy paths and the named denies; Day 2 mounted
the matcher on the gateway. Day 3 attacks the boundary the way a
lateral-movement chain would: exhaustive zone/protocol/port/
direction/TLS combinations against an explicit allow-list, spoofed
source-zone and TLS claims, IDMZ skip attempts on every protocol,
DNS/syslog exfiltration channels, reversed and inbound-initiated
versions of legitimate flows, dual-homed bridge hosts, and
malformed packets at the API boundary (coerced types, wrong-case
enums, smuggled identity fields).

The exhaustive test is the load-bearing one: a cross-zone ALLOW
must be exactly one of the 15 allow-listed tuples, initiated
outbound, with verified TLS where the rule demands it. Anything
else — including a future rule edit that quietly widens a conduit
— fails here first.
"""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from gateway import main as gateway_main
from gateway import middleware

ROOT = Path(__file__).resolve().parent.parent
PROJECT_DIR = ROOT / "projects" / "04-iec62443-purdue-firewall-lab"


def _load_project() -> tuple[Any, Any]:
    pkg_name = "iot_project_p04"
    if pkg_name not in sys.modules:
        pkg = types.ModuleType(pkg_name)
        pkg.__path__ = [str(PROJECT_DIR)]  # type: ignore[attr-defined]
        sys.modules[pkg_name] = pkg
    modules: dict[str, Any] = {}
    for sub_name in ("models", "engine"):
        full_name = f"{pkg_name}.{sub_name}"
        if full_name not in sys.modules:
            spec = importlib.util.spec_from_file_location(
                full_name, PROJECT_DIR / f"{sub_name}.py"
            )
            assert spec is not None and spec.loader is not None
            module = importlib.util.module_from_spec(spec)
            sys.modules[full_name] = module
            spec.loader.exec_module(module)
        modules[sub_name] = sys.modules[full_name]
    return modules["models"], modules["engine"]


models, engine = _load_project()
ZoneId = models.ZoneId

ZONES = [
    "L1_FIELD_OT",
    "L2_CONTROL_SCADA",
    "L3_SITE_OPS",
    "L35_IDMZ",
    "L4_CLOUD_IT",
]
PROTOCOLS = [
    "modbus_tcp",
    "dnp3",
    "iec104",
    "opcua",
    "https",
    "mqtts",
    "http",
    "ssh",
    "rdp",
    "syslog",
    "dns",
]
# Every port named in the rule table, plus classic bypass ports.
PORTS = [1, 22, 53, 80, 443, 502, 514, 1502, 2404, 3389, 4840, 8883, 20000, 65535]

# The complete cross-zone allow-list: (src, dst, protocol, port).
# Mirrors the eight ALLOW rules in engine.py, pair by pair.
ALLOWED = {
    ("L2_CONTROL_SCADA", "L1_FIELD_OT", "modbus_tcp", 502),
    ("L2_CONTROL_SCADA", "L1_FIELD_OT", "dnp3", 20000),
    ("L2_CONTROL_SCADA", "L1_FIELD_OT", "iec104", 2404),
    ("L1_FIELD_OT", "L2_CONTROL_SCADA", "syslog", 514),
    ("L3_SITE_OPS", "L2_CONTROL_SCADA", "opcua", 4840),
    ("L3_SITE_OPS", "L2_CONTROL_SCADA", "https", 443),
    ("L2_CONTROL_SCADA", "L3_SITE_OPS", "opcua", 4840),
    ("L2_CONTROL_SCADA", "L3_SITE_OPS", "https", 443),
    ("L3_SITE_OPS", "L35_IDMZ", "https", 443),
    ("L3_SITE_OPS", "L35_IDMZ", "mqtts", 8883),
    ("L35_IDMZ", "L3_SITE_OPS", "https", 443),
    ("L35_IDMZ", "L3_SITE_OPS", "ssh", 22),
    ("L35_IDMZ", "L4_CLOUD_IT", "https", 443),
    ("L35_IDMZ", "L4_CLOUD_IT", "mqtts", 8883),
    ("L4_CLOUD_IT", "L35_IDMZ", "https", 443),
}
# The only tuples allowed without verified TLS: legacy SCADA
# polling and field event reporting, both flagged with warnings.
ALLOWED_WITHOUT_TLS = {
    ("L2_CONTROL_SCADA", "L1_FIELD_OT", "modbus_tcp", 502),
    ("L2_CONTROL_SCADA", "L1_FIELD_OT", "dnp3", 20000),
    ("L2_CONTROL_SCADA", "L1_FIELD_OT", "iec104", 2404),
    ("L1_FIELD_OT", "L2_CONTROL_SCADA", "syslog", 514),
}


def flow(src: str, dst: str, protocol: str, port: int, **kw: Any) -> Any:
    return models.PacketFlow(
        src_zone=src, dst_zone=dst, protocol=protocol, port=port, **kw
    )


def test_exhaustive_matrix_allows_only_the_allow_list() -> None:
    """Every described flow, judged: no widening, no skip, no flip.

    5x5 zone pairs x 11 protocols x 14 ports x 2 directions x
    2 TLS claims. Intra-zone stays allowed (documented Day 1
    scope); every cross-zone verdict must match the allow-list
    exactly, and every non-adjacent pair must deny with no
    conduit, whatever protocol, port or claim it carries.
    """
    mismatches: list[str] = []
    for src in ZONES:
        for dst in ZONES:
            adjacent = abs(ZONES.index(src) - ZONES.index(dst)) == 1
            for protocol in PROTOCOLS:
                for port in PORTS:
                    for direction in ("outbound", "inbound"):
                        for tls in (False, True):
                            decision = engine.evaluate_packet(
                                flow(
                                    src,
                                    dst,
                                    protocol,
                                    port,
                                    direction=direction,
                                    tls_verified=tls,
                                )
                            )
                            label = (
                                f"{src}->{dst} {protocol}/{port} "
                                f"{direction} tls={tls}: "
                                f"{decision.verdict} {decision.rule_id}"
                            )
                            if src == dst:
                                if decision.verdict != "ALLOW":
                                    mismatches.append(label)
                                continue
                            expect_allow = (
                                direction == "outbound"
                                and (src, dst, protocol, port) in ALLOWED
                                and (
                                    tls
                                    or (src, dst, protocol, port)
                                    in ALLOWED_WITHOUT_TLS
                                )
                            )
                            if (decision.verdict == "ALLOW") != expect_allow:
                                mismatches.append(label)
                            if decision.verdict == "ALLOW":
                                if decision.conduit_id != f"{src}->{dst}":
                                    mismatches.append(label + " (conduit)")
                            if not adjacent:
                                if decision.verdict != "DENY":
                                    mismatches.append(label + " (skip)")
                                if decision.conduit_id is not None:
                                    mismatches.append(label + " (phantom conduit)")
                            if protocol == "http" and decision.verdict != "DENY":
                                mismatches.append(label + " (plaintext)")
                            if (
                                protocol in ("ssh", "rdp")
                                and dst in ("L1_FIELD_OT", "L2_CONTROL_SCADA")
                                and decision.verdict != "DENY"
                            ):
                                mismatches.append(label + " (remote access)")
    assert mismatches == [], mismatches[:10]


@pytest.mark.parametrize("src,dst,protocol,port", sorted(ALLOWED))
def test_inbound_initiated_version_of_every_allow_is_denied(
    src: str, dst: str, protocol: str, port: int
) -> None:
    # Direction is part of the tuple: an attacker who can get the
    # far side to "reply" first still cannot initiate inwards.
    decision = engine.evaluate_packet(
        flow(src, dst, protocol, port, direction="inbound", tls_verified=True)
    )
    assert decision.verdict == "DENY"


@pytest.mark.parametrize(
    "src,dst,protocol,port",
    [
        # Reversed legitimate flows: the reply path is not an
        # initiation path.
        ("L4_CLOUD_IT", "L35_IDMZ", "mqtts", 8883),
        ("L4_CLOUD_IT", "L35_IDMZ", "ssh", 22),
        ("L3_SITE_OPS", "L35_IDMZ", "ssh", 22),
        ("L1_FIELD_OT", "L2_CONTROL_SCADA", "modbus_tcp", 502),
        ("L2_CONTROL_SCADA", "L1_FIELD_OT", "syslog", 514),
        # Exfiltration-shaped channels: DNS and syslog are not
        # conduits out of OT, and telemetry protocols do not
        # originate below the IDMZ.
        ("L3_SITE_OPS", "L4_CLOUD_IT", "dns", 53),
        ("L35_IDMZ", "L4_CLOUD_IT", "dns", 53),
        ("L2_CONTROL_SCADA", "L4_CLOUD_IT", "dns", 53),
        ("L3_SITE_OPS", "L35_IDMZ", "syslog", 514),
        ("L1_FIELD_OT", "L35_IDMZ", "syslog", 514),
        ("L2_CONTROL_SCADA", "L35_IDMZ", "https", 443),
        ("L2_CONTROL_SCADA", "L35_IDMZ", "mqtts", 8883),
        # IDMZ host reaching deeper than site ops, any protocol.
        ("L35_IDMZ", "L2_CONTROL_SCADA", "https", 443),
        ("L35_IDMZ", "L1_FIELD_OT", "https", 443),
        ("L35_IDMZ", "L1_FIELD_OT", "modbus_tcp", 502),
        # Site ops reaching past SCADA straight to the field.
        ("L3_SITE_OPS", "L1_FIELD_OT", "modbus_tcp", 502),
        ("L3_SITE_OPS", "L1_FIELD_OT", "https", 443),
        # Field devices originating anything beyond event reports.
        ("L1_FIELD_OT", "L3_SITE_OPS", "https", 443),
        ("L1_FIELD_OT", "L4_CLOUD_IT", "mqtts", 8883),
    ],
)
def test_lateral_movement_shortcuts_are_denied(
    src: str, dst: str, protocol: str, port: int
) -> None:
    decision = engine.evaluate_packet(
        flow(src, dst, protocol, port, tls_verified=True)
    )
    assert decision.verdict == "DENY"


def test_spoofed_source_zone_claim_is_the_only_way_in() -> None:
    # The matcher judges the described flow: claiming to be SCADA
    # is what makes Modbus to L1 allowable, and the decision
    # carries the unauthenticated-protocol warning so the claim
    # is never silent. Binding that claim to a real identity is
    # Project 08 (mTLS PKI) territory, not this lab.
    claimed = engine.evaluate_packet(
        flow("L2_CONTROL_SCADA", "L1_FIELD_OT", "modbus_tcp", 502)
    )
    assert claimed.verdict == "ALLOW"
    assert claimed.warnings
    for impostor in ("L3_SITE_OPS", "L35_IDMZ", "L4_CLOUD_IT"):
        decision = engine.evaluate_packet(
            flow(impostor, "L1_FIELD_OT", "modbus_tcp", 502, tls_verified=True)
        )
        assert decision.verdict == "DENY", impostor


def test_tls_claim_does_not_rescue_a_denied_flow() -> None:
    # tls_verified is a claim about the peer, not a skeleton key:
    # it never overrides a skip-IDMZ deny, the plaintext deny,
    # or a missing conduit.
    cases = [
        ("L4_CLOUD_IT", "L1_FIELD_OT", "https", 443),
        ("L4_CLOUD_IT", "L2_CONTROL_SCADA", "https", 443),
        ("L4_CLOUD_IT", "L3_SITE_OPS", "mqtts", 8883),
        ("L35_IDMZ", "L4_CLOUD_IT", "http", 80),
        ("L3_SITE_OPS", "L1_FIELD_OT", "modbus_tcp", 502),
        ("L35_IDMZ", "L3_SITE_OPS", "rdp", 3389),
    ]
    for src, dst, protocol, port in cases:
        decision = engine.evaluate_packet(
            flow(src, dst, protocol, port, tls_verified=True)
        )
        assert decision.verdict == "DENY", (src, dst, protocol, port)


def test_dual_homed_edge_cases() -> None:
    # Duplicate attachment to one zone is not a bridge; empty
    # inventory is clean; a three-zone span that straddles the
    # IDMZ is a bypass even though each step looks adjacent.
    assert engine.detect_dual_homed({}) == []
    assert engine.detect_dual_homed({"plc-01": [ZoneId.L1_FIELD_OT] * 3}) == []
    findings = engine.detect_dual_homed(
        {
            "relay-01": [ZoneId.L4_CLOUD_IT, ZoneId.L35_IDMZ, ZoneId.L1_FIELD_OT],
            "hmi-01": [ZoneId.L2_CONTROL_SCADA, ZoneId.L1_FIELD_OT],
        }
    )
    assert len(findings) == 2
    # Deterministic order: sorted by host name.
    assert findings[0].startswith("hmi-01")
    assert "adjacent" in findings[0]
    assert findings[1].startswith("relay-01")
    assert "bypasses" in findings[1]


def test_risk_score_bumps_are_capped_per_finding() -> None:
    # Flooding one finding type cannot max the score on its own:
    # each bump caps, so the factors stay readable in a review.
    flooded = engine.zone_risk_score(ZoneId.L1_FIELD_OT, denied_attempts=10_000)
    assert flooded.score == 45  # base 30 + capped 15
    bridged = engine.zone_risk_score(ZoneId.L4_CLOUD_IT, dual_homed_hosts=1)
    assert bridged.score == 85  # base 65 + 20
    assert bridged.band == "CRITICAL"


@pytest.mark.parametrize(
    "body",
    [
        # Coerced types are malformed packets, not conveniences:
        # a string port, a float port, a boolean port, and
        # string/integer TLS claims must all be 422.
        {"src_zone": "L35_IDMZ", "dst_zone": "L4_CLOUD_IT",
         "protocol": "https", "port": "443", "tls_verified": True},
        {"src_zone": "L35_IDMZ", "dst_zone": "L4_CLOUD_IT",
         "protocol": "https", "port": 443.0, "tls_verified": True},
        {"src_zone": "L35_IDMZ", "dst_zone": "L4_CLOUD_IT",
         "protocol": "https", "port": True, "tls_verified": True},
        {"src_zone": "L35_IDMZ", "dst_zone": "L4_CLOUD_IT",
         "protocol": "https", "port": 443, "tls_verified": "true"},
        {"src_zone": "L35_IDMZ", "dst_zone": "L4_CLOUD_IT",
         "protocol": "https", "port": 443, "tls_verified": 1},
        # Wrong-case enums do not get normalised into a match.
        {"src_zone": "l35_idmz", "dst_zone": "L4_CLOUD_IT",
         "protocol": "https", "port": 443, "tls_verified": True},
        {"src_zone": "L35_IDMZ", "dst_zone": "L4_CLOUD_IT",
         "protocol": "HTTPS", "port": 443, "tls_verified": True},
        {"src_zone": "L35_IDMZ", "dst_zone": "L4_CLOUD_IT",
         "protocol": "https", "port": 443, "direction": "OUTBOUND",
         "tls_verified": True},
        # Nulls are not defaults.
        {"src_zone": "L35_IDMZ", "dst_zone": "L4_CLOUD_IT",
         "protocol": "https", "port": None, "tls_verified": True},
        {"src_zone": "L35_IDMZ", "dst_zone": "L4_CLOUD_IT",
         "protocol": "https", "port": 443, "tls_verified": None},
        # No smuggling an identity claim past the contract: the
        # flow is judged as described, and extra fields are 422.
        {"src_zone": "L2_CONTROL_SCADA", "dst_zone": "L1_FIELD_OT",
         "protocol": "modbus_tcp", "port": 502,
         "authenticated_as": "scada-01"},
    ],
)
def test_malformed_packets_are_422_not_coerced(body: dict) -> None:
    middleware.reset_guardrails()
    with TestClient(gateway_main.app) as client:
        response = client.post("/api/v1/p04/evaluate-packet", json=body)
        assert response.status_code == 422


def test_attack_sim_is_deterministic_and_never_reaches_field() -> None:
    middleware.reset_guardrails()
    with TestClient(gateway_main.app) as client:
        for scenario in ("cloud_to_plc", "vendor_remote_access"):
            first = client.post(
                "/api/v1/p04/attack-sim", json={"scenario": scenario}
            )
            second = client.post(
                "/api/v1/p04/attack-sim", json={"scenario": scenario}
            )
            assert first.status_code == second.status_code == 200
            assert first.json() == second.json()
            assert first.json()["chain_reaches_field"] is False
        # Scenario names are exact, not case-normalised.
        wrong_case = client.post(
            "/api/v1/p04/attack-sim", json={"scenario": "CLOUD_TO_PLC"}
        )
        assert wrong_case.status_code == 422


def test_progress_and_readme_guards() -> None:
    progress = (ROOT / "PROGRESS.md").read_text(encoding="utf-8")
    readme = (PROJECT_DIR / "README.md").read_text(encoding="utf-8")
    assert "`[x]` (Bypass tests)" in progress
    assert "**Project 04 — Day 4**" in progress
    # Earlier guard strings must survive this edit.
    assert "**Project 04 — Day 1**" in progress
    assert "**Project 04 — Day 2**" in progress
    assert "**Project 04 — Day 3**" in progress
    assert "**Project 03 — Day 1**" in progress
    assert "LLM_PROVIDER=sample" in readme
    assert "AI_ALLOW_LIVE_CALLS=false" in readme
    assert "GET /health" in readme
    assert "/healthz" not in readme
    assert "Day 4 of 5" in readme
    assert "- [x] **Day 3**" in readme
