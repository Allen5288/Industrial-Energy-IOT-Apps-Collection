"""Pydantic contracts for Project 02: AEMO NSW1 Battery Arbitrage Optimizer."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator


class BatteryConfig(BaseModel):
    """Physical battery limits the dispatch schedule must respect.

    Defaults model a common residential unit (13.5 kWh / 5 kW). The
    usable state-of-charge window defaults to 10%-95% rather than the
    full nameplate range, which is how residential systems are
    normally operated to protect cycle life.
    """

    # Day 3 fault hardening: unknown fields are rejected, not
    # silently dropped. A misspelled ``doe_export_limit_kw`` (or a
    # misspelled battery limit) must fail loudly with a 422 rather
    # than optimise as if the caller had set no ceiling at all.
    model_config = ConfigDict(extra="forbid")

    capacity_kwh: float = Field(default=13.5, gt=0.0, le=100_000.0, allow_inf_nan=False)
    max_charge_kw: float = Field(default=5.0, ge=0.0, le=100_000.0, allow_inf_nan=False)
    max_discharge_kw: float = Field(
        default=5.0, ge=0.0, le=100_000.0, allow_inf_nan=False
    )
    soc_min_fraction: float = Field(default=0.10, ge=0.0, le=1.0, allow_inf_nan=False)
    soc_max_fraction: float = Field(default=0.95, ge=0.0, le=1.0, allow_inf_nan=False)
    initial_soc_fraction: float = Field(
        default=0.50, ge=0.0, le=1.0, allow_inf_nan=False
    )
    charge_efficiency: float = Field(
        default=0.95,
        ge=0.10,
        le=1.0,
        allow_inf_nan=False,
        description="Fraction of grid energy that lands in the battery",
    )
    discharge_efficiency: float = Field(
        default=0.95,
        ge=0.10,
        le=1.0,
        allow_inf_nan=False,
        description="Fraction of stored energy delivered to the grid",
    )

    @model_validator(mode="after")
    def _soc_window_is_consistent(self) -> BatteryConfig:
        if self.soc_min_fraction >= self.soc_max_fraction:
            raise ValueError("soc_min_fraction must be below soc_max_fraction")
        if not self.soc_min_fraction <= self.initial_soc_fraction <= self.soc_max_fraction:
            raise ValueError(
                "initial_soc_fraction must sit inside the usable SoC window"
            )
        return self


class OptimizeRequest(BaseModel):
    """One deterministic dispatch optimisation over a price series.

    Prices are AEMO regional reference prices in AUD/MWh (the unit
    AEMO publishes for NSW1), one value per interval. A full day at
    5-minute settlement is 288 intervals; 48 half-hour values work
    the same way with ``interval_minutes=30``.
    """

    model_config = ConfigDict(extra="forbid")

    prices_aud_per_mwh: list[float] = Field(..., min_length=1, max_length=288)
    interval_minutes: int = Field(default=5, ge=1, le=60)
    battery: BatteryConfig = Field(default_factory=BatteryConfig)
    degradation_cost_aud_per_kwh: float = Field(
        default=0.05,
        ge=0.0,
        le=10.0,
        allow_inf_nan=False,
        description="Wear cost per kWh of charge+discharge throughput",
    )
    doe_export_limit_kw: float | None = Field(
        default=None,
        ge=0.0,
        le=100_000.0,
        allow_inf_nan=False,
        description=(
            "Hard DNSP dynamic operating envelope export ceiling from "
            "Project 01; caps discharge power when set"
        ),
    )
    require_terminal_soc: bool = Field(
        default=True,
        description=(
            "End the horizon at or above the starting SoC so profit is "
            "not flattered by draining energy that was never paid for"
        ),
    )
    min_final_soc_fraction: float | None = Field(
        default=None, ge=0.0, le=1.0, allow_inf_nan=False
    )

    @model_validator(mode="after")
    def _prices_within_sanity_bounds(self) -> OptimizeRequest:
        # NaN/inf elements fail this band check too (every comparison
        # with NaN is False), so a non-finite price can never reach
        # the solver as a dispatch signal.
        # Input guard, not a market rule: bundled scenarios span
        # -$45/MWh to the $15,000/MWh evening spike, so anything far
        # outside that band is a caller bug, not a dispatch signal.
        for price in self.prices_aud_per_mwh:
            if not -1_000.0 <= price <= 20_000.0:
                raise ValueError(
                    "prices_aud_per_mwh values must sit between -1000 and 20000"
                )
        if (
            self.min_final_soc_fraction is not None
            and self.min_final_soc_fraction > self.battery.soc_max_fraction
        ):
            raise ValueError("min_final_soc_fraction exceeds the usable SoC window")
        return self


class DispatchInterval(BaseModel):
    index: int
    start_minute: int = Field(description="Minutes from horizon start")
    price_aud_per_mwh: float
    charge_kw: float
    discharge_kw: float
    soc_kwh_end: float = Field(description="Stored energy at interval end")


class OptimizeResult(BaseModel):
    region: str = "NSW1"
    interval_minutes: int
    interval_count: int
    schedule: list[DispatchInterval]
    charged_kwh: float
    discharged_kwh: float
    throughput_kwh: float
    equivalent_full_cycles: float = Field(
        description="Throughput / (2 x capacity): one full charge+discharge"
    )
    energy_revenue_aud: float = Field(description="Discharge earnings at spot price")
    energy_cost_aud: float = Field(
        description="Charge spend at spot price; negative when paid to charge"
    )
    degradation_cost_aud: float
    net_profit_aud: float
    initial_soc_kwh: float
    final_soc_kwh: float
    doe_export_limit_kw: float | None
    solver: str = "HiGHS (scipy.optimize.linprog)"
    solver_status: str


class PriceScenario(BaseModel):
    """A bundled, deterministic NSW1 price profile for demos and tests."""

    name: str
    description: str
    region: str = "NSW1"
    interval_minutes: int = 5
    prices_aud_per_mwh: list[float]
    min_price_aud_per_mwh: float
    max_price_aud_per_mwh: float


class PriceScenarioSummary(BaseModel):
    """Scenario listing entry: shape and price range, no price series.

    ``GET /scenarios`` returns these so a caller can pick a profile
    without downloading 288 prices per scenario; the full series is
    one ``GET /scenarios/{name}`` away.
    """

    name: str
    description: str
    region: str = "NSW1"
    interval_minutes: int = 5
    interval_count: int
    min_price_aud_per_mwh: float
    max_price_aud_per_mwh: float


class ScenarioOptimizeRequest(BaseModel):
    """Optimise a bundled scenario by name instead of uploading prices.

    Same battery/degradation/DOE knobs as ``OptimizeRequest``; the
    price series and interval length come from the named scenario.
    """

    model_config = ConfigDict(extra="forbid")

    scenario: str = Field(default="normal_day", min_length=1, max_length=64)
    battery: BatteryConfig = Field(default_factory=BatteryConfig)
    degradation_cost_aud_per_kwh: float = Field(
        default=0.05,
        ge=0.0,
        le=10.0,
        allow_inf_nan=False,
        description="Wear cost per kWh of charge+discharge throughput",
    )
    doe_export_limit_kw: float | None = Field(
        default=None,
        ge=0.0,
        le=100_000.0,
        allow_inf_nan=False,
        description=(
            "Hard DNSP dynamic operating envelope export ceiling from "
            "Project 01; caps discharge power when set"
        ),
    )
    require_terminal_soc: bool = Field(
        default=True,
        description=(
            "End the horizon at or above the starting SoC so profit is "
            "not flattered by draining energy that was never paid for"
        ),
    )
    min_final_soc_fraction: float | None = Field(
        default=None, ge=0.0, le=1.0, allow_inf_nan=False
    )

    @model_validator(mode="after")
    def _final_soc_floor_within_window(self) -> ScenarioOptimizeRequest:
        if (
            self.min_final_soc_fraction is not None
            and self.min_final_soc_fraction > self.battery.soc_max_fraction
        ):
            raise ValueError("min_final_soc_fraction exceeds the usable SoC window")
        return self
