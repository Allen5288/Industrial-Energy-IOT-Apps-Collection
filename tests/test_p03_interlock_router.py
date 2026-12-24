"""Tests for Project 03 Day 2: safety interlock + /api/v1/p03 router.

The interlock contract under test: an accepted write is encoded at
the device scale factor and visible on the next register read; a
rejected write returns its reasons and changes nothing, which each
rejection test proves by reading the map back.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gateway import main as gateway_main
from gateway import middleware

ROOT = Path(__file__).resolve().parent.parent


def _client() -> TestClient:
    middleware.reset_guardrails()
    client = TestClient(gateway_main.app)
    assert client.post("/api/v1/p03/registers/reset").status_code == 200
    return client


def _point(client: TestClient, name: str) -> dict:
    body = client.get("/api/v1/p03/registers").json()
    return next(point for point in body["points"] if point["name"] == name)


def test_status_registers_and_catalog_include_p03() -> None:
    with _client() as client:
        status = client.get("/api/v1/p03/status")
        assert status.status_code == 200
        body = status.json()
        assert body["project"] == "03-sunspec-modbus-edge-gateway"
        assert body["status"] == "live"
        assert body["writable_points"] == [
            "WMaxLimPct",
            "WMaxLim_Ena",
            "OutPFSet",
            "OutPFSet_Ena",
            "WChaMax",
            "MinRsvPct",
        ]

        registers = client.get("/api/v1/p03/registers")
        assert registers.status_code == 200
        reg = registers.json()
        assert [block["model_id"] for block in reg["blocks"]] == [103, 123, 124]
        assert _point(client, "W")["value"] == pytest.approx(5_000.0)
        assert _point(client, "ChaState")["value"] == pytest.approx(63.0)
        assert "10-90" in reg["interlock_policy"]["MinRsvPct"]

        assert client.get("/health").status_code == 200
        ready = client.get("/readyz").json()
        assert "03-sunspec-modbus-edge-gateway" in ready["active_modules"]
        catalog = client.get("/api/v1/catalog").json()
        assert catalog["live_count"] == 4
        assert catalog["planned_count"] == 6
        p03 = next(item for item in catalog["projects"] if item["id"] == "p03")
        assert p03["status"] == "live"
        assert "POST /api/v1/p03/registers/write" in p03["endpoints"]
        # Day 3 has not landed: no uplink endpoint is advertised yet.
        assert not any("uplink" in endpoint for endpoint in p03["endpoints"])


def test_accepted_write_is_encoded_and_read_back() -> None:
    with _client() as client:
        resp = client.post(
            "/api/v1/p03/registers/write",
            json={"point": "WMaxLimPct", "value": 80.0, "scale_factor": -2},
        )
        assert resp.status_code == 200
        decision = resp.json()
        assert decision["accepted"] is True
        assert decision["previous_value"] == pytest.approx(100.0)
        assert decision["applied_value"] == pytest.approx(80.0)
        assert decision["raw_words"] == [8000]  # 80.00 % at SF -2
        assert decision["raw_hex"] == "0x1F40"
        assert _point(client, "WMaxLimPct")["value"] == pytest.approx(80.0)

        enable = client.post(
            "/api/v1/p03/registers/write",
            json={"point": "WMaxLim_Ena", "value": 1},
        ).json()
        assert enable["accepted"] is True
        assert _point(client, "WMaxLim_Ena")["value"] == 1


@pytest.mark.parametrize(
    ("point", "value", "reason"),
    [
        ("WMaxLimPct", 100.1, "0-100"),
        ("WMaxLimPct", -5.0, "0-100"),
        ("OutPFSet", 0.0, "magnitude"),
        ("OutPFSet", 0.5, "magnitude"),
        ("OutPFSet", 1.2, "-1..1"),
        ("WChaMax", 5_001.0, "5000 W rating"),
        ("MinRsvPct", 5.0, "reserve floor"),
        ("MinRsvPct", 95.0, "10-90"),
        ("WMaxLim_Ena", 2.0, "exactly 0 or 1"),
        ("W", 0.0, "read-only"),
        ("ChaState", 100.0, "read-only"),
        ("WMaxLimPct_SF", 0.0, "read-only"),
    ],
)
def test_rejected_writes_change_nothing(point: str, value: float, reason: str) -> None:
    with _client() as client:
        before = _point(client, point)["value"]
        resp = client.post(
            "/api/v1/p03/registers/write", json={"point": point, "value": value}
        )
        assert resp.status_code == 200
        decision = resp.json()
        assert decision["accepted"] is False
        assert decision["applied_value"] is None
        assert decision["raw_words"] == []
        assert any(reason in item for item in decision["reasons"])
        assert _point(client, point)["value"] == before


def test_scale_factor_mismatch_is_rejected_before_any_write() -> None:
    # Caller computed raw 80 assuming SF 0; the device carries SF -2,
    # so the same raw word would mean 0.80 %, not 80 %. Reject it.
    with _client() as client:
        decision = client.post(
            "/api/v1/p03/registers/write",
            json={"point": "WMaxLimPct", "value": 80.0, "scale_factor": 0},
        ).json()
        assert decision["accepted"] is False
        assert any("scale factor mismatch" in item for item in decision["reasons"])
        assert _point(client, "WMaxLimPct")["value"] == pytest.approx(100.0)


def test_unknown_point_404_and_malformed_write_422() -> None:
    with _client() as client:
        unknown = client.post(
            "/api/v1/p03/registers/write",
            json={"point": "NoSuchPoint", "value": 1.0},
        )
        assert unknown.status_code == 404
        assert "Unknown SunSpec point" in unknown.json()["detail"]
        # Non-finite and extra-field bodies are caller bugs: 422,
        # never a 500 and never a silent write.
        assert (
            client.post(
                "/api/v1/p03/registers/write",
                content='{"point": "WMaxLimPct", "value": NaN}',
                headers={"Content-Type": "application/json"},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/v1/p03/registers/write",
                json={"point": "WMaxLimPct", "value": 50.0, "force": True},
            ).status_code
            == 422
        )


def test_reset_restores_the_default_device() -> None:
    with _client() as client:
        client.post(
            "/api/v1/p03/registers/write",
            json={"point": "MinRsvPct", "value": 20.0},
        )
        assert _point(client, "MinRsvPct")["value"] == pytest.approx(20.0)
        assert client.post("/api/v1/p03/registers/reset").status_code == 200
        assert _point(client, "MinRsvPct")["value"] == pytest.approx(10.0)


def test_progress_and_readme_record_day_2_and_guardrails() -> None:
    progress = (ROOT / "PROGRESS.md").read_text(encoding="utf-8")
    assert "`[x]` (Interlock + router)" in progress
    assert "**Project 03 — Day 3**" in progress
    readme = (
        ROOT / "projects" / "03-sunspec-modbus-edge-gateway" / "README.md"
    ).read_text(encoding="utf-8")
    assert "Day 2" in readme
    assert "POST /api/v1/p03/registers/write" in readme
    assert "LLM_PROVIDER=sample" in readme
    assert "AI_ALLOW_LIVE_CALLS=false" in readme
    assert "GET /health" in readme
