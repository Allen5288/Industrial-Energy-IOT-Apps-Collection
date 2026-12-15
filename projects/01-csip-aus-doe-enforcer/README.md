# Project 01 — CSIP-AUS DER Telemetry & DOE Enforcer

> **API Prefix:** `/api/v1/p01` · **Standards:** CSIP-AUS v1.2 (IEEE 2030.5 / TS5573:2025) · **Status:** Day 3 — security & fault injection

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
durable. Day 3 below adds publish authentication and validity-window
expiry enforcement.

## Day 3 — Security & adversarial fault injection (2026-12-15)

Day 2 made the envelope dynamic; Day 3 tries to break it. The
invariant across `tests/test_p01_doe_fault_injection.py` is that a
fault may tighten the limit or reject the request, but it may never
loosen it:

- **Publish authentication:** when `DOE_PUBLISH_API_KEY` is set,
  `POST /doe/publish` requires it as `X-API-Key` or
  `Authorization: Bearer <key>` (constant-time comparison), returns
  `401` otherwise, and a rejected publish leaves the active
  envelope untouched. When the variable is unset the endpoint stays
  open so the public showcase demo works, and `GET /status` reports
  `publish_auth_required` so that trade-off is visible, not silent.
  Set the variable in the Cloud Run environment / Secret Manager to
  enforce it on the live gateway.
- **Validity-window enforcement:** publishing an already-expired
  envelope is rejected (`422`), so a replayed stale envelope cannot
  resurrect an old limit. Inside its window a published envelope
  governs; before it opens or after it expires the site drops to
  that envelope's local failsafe cap (default 1500 W) instead of
  relaxing back to the 5000 W default, and an expired Emergency
  Backstop stays at 0 W. `GET /doe/active` now reports
  `window_status` (`DEFAULT` / `ACTIVE` /
  `NOT_YET_VALID_FAILSAFE` / `EXPIRED_FAILSAFE`) so an operator can
  see which limit is actually governing and why. A future-dated
  publish supersedes immediately and failsafes until its window
  opens, so pre-publishing can only tighten.
- **A site cannot raise its own limit:** `override_doe_exp_lim_w` in
  telemetry may only tighten the published envelope
  (`min(envelope, override)`), an inflated `requested_export_w`
  still clamps, and `emergency_backstop: false` cannot cancel a
  published backstop.
- **Fault cases:** malformed LFDIs (39/41 chars, non-hex, embedded
  space, empty, `0x`-prefixed; lowercase hex stays valid), negative
  net load and hard battery charging flooring export at 0 W,
  negative solar/load rejected, and the exact heartbeat boundary —
  300 s still live, 301 s on the local failsafe cap, nonsense ages
  rejected.

Still in-memory: a gateway restart falls back to the default
envelope. That remains safe (never no limit) rather than durable,
which is the right failure direction for a scale-to-zero demo.

## Day 4 — Interactive DOE Slider & Clamp Visualizer (`docs/`)

The P01 workbench tab is now a live demo, not just a form:

- **Sliders** for solar generation, site load, battery power, and
  the DNSP DOE export limit, two-way synced with the numeric inputs.
- **Clamp visualizer:** exported vs curtailed segments with an
  effective-limit marker, updating on every drag. The preview is a
  pure function mirroring `engine.evaluate_site()` — including the
  Day 3 rule that the slider (a site-supplied override) may only
  tighten the published ceiling, never relax it — so what the bar
  shows is what `POST /site/evaluate` will confirm.
- **Scenario presets:** midday solar peak, evening load, battery
  discharge, comms-loss failsafe (1500 W cap), emergency backstop.
- **Publish from the page:** "Publish Slider Limit as DNSP
  Envelope (1 h)" calls `POST /doe/publish` with a
  `MirrorUsagePoint` block and moves the published ceiling the
  slider tightens against; "Refresh Active Envelope" reads
  `GET /doe/active` and shows the governing limit + `window_status`.
  A `401` (publish API key configured on the gateway) is surfaced
  as the Day 3 guard working, with the ceiling left unchanged.
  Browser Sandbox mode mirrors publish/active/evaluate locally with
  the same tighten-only semantics, so the demo works offline.
- Gateway health probing uses `GET /health`.

## 5-Day Completion Plan
- [x] **Day 1 (Baseline):** LFDI validation + deterministic DOE clamping engine (`engine.py`)
- [x] **Day 2:** Add `POST /api/v1/p01/doe/publish` dynamic DNSP envelope store & `MirrorUsagePoint` validation
- [x] **Day 3:** Adversarial fault-injection tests (expired heartbeat transitions, malformed LFDIs, negative net load), publish API-key auth, validity-window expiry to failsafe
- [x] **Day 4:** Enhance `docs/` interactive NSW DOE slider & clamp visualizer
- [ ] **Day 5:** Architecture diagram, latency/cost notes, and mark Project 01 complete in `PROGRESS.md`
