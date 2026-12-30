"""Day 4 guards for the Project 04 showcase tab in ``docs/``.

The tab is static HTML/JS with no build step, so these tests pin
the wiring that would otherwise only break in a browser: the tab
and panel ids the tab controller expects, calls going only to the
existing p04 endpoints, gateway 422 responses being surfaced
rather than masked by the sandbox, the sandbox mirror carrying
the same zones/conduits/rules as the engine, and health probing
staying on ``GET /health``.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
INDEX = (DOCS / "index.html").read_text(encoding="utf-8")
APP_JS = (DOCS / "app.js").read_text(encoding="utf-8")
STYLES = (DOCS / "styles.css").read_text(encoding="utf-8")


def test_p04_tab_and_panel_are_wired() -> None:
    assert 'id="tab-p04"' in INDEX
    assert 'data-panel="panel-p04"' in INDEX
    assert 'id="panel-p04"' in INDEX
    assert 'aria-labelledby="tab-p04"' in INDEX
    for preset in (
        "cloud-modbus",
        "idmz-egress",
        "egress-no-tls",
        "scada-poll",
        "vendor-rdp",
        "plaintext",
    ):
        assert f'data-p04-preset="{preset}"' in INDEX
    for scenario in ("cloud_to_plc", "vendor_remote_access"):
        assert f'data-p04-scenario="{scenario}"' in INDEX
    assert "initP04()" in APP_JS


def test_p04_calls_only_existing_endpoints() -> None:
    for endpoint in (
        '"/api/v1/p04/topology"',
        '"/api/v1/p04/evaluate-packet"',
        '"/api/v1/p04/attack-sim"',
    ):
        assert endpoint in APP_JS
    assert 'method,' in APP_JS or 'method: "POST"' in APP_JS


def test_p04_error_states_are_surfaced() -> None:
    assert "p04ErrorMessage" in APP_JS
    assert "status === 422" in APP_JS
    assert 'id="p04Error"' in INDEX
    assert 'role="alert"' in INDEX
    assert "No sandbox decision was substituted" in APP_JS


def test_p04_sandbox_mirrors_zones_conduits_and_rules() -> None:
    assert "sandboxTopologyP04" in APP_JS
    assert "sandboxEvaluateP04" in APP_JS
    assert "sandboxAttackSimP04" in APP_JS
    # Same five zones and headline conduits as engine.py.
    for zone in (
        "L1_FIELD_OT",
        "L2_CONTROL_SCADA",
        "L3_SITE_OPS",
        "L35_IDMZ",
        "L4_CLOUD_IT",
    ):
        assert f'"{zone}"' in APP_JS
        assert f'value="{zone}"' in INDEX
    assert "Outbound-only cloud egress" in APP_JS
    # Ordered rule table anchors: denies first, then narrow allows
    # with exact (protocol, port) pairs, TLS fail-closed.
    for rule_id in (
        "DENY-SKIP-IDMZ-TO-FIELD",
        "DENY-SKIP-IDMZ-TO-SCADA",
        "DENY-SKIP-IDMZ-TO-OPS",
        "DENY-PLAINTEXT-HTTP",
        "DENY-REMOTE-ACCESS-TO-CONTROL",
        "DENY-REMOTE-ACCESS-TO-FIELD",
        "ALLOW-SCADA-POLL-FIELD",
        "ALLOW-FIELD-EVENTS",
        "ALLOW-OPS-QUERY-SCADA",
        "ALLOW-HISTORIAN-REPLICATION",
        "ALLOW-OPS-PUBLISH-IDMZ",
        "ALLOW-IDMZ-BROKERED-OPS",
        "ALLOW-IDMZ-CLOUD-EGRESS",
        "ALLOW-CLOUD-TO-IDMZ-PORTAL",
        "ALLOW-INTRA-ZONE",
        "DEFAULT-DENY",
    ):
        assert f'"{rule_id}"' in APP_JS
    assert '["modbus_tcp", 502]' in APP_JS
    assert '["mqtts", 8883]' in APP_JS
    assert '["dnp3", 20000]' in APP_JS
    assert "requires verified TLS" in APP_JS
    assert "described, never sent" in INDEX


def test_p04_diagram_and_tester_hooks_exist() -> None:
    for element_id in (
        "p04SrcZone",
        "p04DstZone",
        "p04Protocol",
        "p04Port",
        "p04Direction",
        "p04Tls",
        "p04EvalBtn",
        "p04TopologyBtn",
        "p04Diagram",
        "p04VerdictOut",
        "p04RuleOut",
        "p04ConduitOut",
        "p04AttackSteps",
        "p04Console",
    ):
        assert f'id="{element_id}"' in INDEX
        assert f'"{element_id}"' in APP_JS
    assert ".p04-diagram" in STYLES
    assert ".p04-zone-idmz" in STYLES
    assert ".p04-error" in STYLES


def test_progress_and_readme_record_day_4_and_guardrails() -> None:
    progress = (ROOT / "PROGRESS.md").read_text(encoding="utf-8")
    assert "`[x]` (Purdue diagram + packet tester)" in progress
    assert "**Project 04 — Day 5**" in progress
    # Older guard strings other test files assert must survive.
    assert "**Project 04 — Day 1**" in progress
    assert "**Project 04 — Day 2**" in progress
    assert "**Project 04 — Day 3**" in progress
    assert "**Project 04 — Day 4**" in progress
    assert "`[x]` (Bypass tests)" in progress
    readme = (
        ROOT / "projects" / "04-iec62443-purdue-firewall-lab" / "README.md"
    ).read_text(encoding="utf-8")
    assert "Day 4" in readme
    assert "POST /api/v1/p04/evaluate-packet" in readme
    assert "LLM_PROVIDER=sample" in readme
    assert "AI_ALLOW_LIVE_CALLS=false" in readme
    assert "GET /health" in readme


def test_health_probing_stays_on_health() -> None:
    assert "/healthz" not in APP_JS
    assert "/healthz" not in INDEX
    assert '"/health"' in APP_JS
