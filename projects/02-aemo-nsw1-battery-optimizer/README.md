# Project 02 — AEMO NSW1 5-Minute Battery Arbitrage Optimizer

> **API Prefix:** `/api/v1/p02` · **Standards:** AEMO NEM 5-Minute Settlement (5MS), `NSW1` Regional Reference Price · **Status:** Day 2 of 5 (2026-12-19) — LP + bundled datasets live on the shared gateway (`/scenarios`, `/optimize`)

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
- Cost guardrails unchanged: no external calls;
  `LLM_PROVIDER=sample` and `AI_ALLOW_LIVE_CALLS=false` untouched.

## 5-Day Completion Plan
- [x] **Day 1 (2026-12-18):** Linear program formulation (HiGHS) + bundled NSW1 sample datasets + unit tests
- [x] **Day 2 (2026-12-19):** `GET /api/v1/p02/scenarios` and `POST /api/v1/p02/optimize` endpoints on the gateway + catalog update
- [ ] **Day 3:** Edge-case tests (negative prices, infeasible DOE, zero- vs high-degradation) and fault handling
- [ ] **Day 4:** Interactive price vs. SoC/dispatch chart in `docs/` with sandbox fallback
- [ ] **Day 5:** Docs, benchmark notes, mark Project 02 complete in `PROGRESS.md`
