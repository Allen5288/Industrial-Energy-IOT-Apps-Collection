"""Pydantic contracts for Project 05: OT physics anomaly detector.

Day 1 is the deterministic core only: a telemetry window in, a
physics-residual report out. No router yet (Day 2 mounts
``/api/v1/p05``), no live device connection at any stage -- samples
are described values, never polled from real plant.

Sign convention, fixed here so every later day agrees:
``battery_power_kw > 0`` charges the battery (energy into storage),
``battery_power_kw < 0`` discharges it. ``setpoint_kw`` uses the
same convention for the commanded value.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _reject_bool_and_str(value: Any) -> Any:
    """Numeric telemetry must arrive as a number, not a claim.

    ``True`` is an ``int`` subclass in Python and ``"5.0"`` coerces
    cleanly, so both would otherwise slip into a physics check as
    plausible values. Reject them at the contract, the same way
    Project 04 rejects coerced packet fields.
    """
    if isinstance(value, (bool, str)):
        raise ValueError("numeric telemetry fields must be numbers")
    return value


class Severity(StrEnum):
    NONE = "NONE"
    LOW = "LOW"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class TelemetrySample(BaseModel):
    """One timestamped inverter/battery telemetry reading."""

    model_config = ConfigDict(extra="forbid")

    timestamp_s: float = Field(ge=0.0, allow_inf_nan=False)
    soc_pct: float = Field(ge=0.0, le=100.0, allow_inf_nan=False)
    battery_power_kw: float = Field(allow_inf_nan=False)
    pv_power_kw: float = Field(ge=0.0, allow_inf_nan=False)
    irradiance_w_m2: float = Field(ge=0.0, le=1600.0, allow_inf_nan=False)
    setpoint_kw: float = Field(allow_inf_nan=False)

    @field_validator(
        "timestamp_s",
        "soc_pct",
        "battery_power_kw",
        "pv_power_kw",
        "irradiance_w_m2",
        "setpoint_kw",
        mode="before",
    )
    @classmethod
    def _numeric_only(cls, value: Any) -> Any:
        return _reject_bool_and_str(value)


class DetectorConfig(BaseModel):
    """Site constants and thresholds for the three Day 1 checks.

    Defaults describe a 13.5 kWh / 5 kW residential battery with a
    6.6 kW PV array. Thresholds are deliberately wide: Day 1 proves
    the residuals separate honest traces from spoofed ones, Day 3
    tunes precision/recall across normal and attack traces.
    """

    model_config = ConfigDict(extra="forbid")

    battery_capacity_kwh: float = Field(default=13.5, gt=0.0, allow_inf_nan=False)
    pv_capacity_kw: float = Field(default=6.6, gt=0.0, allow_inf_nan=False)
    charge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0, allow_inf_nan=False)
    discharge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0, allow_inf_nan=False)
    # Energy-conservation residual, in SoC percentage points.
    soc_residual_high_pp: float = Field(default=2.0, gt=0.0, allow_inf_nan=False)
    soc_residual_critical_pp: float = Field(default=5.0, gt=0.0, allow_inf_nan=False)
    # PV envelope: at/below this irradiance it is effectively night.
    night_irradiance_w_m2: float = Field(default=5.0, ge=0.0, allow_inf_nan=False)
    pv_envelope_tolerance: float = Field(default=1.15, ge=1.0, allow_inf_nan=False)
    pv_envelope_floor_kw: float = Field(default=0.1, ge=0.0, allow_inf_nan=False)
    # Setpoint statistics.
    z_score_high: float = Field(default=3.0, gt=0.0, allow_inf_nan=False)
    min_samples_for_zscore: int = Field(default=5, ge=3)
    oscillation_min_reversals: int = Field(default=4, ge=1)
    oscillation_min_amplitude_kw: float = Field(default=0.5, gt=0.0, allow_inf_nan=False)
    max_setpoint_rate_kw_per_min: float = Field(default=10.0, gt=0.0, allow_inf_nan=False)

    @field_validator("*", mode="before")
    @classmethod
    def _numeric_only(cls, value: Any) -> Any:
        return _reject_bool_and_str(value)


class AnomalyAlert(BaseModel):
    """One fired check, with the numbers that fired it."""

    model_config = ConfigDict(extra="forbid")

    code: str
    severity: Severity
    mitre_ics_technique: str
    message: str
    observed: float
    threshold: float
    sample_index: int | None = None


class ResidualMetrics(BaseModel):
    """The measured residuals behind a report, alert or not."""

    model_config = ConfigDict(extra="forbid")

    sample_count: int
    window_seconds: float
    integrated_energy_kwh: float
    expected_soc_delta_pp: float
    reported_soc_delta_pp: float
    soc_residual_pp: float
    max_pv_envelope_ratio: float
    max_abs_setpoint_zscore: float
    max_setpoint_rate_kw_per_min: float
    setpoint_reversals: int


class AnomalyReport(BaseModel):
    """Detector verdict for one telemetry window."""

    model_config = ConfigDict(extra="forbid")

    severity: Severity
    alerts: list[AnomalyAlert]
    metrics: ResidualMetrics
    recommended_action: str
