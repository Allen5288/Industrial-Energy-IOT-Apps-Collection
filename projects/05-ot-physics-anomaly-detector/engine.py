"""Physics residual & Z-score detector (Day 1).

Spoofed telemetry usually looks plausible field by field: a SoC in
range, a PV output under nameplate, a setpoint within limits. What
it cannot easily fake is *consistency between fields over time*,
because the attacker would have to integrate the same physics the
plant obeys. This engine checks three such consistencies, all
deterministic arithmetic -- no model, no network, no randomness:

1. **Energy conservation.** Trapezoidally integrate battery power
   (efficiency-adjusted per direction) and compare the implied SoC
   change against the reported one. A SoC that jumps while the
   battery sits idle, or stays flat through a hard discharge, is a
   reporting spoof regardless of how reasonable each value looks.
2. **Clear-sky PV envelope.** PV output is bounded by irradiance:
   roughly ``capacity * irradiance / 1000`` plus tolerance. Output
   at night, or far above the envelope, is physically impossible
   for the stated conditions.
3. **Setpoint statistics.** A population Z-score over the window
   flags outlier commands, the rate-of-change bounds how fast a
   legitimate controller slews, and repeated direction reversals
   at amplitude catch hunting/oscillation wear attacks that stay
   inside every static limit.

Day 1 scope is this engine plus its models and tests. Day 2 mounts
it on the gateway with prebuilt attack traces; Day 3 measures
precision/recall. Nothing here actuates plant: the output is a
severity, the alerts with their numbers, and a recommended
safe-mode action for a human or a downstream interlock to take.
"""

from __future__ import annotations

import math
import statistics

from .models import (
    AnomalyAlert,
    AnomalyReport,
    DetectorConfig,
    ResidualMetrics,
    Severity,
    TelemetrySample,
)

# MITRE ATT&CK for ICS technique IDs cited by the alerts.
T_SPOOF_REPORTING = "T0856 Spoof Reporting Message"
T_MANIPULATION_OF_VIEW = "T0832 Manipulation of View"
T_MANIPULATION_OF_CONTROL = "T0831 Manipulation of Control"

_SEVERITY_ORDER = {
    Severity.NONE: 0,
    Severity.LOW: 1,
    Severity.HIGH: 2,
    Severity.CRITICAL: 3,
}

_RECOMMENDED_ACTION = {
    Severity.NONE: "No action; telemetry is consistent with plant physics.",
    Severity.LOW: "Log and watch; re-check on the next telemetry window.",
    Severity.HIGH: (
        "Distrust this source for dispatch decisions; hold last known-good "
        "setpoint and raise an operator alarm."
    ),
    Severity.CRITICAL: (
        "Enter safe mode: freeze setpoints at the local failsafe, isolate "
        "the reporting source, and investigate before re-enabling control."
    ),
}


def _stored_energy_kwh(
    first: TelemetrySample, second: TelemetrySample, config: DetectorConfig
) -> float:
    """Efficiency-adjusted energy into storage over one interval.

    Trapezoidal on power; the efficiency applies to the interval's
    mean direction -- charging stores ``eta_c`` of what flows in,
    discharging draws ``1 / eta_d`` of what flows out.
    """
    dt_hours = (second.timestamp_s - first.timestamp_s) / 3600.0
    mean_kw = (first.battery_power_kw + second.battery_power_kw) / 2.0
    energy_kwh = mean_kw * dt_hours
    if energy_kwh >= 0.0:
        return energy_kwh * config.charge_efficiency
    return energy_kwh / config.discharge_efficiency


def _pv_envelope_kw(sample: TelemetrySample, config: DetectorConfig) -> float:
    """Upper bound on honest PV output at this irradiance."""
    clear_sky_kw = config.pv_capacity_kw * sample.irradiance_w_m2 / 1000.0
    return clear_sky_kw * config.pv_envelope_tolerance + config.pv_envelope_floor_kw


def _setpoint_stats(
    samples: list[TelemetrySample], config: DetectorConfig
) -> tuple[float, float, int]:
    """Return (max |Z-score|, max rate kW/min, direction reversals)."""
    setpoints = [s.setpoint_kw for s in samples]
    max_abs_z = 0.0
    if len(setpoints) >= config.min_samples_for_zscore:
        spread = statistics.pstdev(setpoints)
        if spread > 0.0:
            mean = statistics.fmean(setpoints)
            max_abs_z = max(abs(v - mean) / spread for v in setpoints)

    max_rate = 0.0
    reversals = 0
    previous_sign = 0
    for first, second in zip(samples, samples[1:], strict=False):
        delta_kw = second.setpoint_kw - first.setpoint_kw
        dt_min = (second.timestamp_s - first.timestamp_s) / 60.0
        max_rate = max(max_rate, abs(delta_kw) / dt_min)
        if abs(delta_kw) >= config.oscillation_min_amplitude_kw:
            sign = 1 if delta_kw > 0 else -1
            if previous_sign and sign != previous_sign:
                reversals += 1
            previous_sign = sign
    return max_abs_z, max_rate, reversals


def analyze_window(
    samples: list[TelemetrySample],
    config: DetectorConfig | None = None,
) -> AnomalyReport:
    """Run all three checks over one telemetry window.

    Raises ``ValueError`` for a window that cannot be judged: fewer
    than two samples, or timestamps that do not strictly increase
    (a replayed or reordered trace is a data problem to surface,
    not something to silently sort into looking honest).
    """
    config = config or DetectorConfig()
    if len(samples) < 2:
        raise ValueError("telemetry window needs at least two samples")
    for first, second in zip(samples, samples[1:], strict=False):
        if second.timestamp_s <= first.timestamp_s:
            raise ValueError("sample timestamps must strictly increase")

    alerts: list[AnomalyAlert] = []

    # 1. Energy conservation: integrated power vs reported SoC.
    integrated_kwh = sum(
        _stored_energy_kwh(first, second, config)
        for first, second in zip(samples, samples[1:], strict=False)
    )
    expected_delta_pp = integrated_kwh / config.battery_capacity_kwh * 100.0
    reported_delta_pp = samples[-1].soc_pct - samples[0].soc_pct
    residual_pp = reported_delta_pp - expected_delta_pp
    if abs(residual_pp) >= config.soc_residual_critical_pp:
        alerts.append(
            AnomalyAlert(
                code="SOC_ENERGY_RESIDUAL",
                severity=Severity.CRITICAL,
                mitre_ics_technique=T_SPOOF_REPORTING,
                message=(
                    f"Reported SoC moved {reported_delta_pp:+.2f} pp but integrated "
                    f"battery power explains {expected_delta_pp:+.2f} pp "
                    f"(residual {residual_pp:+.2f} pp)."
                ),
                observed=abs(residual_pp),
                threshold=config.soc_residual_critical_pp,
            )
        )
    elif abs(residual_pp) >= config.soc_residual_high_pp:
        alerts.append(
            AnomalyAlert(
                code="SOC_ENERGY_RESIDUAL",
                severity=Severity.HIGH,
                mitre_ics_technique=T_SPOOF_REPORTING,
                message=(
                    f"Reported SoC moved {reported_delta_pp:+.2f} pp but integrated "
                    f"battery power explains {expected_delta_pp:+.2f} pp "
                    f"(residual {residual_pp:+.2f} pp)."
                ),
                observed=abs(residual_pp),
                threshold=config.soc_residual_high_pp,
            )
        )

    # 2. Clear-sky PV envelope, worst sample wins the alert.
    max_ratio = 0.0
    worst_index: int | None = None
    for index, sample in enumerate(samples):
        ratio = sample.pv_power_kw / _pv_envelope_kw(sample, config)
        if ratio > max_ratio:
            max_ratio = ratio
            worst_index = index
    if worst_index is not None and max_ratio > 1.0:
        worst = samples[worst_index]
        night = worst.irradiance_w_m2 <= config.night_irradiance_w_m2
        alerts.append(
            AnomalyAlert(
                code="NIGHT_PV_GENERATION" if night else "PV_ENVELOPE_EXCEEDED",
                severity=Severity.CRITICAL if night or max_ratio >= 2.0 else Severity.HIGH,
                mitre_ics_technique=T_MANIPULATION_OF_VIEW,
                message=(
                    f"PV reports {worst.pv_power_kw:.2f} kW at "
                    f"{worst.irradiance_w_m2:.0f} W/m2 irradiance; envelope "
                    f"allows {_pv_envelope_kw(worst, config):.2f} kW "
                    f"({max_ratio:.2f}x)."
                ),
                observed=max_ratio,
                threshold=1.0,
                sample_index=worst_index,
            )
        )

    # 3. Setpoint statistics: Z-score, slew rate, oscillation.
    max_abs_z, max_rate, reversals = _setpoint_stats(samples, config)
    if max_abs_z >= config.z_score_high:
        alerts.append(
            AnomalyAlert(
                code="SETPOINT_ZSCORE_OUTLIER",
                severity=Severity.HIGH,
                mitre_ics_technique=T_MANIPULATION_OF_CONTROL,
                message=(
                    f"Setpoint Z-score reaches {max_abs_z:.2f} within the window; "
                    "one command sits far outside the window's own distribution."
                ),
                observed=max_abs_z,
                threshold=config.z_score_high,
            )
        )
    if max_rate > config.max_setpoint_rate_kw_per_min:
        alerts.append(
            AnomalyAlert(
                code="SETPOINT_RATE_EXCEEDED",
                severity=Severity.HIGH,
                mitre_ics_technique=T_MANIPULATION_OF_CONTROL,
                message=(
                    f"Setpoint slews at {max_rate:.2f} kW/min, above the "
                    f"{config.max_setpoint_rate_kw_per_min:.2f} kW/min a "
                    "legitimate controller uses."
                ),
                observed=max_rate,
                threshold=config.max_setpoint_rate_kw_per_min,
            )
        )
    if reversals >= config.oscillation_min_reversals:
        alerts.append(
            AnomalyAlert(
                code="SETPOINT_OSCILLATION",
                severity=Severity.CRITICAL if reversals >= 2 * config.oscillation_min_reversals
                else Severity.HIGH,
                mitre_ics_technique=T_MANIPULATION_OF_CONTROL,
                message=(
                    f"Setpoint reverses direction {reversals} times at "
                    f">= {config.oscillation_min_amplitude_kw:.2f} kW amplitude; "
                    "sustained hunting wears the inverter and battery."
                ),
                observed=float(reversals),
                threshold=float(config.oscillation_min_reversals),
            )
        )

    severity = max(
        (alert.severity for alert in alerts),
        key=lambda value: _SEVERITY_ORDER[value],
        default=Severity.NONE,
    )
    metrics = ResidualMetrics(
        sample_count=len(samples),
        window_seconds=samples[-1].timestamp_s - samples[0].timestamp_s,
        integrated_energy_kwh=integrated_kwh,
        expected_soc_delta_pp=expected_delta_pp,
        reported_soc_delta_pp=reported_delta_pp,
        soc_residual_pp=residual_pp,
        max_pv_envelope_ratio=max_ratio,
        max_abs_setpoint_zscore=max_abs_z,
        max_setpoint_rate_kw_per_min=max_rate,
        setpoint_reversals=reversals,
    )
    if not math.isfinite(metrics.soc_residual_pp):  # pragma: no cover - inputs are finite
        raise ValueError("non-finite residual")
    return AnomalyReport(
        severity=severity,
        alerts=alerts,
        metrics=metrics,
        recommended_action=_RECOMMENDED_ACTION[severity],
    )
