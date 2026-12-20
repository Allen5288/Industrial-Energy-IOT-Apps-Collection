"""Deterministic AEMO NSW1 battery arbitrage optimiser (Day 1 LP, Day 3 faults).

The dispatch problem is a linear program, solved exactly with the
HiGHS solver via ``scipy.optimize.linprog``:

- Decision variables per interval ``t``: ``charge_kw[t]``,
  ``discharge_kw[t]`` and ``soc_kwh[t]`` (stored energy at the end
  of the interval).
- Objective: maximise spot revenue minus spot charge cost minus a
  per-kWh-throughput degradation cost.
- Constraints: SoC dynamics with separate charge/discharge
  efficiencies, usable SoC window, charge/discharge power limits,
  an optional hard DNSP export ceiling (the Project 01 DOE), and an
  optional terminal-SoC floor.

There is no binary charge/discharge selector (that would make it a
MILP). With a positive degradation cost, simultaneous charge and
discharge only burns energy and wear budget, so an optimal LP
solution never does it. Day 3 closes the degenerate corner the LP
alone does not: at zero degradation and a negative price, cycling
charge-into-discharge in one interval *earns* money on paper (the
battery is paid more to absorb energy than it pays to dump the
loss-adjusted remainder), which no single inverter can physically
do. ``_net_simultaneous_dispatch`` cancels that cycle out of every
interval while preserving the SoC trajectory exactly, and
``_verify_schedule`` re-checks every physical limit before a result
is returned, so a solver fault can never surface as a relaxed or
impossible schedule.
"""

from __future__ import annotations

import numpy as np
from scipy.optimize import linprog

from .models import (
    BatteryConfig,
    DispatchInterval,
    OptimizeRequest,
    OptimizeResult,
    PriceScenario,
)


class InfeasibleDispatchError(ValueError):
    """Well-formed request, no schedule satisfies every constraint.

    A ``ValueError`` subclass so existing callers keep working; the
    router maps it to 422. Constraints are never relaxed to make an
    infeasible request fit.
    """


class SolverFaultError(RuntimeError):
    """The solver failed for a reason that is not the caller's fault.

    Numerical failure, an unexpected unbounded result (every variable
    here is bounded, so unbounded means something is wrong), or a
    returned schedule that fails post-solve verification. The router
    maps it to 503: retrying later may work, and no schedule — valid
    or otherwise — is returned.
    """


# Tolerances for post-solve verification. HiGHS solves this LP to far
# better than 1e-6; anything outside these bands is a real fault,
# not solver noise.
_VERIFY_TOL_KW = 1e-6
_VERIFY_TOL_KWH = 1e-6


def _net_simultaneous_dispatch(
    charge_kw: np.ndarray,
    discharge_kw: np.ndarray,
    charge_efficiency: float,
    discharge_efficiency: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Cancel simultaneous charge+discharge, preserving SoC exactly.

    Removing ``x`` kW of charge and ``y`` kW of discharge from one
    interval leaves the SoC step unchanged when
    ``eta_c * x == y / eta_d``, i.e. ``y == eta_c * eta_d * x``.
    Choosing ``x = min(charge, discharge / (eta_c * eta_d))`` zeroes
    at least one side of every interval, so the returned schedule is
    one a single inverter can actually execute, with the identical
    SoC trajectory the solver produced. Money totals are recomputed
    from the netted schedule by the caller, so the AUD breakdown
    always matches the dispatch that is reported.
    """
    round_trip = charge_efficiency * discharge_efficiency
    cancel_charge = np.minimum(charge_kw, discharge_kw / round_trip)
    netted_charge = charge_kw - cancel_charge
    netted_discharge = discharge_kw - round_trip * cancel_charge
    # Floating-point residue at the zeroed side is not dispatch.
    netted_charge[netted_charge < 1e-9] = 0.0
    netted_discharge[netted_discharge < 1e-9] = 0.0
    return netted_charge, netted_discharge


def _verify_schedule(
    *,
    charge_kw: np.ndarray,
    discharge_kw: np.ndarray,
    soc_kwh: np.ndarray,
    initial_soc_kwh: float,
    soc_min_kwh: float,
    soc_max_kwh: float,
    max_charge_kw: float,
    discharge_cap_kw: float,
    terminal_floor_kwh: float,
    charge_efficiency: float,
    discharge_efficiency: float,
    dt_hours: float,
) -> None:
    """Re-check every physical limit on the solver's answer.

    Defence in depth: the LP constraints already encode all of
    these, but a schedule is only returned once it has been proven
    against them independently. Any violation is a solver fault
    (503), never a silently clipped or relaxed schedule.
    """
    for name, values in (
        ("charge_kw", charge_kw),
        ("discharge_kw", discharge_kw),
        ("soc_kwh", soc_kwh),
    ):
        if not np.all(np.isfinite(values)):
            raise SolverFaultError(f"Solver returned non-finite {name} values.")
    if charge_kw.min() < -_VERIFY_TOL_KW or (
        charge_kw.max() > max_charge_kw + _VERIFY_TOL_KW
    ):
        raise SolverFaultError("Solver schedule breaches the charge power limit.")
    if discharge_kw.min() < -_VERIFY_TOL_KW or (
        discharge_kw.max() > discharge_cap_kw + _VERIFY_TOL_KW
    ):
        raise SolverFaultError(
            "Solver schedule breaches the discharge/DOE export ceiling."
        )
    if soc_kwh.min() < soc_min_kwh - _VERIFY_TOL_KWH or (
        soc_kwh.max() > soc_max_kwh + _VERIFY_TOL_KWH
    ):
        raise SolverFaultError("Solver schedule breaches the usable SoC window.")
    if float(soc_kwh[-1]) < terminal_floor_kwh - _VERIFY_TOL_KWH:
        raise SolverFaultError("Solver schedule breaches the terminal SoC floor.")
    if float(np.minimum(charge_kw, discharge_kw).max()) > _VERIFY_TOL_KW:
        raise SolverFaultError(
            "Solver schedule charges and discharges in the same interval."
        )
    previous_soc = np.concatenate(([initial_soc_kwh], soc_kwh[:-1]))
    expected_soc = (
        previous_soc
        + charge_efficiency * dt_hours * charge_kw
        - dt_hours / discharge_efficiency * discharge_kw
    )
    if float(np.abs(soc_kwh - expected_soc).max()) > 1e-5:
        raise SolverFaultError("Solver schedule breaks SoC energy conservation.")


# Half-hourly NSW1 reference prices (AUD/MWh) for a normal day:
# soft overnight, a morning shoulder, the midday solar dip, then the
# evening peak as solar rolls off and residential load arrives.
# Scenarios expand each half-hour value to six 5-minute intervals,
# matching AEMO 5-minute settlement (288 intervals per day). These
# are illustrative bundled profiles, not recorded market data.
_NORMAL_HALF_HOURLY_AUD_PER_MWH: tuple[float, ...] = (
    95.0, 92.0, 90.0, 88.0, 86.0, 85.0,  # 00:00-03:00 overnight
    84.0, 85.0, 88.0, 95.0, 110.0, 135.0,  # 03:00-06:00 pre-dawn lift
    165.0, 185.0, 190.0, 175.0, 150.0, 120.0,  # 06:00-09:00 morning shoulder
    95.0, 75.0, 60.0, 50.0, 45.0, 42.0,  # 09:00-12:00 solar build
    40.0, 42.0, 48.0, 58.0, 75.0, 98.0,  # 12:00-15:00 solar dip, then recovery
    130.0, 175.0, 235.0, 310.0, 390.0, 460.0,  # 15:00-18:00 evening ramp
    520.0, 480.0, 390.0, 300.0, 225.0, 175.0,  # 18:00-21:00 evening peak
    145.0, 125.0, 112.0, 104.0, 99.0, 96.0,  # 21:00-24:00 settle
)


def _expand_to_five_minutes(half_hourly: tuple[float, ...]) -> list[float]:
    return [price for price in half_hourly for _ in range(6)]


def _scenario(name: str, description: str, half_hourly: tuple[float, ...]) -> PriceScenario:
    prices = _expand_to_five_minutes(half_hourly)
    return PriceScenario(
        name=name,
        description=description,
        prices_aud_per_mwh=prices,
        min_price_aud_per_mwh=min(prices),
        max_price_aud_per_mwh=max(prices),
    )


def list_scenarios() -> list[PriceScenario]:
    """Bundled NSW1 price profiles: normal, spike, and negative-midday days."""
    spike = list(_NORMAL_HALF_HOURLY_AUD_PER_MWH)
    # 17:30-19:30 scarcity event: a hot, still evening with a large
    # unit out. Two half hours at the $15,000/MWh spike level.
    spike[35] = 2_500.0
    spike[36] = 15_000.0
    spike[37] = 15_000.0
    spike[38] = 3_000.0

    negative = list(_NORMAL_HALF_HOURLY_AUD_PER_MWH)
    # 10:00-14:00 rooftop-solar flood: generators pay to stay online,
    # so charging a battery earns money before it discharges anything.
    for index in range(20, 28):
        negative[index] = -45.0

    return [
        _scenario(
            "normal_day",
            "Typical NSW1 shape: midday solar dip near $40/MWh, "
            "evening peak near $520/MWh.",
            _NORMAL_HALF_HOURLY_AUD_PER_MWH,
        ),
        _scenario(
            "evening_peak_spike",
            "Normal day plus a 17:30-19:30 scarcity spike to "
            "$15,000/MWh; stored energy is worth far more held back "
            "for the spike than sold into the afternoon ramp.",
            tuple(spike),
        ),
        _scenario(
            "negative_midday",
            "Normal day with 10:00-14:00 at -$45/MWh under excess "
            "rooftop solar; the battery is paid to charge.",
            tuple(negative),
        ),
    ]


def get_scenario(name: str) -> PriceScenario:
    for scenario in list_scenarios():
        if scenario.name == name:
            return scenario
    known = ", ".join(scenario.name for scenario in list_scenarios())
    raise ValueError(f"Unknown scenario {name!r}; expected one of: {known}.")


def optimize(request: OptimizeRequest) -> OptimizeResult:
    """Solve the dispatch LP exactly.

    Raises ``InfeasibleDispatchError`` (a ``ValueError``) when no
    schedule satisfies every constraint, and ``SolverFaultError``
    when the solver itself fails or its answer fails verification.
    Neither path returns a relaxed schedule.
    """
    battery = request.battery
    prices = np.asarray(request.prices_aud_per_mwh, dtype=float)
    count = len(prices)
    dt_hours = request.interval_minutes / 60.0
    price_aud_per_kwh = prices / 1_000.0

    soc_min_kwh = battery.soc_min_fraction * battery.capacity_kwh
    soc_max_kwh = battery.soc_max_fraction * battery.capacity_kwh
    initial_soc_kwh = battery.initial_soc_fraction * battery.capacity_kwh

    discharge_cap_kw = battery.max_discharge_kw
    if request.doe_export_limit_kw is not None:
        # The DOE is a hard ceiling from the DNSP, not a preference:
        # the optimiser may plan under it, never through it. The
        # min() also means a request can never *raise* export above
        # the battery's own discharge rating by quoting a DOE larger
        # than the hardware — the rating still binds. (The ceiling
        # in a request is the caller's stated envelope; the
        # authoritative published envelope lives in Project 01.)
        discharge_cap_kw = min(discharge_cap_kw, request.doe_export_limit_kw)

    # Variable layout: [charge_kw (n), discharge_kw (n), soc_kwh (n)].
    # linprog minimises, so the objective is negative net profit:
    # charge cost + degradation on throughput - discharge revenue.
    degradation = request.degradation_cost_aud_per_kwh
    objective = np.concatenate(
        [
            dt_hours * (price_aud_per_kwh + degradation),
            dt_hours * (degradation - price_aud_per_kwh),
            np.zeros(count),
        ]
    )

    # SoC dynamics, one equality per interval:
    #   soc[t] - soc[t-1] - eta_c*dt*charge[t] + dt/eta_d*discharge[t] = 0
    # with soc[-1] fixed at the initial stored energy (moved to RHS).
    a_eq = np.zeros((count, 3 * count))
    b_eq = np.zeros(count)
    for t in range(count):
        a_eq[t, t] = -battery.charge_efficiency * dt_hours
        a_eq[t, count + t] = dt_hours / battery.discharge_efficiency
        a_eq[t, 2 * count + t] = 1.0
        if t == 0:
            b_eq[t] = initial_soc_kwh
        else:
            a_eq[t, 2 * count + t - 1] = -1.0

    # Terminal SoC floor: at/above the start (so the schedule cannot
    # book profit by draining unpaid-for energy) and/or an explicit
    # caller floor, whichever binds harder.
    a_ub = None
    b_ub = None
    terminal_floor_kwh = soc_min_kwh
    if request.require_terminal_soc:
        terminal_floor_kwh = max(terminal_floor_kwh, initial_soc_kwh)
    if request.min_final_soc_fraction is not None:
        terminal_floor_kwh = max(
            terminal_floor_kwh,
            request.min_final_soc_fraction * battery.capacity_kwh,
        )
    if terminal_floor_kwh > soc_min_kwh:
        a_ub = np.zeros((1, 3 * count))
        a_ub[0, 3 * count - 1] = -1.0
        b_ub = np.array([-terminal_floor_kwh])

    bounds = (
        [(0.0, battery.max_charge_kw)] * count
        + [(0.0, discharge_cap_kw)] * count
        + [(soc_min_kwh, soc_max_kwh)] * count
    )

    result = linprog(
        objective,
        A_ub=a_ub,
        b_ub=b_ub,
        A_eq=a_eq,
        b_eq=b_eq,
        bounds=bounds,
        method="highs",
    )
    if not result.success:
        # scipy/HiGHS status 2 is a proven infeasible problem: the
        # caller's constraints cannot all hold, so say so (422) and
        # relax nothing. Any other failure (iteration limit,
        # numerical trouble, unbounded despite bounded variables) is
        # a solver fault (503), not a verdict on the request.
        if result.status == 2:
            raise InfeasibleDispatchError(
                f"No feasible dispatch schedule ({result.message}). Check the "
                "terminal SoC floor against charge power and horizon length."
            )
        raise SolverFaultError(
            f"Dispatch solver failed (status {result.status}: {result.message})."
        )

    charge_kw = np.maximum(result.x[:count], 0.0)
    discharge_kw = np.maximum(result.x[count : 2 * count], 0.0)
    soc_kwh = result.x[2 * count :]
    # Solver noise below a microwatt-scale threshold is not dispatch.
    charge_kw[charge_kw < 1e-9] = 0.0
    discharge_kw[discharge_kw < 1e-9] = 0.0

    # Day 3: cancel any simultaneous charge/discharge cycle (the
    # zero-degradation negative-price corner) without moving the
    # SoC trajectory, then prove the schedule against every limit
    # before it leaves the engine.
    charge_kw, discharge_kw = _net_simultaneous_dispatch(
        charge_kw,
        discharge_kw,
        battery.charge_efficiency,
        battery.discharge_efficiency,
    )
    _verify_schedule(
        charge_kw=charge_kw,
        discharge_kw=discharge_kw,
        soc_kwh=soc_kwh,
        initial_soc_kwh=initial_soc_kwh,
        soc_min_kwh=soc_min_kwh,
        soc_max_kwh=soc_max_kwh,
        max_charge_kw=battery.max_charge_kw,
        discharge_cap_kw=discharge_cap_kw,
        terminal_floor_kwh=terminal_floor_kwh,
        charge_efficiency=battery.charge_efficiency,
        discharge_efficiency=battery.discharge_efficiency,
        dt_hours=dt_hours,
    )
    # Verified within tolerance; clip solver-noise excursions so the
    # reported values sit exactly inside the physical limits.
    charge_kw = np.clip(charge_kw, 0.0, battery.max_charge_kw)
    discharge_kw = np.clip(discharge_kw, 0.0, discharge_cap_kw)
    soc_kwh = np.clip(soc_kwh, soc_min_kwh, soc_max_kwh)

    charged_kwh = float(charge_kw.sum() * dt_hours)
    discharged_kwh = float(discharge_kw.sum() * dt_hours)
    throughput_kwh = charged_kwh + discharged_kwh
    energy_revenue = float((discharge_kw * price_aud_per_kwh).sum() * dt_hours)
    energy_cost = float((charge_kw * price_aud_per_kwh).sum() * dt_hours)
    degradation_cost = degradation * throughput_kwh

    schedule = [
        DispatchInterval(
            index=t,
            start_minute=t * request.interval_minutes,
            price_aud_per_mwh=round(float(prices[t]), 4),
            charge_kw=round(float(charge_kw[t]), 6),
            discharge_kw=round(float(discharge_kw[t]), 6),
            soc_kwh_end=round(float(soc_kwh[t]), 6),
        )
        for t in range(count)
    ]

    return OptimizeResult(
        interval_minutes=request.interval_minutes,
        interval_count=count,
        schedule=schedule,
        charged_kwh=round(charged_kwh, 6),
        discharged_kwh=round(discharged_kwh, 6),
        throughput_kwh=round(throughput_kwh, 6),
        equivalent_full_cycles=round(
            throughput_kwh / (2.0 * battery.capacity_kwh), 6
        ),
        energy_revenue_aud=round(energy_revenue, 4),
        energy_cost_aud=round(energy_cost, 4),
        degradation_cost_aud=round(degradation_cost, 4),
        net_profit_aud=round(energy_revenue - energy_cost - degradation_cost, 4),
        initial_soc_kwh=round(initial_soc_kwh, 6),
        final_soc_kwh=round(float(soc_kwh[-1]), 6),
        doe_export_limit_kw=request.doe_export_limit_kw,
        solver_status="optimal",
    )


def optimize_scenario(
    name: str,
    battery: BatteryConfig | None = None,
    degradation_cost_aud_per_kwh: float = 0.05,
    doe_export_limit_kw: float | None = None,
    require_terminal_soc: bool = True,
    min_final_soc_fraction: float | None = None,
) -> OptimizeResult:
    """Run a bundled scenario end to end (the Day 2 endpoint's core call)."""
    scenario = get_scenario(name)
    return optimize(
        OptimizeRequest(
            prices_aud_per_mwh=scenario.prices_aud_per_mwh,
            interval_minutes=scenario.interval_minutes,
            battery=battery or BatteryConfig(),
            degradation_cost_aud_per_kwh=degradation_cost_aud_per_kwh,
            doe_export_limit_kw=doe_export_limit_kw,
            require_terminal_soc=require_terminal_soc,
            min_final_soc_fraction=min_final_soc_fraction,
        )
    )
