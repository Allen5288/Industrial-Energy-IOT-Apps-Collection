"""FastAPI router for Project 04: IEC 62443 Purdue firewall lab.

Day 2 mounts the Day 1 zone/conduit policy engine on the shared
gateway, the same way Projects 01-03 are wired
(``gateway/loader.py`` loads this module from the numbered folder
and ``gateway/main.py`` includes ``router``):

- ``GET /api/v1/p04/status`` — project, zones, scenarios, endpoints.
- ``GET /api/v1/p04/topology`` — five Purdue zones, the eight
  adjacent-only conduits, the ordered rule table, default verdict,
  and the baseline zone risk scores.
- ``POST /api/v1/p04/evaluate-packet`` — judge one described flow.
  A well-formed flow always returns 200 with an ALLOW or DENY
  decision and its rule citation (a DENY is an answer, not an
  error); a malformed body — unknown zone/protocol, port out of
  range, unknown field — is a 422.
- ``POST /api/v1/p04/attack-sim`` — run a named four-step
  lateral-movement scenario (``cloud_to_plc`` by default, or
  ``vendor_remote_access``) and report where the chain first
  breaks. An unknown scenario name is a 422.

The router is stateless: the policy is declarative and every
answer is a pure function of the request, which is the right size
for a scale-to-zero demo. Nothing here opens a socket, captures
packets, or touches a real firewall, and nothing touches the
gateway AI provider or cost-cap settings. ``tls_verified`` stays a
caller claim (certificate verification is Project 08 territory);
Day 3 tests spoofed claims and bypass attempts at this boundary.
"""

from __future__ import annotations

from fastapi import APIRouter

from .engine import (
    ATTACK_SCENARIOS,
    CONDUITS,
    RULES,
    ZONES,
    evaluate_packet,
    run_attack_sim,
    topology_response,
)
from .models import (
    AttackSimRequest,
    AttackSimResponse,
    EvaluatePacketResponse,
    PacketFlow,
    TopologyResponse,
    Verdict,
)

router = APIRouter(prefix="/api/v1/p04", tags=["p04-purdue-firewall"])


@router.get("/status")
def get_p04_status() -> dict:
    """Return zones, scenarios, and the endpoint list."""
    return {
        "project": "04-iec62443-purdue-firewall-lab",
        "status": "live",
        "standard": "ISA/IEC 62443-3-2 zones & conduits; Purdue Levels 1-4 + 3.5 IDMZ",
        "zones": [zone.zone_id.value for zone in ZONES],
        "conduit_count": len(CONDUITS),
        "rule_count": len(RULES),
        "default_verdict": Verdict.DENY.value,
        "scenarios": [scenario.value for scenario in ATTACK_SCENARIOS],
        "endpoints": [
            "GET /api/v1/p04/status",
            "GET /api/v1/p04/topology",
            "POST /api/v1/p04/evaluate-packet",
            "POST /api/v1/p04/attack-sim",
        ],
    }


@router.get("/topology", response_model=TopologyResponse)
def get_topology() -> TopologyResponse:
    """Return zones, conduits, ordered rules, and baseline risk."""
    return topology_response()


@router.post("/evaluate-packet", response_model=EvaluatePacketResponse)
def post_evaluate_packet(flow: PacketFlow) -> EvaluatePacketResponse:
    """Judge one described flow against the conduit policy.

    ALLOW and DENY are both 200: the decision body carries the
    deciding rule, the conduit crossed (if any), the reason, the
    IEC 62443 citation, and any warnings (for example the
    unauthenticated-legacy-protocol warning on SCADA polling).
    """
    return EvaluatePacketResponse(flow=flow, decision=evaluate_packet(flow))


@router.post("/attack-sim", response_model=AttackSimResponse)
def post_attack_sim(payload: AttackSimRequest) -> AttackSimResponse:
    """Run a named lateral-movement scenario through the matcher.

    Every step is judged by the same engine as
    ``/evaluate-packet``; the response adds where the chain first
    breaks and whether an unbroken run of ALLOWs reaches L1.
    """
    return run_attack_sim(payload.scenario)
