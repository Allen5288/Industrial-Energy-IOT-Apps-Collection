# Project 04 — IEC 62443 Purdue Model Zone & Conduit Firewall Lab

**Status:** In progress (Day 1 of 5 — zone/conduit policy engine & rule matcher)
**Standards:** ISA/IEC 62443-3-2 (zones & conduits), Purdue Enterprise
Reference Architecture (Levels 1–4 plus the 3.5 industrial DMZ)
**API prefix (from Day 2):** `/api/v1/p04`

A declarative lab for the segmentation question every OT network
review asks: *which flows may cross between which zones, on which
conduit, and what happens to everything else?* Day 1 builds the
policy itself as pure, tested code — five Purdue zones, the
conduits between adjacent levels, an ordered firewall rule table
with default-deny, a deterministic zone risk score, and
dual-homed host detection. No router yet: the gateway endpoints
land on Day 2, so this project correctly stays Planned in the
root README and catalog until then.

## The model

| Zone | Purdue level | Holds |
| :--- | :---: | :--- |
| `L1_FIELD_OT` | 1 | PLCs, RTUs, protection relays, inverter controllers |
| `L2_CONTROL_SCADA` | 2 | SCADA servers, HMIs, historian collectors |
| `L3_SITE_OPS` | 3 | Site historian, engineering workstation, patch staging |
| `L35_IDMZ` | 3.5 | Jump host, reverse proxy, MQTT broker |
| `L4_CLOUD_IT` | 4 | Cloud analytics, vendor portals, corporate IT |

Levels 0 (physical process) and 5 (enterprise) are folded into
their neighbours: field devices sit in L1, and anything beyond the
site boundary is L4. Conduits exist **only between adjacent
levels** — eight directed conduits in total. There is deliberately
no `L4 -> L3`, `L4 -> L2` or `L4 -> L1` conduit: reaching site OT
from IT/cloud must transit the industrial DMZ, and a flow with no
conduit is denied by construction, not by a rule someone must
remember to write.

## How the matcher decides

`evaluate_packet(flow)` takes a described flow — `src_zone`,
`dst_zone`, `protocol`, `port`, `direction` (who initiates),
`tls_verified` (verified peer identity, mTLS where demanded) —
and returns `ALLOW`/`DENY` with the deciding rule ID, the conduit
crossed (if any), a plain-language reason, the IEC 62443
citation, and warnings. Matching is first-match over an ordered
table, like a real firewall ruleset:

1. **Explicit denies first** — skipping the IDMZ to field/SCADA/
   ops, plaintext HTTP on any conduit, and interactive remote
   access (SSH/RDP) landing on SCADA or field devices.
2. **Narrow allows** — SCADA polling field devices
   (Modbus TCP 502, DNP3 20000, IEC 104 2404 on `L2 -> L1` only),
   field event reporting up, OPC UA/HTTPS between ops and SCADA,
   telemetry publish `L3 -> L35`, brokered `L35 -> L3` access,
   **outbound-only** `L35 -> L4` egress on HTTPS 443 / MQTTS 8883,
   and cloud reaching IDMZ-hosted portals (terminating in the
   IDMZ, going no deeper).
3. **Default deny** — anything else, including the right protocol
   on the wrong port, or an inbound-initiated version of an
   outbound-only flow.

Two behaviours are worth calling out:

- **Fail closed on TLS.** A flow that matches an allow rule
  demanding verified TLS but does not present it is denied citing
  that rule — it does not fall through to a later, weaker rule.
- **Legacy OT protocols are allowed but flagged.** Modbus/DNP3/
  IEC 104 have no authentication or encryption; the protection is
  that only L2 may originate them towards L1. The decision carries
  a warning saying so, rather than pretending the flow is safe.

Worked examples (all pinned by tests):

| Flow | Verdict | Rule |
| :--- | :--- | :--- |
| `L4 -> L1` Modbus TCP 502 | DENY | `DENY-SKIP-IDMZ-TO-FIELD` |
| `L4 -> L3` HTTPS 443, TLS verified | DENY | `DENY-SKIP-IDMZ-TO-OPS` |
| `L35 -> L4` MQTTS 8883, outbound, TLS verified | ALLOW | `ALLOW-IDMZ-CLOUD-EGRESS` |
| `L35 -> L4` HTTPS 443, TLS not verified | DENY | `ALLOW-IDMZ-CLOUD-EGRESS` (fail closed) |
| `L2 -> L1` Modbus TCP 502 | ALLOW + warning | `ALLOW-SCADA-POLL-FIELD` |
| `L2 -> L1` Modbus TCP 1502 | DENY | `DEFAULT-DENY` |
| `L1 -> L2` Modbus TCP 502 | DENY | `DEFAULT-DENY` (field may not initiate control upwards) |

## Risk score and dual-homed hosts

`zone_risk_score(zone, dual_homed_hosts=…, plaintext_flows=…,
denied_attempts=…)` is a deterministic 0–100 teaching heuristic
(base exposure per zone, capped bumps per finding, named factors,
LOW/MEDIUM/HIGH/CRITICAL band). It is not an IEC 62443
security-level (SL) claim. `detect_dual_homed(host_zones)` flags
hosts attached to two zones: adjacent-zone bridges as an unpoliced
path, and non-adjacent spans (e.g. one host in both `L4` and `L2`)
as an outright IDMZ bypass. Day 3 builds the lateral-movement
scenarios on these two checks.

## Run it

```bash
python -m pytest tests/test_p04_purdue_policy.py -q
```

The project folder is numbered, so the tests load `models.py` /
`engine.py` via a synthetic package, the same way the gateway
loader mounts earlier projects. Health probing for the deployed
gateway is `GET /health` only. Cost guardrails are unchanged:
`LLM_PROVIDER=sample`, `AI_ALLOW_LIVE_CALLS=false`, $0/month.

## 5-day plan

- [x] **Day 1** — Zone/conduit policy engine & rule matcher
  (`models.py`, `engine.py`, tests)
- [ ] **Day 2** — FastAPI endpoints (`GET /api/v1/p04/topology`,
  `POST /api/v1/p04/evaluate-packet`, `POST /api/v1/p04/attack-sim`)
  + gateway/catalog wiring
- [ ] **Day 3** — Lateral-movement & bypass-detection tests
- [ ] **Day 4** — Interactive Purdue diagram packet tester in `docs/`
- [ ] **Day 5** — Docs & IEC 62443 mapping, case close

## Honest limits (Day 1)

- This evaluates *described* flows. There is no packet capture, no
  real firewall, and no wire inspection at any stage of the lab.
- `tls_verified` is a caller claim in Day 1; nothing verifies a
  certificate chain here (that is Project 08 territory). Day 3
  tests spoofed claims at the API boundary.
- Intra-zone traffic is allowed, with a warning for legacy control
  protocols; zone-internal micro-segmentation is out of scope.
- The risk score is a heuristic for discussion, not a 62443-3-2
  risk assessment or security-level determination.
- No endpoint exists yet, so there is nothing live to probe for
  Project 04 until the Day 2 router lands.
