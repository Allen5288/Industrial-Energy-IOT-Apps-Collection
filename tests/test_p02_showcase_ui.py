"""Day 4 guards for the Project 02 showcase tab in ``docs/``.

The tab is static HTML/JS with no build step, so these tests pin
the wiring that would otherwise only break in a browser: the tab
and panel ids the tab controller expects, calls going only to the
existing compute-only p02 endpoints, 422/503 responses being
surfaced rather than masked by the sandbox, and health probing
staying on ``GET /health``.
"""

from pathlib import Path

DOCS = Path(__file__).resolve().parents[1] / "docs"
INDEX = (DOCS / "index.html").read_text(encoding="utf-8")
APP_JS = (DOCS / "app.js").read_text(encoding="utf-8")
STYLES = (DOCS / "styles.css").read_text(encoding="utf-8")


def test_p02_tab_and_panel_are_wired() -> None:
    assert 'id="tab-p02"' in INDEX
    assert 'data-panel="panel-p02"' in INDEX
    assert 'id="panel-p02"' in INDEX
    assert 'aria-labelledby="tab-p02"' in INDEX
    for preset in (
        "normal",
        "spike",
        "negative",
        "doe2",
        "backstop",
        "custom",
        "infeasible",
    ):
        assert f'data-p02-preset="{preset}"' in INDEX
    assert "initP02()" in APP_JS


def test_p02_calls_only_existing_optimize_endpoints() -> None:
    assert '"/api/v1/p02/optimize/scenario"' in APP_JS
    assert '"/api/v1/p02/optimize"' in APP_JS
    # Compute-only project: the tab never publishes or mutates.
    assert "/api/v1/p02/doe" not in APP_JS
    assert "method: \"POST\"" in APP_JS


def test_p02_error_states_are_surfaced() -> None:
    assert "p02ErrorMessage" in APP_JS
    assert "status === 422" in APP_JS
    assert "status === 503" in APP_JS
    assert 'id="p02Error"' in INDEX
    assert 'role="alert"' in INDEX


def test_p02_sandbox_mirrors_scenarios_and_contracts() -> None:
    for scenario in ("normal_day", "evening_peak_spike", "negative_midday"):
        assert scenario in APP_JS
        assert scenario in INDEX
    assert "sandboxOptimizeP02" in APP_JS
    assert "validateP02Inputs" in APP_JS
    # Price sanity band mirrors models.py.
    assert "-1000" in APP_JS
    assert "20000" in APP_JS


def test_p02_chart_and_table_hooks_exist() -> None:
    for element_id in (
        "p02Chart",
        "p02TableBody",
        "p02NetOut",
        "p02Console",
        "p02OptimizeBtn",
    ):
        assert f'id="{element_id}"' in INDEX
        assert f'"{element_id}"' in APP_JS
    assert ".p02-chart" in STYLES
    assert ".p02-table" in STYLES


def test_health_probing_stays_on_health() -> None:
    assert "/healthz" not in APP_JS
    assert "/healthz" not in INDEX
    assert '"/health"' in APP_JS
