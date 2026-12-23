"""Tests for Project 02 Day 2: /api/v1/p02 router on the shared gateway."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from gateway import main as gateway_main
from gateway import middleware


def _lossless_battery(**overrides) -> dict:
    """10 kWh / 10 kW, full SoC window, no losses: hand-checkable."""
    body = {
        "capacity_kwh": 10.0,
        "max_charge_kw": 10.0,
        "max_discharge_kw": 10.0,
        "soc_min_fraction": 0.0,
        "soc_max_fraction": 1.0,
        "initial_soc_fraction": 0.0,
        "charge_efficiency": 1.0,
        "discharge_efficiency": 1.0,
    }
    body.update(overrides)
    return body


def test_status_and_scenario_listing() -> None:
    middleware.reset_guardrails()
    with TestClient(gateway_main.app) as client:
        status = client.get("/api/v1/p02/status")
        assert status.status_code == 200
        body = status.json()
        assert body["project"] == "02-aemo-nsw1-battery-optimizer"
        assert body["status"] == "live"
        assert body["region"] == "NSW1"
        assert body["scenarios"] == [
            "normal_day",
            "evening_peak_spike",
            "negative_midday",
        ]

        listing = client.get("/api/v1/p02/scenarios")
        assert listing.status_code == 200
        scenarios = {item["name"]: item for item in listing.json()}
        assert set(scenarios) == set(body["scenarios"])
        for item in scenarios.values():
            assert item["interval_minutes"] == 5
            assert item["interval_count"] == 288
            # Listing is a summary: the price series stays behind
            # the per-scenario detail endpoint.
            assert "prices_aud_per_mwh" not in item
        assert scenarios["evening_peak_spike"]["max_price_aud_per_mwh"] == 15_000.0
        assert scenarios["negative_midday"]["min_price_aud_per_mwh"] == -45.0


def test_scenario_detail_and_unknown_name_404() -> None:
    middleware.reset_guardrails()
    with TestClient(gateway_main.app) as client:
        detail = client.get("/api/v1/p02/scenarios/normal_day")
        assert detail.status_code == 200
        body = detail.json()
        assert len(body["prices_aud_per_mwh"]) == 288
        assert body["min_price_aud_per_mwh"] == min(body["prices_aud_per_mwh"])
        assert body["max_price_aud_per_mwh"] == max(body["prices_aud_per_mwh"])

        missing = client.get("/api/v1/p02/scenarios/does_not_exist")
        assert missing.status_code == 404
        assert "Unknown scenario" in missing.json()["detail"]


def test_optimize_custom_prices_matches_hand_calculation() -> None:
    # Buy 10 kWh at $100/MWh, sell at $300/MWh: $3 - $1 = $2 net,
    # the same hand-checked case as the Day 1 engine tests, now
    # through the HTTP layer.
    middleware.reset_guardrails()
    with TestClient(gateway_main.app) as client:
        resp = client.post(
            "/api/v1/p02/optimize",
            json={
                "prices_aud_per_mwh": [100.0, 300.0],
                "interval_minutes": 60,
                "battery": _lossless_battery(),
                "degradation_cost_aud_per_kwh": 0.0,
                "require_terminal_soc": False,
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["solver_status"] == "optimal"
        assert body["interval_count"] == 2
        assert body["charged_kwh"] == pytest.approx(10.0)
        assert body["discharged_kwh"] == pytest.approx(10.0)
        assert body["net_profit_aud"] == pytest.approx(2.0)
        assert body["schedule"][0]["soc_kwh_end"] == pytest.approx(10.0)
        assert body["schedule"][1]["soc_kwh_end"] == pytest.approx(0.0)


def test_optimize_scenario_normal_day_and_doe_ceiling() -> None:
    middleware.reset_guardrails()
    with TestClient(gateway_main.app) as client:
        resp = client.post("/api/v1/p02/optimize/scenario", json={})
        assert resp.status_code == 200
        body = resp.json()
        assert body["interval_count"] == 288
        assert len(body["schedule"]) == 288
        # Idling is always feasible, and the terminal-SoC floor stops
        # profit being booked by draining the starting charge.
        assert body["net_profit_aud"] >= 0.0
        assert body["final_soc_kwh"] >= body["initial_soc_kwh"] - 1e-6

        capped = client.post(
            "/api/v1/p02/optimize/scenario",
            json={"scenario": "evening_peak_spike", "doe_export_limit_kw": 2.0},
        )
        assert capped.status_code == 200
        capped_body = capped.json()
        assert capped_body["doe_export_limit_kw"] == 2.0
        assert all(
            interval["discharge_kw"] <= 2.0 + 1e-9
            for interval in capped_body["schedule"]
        )


def test_optimize_rejects_invalid_and_infeasible_requests() -> None:
    middleware.reset_guardrails()
    with TestClient(gateway_main.app) as client:
        # Price outside the sanity band and an empty series are
        # caller bugs: FastAPI/pydantic validation answers 422.
        assert (
            client.post(
                "/api/v1/p02/optimize", json={"prices_aud_per_mwh": [999_999.0]}
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/v1/p02/optimize", json={"prices_aud_per_mwh": []}
            ).status_code
            == 422
        )

        # Unknown bundled scenario: 404, same as the detail endpoint.
        unknown = client.post(
            "/api/v1/p02/optimize/scenario", json={"scenario": "does_not_exist"}
        )
        assert unknown.status_code == 404

        # Well-formed but infeasible (95% final SoC in one 5-minute
        # interval from 10%): 422 with the reason, no relaxed result.
        infeasible = client.post(
            "/api/v1/p02/optimize",
            json={
                "prices_aud_per_mwh": [100.0],
                "interval_minutes": 5,
                "battery": {"initial_soc_fraction": 0.10},
                "min_final_soc_fraction": 0.95,
            },
        )
        assert infeasible.status_code == 422
        assert "No feasible dispatch" in infeasible.json()["detail"]


def test_catalog_readyz_and_health_include_p02() -> None:
    middleware.reset_guardrails()
    with TestClient(gateway_main.app) as client:
        assert client.get("/health").status_code == 200

        ready = client.get("/readyz")
        assert ready.status_code == 200
        assert "02-aemo-nsw1-battery-optimizer" in ready.json()["active_modules"]

        catalog = client.get("/api/v1/catalog")
        assert catalog.status_code == 200
        body = catalog.json()
        assert body["live_count"] == 4
        assert body["planned_count"] == 6
        p02 = next(item for item in body["projects"] if item["id"] == "p02")
        assert p02["status"] == "live"
        assert "POST /api/v1/p02/optimize" in p02["endpoints"]
        assert "GET /api/v1/p02/scenarios" in p02["endpoints"]
