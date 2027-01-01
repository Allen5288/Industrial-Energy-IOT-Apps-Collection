# Project 05 — OT Physics-Based Telemetry Anomaly Detector

**Status:** In progress (Day 1 of 5, shipped 2027-01-02 — physics
residual & Z-score detector core; gateway endpoints, attack traces,
precision/recall tests, showcase UI and docs close-out follow on
Days 2–5)
**Standards:** MITRE ATT&CK for ICS (Manipulation of View / Control,
Spoof Reporting Message), AESCSF Detection
**API prefix:** `/api/v1/p05` (planned Day 2; not mounted yet)

Spoofed inverter/battery telemetry usually looks plausible field by
field: a SoC in range, PV under nameplate, a setpoint inside its
limits. What it cannot easily fake is consistency *between* fields
over time, because that means integrating the same physics the
plant obeys. Day 1 builds that check as pure, tested code —
`models.py` for the telemetry contract, `engine.py` for three
deterministic residuals. No probabilistic component, no network,
no actuation: the output is a severity, the alerts with the numbers
that fired them, and a recommended safe-mode action.

## Sign convention

Fixed in `models.py` so every later day agrees:
`battery_power_kw > 0` charges (energy into storage), `< 0`
discharges; `setpoint_kw` is the commanded value in the same
convention. Timestamps are seconds within the window and must
strictly increase — a replayed or reordered trace is surfaced as
an error, not silently sorted into looking honest. Numeric fields
reject booleans and numeric strings at the contract: telemetry
must arrive as numbers, not claims.

## The three checks

| Check | Physics / statistics | Fires when | Severity |
| :--- | :--- | :--- | :--- |
| Energy conservation | Trapezoidal ∫P dt, efficiency-adjusted per direction (charging stores ηc of inflow, discharging draws 1/ηd of outflow), vs reported ΔSoC | residual ≥ 2 pp / ≥ 5 pp | HIGH / CRITICAL |
| Clear-sky PV envelope | PV ≤ capacity × irradiance/1000 × 1.15 + 0.1 kW | output above envelope; any real output at ≤ 5 W/m² is night generation | HIGH, CRITICAL at night or ≥ 2× envelope |
| Setpoint statistics | Population Z-score over the window, slew rate, direction reversals at ≥ 0.5 kW amplitude | \|Z\| ≥ 3, rate > 10 kW/min, ≥ 4 reversals | HIGH; CRITICAL at ≥ 8 reversals |

Defaults describe a 13.5 kWh / 5 kW battery with 6.6 kW of PV and
95% charge/discharge efficiency (`DetectorConfig`); every threshold
is configurable per site. Worked examples, all pinned by tests:

- **Honest charge:** 2 kW for 1 h stores 1.9 kWh = 14.07 pp, so
  SoC 50% → 64.07% reports `NONE` with residual ≈ 0.
- **SoC spoof:** SoC 40% → 55% while the battery sits idle is a
  +15 pp residual — `CRITICAL`, citing T0856 Spoof Reporting
  Message, with a safe-mode recommendation.
- **Night PV:** 3 kW of PV at 0 W/m² is `CRITICAL`
  (`NIGHT_PV_GENERATION`, T0832 Manipulation of View).
- **Hunting setpoint:** alternating ±2 kW every minute reverses
  direction 9 times — `CRITICAL` (`SETPOINT_OSCILLATION`, T0831
  Manipulation of Control) even though every individual setpoint
  and slew rate is inside its static limit. A ±0.2 kW wiggle is
  below the amplitude floor and stays `NONE`.

Every report also carries the raw metrics (integrated energy,
expected vs reported ΔSoC, residual, worst PV envelope ratio,
max |Z|, max rate, reversal count) whether or not an alert fired,
so an operator can see how close a clean window came to tripping.

## Build plan

- [x] **Day 1** — Physics residual & Z-score detector (`models.py`,
  `engine.py`) + unit tests (`tests/test_p05_physics_anomaly.py`)
- [ ] **Day 2** — FastAPI router (`POST /api/v1/p05/analyze`,
  `GET /api/v1/p05/inject/{attack_type}`) + prebuilt attack traces
  (`soc_spoof`, `night_pv`, `setpoint_oscillation`), gateway wiring
- [ ] **Day 3** — Precision/recall tests across normal vs attack
  traces; threshold tuning
- [ ] **Day 4** — Interactive anomaly trace inspector in `docs/`
  (Live API + Browser Sandbox fallback)
- [ ] **Day 5** — Docs, MITRE ICS mapping, benchmarks, case close

## Cost and safety guardrails

This project adds no cloud resources and no live calls: the
detector is deterministic arithmetic in the existing scale-to-zero
gateway, keeping the repo at its **$0/month** target. The shared
AI guardrails are untouched — `LLM_PROVIDER=sample` and
`AI_ALLOW_LIVE_CALLS=false` stay as they are, and detection never
depends on a probabilistic component. Probe the gateway with
`GET /health` once Day 2 mounts the router.
