# Project 02 — AEMO NSW1 5-Minute Battery Arbitrage Optimizer

> **API Prefix:** `/api/v1/p02` · **Standards:** AEMO NEM 5-Minute Settlement (5MS), `NSW1` Regional Reference Price · **Status:** Complete (Day 5, 2026-12-22) — live on the shared gateway and showcase

Computes the profit-maximising charge/discharge schedule for a
battery trading against NSW1 spot prices, exactly, as a linear
program solved with HiGHS (`scipy.optimize.linprog`). The default
battery is a residential 13.5 kWh / 5 kW unit; a 200 kWh / 100 kW
commercial unit is the same model with different `BatteryConfig`
values.

## Day 1 — Linear program formulation + NSW1 sample datasets (2026-12-18)

### The formulation

Decision variables per interval `t`: `charge_kw[t]`,
`discharge_kw[t]`, and `soc_kwh[t]` (stored energy at interval end).

- **Objective:** maximise spot revenue − spot charge cost −
  degradation, where degradation is charged per kWh of
  charge+discharge throughput (default $0.05/kWh). A spread thinner
  than the wear cost is correctly sat out — see
  `test_degradation_cost_can_veto_a_thin_spread`.
- **SoC dynamics:** `soc[t] = soc[t-1] + eta_c·dt·charge[t] −
  dt/eta_d·discharge[t]`, with separate charge/discharge
  efficiencies (default 0.95 each, ~90% round trip).
- **Usable window:** SoC stays inside 10%–95% of nameplate by
  default, not the full range.
- **Power limits:** charge/discharge capped independently.
- **DOE ceiling:** an optional hard export limit
  (`doe_export_limit_kw`) caps discharge power — the Project 01
  dynamic operating envelope, treated as a constraint the optimiser
  plans under, never through.
- **Terminal SoC:** by default the horizon must end at or above the
  starting SoC, so profit is never flattered by draining energy
  that was never paid for. An explicit `min_final_soc_fraction`
  floor can bind harder; an unreachable floor is reported as
  infeasible rather than silently relaxed.

There is deliberately no binary charge/discharge selector (that
would make it a MILP). With efficiency below 100% and non-negative
degradation cost, simultaneous charge and discharge only burns
energy and wear budget, so an optimal LP solution never does it
outside degenerate zero-price corners where either choice earns
the same. The normal-day test asserts exactly that.

Prices are AUD/MWh, the unit AEMO publishes for NSW1, converted to
AUD/kWh inside the objective. A day at 5-minute settlement is 288
intervals; 48 half-hour values work with `interval_minutes=30`.

### Bundled scenarios (`engine.list_scenarios()`)

Illustrative deterministic profiles, not recorded market data —
each built from a half-hourly shape expanded to 288 five-minute
intervals:

| Scenario | Shape | What it proves |
| :--- | :--- | :--- |
| `normal_day` | Midday solar dip ~$40/MWh, evening peak ~$520/MWh | Everyday arbitrage against the solar duck curve |
| `evening_peak_spike` | Normal day + 17:30–19:30 scarcity spike to $15,000/MWh | Holding charge back for the spike beats selling into the afternoon ramp |
| `negative_midday` | Normal day with 10:00–14:00 at −$45/MWh | The battery is paid to charge under excess rooftop solar |

### Files

- `models.py` — `BatteryConfig`, `OptimizeRequest`,
  `OptimizeResult`, `PriceScenario` contracts and validation
  (SoC window consistency, price sanity band).
- `engine.py` — scenario datasets, `optimize()` (the LP),
  `optimize_scenario()` convenience wrapper.
- `tests/test_p02_battery_optimizer.py` — hand-checked arbitrage
  arithmetic, degradation veto, negative prices, DOE ceiling,
  physical-limit sweep over the full 288-interval normal day,
  spike-vs-normal margin, infeasible terminal SoC, input
  validation. The numbered folder is loaded the same way
  `gateway/loader.py` loads Project 01.

### Honest limits (Day 1)

- Perfect foresight: the optimiser sees the whole day's prices up
  front. Real dispatch works from forecasts and re-optimises as
  prices firm up; forecast error is out of scope for this case.
- Energy arbitrage only: no FCAS revenue, no network tariffs or
  retail margin, no solar self-consumption value — spot price is
  the only signal.
- Degradation is a flat $/kWh-throughput assumption, not a
  cycle-depth or calendar-ageing model.
- ~~No endpoint yet~~ — closed Day 2 (below). Health probing
  stays `GET /health`.
- Cost guardrails unchanged: this project makes no external calls;
  `LLM_PROVIDER=sample` and `AI_ALLOW_LIVE_CALLS=false` are
  untouched.

## Day 2 — API router + gateway wiring (2026-12-19)

`router.py` mounts the Day 1 LP on the shared gateway the same way
Project 01 is wired: `gateway/loader.py` loads the numbered folder
and `gateway/main.py` includes the router, so one scale-to-zero
Cloud Run service serves both projects. The catalog
(`/api/v1/catalog`, plus the `docs/` sandbox fallback) now lists
Project 02 as live with its endpoints, and `/readyz` reports it in
`active_modules`.

| Endpoint | What it does |
| :--- | :--- |
| `GET /api/v1/p02/status` | Region, solver, bundled scenario names, endpoint list |
| `GET /api/v1/p02/scenarios` | Bundled profiles summarised — shape + price range, no 288-price series |
| `GET /api/v1/p02/scenarios/{name}` | One full 5-minute price series (`404` for an unknown name) |
| `POST /api/v1/p02/optimize` | Optimise a caller-supplied price series; returns schedule + AUD breakdown |
| `POST /api/v1/p02/optimize/scenario` | Optimise a bundled scenario by name (default `normal_day`), same battery/degradation/DOE knobs |

Error semantics are deliberate: validation failures (empty series,
price outside the sanity band, inconsistent SoC window) are `422`
from the pydantic contracts; an unknown scenario name is `404`; a
well-formed but infeasible request (e.g. an unreachable
terminal-SoC floor) is `422` with the solver's reason — never a
silently relaxed schedule. The DOE export ceiling stays a hard
constraint in every interval, exactly as in the Day 1 engine.

Example — spike day under a 2 kW DNSP envelope:

```bash
curl -X POST "$GATEWAY/api/v1/p02/optimize/scenario" \
  -H 'Content-Type: application/json' \
  -d '{"scenario": "evening_peak_spike", "doe_export_limit_kw": 2.0}'
```

### Files (Day 2)

- `router.py` — the five endpoints above; thin HTTP layer over
  `engine.py`, no optimisation logic of its own.
- `models.py` — adds `PriceScenarioSummary` and
  `ScenarioOptimizeRequest` contracts.
- `engine.py` — `optimize_scenario()` now also forwards the
  terminal-SoC options (backwards compatible).
- `gateway/main.py`, `gateway/catalog.py`, `docs/app.js` — p02
  router mounted, catalog/sandbox fallback marked live.
- `tests/test_p02_router.py` — status/listing/detail, hand-checked
  arbitrage through HTTP, scenario + DOE ceiling, 404/422 paths,
  catalog/readyz/health wiring. `tests/test_gateway.py` counts
  updated (3 live / 7 planned).

### Honest limits (Day 2)

- Still perfect foresight and spot-only revenue (Day 1 limits
  unchanged); no live AEMO feed — prices are caller-supplied or
  the bundled illustrative profiles.
- No auth on the p02 endpoints: they are read/compute-only and
  change no state, unlike Project 01's DOE publish. The gateway
  middleware (body cap, rate limiter, security headers) still
  applies, and a 288-interval request/response sits well inside it.
  Day 3 makes this explicit in `/status` (below).
- Cost guardrails unchanged: no external calls;
  `LLM_PROVIDER=sample` and `AI_ALLOW_LIVE_CALLS=false` untouched.

## Day 3 — Security & fault hardening (2026-12-20)

Edge cases are treated as faults to contain, never constraints to
relax. The headline find: at **zero degradation cost and a negative
price**, the raw LP optimum charges and discharges in the same
interval, burning the round-trip loss because the battery is paid
more to absorb energy than it pays to dump the loss-adjusted
remainder. No single inverter can do that, so the engine now nets
the simultaneous cycle out of every interval
(`_net_simultaneous_dispatch`): cancelling `x` kW of charge and
`eta_c * eta_d * x` kW of discharge leaves the SoC trajectory
exactly unchanged and zeroes at least one side, and the AUD totals
are recomputed from the netted, physically executable schedule.

Hardening added, each with a fault-injection test in
`tests/test_p02_fault_injection.py`:

| Fault / edge case | Behaviour |
| :--- | :--- |
| Zero degradation + negative price | No simultaneous charge/discharge; a full battery that must end full idles instead of cycling in place for paper profit |
| DOE ceiling `0` kW (emergency backstop) | Zero discharge, idle schedule — not an error, never export through the ceiling |
| DOE quoted above the battery rating | Discharge still capped at the hardware rating; a request cannot raise export. Absurd/negative ceilings are `422` |
| Misspelled or unknown request fields (e.g. `doe_export_limit` without `_kw`) | Rejected `422` (`extra="forbid"` on the request contracts) instead of silently dropped — a mistyped ceiling can never optimise uncapped |
| `NaN` / `inf` prices, battery values, DOE, degradation | Rejected before the solver (`allow_inf_nan=False` + the price sanity band) |
| Price at the sanity-band edges (−$1,000 / $20,000 per MWh) | Accepted as legitimate signals; just outside is `422`. Horizon capped at 288 intervals |
| Zero charge/discharge power | Idle schedule; an unreachable terminal-SoC floor is proven infeasible (`422`), never relaxed |
| High degradation ($10/kWh cap) vs $15,000/MWh spike | Correctly sits the trade out — wear over charge+discharge throughput exceeds the spike revenue |
| Extreme efficiency (50% each way) | Schedule still conserves energy interval by interval under a DOE cap |
| Solver failure (numerical/unbounded) or a schedule failing post-solve verification | `503` with no schedule attached, distinct from caller infeasibility (`422`) |

Two structural changes sit behind the table:

- **Post-solve verification** (`_verify_schedule`): every result is
  re-checked against charge/discharge/DOE caps, the SoC window,
  the terminal floor, one-direction-at-a-time, finiteness, and SoC
  energy conservation before it is returned. A violation is a
  solver fault (`503`), never a clipped or relaxed schedule.
- **Fault semantics consistent with Project 01:** validation and
  infeasibility are `422` and change nothing; unknown scenario
  names (including path-like strings — names are lookup keys,
  never file paths) are `404`. Project 02 is compute-only and
  publishes no envelope, so unlike Project 01's gated
  `POST /doe/publish` there is no control-plane action to protect
  with an API key; `GET /status` now states `state_changing:
  false` and `auth_required: false` explicitly rather than leaving
  it silent.

### Files (Day 3)

- `engine.py` — `InfeasibleDispatchError` (still a `ValueError`)
  vs `SolverFaultError`, simultaneous-cycle netting, post-solve
  verification, solver-status mapping (proven infeasible `422`,
  any other solver failure `503`).
- `models.py` — `extra="forbid"` and finite-number guards on
  `BatteryConfig`, `OptimizeRequest`, `ScenarioOptimizeRequest`;
  DOE ceiling bounded.
- `router.py` — shared fault-to-HTTP mapping, `/status` disclosure
  fields.
- `tests/test_p02_fault_injection.py` — the fault table above as
  executable tests, including direct verification/netting unit
  tests and the `422`-vs-`503` split.

### Honest limits (Day 3)

- The DOE ceiling in a request is the caller's stated envelope.
  The engine enforces it as a hard cap and a request cannot raise
  export above the battery rating, but a caller can also omit it —
  the authoritative published envelope is Project 01's
  `POST /doe/publish`, and wiring p02 to read the active p01
  envelope server-side is future integration work, not claimed
  here.
- Netting removes the impossible simultaneous cycle while
  preserving the solver's SoC trajectory; it does not re-solve a
  MILP with a binary charge/discharge selector, so in contrived
  zero-degradation corners the netted schedule can in principle
  sit below a MILP optimum. It is always physically executable
  and its accounting always matches the reported dispatch.
- Perfect foresight and spot-only revenue limits from Day 1 are
  unchanged.
- Cost guardrails unchanged: no external calls;
  `LLM_PROVIDER=sample` and `AI_ALLOW_LIVE_CALLS=false` untouched,
  no cost-cap changes. Health probing stays `GET /health`.

## Day 4 — Interactive chart + Browser Sandbox (2026-12-21)

The showcase (`docs/`) gains a **P02: NSW1 Battery Optimizer** tab
beside the Project 01 panel, following the same pattern: preset
scenarios, custom inputs, live gateway calls, and a client-side
sandbox when the gateway is unreachable. No gateway code changed —
the tab calls only the existing compute-only endpoints
(`POST /api/v1/p02/optimize` and `/optimize/scenario`).

What the tab does:

- **Presets:** the three bundled scenarios, the spike under a
  2 kW DOE ceiling, an emergency-backstop DOE of 0 kW, a custom
  8-interval price series, and an infeasible terminal-SoC floor
  that demonstrates the 422 path.
- **Custom inputs:** price source (bundled scenario or a pasted
  AUD/MWh series of 1–288 values with its interval length),
  capacity, charge/discharge power, usable SoC window, initial
  SoC, charge/discharge efficiency, degradation cost, DOE export
  ceiling (blank = none), terminal-SoC requirement, and an
  explicit min-final-SoC floor. Defaults match `BatteryConfig`.
- **Client-side validation mirrors `models.py`** (ranges, SoC
  window consistency, initial SoC inside the window, price sanity
  band −$1,000 to $20,000/MWh, degradation cap), so common
  mistakes are caught before a request is sent. The server stays
  authoritative: a gateway `422` (invalid or proven infeasible)
  or `503` (solver fault) is displayed with its detail and is
  **never** silently replaced by a sandbox schedule. Only a
  network-level failure falls back to the sandbox, labelled as
  such.
- **Chart:** spot price (signed square-root scale, so the
  $15,000/MWh spike does not flatten the rest of the day) against
  state of charge, with per-hour charged/discharged energy bars,
  KPI tiles (net profit, charged/discharged kWh, equivalent full
  cycles, final SoC), an aggregated schedule table, and the AUD
  breakdown as JSON (totals only, not 288 schedule rows).

### Browser Sandbox honesty

Offline, the sandbox reproduces the bundled scenario shapes
exactly and dispatches with a deterministic greedy pair-matching
heuristic: candidate charge/discharge trades ranked by profit per
kWh of stored-energy swing, applied subject to power caps, the
SoC window, the DOE ceiling, the terminal floor, degradation
veto, and Day 3 simultaneous-cycle netting. It respects every
physical limit and its accounting matches its schedule, but it is
not the exact LP — sandbox profit can sit below the live HiGHS
optimum, and the panel says so. An unreachable terminal floor is
a sandbox `422`, mirroring the gateway.

### Files (Day 4)

- `docs/index.html` — P02 tab + panel (presets, inputs, KPIs,
  chart, schedule table, console), workbench intro updated.
- `docs/app.js` — scenario/validation/sandbox pure logic, live
  optimize calls with 422/503 handling, SVG chart + table
  rendering, preset wiring; re-runs live once the gateway probe
  connects.
- `docs/styles.css` — chart, table, error-box, and form-control
  styles on the existing theme variables.
- `tests/test_p02_showcase_ui.py` — guards the tab wiring:
  panel/tab ids, existing-endpoint-only calls, 422/503 handling,
  sandbox markers, and health probing staying on `GET /health`.

### Honest limits (Day 4)

- Sandbox dispatch is greedy, not optimal (above); live numbers
  are the exact LP. Perfect-foresight and spot-only limits from
  Day 1 are unchanged, and the DOE ceiling remains caller-stated
  (Day 3 limit).
- The chart aggregates dispatch into hourly buckets (6-hourly for
  horizons over a day); the full 5-minute schedule is in the API
  response, not rendered row by row.
- Cost guardrails unchanged: no external calls added, no gateway
  behaviour change; `LLM_PROVIDER=sample` and
  `AI_ALLOW_LIVE_CALLS=false` untouched, no cost-cap changes.
  Health probing stays `GET /health`.

## Day 5 — Architecture, benchmark notes, runbook & case close (2026-12-22)

### How it fits together

```mermaid
flowchart LR
    Caller[Caller / showcase P02 tab] -->|POST /optimize or /optimize/scenario| Router[router.py<br/>422 / 404 / 503 mapping]
    Router --> Models[models.py<br/>contracts + validation]
    Models --> Engine[engine.py<br/>HiGHS LP + netting + verify]
    Scenarios[(Bundled NSW1 profiles<br/>288 x 5-min)] --> Engine
    Engine --> Result[Schedule + AUD breakdown]
    Showcase[GitHub Pages tab] -->|live calls, or greedy sandbox on network failure| Router
```

The split that matters: `models.py` is the wire contract,
`router.py` only maps HTTP (validation/infeasibility `422`,
unknown scenario `404`, solver fault `503`) and `engine.py` owns
the optimisation as pure, testable functions. The DOE ceiling is
an input constraint here; the authoritative published envelope
lives in Project 01. Nothing probabilistic sits in the dispatch
path, and every schedule is re-verified against the physical
limits before it is returned.

### Endpoints (complete surface)

| Endpoint | What it does |
| :--- | :--- |
| `GET /api/v1/p02/status` | Region, solver, scenario names, endpoints, `state_changing: false`, `auth_required: false` |
| `GET /api/v1/p02/scenarios` | Bundled profiles summarised (shape + price range) |
| `GET /api/v1/p02/scenarios/{name}` | One full 288-interval price series (`404` unknown) |
| `POST /api/v1/p02/optimize` | Caller-supplied prices (1–288 intervals) → schedule + AUD breakdown |
| `POST /api/v1/p02/optimize/scenario` | Bundled scenario by name, same battery/degradation/DOE knobs |
| `GET /health` | Gateway health probe (use this path on the public Cloud Run URL) |

### Benchmark notes (measured, illustrative profiles)

Measured locally against the engine on `main` (Python 3.12,
SciPy 1.11 HiGHS, median of 21 runs, default 13.5 kWh / 5 kW
battery, degradation $0.05/kWh throughput, terminal SoC held at
the starting level). These are deterministic results on the
bundled illustrative profiles, not recorded market outcomes and
not a revenue forecast:

| Case | Net profit | Charged / discharged | Solve time |
| :--- | ---: | ---: | ---: |
| `normal_day` (288 intervals) | $3.17 | 17.76 / 16.03 kWh | ~10 ms |
| `evening_peak_spike` (288) | $87.29 | 17.76 / 16.03 kWh | ~11 ms |
| `negative_midday` (288) | $4.23 | 17.76 / 16.03 kWh | ~10 ms |
| Spike under a 2 kW DOE ceiling | $35.50 | 14.40 / 13.00 kWh | — |
| Spike under a 0 kW backstop | $0.00 | 0 / 0 kWh (idle) | — |
| Flat $50 → $500/MWh, 48 half-hours | $1.96 | 6.39 / 5.77 kWh | ~2 ms |
| Spike, 200 kWh / 100 kW commercial unit | $1,652.34 | 263.16 / 237.50 kWh | — |

Reading the table: the spike day earns ~28x the normal day from
the *same* throughput (1.25 equivalent full cycles) — value sits
in holding charge for scarcity intervals, not in cycling more. A
2 kW DOE ceiling cuts spike profit by ~59% because export power,
not stored energy, becomes the binding constraint; a 0 kW
backstop correctly idles the battery rather than erroring. Solve
time is negligible next to a 5-minute dispatch interval and next
to the gateway's cold start, so no caching or async job layer is
warranted at this scale. Cloud Run timings will differ (shared
1 vCPU, cold start after scale-to-zero); no live-gateway latency
is claimed here.

Sandbox vs LP, restated plainly: the showcase sandbox is a
greedy pair-matching heuristic, not the exact LP. On the bundled
profiles it lands close to the figures above, but that is a
property of these simple shapes — on arbitrary price series its
profit can sit below the HiGHS optimum, and only the live
endpoints return the exact optimum.

### Demo walkthrough (local)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
uvicorn gateway.main:app --port 8080
```

1. Health, status and scenario catalogue:

   ```bash
   curl localhost:8080/health
   curl localhost:8080/api/v1/p02/status
   curl localhost:8080/api/v1/p02/scenarios
   ```

2. Spike day, uncapped then under a 2 kW DNSP envelope — compare
   `net_profit_aud` (~$87.29 vs ~$35.50 on the bundled profile):

   ```bash
   curl -X POST localhost:8080/api/v1/p02/optimize/scenario \
     -H 'Content-Type: application/json' \
     -d '{"scenario": "evening_peak_spike"}'
   curl -X POST localhost:8080/api/v1/p02/optimize/scenario \
     -H 'Content-Type: application/json' \
     -d '{"scenario": "evening_peak_spike", "doe_export_limit_kw": 2.0}'
   ```

3. Caller-supplied prices (half-hourly works too):

   ```bash
   curl -X POST localhost:8080/api/v1/p02/optimize \
     -H 'Content-Type: application/json' \
     -d '{"prices_aud_per_mwh": [40, 40, 520, 520], "interval_minutes": 30}'
   ```

4. Fault paths: an unknown scenario name is `404`; a price
   outside −$1,000..$20,000/MWh, a misspelled field, or an
   unreachable `min_final_soc_fraction` floor is `422` with the
   reason and no schedule attached.

The same flow runs from the showcase P02 tab (presets, custom
inputs, chart), with the greedy browser sandbox when the gateway
is cold or unreachable — and gateway `422`/`503` responses shown
as-is, never masked by a sandbox schedule.

### Runbook notes

- **`422` on optimise:** caller error — validation (price band,
  SoC-window consistency, unknown/misspelled fields, non-finite
  numbers, >288 intervals) or proven infeasibility (terminal
  floor unreachable). Nothing was relaxed; fix the request.
- **`503` on optimise:** solver fault or a schedule that failed
  post-solve verification. No schedule is attached, by design.
  Retry once; if it persists, treat it as a gateway bug, not a
  bad request.
- **`404` on a scenario:** names are lookup keys
  (`normal_day`, `evening_peak_spike`, `negative_midday`), never
  file paths.
- **Profit looks too good:** check the terminal-SoC setting
  first — with `require_terminal_soc` off and no floor, the
  horizon may drain starting energy that was never paid for.
  Then check degradation: at $0/kWh the optimiser cycles on
  spreads a real battery should sit out.
- **Export above expectation:** the DOE ceiling is caller-stated
  on this API. Omitting `doe_export_limit_kw` means uncapped
  (hardware rating still applies); the authoritative envelope
  is Project 01's publish path.
- **Health checks:** probe `GET /health` on the public URL.
- **Cost guardrails stay put:** `LLM_PROVIDER=sample` and
  `AI_ALLOW_LIVE_CALLS=false` are unchanged by this project;
  P02 itself makes no external calls at all.

### Compliance / modelling map

A faithful model of the concepts below, not an AEMO market
participant system — see Honest limits.

| Concept | Modelled behaviour | Evidence |
| :--- | :--- | :--- |
| 5-minute settlement (5MS) | 288 x 5-min intervals per day (48 x 30-min also accepted); prices in AUD/MWh as published for `NSW1` | `tests/test_p02_battery_optimizer.py` |
| NSW1 spot arbitrage | Exact LP: revenue − charge cost − degradation, SoC dynamics with separate efficiencies | Hand-checked arithmetic + physical-limit sweep in the Day 1 tests |
| DNSP DOE ceiling | Hard per-interval export cap; 0 kW backstop idles, ceiling can never raise export above the rating | DOE tests Days 1–3, fault-injection table |
| Negative prices | Paid-to-charge intervals used; simultaneous charge/discharge netted out so dispatch stays physically executable | `tests/test_p02_fault_injection.py` |
| Degradation-aware dispatch | Flat $/kWh-throughput wear cost; thin spreads and even a $15,000/MWh spike are sat out when wear exceeds revenue | Degradation-veto tests Days 1 and 3 |
| Fault semantics | Validation/infeasibility `422`, unknown scenario `404`, solver fault `503`, no silently relaxed schedule | `tests/test_p02_router.py`, fault-injection tests |
| Compute-only surface | No state change, no auth needed, disclosed in `/status`; gateway body cap / rate limiter still apply | Router tests, Day 4 UI guards |

### Latency & cost notes

A 288-interval solve is ~10 ms locally (above), so on a warm
instance JSON serialisation of the 288-row schedule and gateway
middleware dominate; on the scale-to-zero deployment the first
request after idle pays the Cloud Run cold start, which is why
the showcase falls back to its sandbox instead of blocking on
it. Cost stays at the collection target: one scale-to-zero
Cloud Run service (`min-instances=0`, `max-instances=1`), no
database, no external calls, `$0/month` at demo traffic.

### Honest limits (final)

- Perfect foresight on supplied prices; no forecast, no live
  AEMO feed, bundled profiles are illustrative shapes, not
  recorded market data.
- Spot energy arbitrage only: no FCAS, network tariffs, retail
  margin, solar self-consumption value, or market fees.
- Degradation is a flat throughput charge, not a cycle-depth or
  calendar-ageing model; no binary charge/discharge selector
  (netting keeps dispatch executable, a MILP could in contrived
  zero-degradation corners do marginally better).
- DOE ceiling is caller-stated, not read server-side from
  Project 01's active envelope — that wiring is future
  integration work, not claimed here.
- No auth, deliberately: compute-only endpoints that change no
  state. Anything state-changing belongs behind Project 01's
  publish auth pattern.
- Sandbox dispatch is greedy, not optimal (above); live numbers
  are the exact LP.

### Close-out

Project 02 is complete: exact LP formulation, gateway router,
fault-injection hardening and the interactive chart + sandbox
are live, and `PROGRESS.md` moves the active step to Project 03
Day 1 (SunSpec Modbus TCP inverter simulator & edge gateway —
register map and binary/scale-factor codec).


## 5-Day Completion Plan
- [x] **Day 1 (2026-12-18):** Linear program formulation (HiGHS) + bundled NSW1 sample datasets + unit tests
- [x] **Day 2 (2026-12-19):** `GET /api/v1/p02/scenarios` and `POST /api/v1/p02/optimize` endpoints on the gateway + catalog update
- [x] **Day 3 (2026-12-20):** Edge-case tests (negative prices, infeasible DOE, zero- vs high-degradation) and fault handling
- [x] **Day 4 (2026-12-21):** Interactive price vs. SoC/dispatch chart in `docs/` with sandbox fallback
- [x] **Day 5 (2026-12-22):** Architecture diagram, benchmark notes, compliance map, runbook, and mark Project 02 complete in `PROGRESS.md`
