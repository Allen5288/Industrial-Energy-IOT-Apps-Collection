"""Tests for Project 05 Day 1: physics residual & Z-score detector.

The project folder is numbered (``05-...``) so it is not an
importable package; load it the same way ``gateway/loader.py``
loads earlier projects, via a synthetic package pointing at the
folder. Day 2 mounts the router on the gateway and these engine
tests stay as they are.
"""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parent.parent
PROJECT_DIR = ROOT / "projects" / "05-ot-physics-anomaly-detector"


def _load_project() -> tuple[Any, Any]:
    pkg_name = "iot_project_p05"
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


def sample(t: float, soc: float, **kw: Any) -> Any:
    defaults: dict[str, Any] = {
        "battery_power_kw": 0.0,
        "pv_power_kw": 4.5,
        "irradiance_w_m2": 800.0,
        "setpoint_kw": 0.0,
    }
    defaults.update(kw)
    return models.TelemetrySample(timestamp_s=t, soc_pct=soc, **defaults)


def codes(report: Any) -> list[str]:
    return [alert.code for alert in report.alerts]


def test_honest_charging_trace_is_clean() -> None:
    # 2 kW for 1 h at 95% charge efficiency stores 1.9 kWh of
    # 13.5 kWh = 14.07 pp, so 50% -> 64.07% is the honest report.
    samples = [
        sample(i * 600.0, 50.0 + 14.074 * i / 6, battery_power_kw=2.0, setpoint_kw=2.0)
        for i in range(7)
    ]
    report = engine.analyze_window(samples)
    assert report.severity == "NONE"
    assert report.alerts == []
    assert report.metrics.integrated_energy_kwh == pytest.approx(1.9)
    assert report.metrics.soc_residual_pp == pytest.approx(0.0, abs=0.01)
    assert report.metrics.max_pv_envelope_ratio < 1.0


def test_honest_discharging_trace_is_clean() -> None:
    # -2 kW for 1 h draws 2 / 0.95 = 2.105 kWh = 15.60 pp.
    samples = [
        sample(
            i * 600.0,
            80.0 - 15.595 * i / 6,
            battery_power_kw=-2.0,
            setpoint_kw=-2.0,
            pv_power_kw=0.0,
            irradiance_w_m2=0.0,
        )
        for i in range(7)
    ]
    report = engine.analyze_window(samples)
    assert report.severity == "NONE"
    assert report.metrics.expected_soc_delta_pp == pytest.approx(-15.595, abs=0.01)


def test_soc_jump_while_idle_is_critical_spoof() -> None:
    samples = [sample(0.0, 40.0), sample(600.0, 55.0), sample(1200.0, 55.0)]
    report = engine.analyze_window(samples)
    assert report.severity == "CRITICAL"
    assert codes(report) == ["SOC_ENERGY_RESIDUAL"]
    assert "T0856" in report.alerts[0].mitre_ics_technique
    assert "safe mode" in report.recommended_action


def test_flat_soc_through_discharge_is_flagged() -> None:
    samples = [
        sample(i * 600.0, 60.0, battery_power_kw=-3.0, setpoint_kw=-3.0)
        for i in range(7)
    ]
    report = engine.analyze_window(samples)
    assert "SOC_ENERGY_RESIDUAL" in codes(report)
    assert report.metrics.soc_residual_pp > 5.0


def test_residual_threshold_boundaries() -> None:
    config = models.DetectorConfig(
        battery_capacity_kwh=10.0, charge_efficiency=1.0, discharge_efficiency=1.0
    )
    # 1 kW for 1 h into 10 kWh explains exactly +10 pp.
    high = engine.analyze_window(
        [sample(0.0, 50.0, battery_power_kw=1.0), sample(3600.0, 62.0, battery_power_kw=1.0)],
        config,
    )
    assert high.severity == "HIGH"
    critical = engine.analyze_window(
        [sample(0.0, 50.0, battery_power_kw=1.0), sample(3600.0, 65.0, battery_power_kw=1.0)],
        config,
    )
    assert critical.severity == "CRITICAL"
    honest = engine.analyze_window(
        [sample(0.0, 50.0, battery_power_kw=1.0), sample(3600.0, 60.0, battery_power_kw=1.0)],
        config,
    )
    assert honest.severity == "NONE"


def test_night_pv_generation_is_critical() -> None:
    samples = [
        sample(0.0, 50.0, pv_power_kw=3.0, irradiance_w_m2=0.0),
        sample(600.0, 50.0, pv_power_kw=3.0, irradiance_w_m2=0.0),
    ]
    report = engine.analyze_window(samples)
    assert report.severity == "CRITICAL"
    assert codes(report) == ["NIGHT_PV_GENERATION"]
    assert "T0832" in report.alerts[0].mitre_ics_technique
    assert report.alerts[0].sample_index == 0


def test_pv_above_clear_sky_envelope_is_flagged() -> None:
    # 200 W/m2 allows about 6.6 * 0.2 * 1.15 + 0.1 = 1.62 kW.
    samples = [
        sample(0.0, 50.0, pv_power_kw=5.0, irradiance_w_m2=200.0),
        sample(600.0, 50.0, pv_power_kw=5.0, irradiance_w_m2=200.0),
    ]
    report = engine.analyze_window(samples)
    assert codes(report) == ["PV_ENVELOPE_EXCEEDED"]
    assert report.metrics.max_pv_envelope_ratio == pytest.approx(5.0 / 1.618, rel=0.01)


def test_setpoint_oscillation_is_flagged_without_rate_alert() -> None:
    samples = [
        sample(i * 60.0, 50.0, setpoint_kw=2.0 if i % 2 == 0 else -2.0)
        for i in range(11)
    ]
    report = engine.analyze_window(samples)
    assert "SETPOINT_OSCILLATION" in codes(report)
    assert "SETPOINT_RATE_EXCEEDED" not in codes(report)
    assert report.metrics.setpoint_reversals == 9
    assert report.severity == "CRITICAL"


def test_setpoint_zscore_outlier_is_flagged() -> None:
    samples = [sample(i * 600.0, 50.0, setpoint_kw=1.0) for i in range(20)]
    samples.append(sample(20 * 600.0, 50.0, setpoint_kw=5.0))
    report = engine.analyze_window(samples)
    assert codes(report) == ["SETPOINT_ZSCORE_OUTLIER"]
    assert report.metrics.max_abs_setpoint_zscore >= 3.0


def test_setpoint_slew_rate_is_flagged() -> None:
    samples = [sample(0.0, 50.0, setpoint_kw=0.0), sample(10.0, 50.0, setpoint_kw=5.0)]
    report = engine.analyze_window(samples)
    assert codes(report) == ["SETPOINT_RATE_EXCEEDED"]
    assert report.metrics.max_setpoint_rate_kw_per_min == pytest.approx(30.0)


def test_small_setpoint_wiggle_is_not_oscillation() -> None:
    samples = [
        sample(i * 60.0, 50.0, setpoint_kw=0.2 if i % 2 == 0 else -0.2)
        for i in range(11)
    ]
    report = engine.analyze_window(samples)
    assert report.severity == "NONE"
    assert report.metrics.setpoint_reversals == 0


def test_window_must_be_judgeable() -> None:
    with pytest.raises(ValueError, match="at least two"):
        engine.analyze_window([sample(0.0, 50.0)])
    with pytest.raises(ValueError, match="strictly increase"):
        engine.analyze_window([sample(600.0, 50.0), sample(600.0, 50.0)])
    with pytest.raises(ValueError, match="strictly increase"):
        engine.analyze_window([sample(600.0, 50.0), sample(0.0, 50.0)])


@pytest.mark.parametrize(
    "overrides",
    [
        {"soc_pct": 101.0},
        {"soc_pct": True},
        {"soc_pct": "50.0"},
        {"pv_power_kw": -1.0},
        {"irradiance_w_m2": float("inf")},
        {"unknown_field": 1.0},
    ],
)
def test_sample_contract_rejects_bad_telemetry(overrides: dict[str, Any]) -> None:
    payload: dict[str, Any] = {
        "timestamp_s": 0.0,
        "soc_pct": 50.0,
        "battery_power_kw": 0.0,
        "pv_power_kw": 1.0,
        "irradiance_w_m2": 500.0,
        "setpoint_kw": 0.0,
    }
    payload.update(overrides)
    with pytest.raises(ValidationError):
        models.TelemetrySample(**payload)


def test_progress_and_readme_guards() -> None:
    progress = (ROOT / "PROGRESS.md").read_text(encoding="utf-8")
    readme = (PROJECT_DIR / "README.md").read_text(encoding="utf-8")
    assert "`[x]` (Physics residual + Z-score)" in progress
    assert "**Project 05 — Day 1**" in progress
    assert "**Project 05 — Day 2**" in progress
    # Earlier close-out guards must survive this edit.
    assert "**Project 04 — Day 1**" in progress
    assert "`[x]` (Docs + IEC 62443 mapping) | Complete |" in progress
    assert "LLM_PROVIDER=sample" in readme
    assert "AI_ALLOW_LIVE_CALLS=false" in readme
    assert "$0/month" in readme
    assert "GET /health" in readme
    assert "/healthz" not in readme
