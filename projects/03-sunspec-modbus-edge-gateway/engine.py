"""SunSpec Modbus register map and binary/scale-factor codec (Day 1).

A SunSpec device exposes holding registers as a chain of
self-describing model blocks. The map starts with the ASCII marker
``SunS`` (``0x5375 0x6E53``); each block then opens with a model ID
and a length ``L`` (registers following the two-register header), so
the next block sits at ``address + 2 + L`` and the chain ends with
ID ``0xFFFF``, length ``0``. A reader must walk that chain rather
than hard-code addresses: which models a device carries, and in what
order, moves every later block.

Integer models (101/103 inverter, 123 immediate controls, 124 basic
storage) carry each value as a raw integer plus a separate scale
factor register (``sunssf``, a signed power-of-ten exponent):

    engineering value = raw x 10 ** SF

The scale factor is part of the reading, never a constant to assume:
the same 5,500 W can arrive as raw 5500 at SF 0 or raw 550 at SF 1,
and a power limit of 80.0 % written as raw 80 into a register whose
SF is -1 curtails the plant to 8 %. This codec therefore always
reads the SF register beside the value, and treats the SunSpec
not-implemented sentinels (``0xFFFF`` unsigned, ``0x8000`` signed)
as "no value" instead of scaling them into plausible nonsense.

Scope: Day 1 codec plus the Day 2 write interlock at the end of
this module. Day 1 scope was: a curated subset of points (the ones the edge
gateway will read and, from Day 2, guard writes to), encoded into a
simulated map and decoded back. There is no Modbus TCP socket, no
Common Model (1) identity strings, and no write path yet; the safety
interlock is Day 2 and store-and-forward is Day 3.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .models import (
    DecodedPoint,
    DecodedRegisterMap,
    DeviceSnapshot,
    ModelBlock,
    WriteDecision,
)

BASE_ADDRESS = 40_000
SUNSPEC_ID_WORDS = (0x5375, 0x6E53)  # ASCII "SunS"
END_MODEL_ID = 0xFFFF

# L values for the blocks this simulator emits. Model 101 and 103
# share one 50-register point layout; 123 and 124 are 24 each.
MODEL_LENGTHS = {101: 50, 103: 50, 123: 24, 124: 24}

# A scale factor is a small signed exponent in every real map
# (typically -4..3). Anything outside this band is a corrupt read,
# not a value to scale by.
_SF_MIN, _SF_MAX = -10, 10

# Raw ranges per point type, excluding the not-implemented sentinel
# at the top (unsigned) or bottom (signed) of each range.
_RAW_RANGES = {
    "uint16": (0, 0xFFFE),
    "enum16": (0, 0xFFFE),
    "int16": (-0x7FFF, 0x7FFF),
    "sunssf": (-0x7FFF, 0x7FFF),
    "acc32": (0, 0xFFFF_FFFF),
}
_SENTINEL_WORDS = {"uint16": 0xFFFF, "enum16": 0xFFFF, "int16": 0x8000, "sunssf": 0x8000}
_WORD_COUNTS = {"uint16": 1, "enum16": 1, "int16": 1, "sunssf": 1, "acc32": 2}


@dataclass(frozen=True)
class RegisterDef:
    """One modelled point. Offsets count from the model's ID register."""

    model_id: int  # 103 stands for the shared 101/103 inverter layout
    name: str
    offset: int
    point_type: str
    unit: str
    scale_factor_name: str | None = None
    scale_factor_offset: int | None = None
    default_scale_factor: int | None = None  # None: chosen to fit (W, WChaMax)
    access: str = "R"
    description: str = ""


# Curated subset, in SunSpec point order per model. Points not listed
# here (line-to-line voltages, VA/VAr, DC side, temperatures, event
# bitfields, timers) are not modelled on Day 1 and read back as
# not-implemented in the simulated map.
REGISTER_MAP: tuple[RegisterDef, ...] = (
    # Model 101/103 inverter (integer + scale factor).
    RegisterDef(103, "A", 2, "uint16", "A", "A_SF", 6, -2, description="AC current"),
    RegisterDef(103, "AphA", 3, "uint16", "A", "A_SF", 6, -2, description="Phase A current"),
    RegisterDef(103, "AphB", 4, "uint16", "A", "A_SF", 6, -2, description="Phase B current"),
    RegisterDef(103, "AphC", 5, "uint16", "A", "A_SF", 6, -2, description="Phase C current"),
    RegisterDef(103, "A_SF", 6, "sunssf", "", description="Current scale factor"),
    RegisterDef(103, "PhVphA", 10, "uint16", "V", "V_SF", 13, -1, description="Phase A voltage"),
    RegisterDef(103, "PhVphB", 11, "uint16", "V", "V_SF", 13, -1, description="Phase B voltage"),
    RegisterDef(103, "PhVphC", 12, "uint16", "V", "V_SF", 13, -1, description="Phase C voltage"),
    RegisterDef(103, "V_SF", 13, "sunssf", "", description="Voltage scale factor"),
    RegisterDef(103, "W", 14, "int16", "W", "W_SF", 15, None, description="AC active power"),
    RegisterDef(103, "W_SF", 15, "sunssf", "", description="Power scale factor"),
    RegisterDef(103, "Hz", 16, "uint16", "Hz", "Hz_SF", 17, -2, description="Grid frequency"),
    RegisterDef(103, "Hz_SF", 17, "sunssf", "", description="Frequency scale factor"),
    RegisterDef(103, "PF", 22, "int16", "%", "PF_SF", 23, -2, description="Power factor"),
    RegisterDef(103, "PF_SF", 23, "sunssf", "", description="Power factor scale factor"),
    RegisterDef(103, "WH", 24, "acc32", "Wh", "WH_SF", 26, 0, description="Lifetime AC energy"),
    RegisterDef(103, "WH_SF", 26, "sunssf", "", description="Energy scale factor"),
    RegisterDef(103, "St", 38, "enum16", "", description="Operating state"),
    # Model 123 immediate controls (the Day 2 interlock guards these).
    RegisterDef(
        123, "WMaxLimPct", 5, "uint16", "%", "WMaxLimPct_SF", 23, -2, "RW",
        "Active-power limit, % of rated power",
    ),
    RegisterDef(123, "WMaxLim_Ena", 9, "enum16", "", access="RW",
                description="Power limit enable (0/1)"),
    RegisterDef(
        123, "OutPFSet", 10, "int16", "PF", "OutPFSet_SF", 24, -4, "RW",
        "Power factor setpoint",
    ),
    RegisterDef(123, "OutPFSet_Ena", 14, "enum16", "", access="RW",
                description="Power factor setpoint enable (0/1)"),
    RegisterDef(123, "WMaxLimPct_SF", 23, "sunssf", "", description="Power limit scale factor"),
    RegisterDef(123, "OutPFSet_SF", 24, "sunssf", "", description="PF setpoint scale factor"),
    # Model 124 basic storage.
    RegisterDef(
        124, "WChaMax", 2, "uint16", "W", "WChaMax_SF", 18, None, "RW",
        "Maximum charge power",
    ),
    RegisterDef(
        124, "MinRsvPct", 7, "uint16", "%", "MinRsvPct_SF", 21, -2, "RW",
        "Minimum reserve state of charge",
    ),
    RegisterDef(
        124, "ChaState", 8, "uint16", "%", "ChaState_SF", 22, -2,
        description="State of charge",
    ),
    RegisterDef(124, "ChaSt", 11, "enum16", "", description="Charge state"),
    RegisterDef(124, "WChaMax_SF", 18, "sunssf", "", description="Charge power scale factor"),
    RegisterDef(124, "MinRsvPct_SF", 21, "sunssf", "", description="Reserve scale factor"),
    RegisterDef(124, "ChaState_SF", 22, "sunssf", "", description="State of charge scale factor"),
)

_POINTS_BY_MODEL: dict[int, tuple[RegisterDef, ...]] = {
    model_id: tuple(point for point in REGISTER_MAP if point.model_id == model_id)
    for model_id in (103, 123, 124)
}


def _check_scale_factor(scale_factor: int) -> None:
    if not _SF_MIN <= scale_factor <= _SF_MAX:
        raise ValueError(
            f"Scale factor {scale_factor} is outside the sane band "
            f"{_SF_MIN}..{_SF_MAX}; treating the read as corrupt"
        )


def encode_scaled(value: float, scale_factor: int, point_type: str) -> int:
    """Encode an engineering value as a raw integer at ``scale_factor``.

    Quantisation is round-half-to-even at the register resolution
    (``10 ** SF`` engineering units per count), so encoding is lossy
    by design: 230.04 V at SF -1 stores raw 2300 and reads back as
    230.0 V. Raises ``ValueError`` for non-finite values, absurd
    scale factors, overflow, and raw values that would collide with
    the not-implemented sentinel.
    """
    _check_scale_factor(scale_factor)
    if point_type not in _RAW_RANGES:
        raise ValueError(f"Unknown point type {point_type!r}")
    if not math.isfinite(value):
        raise ValueError(f"Cannot encode non-finite value {value!r}")
    raw = round(value / 10**scale_factor)
    low, high = _RAW_RANGES[point_type]
    if not low <= raw <= high:
        raise ValueError(
            f"Value {value} at scale factor {scale_factor} gives raw {raw}, "
            f"outside the {point_type} range {low}..{high} "
            "(sentinel excluded); choose a larger scale factor"
        )
    return raw


def encode_words(value: float, scale_factor: int, point_type: str) -> list[int]:
    """Encode a value as big-endian 16-bit holding-register words."""
    raw = encode_scaled(value, scale_factor, point_type)
    if point_type == "acc32":
        return [(raw >> 16) & 0xFFFF, raw & 0xFFFF]
    return [raw & 0xFFFF]


def decode_words(words: list[int], scale_factor: int, point_type: str) -> float | None:
    """Decode register words to an engineering value, or ``None``.

    ``None`` means the device reported the point as not-implemented.
    It is returned, never scaled: ``0xFFFF`` at SF -2 is not 655.35.
    """
    _check_scale_factor(scale_factor)
    if point_type not in _WORD_COUNTS:
        raise ValueError(f"Unknown point type {point_type!r}")
    if len(words) != _WORD_COUNTS[point_type]:
        raise ValueError(f"{point_type} needs {_WORD_COUNTS[point_type]} word(s)")
    for word in words:
        if not 0 <= word <= 0xFFFF:
            raise ValueError(f"Register word {word} is outside 0..65535")
    if point_type == "acc32":
        raw = (words[0] << 16) | words[1]
    elif words[0] == _SENTINEL_WORDS[point_type]:
        return None
    elif point_type in ("int16", "sunssf"):
        raw = words[0] - 0x1_0000 if words[0] & 0x8000 else words[0]
    else:
        raw = words[0]
    return raw * 10**scale_factor


def choose_scale_factor(value: float, point_type: str) -> int:
    """Smallest non-negative SF whose raw value fits the point type.

    Used for the wide-range power points: 5,000 W encodes at SF 0,
    55,000 W at SF 1 (raw 5500), so a large inverter never overflows
    the int16 ``W`` register. The search starts at SF 0, matching how
    real devices report power (1 W resolution or coarser, never
    tenths of a watt). Readers must still use the SF register from
    the map; this only decides what the simulator writes there.
    """
    if value == 0:
        return 0
    for scale_factor in range(0, _SF_MAX + 1):
        try:
            encode_scaled(value, scale_factor, point_type)
        except ValueError:
            continue
        return scale_factor
    raise ValueError(f"No scale factor in 0..{_SF_MAX} fits {value} as {point_type}")


def _snapshot_values(snapshot: DeviceSnapshot) -> dict[str, float | None]:
    """Engineering values by point name; ``None`` = not-implemented."""
    inverter, controls, storage = snapshot.inverter, snapshot.controls, snapshot.storage
    three_phase = inverter.inverter_model == 103
    # Balanced three-phase assumption for the simulator: phase B/C
    # mirror phase A. A single-phase Model 101 reports them as
    # not-implemented instead of inventing phases it does not have.
    phase_b_current = inverter.phase_current_a if three_phase else None
    phase_b_voltage = inverter.phase_voltage_v if three_phase else None
    return {
        "A": inverter.ac_current_a,
        "AphA": inverter.phase_current_a,
        "AphB": phase_b_current,
        "AphC": phase_b_current,
        "PhVphA": inverter.phase_voltage_v,
        "PhVphB": phase_b_voltage,
        "PhVphC": phase_b_voltage,
        "W": inverter.ac_power_w,
        "Hz": inverter.frequency_hz,
        "PF": inverter.power_factor_pct,
        "WH": float(inverter.lifetime_energy_wh),
        "St": float(inverter.operating_state),
        "WMaxLimPct": controls.power_limit_pct,
        "WMaxLim_Ena": 1.0 if controls.power_limit_enabled else 0.0,
        "OutPFSet": controls.power_factor_setpoint,
        "OutPFSet_Ena": 1.0 if controls.power_factor_enabled else 0.0,
        "WChaMax": storage.max_charge_power_w,
        "MinRsvPct": storage.min_reserve_pct,
        "ChaState": storage.state_of_charge_pct,
        "ChaSt": float(storage.charge_state),
    }


def build_register_map(
    snapshot: DeviceSnapshot | None = None, base_address: int = BASE_ADDRESS
) -> dict[int, int]:
    """Encode a snapshot as an address -> word holding-register map.

    Chain layout: ``SunS`` marker, inverter block (101 or 103),
    Model 123 controls, Model 124 storage, end marker. Unmodelled
    registers inside each block read as ``0xFFFF`` (not-implemented),
    which is how a sparse vendor map presents points it does not
    support. Absolute addresses follow from the chain; only the base
    is fixed.
    """
    snapshot = snapshot or DeviceSnapshot()
    values = _snapshot_values(snapshot)
    registers: dict[int, int] = {
        base_address: SUNSPEC_ID_WORDS[0],
        base_address + 1: SUNSPEC_ID_WORDS[1],
    }
    address = base_address + 2
    for model_id in (snapshot.inverter.inverter_model, 123, 124):
        length = MODEL_LENGTHS[model_id]
        registers[address] = model_id
        registers[address + 1] = length
        for offset in range(2, length + 2):
            registers[address + offset] = 0xFFFF
        layout_id = 103 if model_id in (101, 103) else model_id
        scale_factors: dict[int, int] = {}
        for point in _POINTS_BY_MODEL[layout_id]:
            if point.point_type == "sunssf":
                continue
            value = values[point.name]
            if value is None:
                registers[address + point.offset] = _SENTINEL_WORDS[point.point_type]
                continue
            if point.scale_factor_offset is None:
                words = encode_words(value, 0, point.point_type)
            else:
                scale_factor = point.default_scale_factor
                if scale_factor is None:
                    scale_factor = choose_scale_factor(value, point.point_type)
                scale_factors[point.scale_factor_offset] = scale_factor
                words = encode_words(value, scale_factor, point.point_type)
            for index, word in enumerate(words):
                registers[address + point.offset + index] = word
        for sf_offset, scale_factor in scale_factors.items():
            registers[address + sf_offset] = encode_words(scale_factor, 0, "sunssf")[0]
        address += length + 2
    registers[address] = END_MODEL_ID
    registers[address + 1] = 0
    return registers


def decode_register_map(
    registers: dict[int, int] | list[int], base_address: int = BASE_ADDRESS
) -> DecodedRegisterMap:
    """Walk a raw map's model chain and decode the modelled points.

    Unknown model blocks are skipped by their stated length, exactly
    as a reader meeting a vendor block it does not model must do.
    A missing ``SunS`` marker, a truncated block, or a chain that
    runs off the supplied registers raises ``ValueError``; partial
    data is never decoded as if it were complete. If a known model
    appears twice, the first block wins and the repeat is skipped.
    """
    if isinstance(registers, list):
        registers = {base_address + index: word for index, word in enumerate(registers)}
    for word in registers.values():
        if not 0 <= word <= 0xFFFF:
            raise ValueError(f"Register word {word} is outside 0..65535")
    marker = (registers.get(base_address), registers.get(base_address + 1))
    if marker != SUNSPEC_ID_WORDS:
        raise ValueError(
            f"No SunS marker at base address {base_address}: got {marker}, "
            f"expected {SUNSPEC_ID_WORDS}"
        )

    blocks: list[ModelBlock] = []
    points: list[DecodedPoint] = []
    decoded_models: set[int] = set()
    address = base_address + 2
    while True:
        if address not in registers or address + 1 not in registers:
            raise ValueError(f"Model chain is truncated at address {address}")
        model_id, length = registers[address], registers[address + 1]
        if model_id == END_MODEL_ID:
            break
        if length == 0:
            raise ValueError(f"Model {model_id} at {address} declares length 0")
        for offset in range(2, length + 2):
            if address + offset not in registers:
                raise ValueError(
                    f"Model {model_id} at {address} is truncated: "
                    f"register {address + offset} is missing"
                )
        blocks.append(ModelBlock(model_id=model_id, address=address, length=length))
        layout_id = 103 if model_id in (101, 103) else model_id
        if layout_id in _POINTS_BY_MODEL and layout_id not in decoded_models:
            decoded_models.add(layout_id)
            points.extend(_decode_block(registers, address, model_id, length, layout_id))
        address += length + 2
    return DecodedRegisterMap(base_address=base_address, blocks=blocks, points=points)


def _decode_block(
    registers: dict[int, int], address: int, model_id: int, length: int, layout_id: int
) -> list[DecodedPoint]:
    decoded: list[DecodedPoint] = []
    for point in _POINTS_BY_MODEL[layout_id]:
        # A vendor block shorter than the full model simply does not
        # carry the later points; skip them rather than read into
        # the next block's header.
        if point.offset + _WORD_COUNTS[point.point_type] > length + 2:
            continue
        words = [
            registers[address + point.offset + index]
            for index in range(_WORD_COUNTS[point.point_type])
        ]
        scale_factor: int | None = None
        if point.point_type == "sunssf":
            value = decode_words(words, 0, "sunssf")
            scale_factor = int(value) if value is not None else None
        elif point.scale_factor_offset is not None:
            if point.scale_factor_offset > length + 1:
                sf_value = None
            else:
                sf_value = decode_words(
                    [registers[address + point.scale_factor_offset]], 0, "sunssf"
                )
            if sf_value is None:
                # Value present but its scale factor is not: the
                # reading cannot be interpreted, so report no value
                # rather than assume SF 0.
                value = None
            else:
                scale_factor = int(sf_value)
                value = decode_words(words, scale_factor, point.point_type)
        else:
            value = decode_words(words, 0, point.point_type)
        decoded.append(
            DecodedPoint(
                model_id=model_id,
                name=point.name,
                address=address + point.offset,
                offset=point.offset,
                point_type=point.point_type,
                unit=point.unit,
                raw_words=words,
                raw_hex=" ".join(f"0x{word:04X}" for word in words),
                scale_factor=scale_factor,
                value=value,
            )
        )
    return decoded


def registers_to_bytes(registers: dict[int, int] | list[int]) -> bytes:
    """Serialise register words as Modbus wire bytes (big-endian)."""
    words = (
        [registers[address] for address in sorted(registers)]
        if isinstance(registers, dict)
        else list(registers)
    )
    payload = bytearray()
    for word in words:
        if not 0 <= word <= 0xFFFF:
            raise ValueError(f"Register word {word} is outside 0..65535")
        payload += word.to_bytes(2, "big")
    return bytes(payload)


def bytes_to_registers(payload: bytes) -> list[int]:
    """Parse Modbus wire bytes back into register words."""
    if len(payload) % 2:
        raise ValueError("Modbus register payload must have an even byte count")
    return [
        int.from_bytes(payload[index : index + 2], "big")
        for index in range(0, len(payload), 2)
    ]


# --- Day 2: edge safety interlock -------------------------------------
#
# The interlock is the only path from a caller to a writable register.
# It is deterministic and total: every attempt gets a decision with
# reasons, a rejected attempt returns the snapshot untouched, and an
# accepted attempt is re-validated as a whole DeviceSnapshot before
# it is handed back. Rules, in check order:
#   1. the point must exist and be RW (telemetry is read-only, and
#      scale-factor registers are never writable by a caller);
#   2. a caller-stated scale factor must match the device map;
#   3. the engineering value must sit inside the point's safe band;
#   4. cross-field guards (reserve floor, rated charge power);
#   5. the value must encode without overflow or sentinel collision.

RATED_POWER_W = 5_000.0
MIN_RESERVE_PCT = 10.0
MAX_RESERVE_PCT = 90.0
MIN_POWER_FACTOR_MAGNITUDE = 0.8

# Safe engineering bands per writable point. These are tighter than
# the snapshot contract on purpose: a snapshot describes a device,
# the interlock decides what a remote caller may ask it to do.
_WRITE_BANDS: dict[str, tuple[float, float, str]] = {
    "WMaxLimPct": (0.0, 100.0, "power limit must be within 0-100 % of rated power"),
    "WMaxLim_Ena": (0.0, 1.0, "enable points accept exactly 0 or 1"),
    "OutPFSet": (-1.0, 1.0, "power factor setpoint must be within -1..1"),
    "OutPFSet_Ena": (0.0, 1.0, "enable points accept exactly 0 or 1"),
    "WChaMax": (0.0, RATED_POWER_W, "charge power must not exceed the 5000 W rating"),
    "MinRsvPct": (
        MIN_RESERVE_PCT,
        MAX_RESERVE_PCT,
        "reserve floor must stay within 10-90 % SoC",
    ),
}

INTERLOCK_POLICY: dict[str, str] = {
    "writable": "Model 123/124 RW points only; telemetry and SF registers are read-only",
    "WMaxLimPct": "0-100 % of rated power",
    "OutPFSet": "magnitude 0.8-1.0, never zero",
    "WChaMax": "0-5000 W (device rating)",
    "MinRsvPct": "10-90 % SoC (never discharge below the 10 % reserve floor)",
    "scale_factor": "a caller-stated SF must match the device map or the write is rejected",
    "rejection": "nothing is written; the decision lists every rule that fired",
}


def writable_point_names() -> list[str]:
    """RW point names in register-map order."""
    return [point.name for point in REGISTER_MAP if point.access == "RW"]


def _point_def(name: str) -> RegisterDef | None:
    for point in REGISTER_MAP:
        if point.name == name:
            return point
    return None


def _device_scale_factor(point: RegisterDef, value: float) -> int | None:
    """SF the simulated device carries for ``point`` at ``value``."""
    if point.scale_factor_offset is None:
        return None
    if point.default_scale_factor is not None:
        return point.default_scale_factor
    return choose_scale_factor(value, point.point_type)


def evaluate_register_write(
    snapshot: DeviceSnapshot,
    point_name: str,
    value: float,
    scale_factor: int | None = None,
):
    """Run one write attempt through the interlock.

    Returns ``(decision, snapshot)``: on acceptance the second item
    is a new, fully re-validated snapshot with the write applied; on
    rejection it is the original snapshot object, unchanged. Raises
    ``KeyError`` only for a point name that does not exist at all —
    the router turns that into a 404, while every known-point
    refusal is a 200 decision with ``accepted=False``.
    """
    point = _point_def(point_name)
    if point is None:
        raise KeyError(f"Unknown SunSpec point {point_name!r}")
    current = decode_register_map(build_register_map(snapshot)).point(point_name)
    reasons: list[str] = []

    if point.access != "RW":
        reasons.append(
            f"{point_name} is read-only telemetry; the interlock never writes it"
        )
    device_sf = None
    if point.access == "RW":
        try:
            device_sf = _device_scale_factor(point, value)
        except ValueError:
            device_sf = None
        if scale_factor is not None and scale_factor != device_sf:
            reasons.append(
                f"scale factor mismatch: caller assumed SF {scale_factor} but the "
                f"device map carries SF {device_sf}; writing anyway would scale "
                "the value by the wrong power of ten"
            )
        low, high, band_reason = _WRITE_BANDS[point_name]
        if not low <= value <= high:
            reasons.append(f"{point_name}={value} rejected: {band_reason}")
        if point_name in ("WMaxLim_Ena", "OutPFSet_Ena") and value not in (0.0, 1.0):
            reasons.append(f"{point_name}={value} rejected: enable points accept exactly 0 or 1")
        if point_name == "OutPFSet" and abs(value) < MIN_POWER_FACTOR_MAGNITUDE:
            reasons.append(
                f"OutPFSet={value} rejected: magnitude must be at least "
                f"{MIN_POWER_FACTOR_MAGNITUDE} (a near-zero PF setpoint is a "
                "wiring/configuration error, not a dispatch instruction)"
            )
        if point_name == "MinRsvPct" and value < MIN_RESERVE_PCT:
            reasons.append(
                "MinRsvPct below 10 % would let the battery discharge past "
                "its reserve floor"
            )

    if not reasons:
        try:
            encode_words(value, device_sf or 0, point.point_type)
        except ValueError as exc:
            reasons.append(f"{point_name}={value} cannot be encoded: {exc}")

    if reasons:
        return (
            WriteDecision(
                point=point_name,
                accepted=False,
                requested_value=value,
                previous_value=current.value,
                unit=point.unit,
                scale_factor=device_sf,
                reasons=reasons,
            ),
            snapshot,
        )

    updated = snapshot.model_copy(deep=True)
    if point_name == "WMaxLimPct":
        updated.controls.power_limit_pct = value
    elif point_name == "WMaxLim_Ena":
        updated.controls.power_limit_enabled = bool(value)
    elif point_name == "OutPFSet":
        updated.controls.power_factor_setpoint = value
    elif point_name == "OutPFSet_Ena":
        updated.controls.power_factor_enabled = bool(value)
    elif point_name == "WChaMax":
        updated.storage.max_charge_power_w = value
    elif point_name == "MinRsvPct":
        updated.storage.min_reserve_pct = value
    # Re-validate the whole device, not just the field that changed.
    updated = DeviceSnapshot.model_validate(updated.model_dump())
    applied = decode_register_map(build_register_map(updated)).point(point_name)
    return (
        WriteDecision(
            point=point_name,
            accepted=True,
            requested_value=value,
            previous_value=current.value,
            applied_value=applied.value,
            unit=point.unit,
            scale_factor=applied.scale_factor,
            raw_words=applied.raw_words,
            raw_hex=applied.raw_hex,
            reasons=[f"{point_name} accepted and encoded at SF {applied.scale_factor}"],
        ),
        updated,
    )
