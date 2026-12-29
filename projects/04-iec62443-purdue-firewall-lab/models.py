"""Pydantic contracts for Project 04: IEC 62443 Purdue firewall lab.

Day 1 built the zone/conduit policy engine and rule matcher;
Day 2 mounts it on the shared gateway (``/api/v1/p04/status``,
``/topology``, ``/evaluate-packet``, ``/attack-sim``); Day 3
hardens the packet contract against malformed/coerced types and
adds the lateral-movement bypass tests. These models
describe the five Purdue zones, the conduits between them, one
simulated packet/flow to evaluate, the ALLOW/DENY decision with
its rule citation, and the named lateral-movement scenarios.
Nothing here opens a socket or touches a real firewall: flows are
described, never captured or sent.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class ZoneId(StrEnum):
    """Purdue zones modelled in this lab (ISA/IEC 62443-3-2).

    Levels 0 (physical process) and 5 (enterprise) are folded into
    their neighbours: field devices sit in L1, and anything beyond
    the site boundary is treated as L4 cloud/IT. The 3.5 industrial
    DMZ is the only bridge between site OT and IT/cloud.
    """

    L1_FIELD_OT = "L1_FIELD_OT"
    L2_CONTROL_SCADA = "L2_CONTROL_SCADA"
    L3_SITE_OPS = "L3_SITE_OPS"
    L35_IDMZ = "L35_IDMZ"
    L4_CLOUD_IT = "L4_CLOUD_IT"


class Protocol(StrEnum):
    """Application protocols the policy table knows about."""

    MODBUS_TCP = "modbus_tcp"
    DNP3 = "dnp3"
    IEC104 = "iec104"
    OPCUA = "opcua"
    HTTPS = "https"
    MQTTS = "mqtts"
    HTTP = "http"
    SSH = "ssh"
    RDP = "rdp"
    SYSLOG = "syslog"
    DNS = "dns"


class Direction(StrEnum):
    """Who initiates the flow, relative to the source zone.

    ``outbound`` means the source zone initiates the connection
    (the usual allow-listed pattern for telemetry leaving OT).
    ``inbound`` means the flow is initiated from outside the source
    zone towards it; the default policy allows no inbound-initiated
    cross-zone flow, which is what makes the IDMZ egress
    outbound-only.
    """

    OUTBOUND = "outbound"
    INBOUND = "inbound"


class Verdict(StrEnum):
    ALLOW = "ALLOW"
    DENY = "DENY"


class Zone(BaseModel):
    """One Purdue security zone."""

    model_config = ConfigDict(extra="forbid")

    zone_id: ZoneId
    purdue_level: float = Field(ge=0.0, le=5.0)
    name: str
    description: str
    example_assets: list[str]


class Conduit(BaseModel):
    """A sanctioned communication path between two adjacent zones.

    In IEC 62443 terms a conduit is where the security controls
    live: traffic between zones may only cross on a named conduit,
    and the firewall rules in ``engine.py`` are the conduit policy.
    A zone pair with no conduit has no legitimate path at all.
    """

    model_config = ConfigDict(extra="forbid")

    conduit_id: str
    src_zone: ZoneId
    dst_zone: ZoneId
    description: str


class PacketFlow(BaseModel):
    """One simulated flow to evaluate against the policy.

    ``tls_verified`` means the flow is TLS with a verified peer
    certificate (mTLS where the rule demands it), not merely
    "port 443 was used". It is a claim the caller makes; Day 3
    adversarial tests cover spoofed claims at the API boundary.

    ``port`` and ``tls_verified`` are strict-typed: a malformed
    packet carrying ``"443"``, ``443.0`` or ``"true"`` is a 422,
    not a value to coerce into an ALLOW. Enum fields stay exact
    and case-sensitive, and unknown fields are forbidden, so no
    identity claim can be smuggled past the contract either.
    """

    model_config = ConfigDict(extra="forbid")

    src_zone: ZoneId
    dst_zone: ZoneId
    protocol: Protocol
    port: int = Field(ge=1, le=65_535, strict=True)
    direction: Direction = Direction.OUTBOUND
    tls_verified: bool = Field(default=False, strict=True)


class PolicyDecision(BaseModel):
    """The matcher verdict for one flow, with its citation."""

    model_config = ConfigDict(extra="forbid")

    verdict: Verdict
    rule_id: str
    conduit_id: str | None
    reason: str
    citation: str
    warnings: list[str] = Field(default_factory=list)


class ZoneRisk(BaseModel):
    """Deterministic risk score for one zone (0-100)."""

    model_config = ConfigDict(extra="forbid")

    zone_id: ZoneId
    score: int = Field(ge=0, le=100)
    band: str
    factors: list[str]


class AttackScenario(StrEnum):
    """Named lateral-movement scenarios for ``POST /attack-sim``.

    Each scenario is a fixed, deterministic four-step chain of
    described flows (see ``engine.py``). Day 3 added the adversarial
    bypass tests around them; the scenario set stays closed so an
    unknown name is a 422, not a silent default.
    """

    CLOUD_TO_PLC = "cloud_to_plc"
    VENDOR_REMOTE_ACCESS = "vendor_remote_access"


class ProtocolPortPair(BaseModel):
    """One exact allowed (protocol, port) pair on a conduit.

    Pairs are published alongside the protocol/port sets because
    the sets alone imply a cross-product: HTTPS on 8883 and MQTTS
    on 443 are not allowed just because both protocols and both
    ports appear on the egress rule.
    """

    model_config = ConfigDict(extra="forbid")

    protocol: Protocol
    port: int = Field(ge=1, le=65_535)


class FirewallRuleView(BaseModel):
    """One ordered policy rule as published by ``GET /topology``."""

    model_config = ConfigDict(extra="forbid")

    rule_id: str
    verdict: Verdict
    src_zone: ZoneId | None
    dst_zone: ZoneId | None
    protocols: list[Protocol] | None
    ports: list[int] | None
    pairs: list[ProtocolPortPair] | None
    direction: Direction | None
    requires_tls: bool
    reason: str


class TopologyResponse(BaseModel):
    """Zones, conduits, rules and baseline zone risk, in one read."""

    model_config = ConfigDict(extra="forbid")

    project: str
    status: str
    zones: list[Zone]
    conduits: list[Conduit]
    rules: list[FirewallRuleView]
    default_verdict: Verdict
    zone_risk: list[ZoneRisk]
    citation: str


class EvaluatePacketResponse(BaseModel):
    """The submitted flow echoed back beside its decision.

    Echoing the flow matters for the Day 4 packet tester: the UI
    can render exactly what was judged, including the defaults
    (``direction=outbound``, ``tls_verified=false``) the caller
    left implicit.
    """

    model_config = ConfigDict(extra="forbid")

    flow: PacketFlow
    decision: PolicyDecision


class AttackSimRequest(BaseModel):
    """Which named scenario to run. Defaults to the cloud probe."""

    model_config = ConfigDict(extra="forbid")

    scenario: AttackScenario = AttackScenario.CLOUD_TO_PLC


class AttackStepResult(BaseModel):
    """One step of a scenario: the flow tried and the verdict."""

    model_config = ConfigDict(extra="forbid")

    step: int = Field(ge=1)
    title: str
    flow: PacketFlow
    decision: PolicyDecision
    blocked: bool


class AttackSimResponse(BaseModel):
    """A whole scenario run, with where the chain first breaks.

    ``blocked_at_step`` is the first DENY in the chain (``None``
    if every step was allowed). ``chain_reaches_field`` is only
    true when an unbroken run of ALLOWs reaches L1: a later
    allowed step after a block (e.g. legitimate SCADA polling)
    does not mean the attacker got there.
    """

    model_config = ConfigDict(extra="forbid")

    scenario: AttackScenario
    steps: list[AttackStepResult]
    blocked_at_step: int | None
    allowed_steps: int = Field(ge=0)
    blocked_steps: int = Field(ge=0)
    chain_reaches_field: bool
    summary: str
    citation: str
