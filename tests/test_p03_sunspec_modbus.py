"""Tests for Project 03 Day 1: SunSpec register map + scale-factor codec.

The project folder is numbered (``03-...``) so it is not an importable
package; load it the same way ``gateway/loader.py`` loads Project 01,
via a synthetic package pointing at the folder. Day 2 mounts the
router on the gateway and these codec tests stay as they are.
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
PROJECT_DIR = ROOT / "projects" / "03-sunspec-modbus-edge-gateway"


def _load_project() -> tuple[Any, Any]:
    pkg_name = "iot_project_p03"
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


def test_chain_layout_walks_by_model_length() -> None:
    registers = engine.build_register_map()
    # SunS marker, then 103 (L=50), 123 (L=24), 124 (L=24), end marker.
    assert registers[40_000] == 0x5375
    assert registers[40_001] == 0x6E53
    assert (registers[40_002], registers[40_003]) == (103, 50)
    assert (registers[40_054], registers[40_055]) == (123, 24)
    assert (registers[40_080], registers[40_081]) == (124, 24)
    assert (registers[40_106], registers[40_107]) == (0xFFFF, 0)

    decoded = engine.decode_register_map(registers)
    assert [(block.model_id, block.address, block.length) for block in decoded.blocks] == [
        (103, 40_002, 50),
        (123, 40_054, 24),
        (124, 40_080, 24),
    ]


def test_default_snapshot_round_trips_in_engineering_units() -> None:
    decoded = engine.decode_register_map(engine.build_register_map())
    assert decoded.point("W").value == pytest.approx(5_000.0)
    assert decoded.point("W").raw_hex == "0x1388"
    assert decoded.point("Hz").value == pytest.approx(50.0)
    assert decoded.point("Hz").scale_factor == -2
    assert decoded.point("PhVphA").value == pytest.approx(230.0)
    assert decoded.point("A").value == pytest.approx(21.74)
    assert decoded.point("PF").value == pytest.approx(100.0)
    assert decoded.point("WH").value == pytest.approx(12_345_678.0)
    assert decoded.point("WH").raw_words == [0x00BC, 0x614E]
    assert decoded.point("St").value == 4
    assert decoded.point("WMaxLimPct").value == pytest.approx(100.0)
    assert decoded.point("WMaxLim_Ena").value == 0
    assert decoded.point("OutPFSet").value == pytest.approx(1.0)
    assert decoded.point("OutPFSet").scale_factor == -4
    assert decoded.point("ChaState").value == pytest.approx(63.0)
    assert decoded.point("MinRsvPct").value == pytest.approx(10.0)
    assert decoded.point("ChaSt").value == 6


def test_decoder_uses_the_scale_factor_in_the_map_not_an_assumption() -> None:
    registers = engine.build_register_map()
    # Same 5,500 W, reported the other way: raw 550 at SF 1. A reader
    # that assumed SF 0 would report 550 W and under-read by 10x.
    w_address = 40_002 + 14
    registers[w_address] = 550
    registers[w_address + 1] = 1  # W_SF
    decoded = engine.decode_register_map(registers)
    assert decoded.point("W").value == pytest.approx(5_500.0)
    assert decoded.point("W").scale_factor == 1


def test_large_power_chooses_a_scale_factor_that_fits_int16() -> None:
    snapshot = models.DeviceSnapshot(
        inverter=models.InverterSnapshot(ac_power_w=55_000.0),
        # WChaMax is uint16, so it needs 70 kW before SF 1 is required.
        storage=models.StorageSnapshot(max_charge_power_w=70_000.0),
    )
    decoded = engine.decode_register_map(engine.build_register_map(snapshot))
    assert decoded.point("W").value == pytest.approx(55_000.0)
    assert decoded.point("W").scale_factor == 1
    assert decoded.point("WChaMax").value == pytest.approx(70_000.0)
    assert decoded.point("WChaMax").scale_factor == 1


def test_negative_power_is_twos_complement_int16() -> None:
    snapshot = models.DeviceSnapshot(
        inverter=models.InverterSnapshot(ac_power_w=-1_500.0)
    )
    registers = engine.build_register_map(snapshot)
    assert registers[40_002 + 14] == 0xFA24  # -1500 as int16
    decoded = engine.decode_register_map(registers)
    assert decoded.point("W").value == pytest.approx(-1_500.0)


def test_not_implemented_sentinels_decode_as_no_value() -> None:
    registers = engine.build_register_map()
    # Unimplemented ChaState (0xFFFF) at SF -2 must not become 655.35 %.
    registers[40_080 + 8] = 0xFFFF
    # Unimplemented signed W (0x8000) must not become -32768 W.
    registers[40_002 + 14] = 0x8000
    decoded = engine.decode_register_map(registers)
    assert decoded.point("ChaState").value is None
    assert decoded.point("W").value is None


def test_missing_scale_factor_means_no_value_not_sf_zero() -> None:
    registers = engine.build_register_map()
    registers[40_002 + 17] = 0x8000  # Hz_SF not implemented
    decoded = engine.decode_register_map(registers)
    assert decoded.point("Hz").value is None
    assert decoded.point("Hz").scale_factor is None


def test_single_phase_model_101_marks_other_phases_not_implemented() -> None:
    snapshot = models.DeviceSnapshot(
        inverter=models.InverterSnapshot(inverter_model=101)
    )
    decoded = engine.decode_register_map(engine.build_register_map(snapshot))
    assert decoded.blocks[0].model_id == 101
    assert decoded.point("PhVphA").value == pytest.approx(230.0)
    assert decoded.point("PhVphB").value is None
    assert decoded.point("AphC").value is None
    assert decoded.point("W").value == pytest.approx(5_000.0)


def test_unknown_model_block_is_skipped_by_length() -> None:
    registers = engine.build_register_map()
    # Splice an unmodelled Model 160 block (L=4) in front of Model 123
    # by rebuilding the chain: SunS, 103, 160, 123, 124, end.
    rebuilt: dict[int, int] = {}
    address = 40_000
    for start, span in ((40_000, 54), (None, 6), (40_054, 26), (40_080, 26), (40_106, 2)):
        if start is None:
            block = [160, 4, 1, 2, 3, 4]
        else:
            block = [registers[start + index] for index in range(span)]
        for word in block:
            rebuilt[address] = word
            address += 1
    decoded = engine.decode_register_map(rebuilt)
    assert [block.model_id for block in decoded.blocks] == [103, 160, 123, 124]
    assert decoded.point("ChaState").value == pytest.approx(63.0)
    assert decoded.point("ChaState").address == 40_080 + 6 + 8


def test_bad_marker_and_truncated_chain_are_rejected() -> None:
    registers = engine.build_register_map()
    registers[40_000] = 0x0000
    with pytest.raises(ValueError, match="SunS"):
        engine.decode_register_map(registers)

    truncated = engine.build_register_map()
    del truncated[40_080 + 10]  # a hole inside Model 124
    with pytest.raises(ValueError, match="truncated"):
        engine.decode_register_map(truncated)

    with pytest.raises(ValueError, match="truncated"):
        engine.decode_register_map([0x5375, 0x6E53, 103])


def test_encode_rejects_overflow_sentinel_collision_and_absurd_sf() -> None:
    with pytest.raises(ValueError, match="outside"):
        engine.encode_scaled(40_000.0, 0, "int16")  # needs SF 1
    with pytest.raises(ValueError, match="outside"):
        engine.encode_scaled(655.35, -2, "uint16")  # raw 65535 = sentinel
    with pytest.raises(ValueError, match="outside"):
        engine.encode_scaled(-32_768.0, 0, "int16")  # raw = sentinel
    with pytest.raises(ValueError, match="corrupt"):
        engine.encode_scaled(1.0, 99, "uint16")
    with pytest.raises(ValueError, match="non-finite"):
        engine.encode_scaled(float("nan"), 0, "uint16")
    # Quantisation at register resolution is explicit, not hidden.
    assert engine.encode_scaled(230.04, -1, "uint16") == 2300
    assert engine.decode_words([2300], -1, "uint16") == pytest.approx(230.0)


def test_wire_bytes_are_big_endian_and_round_trip() -> None:
    registers = engine.build_register_map()
    payload = engine.registers_to_bytes(registers)
    assert payload[:4] == b"SunS"
    assert engine.bytes_to_registers(payload) == [
        registers[address] for address in sorted(registers)
    ]
    assert engine.decode_register_map(engine.bytes_to_registers(payload)).point(
        "W"
    ).value == pytest.approx(5_000.0)
    with pytest.raises(ValueError, match="even"):
        engine.bytes_to_registers(b"\x00")


def test_snapshot_contract_rejects_out_of_range_setpoints() -> None:
    with pytest.raises(ValidationError):
        models.ControlSnapshot(power_limit_pct=100.1)
    with pytest.raises(ValidationError):
        models.ControlSnapshot(power_factor_setpoint=0.0)
    with pytest.raises(ValidationError):
        models.StorageSnapshot(state_of_charge_pct=101.0)
    with pytest.raises(ValidationError):
        models.InverterSnapshot(inverter_model=102)
    with pytest.raises(ValidationError):
        models.InverterSnapshot(ac_power_w=float("inf"))


def test_progress_and_readme_record_day_1_and_guardrails() -> None:
    progress = (ROOT / "PROGRESS.md").read_text(encoding="utf-8")
    assert "`[x]` (Register map + codec)" in progress
    assert "Project 03 — Day 2" in progress
    readme = (PROJECT_DIR / "README.md").read_text(encoding="utf-8")
    assert "Day 1" in readme
    assert "LLM_PROVIDER=sample" in readme
    assert "AI_ALLOW_LIVE_CALLS=false" in readme
    assert "GET /health" in readme
