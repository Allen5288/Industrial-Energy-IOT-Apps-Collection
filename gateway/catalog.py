"""Metadata catalog for all 10 Industrial, Energy, and OT demonstration projects."""

from __future__ import annotations

from typing import Any

PROJECT_CATALOG: list[dict[str, Any]] = [
    {
        "id": "p01",
        "number": "01",
        "slug": "csip-aus-doe-enforcer",
        "folder": "projects/01-csip-aus-doe-enforcer",
        "title": "CSIP-AUS DER Telemetry & DOE Enforcer",
        "summary": (
            "NSW DNSP Dynamic Operating Envelope clamping, 160-bit LFDI certificate validation, "
            "Emergency Backstop curtailment, and comms-loss local failsafe fallback."
        ),
        "status": "live",
        "prefix": "/api/v1/p01",
        "domain_tags": ["NSW Grid", "DER / CSIP-AUS"],
        "standards": ["CSIP-AUS v1.2", "IEEE 2030.5", "TS5573:2025"],
        "sydney_employers": ["Ausgrid", "Endeavour Energy", "Evergen", "Origin"],
        "endpoints": [
            "GET /api/v1/p01/status",
            "POST /api/v1/p01/site/evaluate",
            "GET /api/v1/p01/site/failsafe-sim",
            "POST /api/v1/p01/doe/publish",
            "GET /api/v1/p01/doe/active",
        ],
    },
    {
        "id": "p02",
        "number": "02",
        "slug": "aemo-nsw1-battery-optimizer",
        "folder": "projects/02-aemo-nsw1-battery-optimizer",
        "title": "AEMO NSW1 5-Minute Battery Arbitrage Optimizer",
        "summary": (
            "Deterministic SciPy HiGHS linear optimization over 5-minute NSW1 spot prices, "
            "cycling degradation, and hard DNSP export ceiling constraints."
        ),
        "status": "live",
        "prefix": "/api/v1/p02",
        "domain_tags": ["NSW Grid", "Optimization"],
        "standards": ["AEMO 5MS", "NEM NSW1", "HiGHS LP"],
        "sydney_employers": ["Amber Electric", "Evergen", "Fluence", "Tesla Energy AU"],
        "endpoints": [
            "GET /api/v1/p02/status",
            "GET /api/v1/p02/scenarios",
            "GET /api/v1/p02/scenarios/{name}",
            "POST /api/v1/p02/optimize",
            "POST /api/v1/p02/optimize/scenario",
        ],
    },
    {
        "id": "p03",
        "number": "03",
        "slug": "sunspec-modbus-edge-gateway",
        "folder": "projects/03-sunspec-modbus-edge-gateway",
        "title": "SunSpec Modbus TCP Inverter Simulator & Edge Gateway",
        "summary": (
            "SunSpec 101/103/123/124 holding register map encoder/decoder with hard edge safety "
            "interlocks and store-and-forward offline telemetry buffering."
        ),
        "status": "live",
        "prefix": "/api/v1/p03",
        "domain_tags": ["NSW Grid", "OT Protocol"],
        "standards": ["SunSpec Modbus", "Models 101/103/123/124"],
        "sydney_employers": ["Utilities", "Solar/BESS OEMs", "Data Center BMS"],
        "endpoints": [
            "GET /api/v1/p03/status",
            "GET /api/v1/p03/registers",
            "POST /api/v1/p03/registers/write",
            "POST /api/v1/p03/registers/reset",
            "GET /api/v1/p03/uplink",
            "POST /api/v1/p03/uplink/toggle",
            "POST /api/v1/p03/uplink/messages",
        ],
    },
    {
        "id": "p04",
        "number": "04",
        "slug": "iec62443-purdue-firewall-lab",
        "folder": "projects/04-iec62443-purdue-firewall-lab",
        "title": "IEC 62443 Purdue Model Zone & Conduit Firewall Lab",
        "summary": (
            "Declarative Level 1–5 Purdue policy engine evaluating OT packet flows, "
            "IDMZ conduits, lateral-movement blocks, and zone risk scores."
        ),
        "status": "live",
        "prefix": "/api/v1/p04",
        "domain_tags": ["OT Security", "IEC 62443"],
        "standards": ["ISA/IEC 62443-3-2", "Purdue Model"],
        "sydney_employers": ["Transgrid", "Ausgrid", "Sydney Water", "AirTrunk", "NEXTDC"],
        "endpoints": [
            "GET /api/v1/p04/status",
            "GET /api/v1/p04/topology",
            "POST /api/v1/p04/evaluate-packet",
            "POST /api/v1/p04/attack-sim",
        ],
    },
    {
        "id": "p05",
        "number": "05",
        "slug": "ot-physics-anomaly-detector",
        "folder": "projects/05-ot-physics-anomaly-detector",
        "title": "OT Physics-Based Telemetry Anomaly Detector",
        "summary": (
            "First-principles electrical energy conservation, nighttime PV envelope, and "
            "Z-score oscillation checks mapped to MITRE ATT&CK for ICS."
        ),
        "status": "planned",
        "prefix": "/api/v1/p05",
        "domain_tags": ["OT Security", "NSW Grid"],
        "standards": ["MITRE ATT&CK ICS", "AESCSF"],
        "sydney_employers": ["Utilities", "VPP Operators", "OT SOC Teams"],
        "endpoints": [
            "POST /api/v1/p05/analyze",
            "GET /api/v1/p05/inject/{attack_type}",
        ],
    },
    {
        "id": "p06",
        "number": "06",
        "slug": "datacenter-epms-pue-twin",
        "folder": "projects/06-datacenter-epms-pue-twin",
        "title": "Data Center EPMS Power Chain & PUE Digital Twin",
        "summary": (
            "Hyperscale MV switchgear to rack IT load and chiller PUE simulator featuring "
            "Western Sydney heatwave derating (44 C) and N+1 UPS failover verification."
        ),
        "status": "planned",
        "prefix": "/api/v1/p06",
        "domain_tags": ["Data Center", "EPMS"],
        "standards": ["DCIM / EPMS", "PUE", "N+1 Redundancy"],
        "sydney_employers": ["AirTrunk", "NEXTDC", "Equinix", "AWS/Azure Sydney"],
        "endpoints": [
            "POST /api/v1/p06/simulate",
            "POST /api/v1/p06/failover-test",
        ],
    },
    {
        "id": "p07",
        "number": "07",
        "slug": "vpp-fleet-fcas-aggregator",
        "folder": "projects/07-vpp-fleet-fcas-aggregator",
        "title": "VPP Fleet Aggregator & Grid Frequency (FCAS) Responder",
        "summary": (
            "50-site NSW battery fleet droop controller responding to NEM 50 Hz deadband "
            "excursions with headroom-proportional Fast Raise/Lower dispatch."
        ),
        "status": "planned",
        "prefix": "/api/v1/p07",
        "domain_tags": ["NSW Grid", "VPP / FCAS"],
        "standards": ["AEMO FCAS", "NEM 50 Hz Deadband"],
        "sydney_employers": ["Origin", "AGL", "Evergen", "Reposit", "Transgrid"],
        "endpoints": [
            "GET /api/v1/p07/fleet",
            "POST /api/v1/p07/fcas/event",
        ],
    },
    {
        "id": "p08",
        "number": "08",
        "slug": "zerotrust-ot-mtls-pki",
        "folder": "projects/08-zerotrust-ot-mtls-pki",
        "title": "Zero-Trust OT Device Provisioning & mTLS PKI Lifecycle",
        "summary": (
            "Ephemeral Mini-CA issuing X.509v3 edge certificates, exact CSIP-AUS LFDI "
            "derivation, certificate rotation, and immediate CRL revocation checks."
        ),
        "status": "planned",
        "prefix": "/api/v1/p08",
        "domain_tags": ["OT Security", "Zero Trust PKI"],
        "standards": ["X.509v3", "mTLS", "IEC 62443-3-3"],
        "sydney_employers": ["Utilities", "IoT/DER Vendors", "OT Architects"],
        "endpoints": [
            "POST /api/v1/p08/devices/provision",
            "POST /api/v1/p08/devices/verify",
            "POST /api/v1/p08/devices/revoke",
        ],
    },
    {
        "id": "p09",
        "number": "09",
        "slug": "soci-cirmp-audit-ledger",
        "folder": "projects/09-soci-cirmp-audit-ledger",
        "title": "SOCI Act / CIRMP Incident Triage & Immutable Audit Ledger",
        "summary": (
            "Tamper-evident SHA-256 hash-chained audit ledger with deterministic "
            "Australian SOCI Act 2018 (12h vs 72h) cyber incident classification."
        ),
        "status": "planned",
        "prefix": "/api/v1/p09",
        "domain_tags": ["OT Security", "Governance / SOCI"],
        "standards": ["SOCI Act 2018", "CIRMP", "SHA-256 Chain"],
        "sydney_employers": ["Critical Infrastructure Compliance", "InfoSec", "NSW Utilities"],
        "endpoints": [
            "POST /api/v1/p09/ledger/append",
            "GET /api/v1/p09/ledger/verify",
            "POST /api/v1/p09/soci/classify",
        ],
    },
    {
        "id": "p10",
        "number": "10",
        "slug": "guarded-ai-ot-copilot",
        "folder": "projects/10-guarded-ai-ot-copilot",
        "title": "Guarded AI OT Operations Copilot (Read-Only + Evals)",
        "summary": (
            "Cost-controlled read-only AI Ops Copilot featuring real Gemini/OpenAI/Azure "
            "adapters, zero-spend internal sample inference, OWASP guardrails, and CI evals."
        ),
        "status": "live",
        "prefix": "/api/v1/p10",
        "domain_tags": ["AI Security", "NSW Grid", "Data Center"],
        "standards": ["OWASP Agentic Top 10 (2026)", "Read-Only Tools", "CI Red-Team Eval"],
        "sydney_employers": ["AI Energy Platforms", "Data Center Ops", "Enterprise Architects"],
        "endpoints": [
            "POST /api/v1/ai/ask",
            "POST /api/v1/p10/copilot/ask",
            "GET /api/v1/ai/status",
            "GET /api/v1/p10/eval/summary",
        ],
    },
]


def get_catalog_payload(service_name: str, version: str) -> dict[str, Any]:
    live_count = sum(1 for item in PROJECT_CATALOG if item["status"] == "live")
    return {
        "service": service_name,
        "version": version,
        "total_projects": len(PROJECT_CATALOG),
        "live_count": live_count,
        "planned_count": len(PROJECT_CATALOG) - live_count,
        "cost_target_usd_month": 0.0,
        "projects": PROJECT_CATALOG,
    }
