# Project 01 — CSIP-AUS DER Telemetry & DOE Enforcer

> **API Prefix:** `/api/v1/p01` · **Standards:** CSIP-AUS v1.2 (IEEE 2030.5 / TS5573:2025) · **Status:** Live Stub (PR #1)

Simulates an NSW DNSP Utility Server issuing Dynamic Operating Envelopes (`OpModExpLimW`, `OpModImpLimW`, `OpModGenLimW`) and Emergency Backstop (`0 W` export curtailment) to distributed solar/battery inverters.

## Deterministic Safety & Compliance Rules
1. **160-bit LFDI Verification:** Every telemetry submission must supply a valid 40-character hexadecimal Long Form Device Identifier (truncated SHA-256 of the X.509 device certificate). Invalid LFDIs return HTTP `422`.
2. **Deterministic Export Clamping:** Available net export $\max(0, P_{\text{solar}} + P_{\text{battery}} - P_{\text{load}})$ is clamped strictly by `active_exp_limit_w` (or `0 W` when `emergency_backstop=True`). Zero probabilistic AI logic is permitted in the clamping path.
3. **Autonomous Comms-Loss Failsafe:** If the DNSP utility heartbeat expires beyond `heartbeat_timeout_sec` (`300s`), the site automatically reverts to `LOCAL_FAILSAFE_EXPORT_CAP` (`1500 W`).

## Endpoints (PR #1 Stub)
- `GET /api/v1/p01/status` — Active feeder envelope (`SYD-NW-04`), valid sample LFDI, and recent buffer count.
- `POST /api/v1/p01/site/evaluate` — Validate LFDI and compute deterministic clamped inverter export setpoint.
- `GET /api/v1/p01/site/failsafe-sim?heartbeat_age_sec=420` — Test comms-loss failsafe fallback.

## Muse 5-Day Completion Plan
- [x] **Day 1 (Baseline):** LFDI validation + deterministic DOE clamping engine (`engine.py`)
- [ ] **Day 2:** Add `POST /api/v1/p01/doe/publish` dynamic DNSP envelope store & `MirrorUsagePoint` validation
- [ ] **Day 3:** Adversarial fault-injection tests (expired heartbeat transitions, malformed LFDIs, negative net load)
- [ ] **Day 4:** Enhance `docs/` interactive NSW DOE slider & clamp visualizer
- [ ] **Day 5:** Architecture diagram, latency/cost notes, and mark Project 01 complete in `PROGRESS.md`
