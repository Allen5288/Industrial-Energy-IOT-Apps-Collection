# Project 04 — IEC 62443 Purdue Model Zone & Conduit Firewall Lab

**Status:** Complete (Day 5 of 5, closed 2027-01-01 — zone/conduit
policy engine, FastAPI endpoints under `/api/v1/p04`, exhaustive
bypass tests, interactive Purdue diagram packet tester in `docs/`,
and this architecture / IEC 62443 mapping / runbook close-out)
**Standards:** ISA/IEC 62443-3-2 (zones & conduits), Purdue Enterprise
Reference Architecture (Levels 1–4 plus the 3.5 industrial DMZ)
**API prefix:** `/api/v1/p04` (live on the shared gateway)

A declarative lab for the segmentation question every OT network
review asks: *which flows may cross between which zones, on which
conduit, and what happens to everything else?* Day 1 builds the
policy itself as pure, tested code — five Purdue zones, the
conduits between adjacent levels, an ordered firewall rule table
with default-deny, a deterministic zone risk score, and
dual-homed host detection. Day 2 mounts that engine on the shared
gateway, so the project is now Live in the root README and
catalog. Day 3 attacks that boundary adversarially (below), Day 4
puts the policy on the showcase page as an interactive Purdue
diagram packet tester, and Day 5 closes the case with the
architecture, mapping and runbook notes below.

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

## Endpoints (Day 2)

| Endpoint | What it does |
| :--- | :--- |
| `GET /api/v1/p04/status` | Project, zone IDs, conduit/rule counts, scenario names, endpoint list |
| `GET /api/v1/p04/topology` | Five zones, eight adjacent-only conduits, the ordered rule table, `default_verdict: DENY`, baseline zone risk scores |
| `POST /api/v1/p04/evaluate-packet` | Judge one described flow; echoes the flow beside the decision |
| `POST /api/v1/p04/attack-sim` | Run a named four-step lateral-movement scenario |

A well-formed flow always gets **200** with an `ALLOW` or `DENY`
decision — a deny is an answer with a rule citation, not an HTTP
error. A malformed body (unknown zone or protocol, port outside
1–65535, unknown field) is a **422**. `direction` defaults to
`outbound` and `tls_verified` to `false`, so the safe reading is
the default: an IDMZ-to-cloud HTTPS flow that forgets to claim
verified TLS is denied, fail closed, citing
`ALLOW-IDMZ-CLOUD-EGRESS`.

```bash
curl -s -X POST "$GATEWAY/api/v1/p04/evaluate-packet" \
  -H 'Content-Type: application/json' \
  -d '{"src_zone":"L4_CLOUD_IT","dst_zone":"L1_FIELD_OT",
       "protocol":"modbus_tcp","port":502}'
# -> decision.verdict DENY, rule DENY-SKIP-IDMZ-TO-FIELD,
#    conduit_id null (no such conduit exists)
```

`POST /attack-sim` takes `{"scenario": "cloud_to_plc"}` (the
default) or `{"scenario": "vendor_remote_access"}`; an unknown
name is a 422. Each scenario is four described flows judged by
the same matcher, including one legitimate flow for contrast, and
the response reports `blocked_at_step` (first DENY),
`allowed_steps`/`blocked_steps`, and `chain_reaches_field` —
true only for an *unbroken* run of ALLOWs into L1, so an allowed
contrast step after a block (legitimate SCADA polling) cannot be
misread as the attacker reaching the field. In `cloud_to_plc` the
cloud reaches the IDMZ portal, is blocked skipping the IDMZ into
site ops at step 2, and the direct Modbus probe is denied at
step 3, while IDMZ-to-cloud MQTTS egress stays allowed. In
`vendor_remote_access` the brokered jump-host session into site
ops is allowed, then interactive RDP onto SCADA and SSH onto a
field device are both denied.

The router is stateless — the policy is declarative, so every
answer is a pure function of the request and a cold start changes
nothing.

## Bypass tests (Day 3)

`tests/test_p04_bypass.py` treats the policy as an attacker
would. The load-bearing test is exhaustive: all 5x5 zone pairs
x 11 protocols x 14 ports (every rule port plus classic bypass
ports) x both directions x both TLS claims — 15,400 described
flows — must match an explicit 15-tuple cross-zone allow-list
exactly. A non-adjacent pair denies with no conduit whatever it
carries, plaintext HTTP and interactive remote access to SCADA/
field always deny, and a future rule edit that quietly widens a
conduit fails this test before it ships.

Named cases sit on top of the matrix: inbound-initiated and
reversed versions of every legitimate flow, DNS/syslog
exfiltration channels out of OT, an IDMZ host reaching past site
ops, site ops reaching past SCADA to the field, spoofed
source-zone claims (only claiming SCADA makes Modbus to L1
allowable, warning attached), TLS claims that rescue nothing,
dual-homed bridges including a three-zone IDMZ-straddling span,
and capped risk-score bumps under finding floods.

Malformed packets at the API boundary are 422, never coerced:
`port` and `tls_verified` are strict-typed in `models.py`, so
`"443"`, `443.0`, `true` as a port, `"true"` or `1` as a TLS
claim, wrong-case zone/protocol/direction values, nulls, and
smuggled extra fields such as `authenticated_as` are all
rejected instead of being normalised into an ALLOW.

## Showcase packet tester (Day 4 of 5)

The `docs/` workbench gains a **P04: Purdue Firewall Lab** tab.
The right-hand diagram draws the five zones top-down (L4 cloud/IT
to L1 field OT) with the conduit descriptions between adjacent
levels and the baseline zone risk from `GET /api/v1/p04/topology`;
the L3.5 IDMZ is drawn dashed as the only bridge. The tester
describes one flow — source/destination zone, protocol, port,
who initiates, verified-TLS claim — and posts it to
`POST /api/v1/p04/evaluate-packet`, highlighting the source zone
and colouring the destination by verdict, with the deciding rule
and conduit (or "none — no such conduit") beside the diagram.
Presets cover the teaching cases: cloud-to-PLC Modbus denied,
IDMZ MQTTS egress allowed, the same egress without verified TLS
denied fail-closed, SCADA polling allowed with its legacy-protocol
warning, vendor RDP onto SCADA denied, and plaintext HTTP denied.
Two buttons run `POST /api/v1/p04/attack-sim` for
`cloud_to_plc` and `vendor_remote_access` and list each step's
verdict and rule.

Offline, the Browser Sandbox mirrors the policy in the tab: the
same zones, conduits, ordered rule table with exact
(protocol, port) pairs, TLS fail-closed behaviour, warnings and
attack scenarios, so a sandbox decision is the decision the
gateway would give for the same described flow. A gateway 422
(malformed packet description) is shown as-is and never replaced
by a sandbox decision. `tests/test_p04_showcase_ui.py` pins the
tab wiring, the endpoints called, and the sandbox mirror anchors.

## Risk score and dual-homed hosts

`zone_risk_score(zone, dual_homed_hosts=…, plaintext_flows=…,
denied_attempts=…)` is a deterministic 0–100 teaching heuristic
(base exposure per zone, capped bumps per finding, named factors,
LOW/MEDIUM/HIGH/CRITICAL band). It is not an IEC 62443
security-level (SL) claim. `detect_dual_homed(host_zones)` flags
hosts attached to two zones: adjacent-zone bridges as an unpoliced
path, and non-adjacent spans (e.g. one host in both `L4` and `L2`)
as an outright IDMZ bypass.

## Day 5 — architecture, IEC 62443 mapping, runbook & case close (2027-01-01)

### How it fits together

```text
docs/ P04 tab (live-first, Browser Sandbox fallback)
        |  GET topology / POST evaluate-packet / attack-sim
gateway/ (shared FastAPI, catalog p04 live, GET /health)
        |
projects/04-iec62443-purdue-firewall-lab/router.py
        |-- engine.py  zones, conduits, ordered rules, risk score
        `-- models.py  strict described-flow / response contracts
```

The router is stateless and the policy is declarative: every
decision is a pure function of the described flow, so a cold
start, a second instance or the offline sandbox mirror all give
the same answer for the same flow, and only the live gateway answer
is authoritative; a gateway 422 is shown as-is in the showcase
and never replaced by a sandbox decision.

### Endpoints (complete surface)

- `GET /api/v1/p04/status` — zones, conduit/rule counts,
  scenario names, endpoint list.
- `GET /api/v1/p04/topology` — five zones, eight adjacent-only
  conduits, the ordered rule table, `default_verdict: DENY`,
  baseline zone risk scores.
- `POST /api/v1/p04/evaluate-packet` — judge one described flow;
  `ALLOW` and `DENY` are both HTTP 200 with the deciding rule,
  conduit (or none), reason, citation and warnings; a malformed
  body is 422 and is never coerced.
- `POST /api/v1/p04/attack-sim` — run `cloud_to_plc` (default)
  or `vendor_remote_access`; reports `blocked_at_step`,
  allowed/blocked steps and `chain_reaches_field`.
- Gateway health probing is `GET /health`.

### Benchmark notes (measured shape, no invented timings)

No latency figures are claimed for this project: the matcher is
deterministic in-process table lookup over described flows, and
the honest measurable facts are the sizes and bounds the tests
pin. The policy is 5 zones and 8 directed adjacent-only
conduits, decided by an ordered rule table ending in
`DEFAULT-DENY`. The Day 3 exhaustive matrix judges 15,400
described flows (5x5 zone pairs x 11 protocols x 14 ports x
both directions x both TLS claims) against an explicit 15-tuple
cross-zone allow-list, so the only cross-zone flows that can
ever allow are those 15 tuples. Each attack scenario is four
described flows. Anyone needing throughput numbers should
measure on their own hardware against a real firewall ruleset; a
described-flow matcher timing would not transfer.

### Demo walkthrough (local)

```bash
pip install -e ".[dev]"
uvicorn gateway.main:app --port 8080
curl localhost:8080/health
curl localhost:8080/api/v1/p04/topology
# Cloud straight to a PLC: DENY, DENY-SKIP-IDMZ-TO-FIELD, no conduit.
curl -X POST localhost:8080/api/v1/p04/evaluate-packet \
  -H 'content-type: application/json' \
  -d '{"src_zone":"L4_CLOUD_IT","dst_zone":"L1_FIELD_OT",
       "protocol":"modbus_tcp","port":502}'
# The legitimate path out: IDMZ MQTTS egress, outbound, TLS verified.
curl -X POST localhost:8080/api/v1/p04/evaluate-packet \
  -H 'content-type: application/json' \
  -d '{"src_zone":"L35_IDMZ","dst_zone":"L4_CLOUD_IT",
       "protocol":"mqtts","port":8883,"direction":"outbound",
       "tls_verified":true}'
curl -X POST localhost:8080/api/v1/p04/attack-sim \
  -H 'content-type: application/json' -d '{"scenario":"cloud_to_plc"}'
```

Or open the Pages showcase P04 tab and use the presets:
cloud-to-PLC Modbus denied, IDMZ MQTTS egress allowed, the same
egress without verified TLS denied fail-closed, SCADA polling
allowed with its legacy-protocol warning, vendor RDP onto SCADA
denied, plaintext HTTP denied, then both attack scenarios.

### Runbook notes

- **A flow was denied:** read the deciding rule ID and citation
  in the decision. `DENY-SKIP-IDMZ-*` means there is no conduit
  at all — route via the IDMZ; `DEFAULT-DENY` usually means the
  right protocol on the wrong port, the wrong direction, or a
  reversed flow.
- **An expected allow denied citing its own allow rule:** the
  rule demands verified TLS and the flow did not claim it. That
  is fail-closed by design; fix the TLS claim at the source,
  never by adding a weaker rule below it.
- **422 instead of a decision:** the packet description was
  malformed (unknown/wrong-case zone or protocol, port outside
  1–65535 or not a strict integer, non-boolean TLS claim, extra
  fields). Nothing was judged; correct the description.
- **A host shows up in two zones:** treat a non-adjacent span as
  an IDMZ bypass until proven otherwise; an adjacent bridge is
  still an unpoliced path around the conduit rules.
- **Health check:** probe `GET /health` on the gateway, then
  `GET /api/v1/p04/status` for the project surface. State is
  stateless, so a restart changes no decision.

### Compliance / modelling map

| Claim | Where it is modelled | Limit |
| :--- | :--- | :--- |
| ISA/IEC 62443-3-2 zones & conduits | 5 zones, 8 adjacent-only conduits, ordered rules in `engine.py` | Teaching model of one site shape; not a 62443 risk assessment, and not certified |
| IDMZ as the only IT/OT bridge | No `L4 -> L3/L2/L1` conduit exists; skip-IDMZ flows deny with no conduit | Described flows only; a real network must enforce this in firewalls and routing |
| Least-privilege conduits, default deny | Narrow (protocol, port, direction) allows, `DEFAULT-DENY` last, 15-tuple allow-list pinned by 15,400-flow matrix | Rule set is illustrative, not a site firewall policy |
| Verified identity on egress | `tls_verified` demanded on IDMZ egress, fail closed without it | Caller claim only; certificate verification is Project 08 territory |
| Legacy OT protocol exposure named | Modbus/DNP3/IEC 104 allowed `L2 -> L1` only, always with an unauthenticated-protocol warning | No authentication or encryption is added to those protocols |
| Zone risk discussion | Deterministic 0–100 heuristic with capped, named factors | Not an IEC 62443 security-level (SL) determination |
| $0/month guardrails | `LLM_PROVIDER=sample`, `AI_ALLOW_LIVE_CALLS=false` | No model or network call in this project at all |

### Latency & cost notes

Scale-to-zero gateway, static Pages showcase, stateless router:
the project adds no always-on resource and no external call, so
it stays inside the collection's $0/month target with
`LLM_PROVIDER=sample` and `AI_ALLOW_LIVE_CALLS=false` untouched
and no cost-cap changes. Cold-start latency is the shared
gateway's, not this project's; the sandbox tab covers the demo
while the gateway wakes.

### Close-out

Project 04 is complete: Days 1–5 shipped (policy engine,
endpoints, bypass tests, Purdue packet tester, this close-out),
the catalog lists p04 live, and `PROGRESS.md` moves the Active
Next Step to **Project 05 — Day 1**. Follow-on work, if ever
picked up, would be identity-bound flows (Project 08 mTLS),
intra-zone micro-segmentation, a real firewall ruleset export,
and packet capture against a lab network — none of it claimed
by this case.

## Run it

```bash
python -m pytest tests/test_p04_purdue_policy.py tests/test_p04_router.py tests/test_p04_bypass.py tests/test_p04_showcase_ui.py tests/test_p04_docs_close.py -q
ruff check .
python -m gateway.ai.eval_suite --strict
```

The project folder is numbered, so the tests load `models.py` /
`engine.py` via a synthetic package, the same way the gateway
loader mounts earlier projects. Health probing for the deployed
gateway is `GET /health` only. Cost guardrails are unchanged:
`LLM_PROVIDER=sample`, `AI_ALLOW_LIVE_CALLS=false`, $0/month.

## 5-day plan

- [x] **Day 1** — Zone/conduit policy engine & rule matcher
  (`models.py`, `engine.py`, tests)
- [x] **Day 2** — FastAPI endpoints (`GET /api/v1/p04/topology`,
  `POST /api/v1/p04/evaluate-packet`, `POST /api/v1/p04/attack-sim`)
  + gateway/catalog wiring
- [x] **Day 3** — Lateral-movement & bypass-detection tests
  (`tests/test_p04_bypass.py`, strict packet typing in `models.py`)
- [x] **Day 4** — Interactive Purdue diagram packet tester in `docs/`
- [x] **Day 5** — Docs & IEC 62443 mapping, case close
  (this section; Project 04 complete)

## Honest limits (final)

- This evaluates *described* flows. There is no packet capture, no
  real firewall, and no wire inspection at any stage of the lab.
- `tls_verified` and `src_zone` are caller claims; nothing
  verifies a certificate chain or binds a flow to a real host
  identity here (that is Project 08 territory). The Day 3 tests
  pin exactly what a spoofed claim can and cannot buy: claiming
  to be SCADA is the only way Modbus reaches L1, and it always
  carries the unauthenticated-protocol warning.
- Intra-zone traffic is allowed, with a warning for legacy control
  protocols; zone-internal micro-segmentation is out of scope.
- The risk score is a heuristic for discussion, not a 62443-3-2
  risk assessment or security-level determination.
- The endpoints have no authentication and need none for
  described-flow simulation, but they must never be wired to a
  real firewall or plant network as a control path.
- Attack scenarios are fixed teaching chains, not a penetration
  test; the exhaustive matrix proves the *policy table* admits
  only the 15 allow-listed tuples, not that a real network
  implements this table.
- **The sandbox is a mirror, not the engine.** The Browser Sandbox
  copy of the zones, conduits and rules in `docs/app.js` is
  hand-maintained against `engine.py`; guard tests pin the rule
  IDs, (protocol, port) pairs and endpoints, but the live gateway
  remains the source of truth and the UI says which one answered.
