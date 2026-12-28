"""Zone/conduit policy engine and rule matcher (Day 1).

ISA/IEC 62443-3-2 segments an OT network into security zones
(groupings of assets with common security requirements) joined by
conduits (the controlled paths between zones). The Purdue model
gives the zones their shape: L1 field devices, L2 supervisory
control, L3 site operations, the L3.5 industrial DMZ, and L4
enterprise/cloud IT. The security property this lab enforces is
simple to state and easy to break by accident: traffic may only
cross between *adjacent* zones, only on a named conduit, only for
an allow-listed (protocol, port, direction) tuple, and anything
not explicitly allowed is denied. A direct L4 -> L1 Modbus flow is
therefore not "a rule we forgot" but a flow with no conduit at
all, which is exactly how flat-network intrusions reach PLCs.

Matching is first-match over an ordered rule table, like a real
firewall ruleset: explicit DENY rules for the dangerous shortcuts
sit above the ALLOW rules, and a default-deny closes the table.
A rule that matches on zones/protocol/port but demands verified
TLS the flow does not have is a DENY citing that rule, not a
fall-through to a later, weaker rule (fail closed).

Scope for Day 1: the declarative topology, the matcher, a
deterministic zone risk score, and dual-homed host detection.
No router (Day 2), no lateral-movement scenario runner (Day 3),
no packet capture or real firewall integration at any stage; this
evaluates described flows, it does not inspect wire traffic.
"""

from __future__ import annotations

from dataclasses import dataclass

from .models import (
    Conduit,
    Direction,
    PacketFlow,
    PolicyDecision,
    Protocol,
    Verdict,
    Zone,
    ZoneId,
    ZoneRisk,
)

CITATION = "ISA/IEC 62443-3-2 zones & conduits; Purdue Levels 1-4 + 3.5 IDMZ"

ZONES: tuple[Zone, ...] = (
    Zone(
        zone_id=ZoneId.L1_FIELD_OT,
        purdue_level=1.0,
        name="Field OT",
        description="PLCs, RTUs, protection relays, inverter controllers.",
        example_assets=["PLC", "RTU", "protection relay"],
    ),
    Zone(
        zone_id=ZoneId.L2_CONTROL_SCADA,
        purdue_level=2.0,
        name="Control / SCADA",
        description="SCADA servers, HMIs, historian collectors.",
        example_assets=["SCADA server", "HMI", "historian collector"],
    ),
    Zone(
        zone_id=ZoneId.L3_SITE_OPS,
        purdue_level=3.0,
        name="Site operations",
        description="Site historian, engineering workstation, patch staging.",
        example_assets=["site historian", "engineering workstation"],
    ),
    Zone(
        zone_id=ZoneId.L35_IDMZ,
        purdue_level=3.5,
        name="Industrial DMZ",
        description="Jump host, reverse proxy, MQTT broker, data diode relay.",
        example_assets=["jump host", "MQTT broker", "reverse proxy"],
    ),
    Zone(
        zone_id=ZoneId.L4_CLOUD_IT,
        purdue_level=4.0,
        name="Cloud / enterprise IT",
        description="Cloud analytics, vendor portals, corporate IT.",
        example_assets=["cloud analytics", "vendor portal"],
    ),
)

_ZONE_ORDER = {zone.zone_id: index for index, zone in enumerate(ZONES)}


def _conduit(src: ZoneId, dst: ZoneId, description: str) -> Conduit:
    return Conduit(
        conduit_id=f"{src.value}->{dst.value}",
        src_zone=src,
        dst_zone=dst,
        description=description,
    )


# Conduits exist only between adjacent Purdue levels, in both
# directions (each direction is policed by its own rules). There
# is deliberately no L4<->L3, L4<->L2 or L4<->L1 conduit: reaching
# site OT from IT/cloud must transit the IDMZ.
CONDUITS: tuple[Conduit, ...] = (
    _conduit(ZoneId.L2_CONTROL_SCADA, ZoneId.L1_FIELD_OT, "SCADA polling/control"),
    _conduit(ZoneId.L1_FIELD_OT, ZoneId.L2_CONTROL_SCADA, "Field event reporting"),
    _conduit(ZoneId.L3_SITE_OPS, ZoneId.L2_CONTROL_SCADA, "Ops queries to SCADA"),
    _conduit(ZoneId.L2_CONTROL_SCADA, ZoneId.L3_SITE_OPS, "Historian replication"),
    _conduit(ZoneId.L3_SITE_OPS, ZoneId.L35_IDMZ, "Telemetry publish to IDMZ"),
    _conduit(ZoneId.L35_IDMZ, ZoneId.L3_SITE_OPS, "Brokered access from IDMZ"),
    _conduit(ZoneId.L35_IDMZ, ZoneId.L4_CLOUD_IT, "Outbound-only cloud egress"),
    _conduit(ZoneId.L4_CLOUD_IT, ZoneId.L35_IDMZ, "Portal access to IDMZ only"),
)

_CONDUIT_IDS = {(c.src_zone, c.dst_zone): c.conduit_id for c in CONDUITS}


@dataclass(frozen=True)
class FirewallRule:
    """One ordered policy rule. ``None`` fields match anything."""

    rule_id: str
    verdict: Verdict
    src_zone: ZoneId | None
    dst_zone: ZoneId | None
    protocols: frozenset[Protocol] | None
    ports: frozenset[int] | None
    direction: Direction | None
    requires_tls: bool
    reason: str
    # Exact allowed (protocol, port) pairs. When set it supersedes the
    # independent protocols x ports cross-product, which would otherwise
    # admit unlisted combinations such as (OPCUA, 443) or (HTTPS, 4840).
    pairs: frozenset[tuple[Protocol, int]] | None = None


def _rule(
    rule_id: str,
    verdict: Verdict,
    src: ZoneId | None,
    dst: ZoneId | None,
    protocols: set[Protocol] | None,
    ports: set[int] | None,
    reason: str,
    *,
    direction: Direction | None = Direction.OUTBOUND,
    requires_tls: bool = False,
    pairs: set[tuple[Protocol, int]] | None = None,
) -> FirewallRule:
    if pairs is not None:
        protocols = {proto for proto, _ in pairs}
        ports = {port for _, port in pairs}
    return FirewallRule(
        pairs=frozenset(pairs) if pairs is not None else None,
        rule_id=rule_id,
        verdict=verdict,
        src_zone=src,
        dst_zone=dst,
        protocols=frozenset(protocols) if protocols is not None else None,
        ports=frozenset(ports) if ports is not None else None,
        direction=direction,
        requires_tls=requires_tls,
        reason=reason,
    )


L1, L2, L3, L35, L4 = (
    ZoneId.L1_FIELD_OT,
    ZoneId.L2_CONTROL_SCADA,
    ZoneId.L3_SITE_OPS,
    ZoneId.L35_IDMZ,
    ZoneId.L4_CLOUD_IT,
)

# Ordered: explicit denies for the classic shortcuts first, then
# the narrow allows, then default deny in evaluate_packet().
RULES: tuple[FirewallRule, ...] = (
    _rule(
        "DENY-SKIP-IDMZ-TO-FIELD",
        Verdict.DENY,
        L4,
        L1,
        None,
        None,
        "Cloud/IT must never reach field devices directly; "
        "there is no L4->L1 conduit and the IDMZ may not be skipped.",
        direction=None,
    ),
    _rule(
        "DENY-SKIP-IDMZ-TO-SCADA",
        Verdict.DENY,
        L4,
        L2,
        None,
        None,
        "Cloud/IT must never reach SCADA directly; "
        "broker through the IDMZ and site ops instead.",
        direction=None,
    ),
    _rule(
        "DENY-SKIP-IDMZ-TO-OPS",
        Verdict.DENY,
        L4,
        L3,
        None,
        None,
        "Cloud/IT may only terminate in the IDMZ; "
        "site ops is reached from the IDMZ, not from L4.",
        direction=None,
    ),
    _rule(
        "DENY-PLAINTEXT-HTTP",
        Verdict.DENY,
        None,
        None,
        {Protocol.HTTP},
        None,
        "Plaintext HTTP is not permitted on any cross-zone conduit; "
        "use HTTPS with a verified peer certificate.",
        direction=None,
    ),
    _rule(
        "DENY-REMOTE-ACCESS-TO-CONTROL",
        Verdict.DENY,
        None,
        L2,
        {Protocol.RDP, Protocol.SSH},
        None,
        "Interactive remote access terminates at the IDMZ jump host "
        "and site ops, never directly on SCADA.",
        direction=None,
    ),
    _rule(
        "DENY-REMOTE-ACCESS-TO-FIELD",
        Verdict.DENY,
        None,
        L1,
        {Protocol.RDP, Protocol.SSH},
        None,
        "No interactive sessions to field devices; control goes "
        "through SCADA on the L2->L1 conduit.",
        direction=None,
    ),
    _rule(
        "ALLOW-SCADA-POLL-FIELD",
        Verdict.ALLOW,
        L2,
        L1,
        None,
        None,
        "SCADA polls/controls field devices on the L2->L1 conduit. "
        "These legacy OT protocols are unauthenticated, so the "
        "conduit is the control: only L2 may originate them.",
        pairs={(Protocol.MODBUS_TCP, 502), (Protocol.DNP3, 20_000), (Protocol.IEC104, 2_404)},
    ),
    _rule(
        "ALLOW-FIELD-EVENTS",
        Verdict.ALLOW,
        L1,
        L2,
        None,
        None,
        "Field devices may report events up to SCADA; they may not "
        "initiate control-protocol sessions upwards.",
        pairs={(Protocol.SYSLOG, 514)},
    ),
    _rule(
        "ALLOW-OPS-QUERY-SCADA",
        Verdict.ALLOW,
        L3,
        L2,
        None,
        None,
        "Site ops queries SCADA over OPC UA / HTTPS with verified TLS.",
        requires_tls=True,
        pairs={(Protocol.OPCUA, 4_840), (Protocol.HTTPS, 443)},
    ),
    _rule(
        "ALLOW-HISTORIAN-REPLICATION",
        Verdict.ALLOW,
        L2,
        L3,
        None,
        None,
        "SCADA replicates historian data up to site ops over "
        "verified TLS; initiation stays inside OT.",
        requires_tls=True,
        pairs={(Protocol.OPCUA, 4_840), (Protocol.HTTPS, 443)},
    ),
    _rule(
        "ALLOW-OPS-PUBLISH-IDMZ",
        Verdict.ALLOW,
        L3,
        L35,
        None,
        None,
        "Site ops publishes telemetry to the IDMZ broker/proxy "
        "over verified TLS (mTLS).",
        requires_tls=True,
        pairs={(Protocol.HTTPS, 443), (Protocol.MQTTS, 8_883)},
    ),
    _rule(
        "ALLOW-IDMZ-BROKERED-OPS",
        Verdict.ALLOW,
        L35,
        L3,
        None,
        None,
        "Brokered access from the IDMZ jump host into site ops "
        "only, over verified TLS / key-authenticated SSH.",
        requires_tls=True,
        pairs={(Protocol.HTTPS, 443), (Protocol.SSH, 22)},
    ),
    _rule(
        "ALLOW-IDMZ-CLOUD-EGRESS",
        Verdict.ALLOW,
        L35,
        L4,
        None,
        None,
        "Outbound-only egress from the IDMZ to cloud/IT over "
        "verified TLS (mTLS); cloud may not initiate inwards.",
        requires_tls=True,
        pairs={(Protocol.HTTPS, 443), (Protocol.MQTTS, 8_883)},
    ),
    _rule(
        "ALLOW-CLOUD-TO-IDMZ-PORTAL",
        Verdict.ALLOW,
        L4,
        L35,
        None,
        None,
        "Cloud/IT may reach IDMZ-hosted portals over verified TLS; "
        "the flow terminates in the IDMZ and goes no deeper.",
        requires_tls=True,
        pairs={(Protocol.HTTPS, 443)},
    ),
)


def _matches(rule: FirewallRule, flow: PacketFlow) -> bool:
    return (
        (rule.src_zone is None or rule.src_zone == flow.src_zone)
        and (rule.dst_zone is None or rule.dst_zone == flow.dst_zone)
        and (rule.protocols is None or flow.protocol in rule.protocols)
        and (rule.pairs is None or (flow.protocol, flow.port) in rule.pairs)
        and (rule.pairs is not None or rule.ports is None or flow.port in rule.ports)
        and (rule.direction is None or rule.direction == flow.direction)
    )


def evaluate_packet(flow: PacketFlow) -> PolicyDecision:
    """Evaluate one described flow; default is DENY.

    Intra-zone traffic is allowed (zone-internal segmentation is
    out of scope for Day 1) but flagged when it uses a legacy
    unauthenticated control protocol, so the warning is visible
    rather than silent.
    """
    conduit_id = _CONDUIT_IDS.get((flow.src_zone, flow.dst_zone))
    if flow.src_zone == flow.dst_zone:
        warnings = []
        if flow.protocol in (Protocol.MODBUS_TCP, Protocol.DNP3, Protocol.IEC104):
            warnings.append(
                "Unauthenticated legacy OT protocol inside the zone; "
                "any compromised host in this zone can issue control."
            )
        return PolicyDecision(
            verdict=Verdict.ALLOW,
            rule_id="ALLOW-INTRA-ZONE",
            conduit_id=None,
            reason="Source and destination are in the same zone; "
            "no conduit is crossed.",
            citation=CITATION,
            warnings=warnings,
        )
    for rule in RULES:
        if not _matches(rule, flow):
            continue
        if rule.verdict is Verdict.ALLOW and rule.requires_tls and not flow.tls_verified:
            return PolicyDecision(
                verdict=Verdict.DENY,
                rule_id=rule.rule_id,
                conduit_id=conduit_id,
                reason=f"{rule.reason} Denied: this conduit requires "
                "verified TLS (mTLS) and the flow does not present it.",
                citation=CITATION,
            )
        warnings = []
        if rule.verdict is Verdict.ALLOW and flow.protocol in (
            Protocol.MODBUS_TCP,
            Protocol.DNP3,
            Protocol.IEC104,
        ):
            warnings.append(
                "Legacy OT protocol has no authentication or encryption; "
                "protection comes from conduit restriction alone."
            )
        return PolicyDecision(
            verdict=rule.verdict,
            rule_id=rule.rule_id,
            conduit_id=conduit_id,
            reason=rule.reason,
            citation=CITATION,
            warnings=warnings,
        )
    return PolicyDecision(
        verdict=Verdict.DENY,
        rule_id="DEFAULT-DENY",
        conduit_id=conduit_id,
        reason="No allow rule matches this (src, dst, protocol, port, "
        "direction) tuple"
        + (" and no conduit exists for this zone pair." if conduit_id is None else "."),
        citation=CITATION,
    )


def topology() -> dict[str, object]:
    """Declarative topology for the Day 2 ``/topology`` endpoint."""
    return {
        "zones": [zone.model_dump(mode="json") for zone in ZONES],
        "conduits": [conduit.model_dump(mode="json") for conduit in CONDUITS],
        "rules": [
            {
                "rule_id": rule.rule_id,
                "verdict": rule.verdict.value,
                "src_zone": rule.src_zone.value if rule.src_zone else None,
                "dst_zone": rule.dst_zone.value if rule.dst_zone else None,
                "protocols": sorted(p.value for p in rule.protocols)
                if rule.protocols
                else None,
                "ports": sorted(rule.ports) if rule.ports else None,
                "pairs": sorted([p.value, port] for p, port in rule.pairs) if rule.pairs else None,
                "direction": rule.direction.value if rule.direction else None,
                "requires_tls": rule.requires_tls,
                "reason": rule.reason,
            }
            for rule in RULES
        ],
        "default_verdict": Verdict.DENY.value,
        "citation": CITATION,
    }


def detect_dual_homed(host_zones: dict[str, list[ZoneId]]) -> list[str]:
    """Flag hosts attached to zones that bypass the conduit model.

    A host in two adjacent zones is already a concern (it is an
    unpoliced bridge); a host spanning non-adjacent zones, or
    straddling the IDMZ boundary (site OT and L4 at once), defeats
    the segmentation outright and is reported as a bypass. Day 3
    builds the lateral-movement scenarios on top of this check.
    """
    findings: list[str] = []
    for host in sorted(host_zones):
        zones = sorted(set(host_zones[host]), key=_ZONE_ORDER.__getitem__)
        if len(zones) < 2:
            continue
        span = _ZONE_ORDER[zones[-1]] - _ZONE_ORDER[zones[0]]
        names = ", ".join(zone.value for zone in zones)
        if span > 1:
            findings.append(
                f"{host}: dual-homed across non-adjacent zones ({names}); "
                "bypasses the IDMZ conduit model."
            )
        else:
            findings.append(
                f"{host}: dual-homed across adjacent zones ({names}); "
                "unpoliced bridge between conduits."
            )
    return findings


# Base exposure by zone: deeper OT is more critical but less
# reachable; L4 is most exposed, L1 most consequential. The score
# is a teaching heuristic, not an IEC 62443 security-level claim.
_BASE_RISK = {L1: 30, L2: 35, L3: 40, L35: 55, L4: 65}


def zone_risk_score(
    zone_id: ZoneId,
    *,
    dual_homed_hosts: int = 0,
    denied_attempts: int = 0,
    plaintext_flows: int = 0,
) -> ZoneRisk:
    """Deterministic 0-100 risk score with named contributing factors."""
    if min(dual_homed_hosts, denied_attempts, plaintext_flows) < 0:
        raise ValueError("risk inputs must be non-negative")
    score = _BASE_RISK[zone_id]
    factors = [f"base exposure {score} for {zone_id.value}"]
    if dual_homed_hosts:
        bump = min(40, 20 * dual_homed_hosts)
        score += bump
        factors.append(f"+{bump} for {dual_homed_hosts} dual-homed host(s)")
    if plaintext_flows:
        bump = min(20, 5 * plaintext_flows)
        score += bump
        factors.append(f"+{bump} for {plaintext_flows} plaintext flow(s)")
    if denied_attempts:
        bump = min(15, denied_attempts)
        score += bump
        factors.append(f"+{bump} for {denied_attempts} denied attempt(s)")
    score = min(100, score)
    band = "LOW" if score < 40 else "MEDIUM" if score < 65 else "HIGH" if score < 85 else "CRITICAL"
    return ZoneRisk(zone_id=zone_id, score=score, band=band, factors=factors)
