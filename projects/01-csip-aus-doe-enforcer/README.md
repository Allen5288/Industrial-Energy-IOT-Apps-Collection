# Project 01 — CSIP-AUS DER Telemetry & DOE Enforcer

> **API Prefix:** `/api/v1/p01` · **Standards:** CSIP-AUS v1.2 (IEEE 2030.5 / TS5573:2025) · **Status:** Day 2 — dynamic envelope publish

Simulates an NSW DNSP Utility Server issuing Dynamic Operating Envelopes (`OpModExpLimW`, `OpModImpLimW`, `OpModGenLimW`) and Emergency Backstop (`0 W` export curtailment) to distributed solar/battery inverters.

## Deterministic Safety & Compliance Rules
1. **160-bit LFDI Verification:** Every telemetry submission must supply a valid 40-character hexadecimal Long Form Device Identifier (truncated SHA-256 of the X.509 device certificate). Invalid LFDIs return HTTP `422`.
2. **Deterministic Export Clamping:** Available net export $\max(0, P_{\text{solar}} + P_{\text{battery}} - P_{\text{load}})$ is clamped strictly by `active_exp_limit_w` (or `0 W` when `emergency_backstop=True`). Zero probabilistic AI logic is permitted in the clamping path.
3. **Autonomous Comms-Loss Failsafe:** If the DNSP utility heartbeat expires beyond `heartbeat_timeout_sec` (`300s`), the site automatically reverts to `LOCAL_FAILSAFE_EXPORT_CAP` (`1500 W`).

## Endpoints
- `GET /api/v1/p01/status` — Active feeder envelope (`SYD-NW-04`), valid sample LFDI, and recent buffer count.
- `POST /api/v1/p01/site/evaluate` — Validate LFDI and compute deterministic clamped inverter export setpoint.
- `GET /api/v1/p01/site/failsafe-sim?heartbeat_age_sec=420` — Test comms-loss failsafe fallback.
- `POST /api/v1/p01/doe/publish` — Publish a dynamic DNSP envelope (Day 2, below).
- `GET /api/v1/p01/doe/active` — Envelope currently governing a feeder/site.

## Day 2 — Dynamic DNSP envelope publish (2026-12-14)

Day 1 clamped against one hard-coded envelope. A dynamic operating
envelope is only dynamic if the DNSP can change it intraday, so Day 2
adds the publish path: `POST /doe/publish` validates and stores an
envelope per `(feeder_id, site_id)`, and `/site/evaluate`,
`/site/failsafe-sim` and `/status` immediately govern by the
published envelope instead of the default. Publishing again replaces
the previous envelope (`superseded_previous: true`) — that is how a
limit tightens at 6pm and relaxes at 9pm, and an
`emergency_backstop: true` publish curtails export to 0 W from the
next evaluation with no restart.

Validation is the substance. The `MirrorUsagePoint` block must carry
a 40-hex LFDI and a 32-hex (128-bit) mRID, the validity window must
be timezone-aware ISO 8601 with `valid_until` after `valid_from`, and
an export limit above the generation limit is rejected as a DNSP-side
configuration error rather than stored silently. The response carries
a deterministic `envelope_id` (hash of the publish payload), so a DNSP
retry of the same publish is recognisable as a retry.

Honest limits: the store is in-memory, so a gateway restart falls
back to the default 5000 W envelope — safe (never no limit), but not
durable, and there is no authentication on the publish endpoint yet.
Both are Day 3 territory (fault injection and security), along with
expiry enforcement of the validity window.

## 5-Day Completion Plan
- [x] **Day 1 (Baseline):** LFDI validation + deterministic DOE clamping engine (`engine.py`)
- [x] **Day 2:** Add `POST /api/v1/p01/doe/publish` dynamic DNSP envelope store & `MirrorUsagePoint` validation
- [ ] **Day 3:** Adversarial fault-injection tests (expired heartbeat transitions, malformed LFDIs, negative net load)
- [ ] **Day 4:** Enhance `docs/` interactive NSW DOE slider & clamp visualizer
- [ ] **Day 5:** Architecture diagram, latency/cost notes, and mark Project 01 complete in `PROGRESS.md`
