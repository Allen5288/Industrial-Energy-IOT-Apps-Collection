"""Pydantic contracts for Project 03: SunSpec Modbus edge gateway.

Day 1 is the register map and codec only: these models describe one
simulated inverter/storage snapshot in engineering units, plus the
decoded view of a raw holding-register map. The FastAPI router and
the write safety interlock arrive on Day 2, so nothing here accepts
a register write yet.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator


class InverterSnapshot(BaseModel):
    """Engineering-unit values behind the Model 101/103 points.

    Defaults model a 5 kW three-phase rooftop inverter on a NSW
    230/400 V, 50 Hz supply. ``inverter_model`` selects the SunSpec
    block that will carry the values: 101 (single phase) or 103
    (three phase). Both blocks share one point layout; on Model 101
    the phase B/C points are encoded as not-implemented.
    """

    model_config = ConfigDict(extra="forbid")

    inverter_model: int = Field(default=103)
    ac_current_a: float = Field(default=21.74, ge=0.0, le=10_000.0, allow_inf_nan=False)
    phase_current_a: float | None = Field(
        default=7.25, ge=0.0, le=10_000.0, allow_inf_nan=False
    )
    phase_voltage_v: float = Field(
        default=230.0, gt=0.0, le=1_000.0, allow_inf_nan=False
    )
    ac_power_w: float = Field(
        default=5_000.0, ge=-1_000_000.0, le=1_000_000.0, allow_inf_nan=False
    )
    frequency_hz: float = Field(default=50.0, gt=0.0, le=100.0, allow_inf_nan=False)
    power_factor_pct: float = Field(
        default=100.0, ge=-100.0, le=100.0, allow_inf_nan=False
    )
    lifetime_energy_wh: int = Field(default=12_345_678, ge=0, le=4_294_967_295)
    operating_state: int = Field(
        default=4,
        ge=1,
        le=8,
        description="SunSpec St enum: 1 off, 2 sleeping, 4 MPPT/producing, 7 fault",
    )

    @model_validator(mode="after")
    def _model_is_single_or_three_phase(self) -> InverterSnapshot:
        if self.inverter_model not in (101, 103):
            raise ValueError("inverter_model must be 101 (single phase) or 103")
        return self


class ControlSnapshot(BaseModel):
    """Model 123 immediate-control setpoints, in engineering units.

    The bounds here are the contract for a well-formed snapshot. They
    are not the Day 2 safety interlock: rejecting a hostile or
    out-of-bounds *write* at the edge is a separate check that runs
    before any value reaches a register.
    """

    model_config = ConfigDict(extra="forbid")

    power_limit_pct: float = Field(
        default=100.0,
        ge=0.0,
        le=100.0,
        allow_inf_nan=False,
        description="WMaxLimPct: active-power ceiling as % of rated power",
    )
    power_limit_enabled: bool = Field(default=False, description="WMaxLim_Ena")
    power_factor_setpoint: float = Field(
        default=1.0,
        ge=-1.0,
        le=1.0,
        allow_inf_nan=False,
        description="OutPFSet: signed displacement power factor setpoint",
    )
    power_factor_enabled: bool = Field(default=False, description="OutPFSet_Ena")

    @model_validator(mode="after")
    def _power_factor_setpoint_is_not_zero(self) -> ControlSnapshot:
        if self.power_factor_setpoint == 0.0:
            raise ValueError("power_factor_setpoint must not be zero")
        return self


class StorageSnapshot(BaseModel):
    """Model 124 basic-storage values, in engineering units."""

    model_config = ConfigDict(extra="forbid")

    max_charge_power_w: float = Field(
        default=5_000.0, ge=0.0, le=1_000_000.0, allow_inf_nan=False
    )
    min_reserve_pct: float = Field(
        default=10.0,
        ge=0.0,
        le=100.0,
        allow_inf_nan=False,
        description="MinRsvPct: minimum reserve state of charge, %",
    )
    state_of_charge_pct: float = Field(
        default=63.0,
        ge=0.0,
        le=100.0,
        allow_inf_nan=False,
        description="ChaState: battery state of charge, %",
    )
    charge_state: int = Field(
        default=6,
        ge=1,
        le=7,
        description="SunSpec ChaSt enum: 3 charging, 4 discharging, 6 holding",
    )


class DeviceSnapshot(BaseModel):
    """One complete simulated device: inverter + controls + storage."""

    model_config = ConfigDict(extra="forbid")

    inverter: InverterSnapshot = Field(default_factory=InverterSnapshot)
    controls: ControlSnapshot = Field(default_factory=ControlSnapshot)
    storage: StorageSnapshot = Field(default_factory=StorageSnapshot)


class DecodedPoint(BaseModel):
    """One register point after scale-factor decoding.

    ``value`` is ``None`` when the device reports the point as
    not-implemented (the SunSpec sentinel for its type). A sentinel
    must never be scaled into a plausible-looking engineering value:
    an unimplemented ``ChaState`` of ``0xFFFF`` at SF -2 would
    otherwise read as a 655.35 % state of charge.
    """

    model_config = ConfigDict(extra="forbid")

    model_id: int
    name: str
    address: int = Field(description="Holding-register address in this map")
    offset: int = Field(description="Offset from the model's ID register")
    point_type: str
    unit: str
    raw_words: list[int]
    raw_hex: str
    scale_factor: int | None = None
    value: float | None = None


class ModelBlock(BaseModel):
    """One SunSpec model block found while walking the chain."""

    model_config = ConfigDict(extra="forbid")

    model_id: int
    address: int = Field(description="Address of the model ID register")
    length: int = Field(description="L: registers following the ID/L header")


class DecodedRegisterMap(BaseModel):
    """Result of walking and decoding a raw holding-register map."""

    model_config = ConfigDict(extra="forbid")

    base_address: int
    blocks: list[ModelBlock]
    points: list[DecodedPoint]

    def point(self, name: str) -> DecodedPoint:
        """Return the decoded point called ``name`` or raise KeyError."""
        for decoded in self.points:
            if decoded.name == name:
                return decoded
        raise KeyError(f"No decoded point named {name!r} in this map")
