"""Tests for Project 04 Day 1: zone/conduit policy engine + matcher.

The project folder is numbered (``04-...``) so it is not an
importable package; load it the same way ``gateway/loader.py``
loads earlier projects, via a synthetic package pointing at the
folder. Day 2 mounts the router on the gateway and these policy
tests stay as they are.
"""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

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


def flow(src: str, dst: str, protocol: str, port: int, **kw: Any) -> Any:
    return models.PacketFlow(
        src_zone=src, dst_zone=dst, protocol=protocol, port=port, **kw
    )


def test_topology_has_five_zones_and_adjacent_conduits_only() -> None:
    topo = engine.topology()
    assert [z["zone_id"] for z in topo["zones"]] == [
        "L1_FIELD_OT",
        "L2_CONTROL_SCADA",
        "L3_SITE_OPS",
        "L35_IDMZ",
        "L4_CLOUD_IT",
    ]
    pairs = {(c["src_zone"], c["dst_zone"]) for c in topo["conduits"]}
    assert len(pairs) == 8
    # No conduit skips the IDMZ or any other level.
    assert ("L4_CLOUD_IT", "L1_FIELD_OT") not in pairs
    assert ("L4_CLOUD_IT", "L3_SITE_OPS") not in pairs
    assert topo["default_verdict"] == "DENY"


def test_cloud_to_field_modbus_is_explicitly_denied() -> None:
    decision = engine.evaluate_packet(
        flow("L4_CLOUD_IT", "L1_FIELD_OT", "modbus_tcp", 502)
    )
    assert decision.verdict == "DENY"
    assert decision.rule_id == "DENY-SKIP-IDMZ-TO-FIELD"
    assert decision.conduit_id is None
    assert "62443" in decision.citation


def test_cloud_to_scada_and_ops_are_denied_even_over_https() -> None:
    for dst, rule in (
        ("L2_CONTROL_SCADA", "DENY-SKIP-IDMZ-TO-SCADA"),
        ("L3_SITE_OPS", "DENY-SKIP-IDMZ-TO-OPS"),
    ):
        decision = engine.evaluate_packet(
            flow("L4_CLOUD_IT", dst, "https", 443, tls_verified=True)
        )
        assert (decision.verdict, decision.rule_id) == ("DENY", rule)


def test_idmz_cloud_egress_allowed_outbound_with_verified_tls() -> None:
    for protocol, port in (("https", 443), ("mqtts", 8883)):
        decision = engine.evaluate_packet(
            flow("L35_IDMZ", "L4_CLOUD_IT", protocol, port, tls_verified=True)
        )
        assert decision.verdict == "ALLOW"
        assert decision.rule_id == "ALLOW-IDMZ-CLOUD-EGRESS"
        assert decision.conduit_id == "L35_IDMZ->L4_CLOUD_IT"


def test_idmz_egress_without_verified_tls_fails_closed() -> None:
    decision = engine.evaluate_packet(
        flow("L35_IDMZ", "L4_CLOUD_IT", "https", 443, tls_verified=False)
    )
    assert decision.verdict == "DENY"
    assert decision.rule_id == "ALLOW-IDMZ-CLOUD-EGRESS"
    assert "verified TLS" in decision.reason


def test_inbound_initiated_egress_is_not_the_allow_rule() -> None:
    decision = engine.evaluate_packet(
        flow(
            "L35_IDMZ",
            "L4_CLOUD_IT",
            "https",
            443,
            direction="inbound",
            tls_verified=True,
        )
    )
    assert decision.verdict == "DENY"
    assert decision.rule_id == "DEFAULT-DENY"


def test_scada_polls_field_on_legacy_protocols_with_warning() -> None:
    for protocol, port in (("modbus_tcp", 502), ("dnp3", 20000), ("iec104", 2404)):
        decision = engine.evaluate_packet(
            flow("L2_CONTROL_SCADA", "L1_FIELD_OT", protocol, port)
        )
        assert decision.verdict == "ALLOW"
        assert decision.rule_id == "ALLOW-SCADA-POLL-FIELD"
        assert decision.warnings  # unauthenticated legacy protocol flagged


def test_wrong_port_on_right_conduit_is_default_denied() -> None:
    decision = engine.evaluate_packet(
        flow("L2_CONTROL_SCADA", "L1_FIELD_OT", "modbus_tcp", 1502)
    )
    assert (decision.verdict, decision.rule_id) == ("DENY", "DEFAULT-DENY")
    assert decision.conduit_id == "L2_CONTROL_SCADA->L1_FIELD_OT"


def test_field_cannot_initiate_control_upwards() -> None:
    decision = engine.evaluate_packet(
        flow("L1_FIELD_OT", "L2_CONTROL_SCADA", "modbus_tcp", 502)
    )
    assert decision.verdict == "DENY"
    events = engine.evaluate_packet(
        flow("L1_FIELD_OT", "L2_CONTROL_SCADA", "syslog", 514)
    )
    assert (events.verdict, events.rule_id) == ("ALLOW", "ALLOW-FIELD-EVENTS")


def test_plaintext_http_denied_on_every_conduit() -> None:
    decision = engine.evaluate_packet(
        flow("L3_SITE_OPS", "L35_IDMZ", "http", 80)
    )
    assert (decision.verdict, decision.rule_id) == ("DENY", "DENY-PLAINTEXT-HTTP")


def test_remote_access_never_lands_on_scada_or_field() -> None:
    for dst in ("L2_CONTROL_SCADA", "L1_FIELD_OT"):
        for protocol, port in (("ssh", 22), ("rdp", 3389)):
            decision = engine.evaluate_packet(
                flow("L35_IDMZ", dst, protocol, port, tls_verified=True)
            )
            assert decision.verdict == "DENY"
            assert decision.rule_id.startswith("DENY-REMOTE-ACCESS")


def test_brokered_idmz_to_ops_and_cloud_portal_stop_at_boundary() -> None:
    brokered = engine.evaluate_packet(
        flow("L35_IDMZ", "L3_SITE_OPS", "https", 443, tls_verified=True)
    )
    assert (brokered.verdict, brokered.rule_id) == (
        "ALLOW",
        "ALLOW-IDMZ-BROKERED-OPS",
    )
    portal = engine.evaluate_packet(
        flow("L4_CLOUD_IT", "L35_IDMZ", "https", 443, tls_verified=True)
    )
    assert (portal.verdict, portal.rule_id) == (
        "ALLOW",
        "ALLOW-CLOUD-TO-IDMZ-PORTAL",
    )


def test_intra_zone_allowed_but_legacy_protocol_warned() -> None:
    decision = engine.evaluate_packet(
        flow("L2_CONTROL_SCADA", "L2_CONTROL_SCADA", "modbus_tcp", 502)
    )
    assert (decision.verdict, decision.rule_id) == ("ALLOW", "ALLOW-INTRA-ZONE")
    assert decision.warnings


def test_dual_homed_detection_flags_idmz_bypass() -> None:
    findings = engine.detect_dual_homed(
        {
            "historian-01": [ZoneId.L3_SITE_OPS],
            "jump-01": [ZoneId.L35_IDMZ, ZoneId.L3_SITE_OPS],
            "vendor-box": [ZoneId.L4_CLOUD_IT, ZoneId.L2_CONTROL_SCADA],
        }
    )
    assert len(findings) == 2
    assert any("vendor-box" in f and "bypasses" in f for f in findings)
    assert any("jump-01" in f and "adjacent" in f for f in findings)


def test_zone_risk_score_is_deterministic_and_capped() -> None:
    base = engine.zone_risk_score(ZoneId.L35_IDMZ)
    assert (base.score, base.band) == (55, "MEDIUM")
    worse = engine.zone_risk_score(
        ZoneId.L35_IDMZ, dual_homed_hosts=2, plaintext_flows=4, denied_attempts=30
    )
    assert worse.score == 100
    assert worse.band == "CRITICAL"
    assert len(worse.factors) == 4
    with pytest.raises(ValueError):
        engine.zone_risk_score(ZoneId.L1_FIELD_OT, denied_attempts=-1)


def test_flow_contract_rejects_unknown_fields_and_bad_ports() -> None:
    with pytest.raises(ValidationError):
        flow("L3_SITE_OPS", "L35_IDMZ", "https", 0)
    with pytest.raises(ValidationError):
        models.PacketFlow(
            src_zone="L3_SITE_OPS",
            dst_zone="L35_IDMZ",
            protocol="https",
            port=443,
            src_ip="10.0.0.1",
        )


def test_progress_and_readme_guards() -> None:
    progress = (ROOT / "PROGRESS.md").read_text(encoding="utf-8")
    readme = (PROJECT_DIR / "README.md").read_text(encoding="utf-8")
    assert "`[x]` (Zone/conduit policy)" in progress
    assert "**Project 04 — Day 1**" in progress
    assert "**Project 04 — Day 2**" in progress
    # Earlier close-out guards must survive this edit.
    assert "**Project 03 — Day 1**" in progress
    assert "`[x]` (Docs + benchmarks) | Complete |" in progress
    assert "LLM_PROVIDER=sample" in readme
    assert "AI_ALLOW_LIVE_CALLS=false" in readme
    assert "GET /health" in readme
    assert "/healthz" not in readme


@pytest.mark.parametrize(
    ("src", "dst", "protocol", "port"),
    [
        ("L2_CONTROL_SCADA", "L1_FIELD_OT", "modbus_tcp", 20000),
        ("L2_CONTROL_SCADA", "L1_FIELD_OT", "dnp3", 502),
        ("L2_CONTROL_SCADA", "L1_FIELD_OT", "iec104", 502),
        ("L3_SITE_OPS", "L2_CONTROL_SCADA", "opcua", 443),
        ("L3_SITE_OPS", "L2_CONTROL_SCADA", "https", 4840),
        ("L35_IDMZ", "L4_CLOUD_IT", "https", 8883),
        ("L35_IDMZ", "L4_CLOUD_IT", "mqtts", 443),
        ("L35_IDMZ", "L3_SITE_OPS", "ssh", 443),
        ("L35_IDMZ", "L3_SITE_OPS", "https", 22),
    ],
)
def test_unlisted_protocol_port_combinations_are_default_denied(
    src: str, dst: str, protocol: str, port: int
) -> None:
    decision = engine.evaluate_packet(flow(src, dst, protocol, port, tls_verified=True))
    assert decision.verdict == "DENY"
    assert decision.rule_id == "DEFAULT-DENY"
