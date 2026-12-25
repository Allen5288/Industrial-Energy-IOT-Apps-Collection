"""Day 4 guards for the Project 03 showcase tab in ``docs/``.

The tab is static HTML/JS with no build step, so these tests pin
the wiring that would otherwise only break in a browser: the tab
and panel ids the tab controller expects, calls going only to the
existing p03 endpoints, gateway 404/422 responses being surfaced
rather than masked by the sandbox, the sandbox mirror carrying
the same points/bands as the engine, and health probing staying
on ``GET /health``.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
INDEX = (DOCS / "index.html").read_text(encoding="utf-8")
APP_JS = (DOCS / "app.js").read_text(encoding="utf-8")
STYLES = (DOCS / "styles.css").read_text(encoding="utf-8")


def test_p03_tab_and_panel_are_wired() -> None:
    assert 'id="tab-p03"' in INDEX
    assert 'data-panel="panel-p03"' in INDEX
    assert 'id="panel-p03"' in INDEX
    assert 'aria-labelledby="tab-p03"' in INDEX
    for preset in (
        "curtail",
        "overlimit",
        "sfmismatch",
        "reserve",
        "pf",
        "telemetry",
    ):
        assert f'data-p03-preset="{preset}"' in INDEX
    assert "initP03()" in APP_JS


def test_p03_calls_only_existing_endpoints() -> None:
    for endpoint in (
        '"/api/v1/p03/registers"',
        '"/api/v1/p03/registers/write"',
        '"/api/v1/p03/registers/reset"',
        '"/api/v1/p03/uplink"',
        '"/api/v1/p03/uplink/toggle"',
    ):
        assert endpoint in APP_JS
    assert 'method,' in APP_JS or 'method: "POST"' in APP_JS


def test_p03_error_states_are_surfaced() -> None:
    assert "p03ErrorMessage" in APP_JS
    assert "status === 404" in APP_JS
    assert "status === 422" in APP_JS
    assert 'id="p03Error"' in INDEX
    assert 'role="alert"' in INDEX


def test_p03_sandbox_mirrors_map_and_bands() -> None:
    assert "sandboxRegistersP03" in APP_JS
    assert "sandboxWriteP03" in APP_JS
    assert "sandboxToggleP03" in APP_JS
    # Same writable set and headline bands as engine.py.
    for point in (
        "WMaxLimPct",
        "WMaxLim_Ena",
        "OutPFSet",
        "OutPFSet_Ena",
        "WChaMax",
        "MinRsvPct",
    ):
        assert f'"{point}"' in APP_JS
    assert "WMaxLimPct: [0, 100" in APP_JS
    assert "WChaMax: [0, 5000" in APP_JS
    assert "MinRsvPct: [10, 90" in APP_JS
    # Default map anchors: chain addresses and scale factors.
    assert "40059" in APP_JS  # WMaxLimPct
    assert "40088" in APP_JS  # ChaState
    assert "simulation of the simulated device" in INDEX
    assert "simulation of a simulator" in APP_JS


def test_p03_table_and_tester_hooks_exist() -> None:
    for element_id in (
        "p03TableBody",
        "p03Point",
        "p03Value",
        "p03ScaleFactor",
        "p03WriteBtn",
        "p03RefreshBtn",
        "p03ResetBtn",
        "p03UplinkBtn",
        "p03Console",
    ):
        assert f'id="{element_id}"' in INDEX
        assert f'"{element_id}"' in APP_JS
    assert ".p03-table" in STYLES
    assert ".p03-error" in STYLES


def test_progress_and_readme_record_day_4_and_guardrails() -> None:
    progress = (ROOT / "PROGRESS.md").read_text(encoding="utf-8")
    assert "`[x]` (Register table + write tester)" in progress
    assert "**Project 03 — Day 5**" in progress
    # Older guard strings other test files assert must survive.
    assert "**Project 03 — Day 1**" in progress
    assert "Project 03 — Day 2" in progress
    assert "**Project 03 — Day 3**" in progress
    assert "**Project 03 — Day 4**" in progress
    readme = (
        ROOT / "projects" / "03-sunspec-modbus-edge-gateway" / "README.md"
    ).read_text(encoding="utf-8")
    assert "Day 4" in readme
    assert "POST /api/v1/p03/registers/write" in readme
    assert "LLM_PROVIDER=sample" in readme
    assert "AI_ALLOW_LIVE_CALLS=false" in readme
    assert "GET /health" in readme


def test_health_probing_stays_on_health() -> None:
    assert "/healthz" not in APP_JS
    assert "/healthz" not in INDEX
    assert '"/health"' in APP_JS
