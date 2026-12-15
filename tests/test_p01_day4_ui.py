"""Tests for Project 01 Day 4: NSW DOE slider & clamp visualizer in docs/.

The showcase is zero-build vanilla JS, so these tests pin the
contract between the page, the client script, and the gateway
engine instead of rendering a browser:

- every slider/preset/visualizer control the script wires up
  exists in the HTML (a renamed id would silently kill the demo);
- the client preview mirrors ``engine.evaluate_site`` semantics,
  including the Day 3 rule that a site override may only tighten
  the published envelope;
- the publish/active demo calls the Day 2/3 endpoints with a
  payload shape the real API accepts (verified against the app);
- health probing uses ``/health`` (the z-suffixed path is
  reserved by the Google frontend on run.app);
- the $0 guardrails stay untouched.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from gateway import main as gateway_main
from gateway import middleware
from gateway.loader import get_loaded_engine

ROOT = Path(__file__).resolve().parents[1]
INDEX_HTML = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
APP_JS = (ROOT / "docs" / "app.js").read_text(encoding="utf-8")
STYLES_CSS = (ROOT / "docs" / "styles.css").read_text(encoding="utf-8")

SLIDER_IDS = ["p01SolarRange", "p01LoadRange", "p01BatteryRange", "p01DoeLimitRange"]
PRESETS = ["midday", "evening", "battery", "failsafe", "backstop"]


def test_slider_controls_exist_and_are_wired() -> None:
    for slider_id in SLIDER_IDS:
        assert f'id="{slider_id}" type="range"' in INDEX_HTML
        assert f'"{slider_id}"' in APP_JS
    assert "renderP01Visualizer" in APP_JS
    assert 'addEventListener("input"' in APP_JS


def test_visualizer_markup_and_styles() -> None:
    for element_id in [
        "p01VizTrack",
        "p01VizExport",
        "p01VizCurtailed",
        "p01VizMarker",
        "p01VizStatus",
        "p01VizReadout",
        "p01ActiveDoe",
        "p01PublishBtn",
        "p01ActiveBtn",
    ]:
        assert f'id="{element_id}"' in INDEX_HTML
    for css_class in [".viz-track", ".viz-export", ".viz-curtailed", ".viz-marker", ".preset-row"]:
        assert css_class in STYLES_CSS


def test_scenario_presets_cover_the_demo_story() -> None:
    for preset in PRESETS:
        assert f'data-p01-preset="{preset}"' in INDEX_HTML
        assert re.search(rf"\b{preset}:\s*\{{", APP_JS)
    # Failsafe preset lands on the 1500 W local cap; backstop checks the box.
    assert "limit: 1500" in APP_JS
    assert "backstop: true" in APP_JS


def test_preview_mirrors_engine_tighten_only_rule() -> None:
    # computeP01Preview must clamp against min(published, slider),
    # never the slider alone, and force 0 W under backstop.
    assert "Math.min(publishedLimitW, sliderLimitW)" in APP_JS
    assert "backstop ? 0" in APP_JS
    # Sandbox evaluate applies the same rule offline.
    assert "Math.min(publishedLimit, Number(override))" in APP_JS


def test_publish_and_active_demo_endpoints_wired() -> None:
    assert "/api/v1/p01/doe/publish" in APP_JS
    assert "/api/v1/p01/doe/active?feeder_id=SYD-NW-04&site_id=NSW-SITE-04" in APP_JS
    # A 401 from the Day 3 publish guard is explained, not swallowed.
    assert "status === 401" in APP_JS


def test_health_probe_uses_health_not_reserved_path() -> None:
    assert 'data-probe="/health"' in INDEX_HTML
    assert "/healthz" not in INDEX_HTML
    assert "/healthz" not in APP_JS


def test_zero_cost_guardrails_unchanged() -> None:
    env_example = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert "LLM_PROVIDER=sample" in env_example
    assert "AI_ALLOW_LIVE_CALLS=false" in env_example
    assert "AI_DAILY_REQUEST_CAP=100" in env_example


def test_ui_publish_payload_shape_accepted_by_real_api() -> None:
    """The exact payload runP01Publish() builds must publish cleanly."""
    engine = get_loaded_engine("p01")
    engine.clear_published_envelopes()
    middleware.reset_guardrails()
    now = datetime.now(UTC)
    payload = {
        "feeder_id": "SYD-NW-04",
        "site_id": "NSW-SITE-04",
        "op_mod_exp_lim_w": 3000,
        "op_mod_imp_lim_w": 10000,
        "op_mod_gen_lim_w": 8000,
        "emergency_backstop": False,
        "failsafe_exp_lim_w": 1500,
        "heartbeat_timeout_sec": 300,
        "valid_from": now.isoformat().replace("+00:00", "Z"),
        "valid_until": (now + timedelta(hours=1)).isoformat().replace("+00:00", "Z"),
        "mirror_usage_point": {
            "lfdi": engine.SAMPLE_VALID_LFDI,
            "mrid": "A4F19C308E22B710D445018E99C77B12",
            "description": "NSW-SITE-04 rooftop PV + battery (showcase)",
        },
    }
    with TestClient(gateway_main.app) as client:
        published = client.post("/api/v1/p01/doe/publish", json=payload)
        assert published.status_code == 201

        active = client.get(
            "/api/v1/p01/doe/active",
            params={"feeder_id": "SYD-NW-04", "site_id": "NSW-SITE-04"},
        )
        assert active.status_code == 200
        assert active.json()["window_status"] == "ACTIVE"
        assert active.json()["active_doe"]["op_mod_exp_lim_w"] == 3000

        # Slider dragged above the published ceiling: still clamped
        # to 3000 W, which is what the visualizer preview shows.
        evaluated = client.post(
            "/api/v1/p01/site/evaluate",
            json={
                "lfdi": engine.SAMPLE_VALID_LFDI,
                "solar_gen_w": 7400,
                "site_load_w": 1200,
                "battery_power_w": 0,
                "override_doe_exp_lim_w": 9000,
                "emergency_backstop": False,
            },
        )
        assert evaluated.status_code == 200
        assert evaluated.json()["active_exp_limit_w"] == 3000
        assert evaluated.json()["clamped_export_w"] == 3000
        assert evaluated.json()["curtailed_w"] == 3200
    engine.clear_published_envelopes()
