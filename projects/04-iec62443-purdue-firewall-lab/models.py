"""Pydantic contracts for Project 04: IEC 62443 Purdue firewall lab.

Day 1 is the zone/conduit policy engine and rule matcher only:
these models describe the five Purdue zones, the conduits between
them, one simulated packet/flow to evaluate, and the ALLOW/DENY
decision with its rule citation. The FastAPI router
(``/api/v1/p04/topology``, ``/evaluate-packet``, ``/attack-sim``)
arrives on Day 2, so nothing here opens a socket or touches a real
firewall.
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
    """

    model_config = ConfigDict(extra="forbid")

    src_zone: ZoneId
    dst_zone: ZoneId
    protocol: Protocol
    port: int = Field(ge=1, le=65_535)
    direction: Direction = Direction.OUTBOUND
    tls_verified: bool = False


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
