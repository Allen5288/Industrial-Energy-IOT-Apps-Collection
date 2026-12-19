"""Tests for Project 02 Day 3: security/fault hardening of the optimiser.

Day 1 proved the LP maths and Day 2 the HTTP wiring. Day 3 attacks
the corners an adversarial or merely careless caller can reach:

- zero degradation + negative prices (the LP alone would happily
  charge and discharge in the same interval to burn energy for
  money — no single inverter can do that),
- a DOE ceiling of 0 (emergency backstop) and a DOE quoted above
  the battery rating (a request must never raise export),
- misspelled/unknown fields (a mistyped DOE ceiling must fail
  loudly, never silently optimise uncapped),
- non-finite numbers and prices outside the sanity band,
- degenerate hardware (zero charge/discharge power) and
  infeasible requests, which must be reported, never relaxed,
- solver faults, which are a 503 with no schedule, distinct from
  a caller's infeasible constraints (422).

The numbered project folder is loaded the same way
``gateway/loader.py`` loads Project 01, via a synthetic package.
"""

from __future__ import annotations

import importlib.util
import math
import sys
import types
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from gateway import main as gateway_main
from gateway import middleware

PROJECT_DIR = (
    Path(__file__).resolve().parent.parent
    / "projects"
    / "02-aemo-nsw1-battery-optimizer"
)


def _load_project() -> tuple[Any, Any, Any]:
    pkg_name = "iot_project_p02"
    if pkg_name not in sys.modules:
        pkg = types.ModuleType(pkg_name)
        pkg.__path__ = [str(PROJECT_DIR)]  # type: ignore[attr-defined]
        sys.modules[pkg_name] = pkg
    modules: dict[str, Any] = {}
    for sub_name in ("models", "engine", "router"):
        full_name = f"{pkg_name}.{sub_name}"
        if full_name not in sys.modules:
            spec = importlib.util.spec_from_file_location(
                full_name, PROJECT_DIR / f"{sub_name}.py"
            )
            assert spec is not None and spec.loader is not None
            module = importlib.util.module_from_spec(spec)
            sys.modules[full_name] = module
            spec.loader.exec_module(module)
        modules[sub_name] = sys.modules[full_name]
    return modules["models"], modules["engine"], modules["router"]


models, engine, router_module = _load_project()


def _battery(**overrides: Any) -> Any:
    """10 kWh / 10 kW, full SoC window, lossless unless overridden."""
    config = {
        "capacity_kwh": 10.0,
        "max_charge_kw": 10.0,
        "max_discharge_kw": 10.0,
        "soc_min_fraction": 0.0,
        "soc_max_fraction": 1.0,
        "initial_soc_fraction": 0.0,
        "charge_efficiency": 1.0,
        "discharge_efficiency": 1.0,
    }
    config.update(overrides)
    return models.BatteryConfig(**config)


def _assert_physically_executable(result: Any, battery: Any, doe_kw: Any) -> None:
    """Schedule invariants a real inverter + envelope must satisfy."""
    discharge_cap = battery.max_discharge_kw
    if doe_kw is not None:
        discharge_cap = min(discharge_cap, doe_kw)
    dt_hours = result.interval_minutes / 60.0
    soc_kwh = result.initial_soc_kwh
    revenue = cost = 0.0
    for interval in result.schedule:
        assert math.isfinite(interval.charge_kw)
        assert math.isfinite(interval.discharge_kw)
        assert 0.0 <= interval.charge_kw <= battery.max_charge_kw + 1e-9
        assert 0.0 <= interval.discharge_kw <= discharge_cap + 1e-9
        # One inverter, one direction at a time.
        assert min(interval.charge_kw, interval.discharge_kw) == pytest.approx(
            0.0, abs=1e-9
        )
        soc_kwh += (
            battery.charge_efficiency * dt_hours * interval.charge_kw
            - dt_hours / battery.discharge_efficiency * interval.discharge_kw
        )
        assert interval.soc_kwh_end == pytest.approx(soc_kwh, abs=1e-5)
        assert (
            battery.soc_min_fraction * battery.capacity_kwh - 1e-6
            <= interval.soc_kwh_end
            <= battery.soc_max_fraction * battery.capacity_kwh + 1e-6
        )
        price_aud_per_kwh = interval.price_aud_per_mwh / 1_000.0
        revenue += interval.discharge_kw * dt_hours * price_aud_per_kwh
        cost += interval.charge_kw * dt_hours * price_aud_per_kwh
    # The AUD breakdown must match the dispatch actually reported,
    # including after simultaneous-cycle netting.
    assert result.energy_revenue_aud == pytest.approx(revenue, abs=1e-4)
    assert result.energy_cost_aud == pytest.approx(cost, abs=1e-4)
    assert result.net_profit_aud == pytest.approx(
        revenue - cost - result.degradation_cost_aud, abs=1e-4
    )


def test_zero_degradation_negative_price_cannot_cycle_in_place() -> None:
    # Full battery, one hour at -$1,000/MWh, zero degradation, and
    # the horizon must end full. The raw LP optimum charges and
    # discharges simultaneously, burning the round-trip loss for
    # profit. Physically the only executable schedule is idle:
    # charging breaches the SoC ceiling, discharging breaches the
    # terminal floor. Netting must return exactly that.
    battery = _battery(
        max_charge_kw=5.0,
        max_discharge_kw=5.0,
        initial_soc_fraction=1.0,
        charge_efficiency=0.95,
        discharge_efficiency=0.95,
    )
    result = engine.optimize(
        models.OptimizeRequest(
            prices_aud_per_mwh=[-1_000.0],
            interval_minutes=60,
            battery=battery,
            degradation_cost_aud_per_kwh=0.0,
            require_terminal_soc=True,
        )
    )
    assert result.throughput_kwh == pytest.approx(0.0, abs=1e-9)
    assert result.net_profit_aud == pytest.approx(0.0, abs=1e-9)
    assert result.final_soc_kwh == pytest.approx(10.0)
    _assert_physically_executable(result, battery, None)


def test_negative_price_charging_stays_one_directional() -> None:
    # Empty battery paid $1/kWh to charge for an hour at 5 kW:
    # earn $5, store 4.75 kWh, discharge nothing.
    battery = _battery(
        max_charge_kw=5.0,
        max_discharge_kw=5.0,
        charge_efficiency=0.95,
        discharge_efficiency=0.95,
    )
    result = engine.optimize(
        models.OptimizeRequest(
            prices_aud_per_mwh=[-1_000.0],
            interval_minutes=60,
            battery=battery,
            degradation_cost_aud_per_kwh=0.0,
            require_terminal_soc=False,
        )
    )
    assert result.schedule[0].charge_kw == pytest.approx(5.0)
    assert result.schedule[0].discharge_kw == pytest.approx(0.0, abs=1e-9)
    assert result.final_soc_kwh == pytest.approx(4.75)
    assert result.net_profit_aud == pytest.approx(5.0)
    _assert_physically_executable(result, battery, None)


def test_netting_preserves_soc_step_exactly() -> None:
    # eta_c = eta_d = 0.95, so cancelling 1 kW of charge cancels
    # 0.9025 kW of discharge with the identical SoC step.
    charge, discharge = engine._net_simultaneous_dispatch(
        np.array([5.0, 5.0]),
        np.array([4.5125, 0.9025]),
        0.95,
        0.95,
    )
    assert charge.tolist() == pytest.approx([0.0, 4.0])
    assert discharge.tolist() == pytest.approx([0.0, 0.0], abs=1e-9)


def test_doe_zero_is_emergency_backstop_not_an_error() -> None:
    # A 0 kW envelope (Project 01 emergency backstop) forbids all
    # export. With charging priced and nothing saleable, the
    # correct answer is an idle schedule — not infeasible, and
    # never a discharge through the ceiling.
    battery = _battery(initial_soc_fraction=0.5)
    result = engine.optimize(
        models.OptimizeRequest(
            prices_aud_per_mwh=[100.0, 15_000.0],
            interval_minutes=60,
            battery=battery,
            degradation_cost_aud_per_kwh=0.0,
            doe_export_limit_kw=0.0,
            require_terminal_soc=False,
        )
    )
    assert all(interval.discharge_kw == 0.0 for interval in result.schedule)
    assert result.discharged_kwh == pytest.approx(0.0, abs=1e-9)
    assert result.net_profit_aud == pytest.approx(0.0, abs=1e-9)
    _assert_physically_executable(result, battery, 0.0)


def test_request_cannot_raise_export_above_battery_rating() -> None:
    # Quoting a DOE far above the 10 kW discharge rating must not
    # lift export past the hardware limit.
    battery = _battery()
    result = engine.optimize(
        models.OptimizeRequest(
            prices_aud_per_mwh=[0.0, 1_000.0],
            interval_minutes=60,
            battery=battery,
            degradation_cost_aud_per_kwh=0.0,
            doe_export_limit_kw=999.0,
            require_terminal_soc=False,
        )
    )
    assert all(
        interval.discharge_kw <= battery.max_discharge_kw + 1e-9
        for interval in result.schedule
    )
    assert result.discharged_kwh == pytest.approx(10.0)
    _assert_physically_executable(result, battery, 999.0)
    # Absurd magnitudes are rejected before they reach the solver.
    with pytest.raises(ValidationError):
        models.OptimizeRequest(
            prices_aud_per_mwh=[100.0], doe_export_limit_kw=1_000_000.0
        )
    with pytest.raises(ValidationError):
        models.OptimizeRequest(
            prices_aud_per_mwh=[100.0], doe_export_limit_kw=-1.0
        )


def test_misspelled_or_unknown_fields_are_rejected_not_dropped() -> None:
    # The dangerous typo: doe_export_limit (missing _kw). Silently
    # dropping it would optimise with no ceiling at all.
    with pytest.raises(ValidationError):
        models.OptimizeRequest(
            prices_aud_per_mwh=[100.0], doe_export_limit=2.0
        )
    with pytest.raises(ValidationError):
        models.BatteryConfig(max_discharge=2.0)
    with pytest.raises(ValidationError):
        models.ScenarioOptimizeRequest(doe_limit_kw=2.0)

    middleware.reset_guardrails()
    with TestClient(gateway_main.app) as client:
        typo = client.post(
            "/api/v1/p02/optimize",
            json={"prices_aud_per_mwh": [100.0, 300.0], "doe_export_limit": 0.0},
        )
        assert typo.status_code == 422
        nested_typo = client.post(
            "/api/v1/p02/optimize",
            json={
                "prices_aud_per_mwh": [100.0, 300.0],
                "battery": {"max_discharge": 0.0},
            },
        )
        assert nested_typo.status_code == 422


def test_non_finite_numbers_never_reach_the_solver() -> None:
    for bad_price in (math.nan, math.inf, -math.inf):
        with pytest.raises(ValidationError):
            models.OptimizeRequest(prices_aud_per_mwh=[bad_price])
    with pytest.raises(ValidationError):
        models.BatteryConfig(capacity_kwh=math.inf)
    with pytest.raises(ValidationError):
        models.BatteryConfig(charge_efficiency=math.nan)
    with pytest.raises(ValidationError):
        models.OptimizeRequest(
            prices_aud_per_mwh=[100.0], doe_export_limit_kw=math.nan
        )
    with pytest.raises(ValidationError):
        models.OptimizeRequest(
            prices_aud_per_mwh=[100.0],
            degradation_cost_aud_per_kwh=math.inf,
        )

    middleware.reset_guardrails()
    with TestClient(gateway_main.app) as client:
        raw_nan = client.post(
            "/api/v1/p02/optimize",
            content='{"prices_aud_per_mwh": [NaN]}',
            headers={"Content-Type": "application/json"},
        )
        assert raw_nan.status_code == 422


def test_price_sanity_band_boundaries() -> None:
    # Band edges are legitimate dispatch signals (paid $1/kWh to
    # charge, $20/kWh spike discharge); just outside is a caller bug.
    battery = _battery()
    result = engine.optimize(
        models.OptimizeRequest(
            prices_aud_per_mwh=[-1_000.0, 20_000.0],
            interval_minutes=60,
            battery=battery,
            degradation_cost_aud_per_kwh=0.0,
            require_terminal_soc=False,
        )
    )
    assert result.net_profit_aud == pytest.approx(210.0)
    _assert_physically_executable(result, battery, None)
    for bad_price in (-1_000.01, 20_000.01):
        with pytest.raises(ValidationError):
            models.OptimizeRequest(prices_aud_per_mwh=[bad_price])
    # Horizon is capped at one 5-minute-settlement day.
    with pytest.raises(ValidationError):
        models.OptimizeRequest(prices_aud_per_mwh=[100.0] * 289)


def test_zero_power_battery_idles_and_unreachable_floor_is_infeasible() -> None:
    battery = _battery(
        max_charge_kw=0.0, max_discharge_kw=0.0, initial_soc_fraction=0.5
    )
    result = engine.optimize(
        models.OptimizeRequest(
            prices_aud_per_mwh=[100.0, 15_000.0],
            interval_minutes=60,
            battery=battery,
            degradation_cost_aud_per_kwh=0.0,
        )
    )
    assert result.throughput_kwh == pytest.approx(0.0, abs=1e-9)
    assert result.final_soc_kwh == pytest.approx(result.initial_soc_kwh)

    # No charge power but a 95% terminal floor from 50%: proven
    # infeasible, reported as such, never relaxed to fit.
    with pytest.raises(engine.InfeasibleDispatchError, match="No feasible"):
        engine.optimize(
            models.OptimizeRequest(
                prices_aud_per_mwh=[100.0],
                interval_minutes=60,
                battery=battery,
                min_final_soc_fraction=0.95,
            )
        )
    # Backwards compatible: infeasibility is still a ValueError.
    assert issubclass(engine.InfeasibleDispatchError, ValueError)


def test_high_degradation_vetoes_even_a_spike() -> None:
    # $15,000/MWh is $15/kWh of revenue, but wear at the $10/kWh
    # cap over charge+discharge throughput costs ~$20 per kWh sold:
    # sit it out. At zero degradation the same spread earns $150.
    battery = _battery()
    worn_out = engine.optimize(
        models.OptimizeRequest(
            prices_aud_per_mwh=[0.0, 15_000.0],
            interval_minutes=60,
            battery=battery,
            degradation_cost_aud_per_kwh=10.0,
            require_terminal_soc=False,
        )
    )
    assert worn_out.throughput_kwh == pytest.approx(0.0, abs=1e-9)
    assert worn_out.net_profit_aud == pytest.approx(0.0, abs=1e-9)

    free_wear = engine.optimize(
        models.OptimizeRequest(
            prices_aud_per_mwh=[0.0, 15_000.0],
            interval_minutes=60,
            battery=battery,
            degradation_cost_aud_per_kwh=0.0,
            require_terminal_soc=False,
        )
    )
    assert free_wear.net_profit_aud == pytest.approx(150.0)
    _assert_physically_executable(free_wear, battery, None)


def test_extreme_efficiency_schedule_still_conserves_energy() -> None:
    # 50% each way (25% round trip) under a negative-then-peak
    # spread: whatever the LP chooses, the reported schedule must
    # conserve energy interval by interval and stay one-directional.
    battery = _battery(charge_efficiency=0.5, discharge_efficiency=0.5)
    result = engine.optimize(
        models.OptimizeRequest(
            prices_aud_per_mwh=[-45.0, 300.0, -45.0, 300.0],
            interval_minutes=60,
            battery=battery,
            degradation_cost_aud_per_kwh=0.0,
            doe_export_limit_kw=3.0,
            require_terminal_soc=False,
        )
    )
    _assert_physically_executable(result, battery, 3.0)


def test_post_solve_verification_rejects_impossible_schedules() -> None:
    base = {
        "initial_soc_kwh": 5.0,
        "soc_min_kwh": 0.0,
        "soc_max_kwh": 10.0,
        "max_charge_kw": 10.0,
        "discharge_cap_kw": 2.0,
        "terminal_floor_kwh": 0.0,
        "charge_efficiency": 1.0,
        "discharge_efficiency": 1.0,
        "dt_hours": 1.0,
    }
    # Discharge through the DOE ceiling.
    with pytest.raises(engine.SolverFaultError, match="ceiling"):
        engine._verify_schedule(
            charge_kw=np.array([0.0]),
            discharge_kw=np.array([5.0]),
            soc_kwh=np.array([0.0]),
            **base,
        )
    # Simultaneous charge and discharge.
    with pytest.raises(engine.SolverFaultError, match="same interval"):
        engine._verify_schedule(
            charge_kw=np.array([1.0]),
            discharge_kw=np.array([1.0]),
            soc_kwh=np.array([5.0]),
            **base,
        )
    # Energy from nowhere: SoC jumps with no charging.
    with pytest.raises(engine.SolverFaultError, match="conservation"):
        engine._verify_schedule(
            charge_kw=np.array([0.0]),
            discharge_kw=np.array([0.0]),
            soc_kwh=np.array([9.0]),
            **base,
        )
    # Non-finite solver output.
    with pytest.raises(engine.SolverFaultError, match="non-finite"):
        engine._verify_schedule(
            charge_kw=np.array([math.nan]),
            discharge_kw=np.array([0.0]),
            soc_kwh=np.array([5.0]),
            **base,
        )


def test_solver_fault_is_503_and_infeasible_is_422() -> None:
    def solver_fault() -> Any:
        raise engine.SolverFaultError("Dispatch solver failed (status 4).")

    with pytest.raises(HTTPException) as fault:
        router_module._optimize_or_http_error(solver_fault)
    assert fault.value.status_code == 503

    def infeasible() -> Any:
        raise engine.InfeasibleDispatchError("No feasible dispatch schedule.")

    with pytest.raises(HTTPException) as no_fit:
        router_module._optimize_or_http_error(infeasible)
    assert no_fit.value.status_code == 422


def test_router_fault_semantics_and_status_disclosure() -> None:
    middleware.reset_guardrails()
    with TestClient(gateway_main.app) as client:
        status = client.get("/api/v1/p02/status")
        assert status.status_code == 200
        # Compute-only router: no state, no envelope publish, and
        # therefore no API-key gate — stated, never silent (the
        # Project 01 publish endpoint is the gated control plane).
        assert status.json()["state_changing"] is False
        assert status.json()["auth_required"] is False

        # Infeasible over HTTP: 422 with the reason, no schedule.
        infeasible = client.post(
            "/api/v1/p02/optimize",
            json={
                "prices_aud_per_mwh": [100.0],
                "interval_minutes": 60,
                "battery": {
                    "max_charge_kw": 0.0,
                    "initial_soc_fraction": 0.5,
                },
                "min_final_soc_fraction": 0.95,
            },
        )
        assert infeasible.status_code == 422
        assert "No feasible dispatch" in infeasible.json()["detail"]
        assert "schedule" not in infeasible.json()

        # Scenario names are lookup keys, never file paths.
        traversal = client.post(
            "/api/v1/p02/optimize/scenario",
            json={"scenario": "../../PROGRESS.md"},
        )
        assert traversal.status_code == 404
