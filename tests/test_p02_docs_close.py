"""Day 5 guards for the Project 02 close-out docs.

The close-out is documentation, so these tests pin the claims that
must not silently drift: completion status in the project README
and PROGRESS.md, the benchmark/runbook sections, health probing
on ``GET /health``, and the unchanged $0 cost guardrails.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = (
    ROOT / "projects" / "02-aemo-nsw1-battery-optimizer" / "README.md"
).read_text(encoding="utf-8")
PROGRESS = (ROOT / "PROGRESS.md").read_text(encoding="utf-8")


def test_project_02_marked_complete() -> None:
    assert "**Status:** Complete (Day 5" in README
    assert "- [x] **Day 5" in README
    assert "`[x]` (Docs + benchmarks) | Complete |" in PROGRESS
    assert "**Project 03 — Day 1**" in PROGRESS


def test_close_out_sections_present() -> None:
    for heading in (
        "### How it fits together",
        "### Benchmark notes",
        "### Demo walkthrough (local)",
        "### Runbook notes",
        "### Compliance / modelling map",
        "### Honest limits (final)",
    ):
        assert heading in README


def test_benchmark_and_sandbox_honesty() -> None:
    # Measured LP figures on the bundled profiles, labelled as such.
    assert "$87.29" in README
    assert "not a revenue forecast" in README
    # Sandbox is greedy, never presented as the exact optimum.
    assert "greedy pair-matching heuristic, not the exact LP" in README
    assert "only the live" in README


def test_endpoints_and_health_probe() -> None:
    for endpoint in (
        "GET /api/v1/p02/status",
        "GET /api/v1/p02/scenarios",
        "POST /api/v1/p02/optimize",
        "POST /api/v1/p02/optimize/scenario",
        "GET /health",
    ):
        assert endpoint in README
    assert "/healthz" not in README


def test_cost_guardrails_unchanged() -> None:
    assert "LLM_PROVIDER=sample" in README
    assert "AI_ALLOW_LIVE_CALLS=false" in README
    assert "$0/month" in README
