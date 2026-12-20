"""FastAPI router for Project 02: AEMO NSW1 Battery Arbitrage Optimizer.

Day 2 mounts the Day 1 LP on the shared gateway, the same way
Project 01 is wired (``gateway/loader.py`` loads this module from the
numbered folder and ``gateway/main.py`` includes ``router``):

- ``GET /api/v1/p02/status`` — project/solver/scenario summary.
- ``GET /api/v1/p02/scenarios`` — bundled NSW1 profiles, summarised
  (name, shape, price range) without the 288-price series.
- ``GET /api/v1/p02/scenarios/{name}`` — one full price series.
- ``POST /api/v1/p02/optimize`` — optimise a caller-supplied price
  series (AUD/MWh, one value per interval).
- ``POST /api/v1/p02/optimize/scenario`` — optimise a bundled
  scenario by name, with the same battery/degradation/DOE knobs.

The optimiser is deterministic and makes no external calls: the
same request always returns the same schedule, and nothing here
touches the gateway's AI provider or cost-cap settings. Unknown
scenario names are a 404; a well-formed request with no feasible
dispatch (for example an unreachable terminal-SoC floor) is a 422
with the solver's reason, never a silently relaxed schedule.

Day 3 fault semantics, consistent with Project 01: validation and
infeasibility are 422 and change nothing (this router is
compute-only — it holds no state and publishes no envelope, so
unlike Project 01's DOE publish there is no control-plane action
to gate with an API key; ``/status`` says so explicitly). A solver
fault is a 503 with no schedule attached, so a caller can tell
"your constraints cannot all hold" apart from "the optimiser
itself failed, retry later". Unknown or misspelled request fields
are rejected (422) rather than dropped, so a mistyped DOE ceiling
can never silently optimise uncapped.
"""

from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter, HTTPException

from .engine import (
    InfeasibleDispatchError,
    SolverFaultError,
    get_scenario,
    list_scenarios,
    optimize,
    optimize_scenario,
)
from .models import (
    OptimizeRequest,
    OptimizeResult,
    PriceScenario,
    PriceScenarioSummary,
    ScenarioOptimizeRequest,
)

router = APIRouter(prefix="/api/v1/p02", tags=["p02-aemo-nsw1-battery"])


def _scenario_or_404(name: str) -> PriceScenario:
    try:
        return get_scenario(name)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/status")
def get_p02_status() -> dict:
    """Return region, solver, bundled scenarios, and endpoint list."""
    return {
        "project": "02-aemo-nsw1-battery-optimizer",
        "status": "live",
        "region": "NSW1",
        "standard": "AEMO NEM 5-Minute Settlement (5MS), NSW1 RRP",
        "solver": "HiGHS (scipy.optimize.linprog)",
        "scenarios": [scenario.name for scenario in list_scenarios()],
        # Compute-only: no state changes and no envelope publish,
        # so no API key gate (contrast Project 01 /doe/publish).
        "state_changing": False,
        "auth_required": False,
        "endpoints": [
            "GET /api/v1/p02/status",
            "GET /api/v1/p02/scenarios",
            "GET /api/v1/p02/scenarios/{name}",
            "POST /api/v1/p02/optimize",
            "POST /api/v1/p02/optimize/scenario",
        ],
    }


@router.get("/scenarios", response_model=list[PriceScenarioSummary])
def get_scenarios() -> list[PriceScenarioSummary]:
    """List bundled NSW1 price scenarios without their price series."""
    return [
        PriceScenarioSummary(
            name=scenario.name,
            description=scenario.description,
            region=scenario.region,
            interval_minutes=scenario.interval_minutes,
            interval_count=len(scenario.prices_aud_per_mwh),
            min_price_aud_per_mwh=scenario.min_price_aud_per_mwh,
            max_price_aud_per_mwh=scenario.max_price_aud_per_mwh,
        )
        for scenario in list_scenarios()
    ]


@router.get("/scenarios/{name}", response_model=PriceScenario)
def get_scenario_detail(name: str) -> PriceScenario:
    """Return one bundled scenario with its full 5-minute price series."""
    return _scenario_or_404(name)


def _optimize_or_http_error(
    call: Callable[[], OptimizeResult],
) -> OptimizeResult:
    """Map engine faults to HTTP: infeasible 422, solver fault 503."""
    try:
        return call()
    except InfeasibleDispatchError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SolverFaultError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/optimize", response_model=OptimizeResult)
def post_optimize(payload: OptimizeRequest) -> OptimizeResult:
    """Optimise dispatch against a caller-supplied NSW1 price series.

    Returns the per-interval charge/discharge/SoC schedule plus the
    AUD breakdown (revenue, charge cost, degradation, net profit).
    An infeasible request is a 422, not a relaxed schedule.
    """
    return _optimize_or_http_error(lambda: optimize(payload))


@router.post("/optimize/scenario", response_model=OptimizeResult)
def post_optimize_scenario(payload: ScenarioOptimizeRequest) -> OptimizeResult:
    """Optimise a bundled scenario by name (default ``normal_day``).

    The DOE export ceiling, when set, is the hard Project 01
    envelope: discharge power is capped at it in every interval.
    """
    _scenario_or_404(payload.scenario)
    return _optimize_or_http_error(
        lambda: optimize_scenario(
            payload.scenario,
            battery=payload.battery,
            degradation_cost_aud_per_kwh=payload.degradation_cost_aud_per_kwh,
            doe_export_limit_kw=payload.doe_export_limit_kw,
            require_terminal_soc=payload.require_terminal_soc,
            min_final_soc_fraction=payload.min_final_soc_fraction,
        )
    )
