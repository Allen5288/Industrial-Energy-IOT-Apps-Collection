"""Day 5 guards for the Project 04 close-out docs.

The close-out is documentation, so these tests pin the claims that
must not silently drift: completion status in the project README
and PROGRESS.md, the architecture/mapping/runbook sections,
health probing on ``GET /health``, and the unchanged $0 cost
guardrails. Older Day 1-4 guard strings other test files assert
must also survive the close-out edit.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = (
    ROOT / "projects" / "04-iec62443-purdue-firewall-lab" / "README.md"
).read_text(encoding="utf-8")
PROGRESS = (ROOT / "PROGRESS.md").read_text(encoding="utf-8")


def test_project_04_marked_complete() -> None:
    assert "**Status:** Complete (Day 5" in README
    assert "- [x] **Day 5" in README
    assert "`[x]` (Docs + IEC 62443 mapping) | Complete |" in PROGRESS
    assert "**Project 05 — Day 1**" in PROGRESS


def test_close_out_sections_present() -> None:
    for heading in (
        "### How it fits together",
        "### Endpoints (complete surface)",
        "### Benchmark notes",
        "### Demo walkthrough (local)",
        "### Runbook notes",
        "### Compliance / modelling map",
        "### Latency & cost notes",
        "### Close-out",
        "## Honest limits (final)",
    ):
        assert heading in README


def test_benchmark_honesty() -> None:
    # Sizes/bounds the suite pins; no invented latency figures.
    assert "No latency figures are claimed" in README
    assert "5 zones and 8 directed adjacent-only" in README
    assert "15,400" in README
    assert "15-tuple" in README
    assert "only the live gateway answer" in README
    assert "not certified" in README


def test_endpoints_and_health_probe() -> None:
    for endpoint in (
        "GET /api/v1/p04/status",
        "GET /api/v1/p04/topology",
        "POST /api/v1/p04/evaluate-packet",
        "POST /api/v1/p04/attack-sim",
        "GET /health",
    ):
        assert endpoint in README
    assert "/healthz" not in README


def test_cost_guardrails_unchanged() -> None:
    assert "LLM_PROVIDER=sample" in README
    assert "AI_ALLOW_LIVE_CALLS=false" in README
    assert "$0/month" in README


def test_earlier_day_guard_strings_survive() -> None:
    for marker in (
        "`[x]` (Zone/conduit policy)",
        "`[x]` (FastAPI endpoints)",
        "`[x]` (Bypass tests)",
        "`[x]` (Purdue diagram + packet tester)",
        "**Project 04 — Day 1**",
        "**Project 04 — Day 2**",
        "**Project 04 — Day 3**",
        "**Project 04 — Day 4**",
        "**Project 04 — Day 5**",
        "**Project 03 — Day 5**",
    ):
        assert marker in PROGRESS
    assert "Day 4" in README
    assert "POST /api/v1/p04/evaluate-packet" in README
