"""Tests for Project 02 Day 1: AEMO NSW1 battery arbitrage LP + datasets.

The project folder is numbered (``02-...``) so it is not an importable
package; load it the same way ``gateway/loader.py`` loads Project 01,
via a synthetic package pointing at the folder. Day 2 mounts the
router on the gateway and these engine tests stay as they are.
"""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

PROJECT_DIR = (
    Path(__file__).resolve().parent.parent
    / "projects"
    / "02-aemo-nsw1-battery-optimizer"
)


def _load_project() -> tuple[Any, Any]:
    pkg_name = "iot_project_p02"
    if pkg_name not in sys.modules:
        pkg = types.ModuleType(pkg_name)
        pkg.__path__ = [str(PROJECT_DIR)]  # type: ignore[attr-defined]
        sys.modules[pkg_name] = pkg
    modules: dict[str, Any] = {}
    for sub_name in ("models", "engine"):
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
    return modules["models"], modules["engine"]


models, engine = _load_project()


def _lossless_battery(**overrides: Any) -> Any:
    """10 kWh / 10 kW, full SoC window, no efficiency loss: hand-checkable."""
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


def test_bundled_scenarios_are_full_five_minute_days() -> None:
    scenarios = {scenario.name: scenario for scenario in engine.list_scenarios()}
    assert set(scenarios) == {"normal_day", "evening_peak_spike", "negative_midday"}
    for scenario in scenarios.values():
        assert scenario.region == "NSW1"
        assert scenario.interval_minutes == 5
        assert len(scenario.prices_aud_per_mwh) == 288
    assert scenarios["evening_peak_spike"].max_price_aud_per_mwh == 15_000.0
    assert scenarios["negative_midday"].min_price_aud_per_mwh == -45.0
    normal = scenarios["normal_day"]
    assert normal.min_price_aud_per_mwh > 0.0
    assert normal.max_price_aud_per_mwh < 1_000.0
    with pytest.raises(ValueError, match="Unknown scenario"):
        engine.get_scenario("does_not_exist")


def test_simple_arbitrage_matches_hand_calculation() -> None:
    # Buy 10 kWh at $100/MWh ($0.10/kWh), sell at $300/MWh: $3 - $1 = $2.
    result = engine.optimize(
        models.OptimizeRequest(
            prices_aud_per_mwh=[100.0, 300.0],
            interval_minutes=60,
            battery=_lossless_battery(),
            degradation_cost_aud_per_kwh=0.0,
            require_terminal_soc=False,
        )
    )
    assert result.solver_status == "optimal"
    assert result.charged_kwh == pytest.approx(10.0)
    assert result.discharged_kwh == pytest.approx(10.0)
    assert result.energy_cost_aud == pytest.approx(1.0)
    assert result.energy_revenue_aud == pytest.approx(3.0)
    assert result.net_profit_aud == pytest.approx(2.0)
    assert result.schedule[0].soc_kwh_end == pytest.approx(10.0)
    assert result.schedule[1].soc_kwh_end == pytest.approx(0.0)


def test_degradation_cost_can_veto_a_thin_spread() -> None:
    # Same $2 spread, but wear at $0.20/kWh over 20 kWh of throughput
    # costs $4: the correct dispatch is to sit the trade out entirely.
    result = engine.optimize(
        models.OptimizeRequest(
            prices_aud_per_mwh=[100.0, 300.0],
            interval_minutes=60,
            battery=_lossless_battery(),
            degradation_cost_aud_per_kwh=0.20,
            require_terminal_soc=False,
        )
    )
    assert result.throughput_kwh == pytest.approx(0.0, abs=1e-6)
    assert result.net_profit_aud == pytest.approx(0.0, abs=1e-6)


def test_flat_price_with_losses_and_terminal_soc_stays_idle() -> None:
    # No spread, 10% loss each way, and the battery must end where it
    # started: every cycle loses money, so the LP idles.
    result = engine.optimize(
        models.OptimizeRequest(
            prices_aud_per_mwh=[100.0] * 12,
            interval_minutes=30,
            battery=_lossless_battery(
                initial_soc_fraction=0.5,
                charge_efficiency=0.9,
                discharge_efficiency=0.9,
            ),
            degradation_cost_aud_per_kwh=0.0,
            require_terminal_soc=True,
        )
    )
    assert result.throughput_kwh == pytest.approx(0.0, abs=1e-6)
    assert result.final_soc_kwh == pytest.approx(result.initial_soc_kwh)


def test_negative_price_pays_the_battery_to_charge() -> None:
    # Charge 10 kWh at -$45/MWh (paid $0.45), discharge at $100/MWh
    # ($1.00): net $1.45, and the charge "cost" is negative.
    result = engine.optimize(
        models.OptimizeRequest(
            prices_aud_per_mwh=[-45.0, 100.0],
            interval_minutes=60,
            battery=_lossless_battery(),
            degradation_cost_aud_per_kwh=0.0,
            require_terminal_soc=False,
        )
    )
    assert result.energy_cost_aud == pytest.approx(-0.45)
    assert result.net_profit_aud == pytest.approx(1.45)


def test_doe_export_ceiling_caps_discharge_power() -> None:
    # Free energy then $1,000/MWh, but the DNSP envelope from Project
    # 01 caps export at 2 kW: only 2 kWh can be sold in the hour, so
    # only 2 kWh is worth charging.
    result = engine.optimize(
        models.OptimizeRequest(
            prices_aud_per_mwh=[0.0, 1_000.0],
            interval_minutes=60,
            battery=_lossless_battery(),
            degradation_cost_aud_per_kwh=0.0,
            doe_export_limit_kw=2.0,
            require_terminal_soc=False,
        )
    )
    assert all(interval.discharge_kw <= 2.0 + 1e-9 for interval in result.schedule)
    assert result.discharged_kwh == pytest.approx(2.0)
    assert result.charged_kwh == pytest.approx(2.0)


def test_normal_day_schedule_respects_every_physical_limit() -> None:
    result = engine.optimize_scenario("normal_day")
    battery = models.BatteryConfig()
    soc_min = battery.soc_min_fraction * battery.capacity_kwh
    soc_max = battery.soc_max_fraction * battery.capacity_kwh
    assert result.interval_count == 288
    for interval in result.schedule:
        assert 0.0 <= interval.charge_kw <= battery.max_charge_kw + 1e-9
        assert 0.0 <= interval.discharge_kw <= battery.max_discharge_kw + 1e-9
        assert soc_min - 1e-6 <= interval.soc_kwh_end <= soc_max + 1e-6
        # Efficiency + degradation make simultaneous charge/discharge
        # a pure loss, so an optimal schedule never does both.
        assert min(interval.charge_kw, interval.discharge_kw) == pytest.approx(
            0.0, abs=1e-6
        )
    # Terminal-SoC floor: profit is not booked by draining the start.
    assert result.final_soc_kwh >= result.initial_soc_kwh - 1e-6
    # Idling is always feasible, so optimal net profit cannot be negative.
    assert result.net_profit_aud >= 0.0
    assert result.equivalent_full_cycles == pytest.approx(
        result.throughput_kwh / (2.0 * battery.capacity_kwh), abs=1e-6
    )


def test_spike_day_earns_far_more_than_a_normal_day() -> None:
    normal = engine.optimize_scenario("normal_day")
    spike = engine.optimize_scenario("evening_peak_spike")
    # Even a few kWh held back for $15,000/MWh ($15/kWh) dwarfs a
    # normal day's whole arbitrage margin.
    assert spike.net_profit_aud > normal.net_profit_aud + 20.0
    spike_intervals = [
        interval
        for interval in spike.schedule
        if interval.price_aud_per_mwh == 15_000.0
    ]
    assert spike_intervals
    assert all(interval.discharge_kw > 0.0 for interval in spike_intervals)


def test_unreachable_terminal_soc_is_reported_infeasible() -> None:
    # One 5-minute interval at 5 kW can add at most ~0.4 kWh; asking
    # to finish at 95% from 10% has no feasible schedule.
    with pytest.raises(ValueError, match="No feasible dispatch"):
        engine.optimize(
            models.OptimizeRequest(
                prices_aud_per_mwh=[100.0],
                interval_minutes=5,
                battery=models.BatteryConfig(initial_soc_fraction=0.10),
                min_final_soc_fraction=0.95,
            )
        )


def test_invalid_battery_and_price_inputs_are_rejected() -> None:
    with pytest.raises(ValidationError):
        models.BatteryConfig(
            soc_min_fraction=0.10,
            soc_max_fraction=0.95,
            initial_soc_fraction=0.99,
        )
    with pytest.raises(ValidationError):
        models.BatteryConfig(soc_min_fraction=0.95, soc_max_fraction=0.10)
    with pytest.raises(ValidationError):
        models.OptimizeRequest(prices_aud_per_mwh=[])
    with pytest.raises(ValidationError):
        models.OptimizeRequest(prices_aud_per_mwh=[999_999.0])
