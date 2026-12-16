# Project 01 — CSIP-AUS DER Telemetry & DOE Enforcer

> **API Prefix:** `/api/v1/p01` · **Standards:** CSIP-AUS v1.2 (IEEE 2030.5 / TS5573:2025) · **Status:** Complete (Day 5, 2026-12-17) — live on the shared gateway and showcase

Simulates an NSW DNSP Utility Server issuing Dynamic Operating Envelopes (`OpModExpLimW`, `OpModImpLimW`, `OpModGenLimW`) and Emergency Backstop (`0 W` export curtailment) to distributed solar/battery inverters.

## Deterministic Safety & Compliance Rules
1. **160-bit LFDI Verification:** Every telemetry submission must supply a valid 40-character hexadecimal Long Form Device Identifier (truncated SHA-256 of the X.509 device certificate). Invalid LFDIs return HTTP `422`.
2. **Deterministic Export Clamping:** Available net export $\max(0, P_{\text{solar}} + P_{\text{battery}} - P_{\text{load}})$ is clamped strictly by `active_exp_limit_w` (or `0 W` when `emergency_backstop=True`). Zero probabilistic logic is permitted in the clamping path.
3. **Autonomous Comms-Loss Failsafe:** If the DNSP utility heartbeat expires beyond `heartbeat_timeout_sec` (`300s`), the site automatically reverts to `LOCAL_FAILSAFE_EXPORT_CAP` (`1500 W`).

## Endpoints
- `GET /api/v1/p01/status` — Active feeder envelope (`SYD-NW-04`), valid sample LFDI, and recent buffer count.
- `POST /api/v1/p01/site/evaluate` — Validate LFDI and compute deterministic clamped inverter export setpoint.
- `GET /api/v1/p01/site/failsafe-sim?heartbeat_age_sec=420` — Test comms-loss failsafe fallback.
- `POST /api/v1/p01/doe/publish` — Publish a dynamic DNSP envelope (Day 2, below).
- `GET /api/v1/p01/doe/active` — Envelope currently governing a feeder/site.
- `GET /health` — Gateway health probe (use this path on the public Cloud Run URL).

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

## Day 5 — Architecture, compliance map, runbook & case close (2026-12-17)

### How it fits together

```mermaid
flowchart LR
    DNSP[DNSP operator / showcase] -->|POST /doe/publish| Router[router.py<br/>auth + HTTP mapping]
    Site[Site telemetry] -->|POST /site/evaluate| Router
    Router --> Engine[engine.py<br/>deterministic clamp]
    Engine --> Store[(In-memory envelope store<br/>keyed by feeder + site)]
    Engine --> Default[Default envelope<br/>5000 W export]
    Router -->|GET /doe/active, /status| Operator[Operator view<br/>window_status]
    Showcase[GitHub Pages slider] -->|live calls or sandbox mirror| Router
```

The split that matters: `models.py` is the wire contract,
`router.py` only maps HTTP (status codes, publish auth) and
`engine.py` owns every safety decision as pure, testable functions.
Nothing probabilistic sits in the clamping path, and the showcase
preview mirrors the same tighten-only arithmetic so the bar and the
API cannot disagree about which limit governs.

### Compliance map (what is modelled, and the evidence)

This is a faithful model of the CSIP-AUS concepts below, not a
certified CSIP-AUS / IEEE 2030.5 implementation — see Honest limits.

| Concept | Modelled behaviour | Evidence |
| :--- | :--- | :--- |
| LFDI device identity | Exact 40-hex (160-bit) shape checked on telemetry and on publish `MirrorUsagePoint`; anything else is `422` | `tests/test_p01_doe_enforcer.py`, fault-injection LFDI cases |
| `MirrorUsagePoint` / mRID | 32-hex (128-bit) mRID required on publish; deterministic `envelope_id` makes a retry recognisable | `tests/test_p01_doe_publish.py` |
| Dynamic operating envelope | Publish replaces the governing envelope per `(feeder_id, site_id)` immediately; `OpModExpLimW` above `OpModGenLimW` rejected as a config error | `tests/test_p01_doe_publish.py` |
| Emergency Backstop | Published or requested backstop clamps export to `0 W`; a site cannot cancel a published backstop, and expiry does not release it | `tests/test_p01_doe_fault_injection.py` |
| Validity window | Timezone-aware ISO 8601 window; expired publish rejected, outside the window the failsafe cap governs, `window_status` says why | `tests/test_p01_doe_fault_injection.py` |
| Comms-loss failsafe | Heartbeat age `> 300 s` drops to the local `1500 W` cap; exactly `300 s` stays live | `tests/test_p01_doe_enforcer.py`, boundary cases in fault injection |
| Tighten-only site input | Site override can only lower the ceiling (`min(envelope, override)`); inflated requests still clamp | `tests/test_p01_doe_fault_injection.py`, Day 4 UI tests |
| Publish authorisation | Optional `DOE_PUBLISH_API_KEY` (`X-API-Key` or Bearer, constant-time compare); `401` leaves the active envelope untouched | `tests/test_p01_doe_fault_injection.py` |

### Demo walkthrough (local)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
uvicorn gateway.main:app --port 8080
```

1. Health and governing envelope:

   ```bash
   curl localhost:8080/health
   curl localhost:8080/api/v1/p01/status
   curl localhost:8080/api/v1/p01/doe/active
   ```

   Expect the default envelope (`SYD-NW-04` / `NSW-SITE-04`,
   5000 W export) with `window_status: "DEFAULT"` until something
   is published.

2. Clamp a sunny site (8000 W solar, 1000 W load = 7000 W available):

   ```bash
   curl -X POST localhost:8080/api/v1/p01/site/evaluate \
     -H 'Content-Type: application/json' \
     -d '{"lfdi":"A4F19C308E22B710D445018E99C77B1204A8E61F",
          "solar_gen_w":8000,"site_load_w":1000,"battery_power_w":0}'
   ```

   Expect `clamped_export_w: 5000`, `curtailed_w: 2000`,
   `compliance_status: "CLAMPED"` under the default envelope.

3. Publish a tighter envelope for the next hour (set `valid_from`
   to now and `valid_until` an hour later, UTC), then repeat step 2
   and watch the clamp move with no restart:

   ```bash
   curl -X POST localhost:8080/api/v1/p01/doe/publish \
     -H 'Content-Type: application/json' \
     -d '{"feeder_id":"SYD-NW-04","site_id":"NSW-SITE-04",
          "op_mod_exp_lim_w":2000,"op_mod_imp_lim_w":10000,
          "op_mod_gen_lim_w":8000,"emergency_backstop":false,
          "valid_from":"<now, ISO 8601 UTC>",
          "valid_until":"<now + 1h, ISO 8601 UTC>",
          "mirror_usage_point":{
            "lfdi":"A4F19C308E22B710D445018E99C77B1204A8E61F",
            "mrid":"0123456789ABCDEF0123456789ABCDEF"}}'
   curl localhost:8080/api/v1/p01/doe/active
   ```

   Set `emergency_backstop: true` instead and the next evaluation
   curtails to `0 W` (`CURTAILED_BACKSTOP`).

4. Comms loss: `curl 'localhost:8080/api/v1/p01/site/failsafe-sim?heartbeat_age_sec=420'`
   returns `LOCAL_FAILSAFE_EXPORT_CAP` at `1500 W`; `300` stays live,
   `301` failsafes.

The same flow runs from the showcase P01 tab (sliders, presets,
publish, refresh active), with a browser sandbox mirror when the
gateway is cold or unreachable.

### Runbook notes

- **Which limit is governing?** `GET /api/v1/p01/doe/active` —
  read `window_status` first. `EXPIRED_FAILSAFE` /
  `NOT_YET_VALID_FAILSAFE` mean the failsafe cap, not the published
  limit, is in force; publish a fresh in-window envelope to restore
  normal operation.
- **Publish returns `401`:** `DOE_PUBLISH_API_KEY` is set on the
  gateway. Send it as `X-API-Key` or `Authorization: Bearer <key>`.
  The previously active envelope is unchanged by a rejected publish.
  `GET /status` reports `publish_auth_required` so this is visible
  before you try. Leave the variable unset only for the public demo.
- **Publish returns `422`:** malformed LFDI/mRID, naive or inverted
  validity window, already-expired window, or export limit above
  the generation limit. Fix the payload; nothing was stored.
- **After a gateway restart / scale-to-zero cold start:** published
  envelopes are gone and the default 5000 W envelope governs
  (`window_status: "DEFAULT"`). That is the safe direction — never
  no limit — but a backstop must be re-published after a restart.
- **Health checks:** probe `GET /health` on the public URL.
- **Cost guardrails stay put:** `LLM_PROVIDER=sample` and
  `AI_ALLOW_LIVE_CALLS=false` are unchanged by this project; P01
  itself makes no external calls at all.

### Latency & cost notes

No benchmark numbers are claimed here because none were measured
for this close-out. Structurally, evaluation is a dictionary lookup
plus a few arithmetic operations with no I/O, database or network
call in the path, so on a warm instance the gateway middleware and
JSON serialisation dominate; on the scale-to-zero deployment the
first request after idle pays the Cloud Run cold start, which is
why the showcase falls back to its sandbox mirror instead of
blocking on it. Cost stays at the collection target: one
scale-to-zero Cloud Run service (`min-instances=0`,
`max-instances=1`), in-memory state, no database, `$0/month` at
demo traffic.

### Honest limits

- JSON model of CSIP-AUS concepts, not the IEEE 2030.5 wire
  protocol: no SEP2 XML, no device discovery/registration flow, no
  `DERControl` dispatch to a real inverter.
- LFDI is shape-checked only; there is no X.509 chain verification
  or certificate-derived LFDI comparison (that is Project 08's job).
- Envelope store and recent-evaluation buffer are in-memory and
  per-instance: not durable, not shared, reset on restart.
- `evaluate` clamps export only. Import and generation limits are
  validated and stored on publish, but no import/gen setpoint is
  computed yet.
- Heartbeat failsafe is simulated from a supplied age, not driven
  by real utility-server polling.
- Publish auth is a single shared key and optional for the demo;
  production would need per-DNSP credentials and audit logging.

### Close-out

Day 5 also fixes local setup: `pyproject.toml` now lists the
setuptools packages explicitly (`gateway`, `gateway.ai`), because
flat-layout auto-discovery refused the repo root (`gateway/`,
`projects/`, `docs/`, `infra/`, `tests/` side by side) and broke
`pip install -e ".[dev]"`. Numbered `projects/` folders stay
disk-loaded by `gateway/loader.py`, exactly as in the container.

Project 01 is complete: deterministic clamping, dynamic publish,
fault-injection hardening and the interactive visualizer are live,
and `PROGRESS.md` moves the active step to Project 02 Day 1.

## 5-Day Completion Plan
- [x] **Day 1 (Baseline):** LFDI validation + deterministic DOE clamping engine (`engine.py`)
- [x] **Day 2:** Add `POST /api/v1/p01/doe/publish` dynamic DNSP envelope store & `MirrorUsagePoint` validation
- [x] **Day 3:** Adversarial fault-injection tests (expired heartbeat transitions, malformed LFDIs, negative net load), publish API-key auth, validity-window expiry to failsafe
- [x] **Day 4:** Enhance `docs/` interactive NSW DOE slider & clamp visualizer
- [x] **Day 5:** Architecture diagram, compliance map, runbook, latency/cost notes, and mark Project 01 complete in `PROGRESS.md`
