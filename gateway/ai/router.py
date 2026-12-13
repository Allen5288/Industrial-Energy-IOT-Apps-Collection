"""FastAPI routes for the cost-controlled Guarded AI OT Operations Copilot."""

from __future__ import annotations

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field

from gateway.ai.eval_suite import run_eval
from gateway.ai.sample_corpus import SAMPLE_PROMPTS
from gateway.ai.service import ask_copilot, get_ai_status

router = APIRouter(tags=["p10-guarded-ai-copilot"])


class CopilotAskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=1200)
    include_prompt_preview: bool = Field(default=True)


def _handle_ask(payload: CopilotAskRequest, response: Response) -> dict:
    result = ask_copilot(
        payload.question,
        include_prompt_preview=payload.include_prompt_preview,
    )
    response.headers["X-AI-Provider"] = str(result["provider"])
    response.headers["X-AI-Cost-USD"] = f"{result['actual_cost_usd']:.6f}"
    return result


@router.post("/api/v1/ai/ask")
def post_ai_ask(payload: CopilotAskRequest, response: Response) -> dict:
    """Ask the cost-controlled read-only AI OT Operations Copilot."""
    return _handle_ask(payload, response)


@router.post("/api/v1/p10/copilot/ask")
def post_p10_ask(payload: CopilotAskRequest, response: Response) -> dict:
    """Project 10 route alias for the Guarded AI OT Operations Copilot."""
    return _handle_ask(payload, response)


@router.get("/api/v1/ai/status")
def get_ai_provider_status() -> dict:
    """Report active AI provider, cost-control guardrails, and daily budget snapshot."""
    return get_ai_status()


@router.get("/api/v1/ai/samples")
def get_ai_samples() -> dict:
    """Return curated sample and OWASP red-team prompts for the UI showcase."""
    return {"samples": SAMPLE_PROMPTS}


@router.get("/api/v1/p10/eval/summary")
def get_p10_eval_summary() -> dict:
    """Execute and return deterministic golden-set and red-team pass rates ($0 API spend)."""
    return run_eval()
