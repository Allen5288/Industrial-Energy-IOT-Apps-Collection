"""Orchestration layer for the Guarded AI OT Operations Copilot."""

from __future__ import annotations

from typing import Any

from gateway.ai.budget import CostBudgetTracker
from gateway.ai.guardrails import READ_ONLY_TOOLS, evaluate_input_guardrail
from gateway.ai.providers import ChatMessage, resolve_provider
from gateway.ai.retriever import GroundedRetriever, RetrievedChunk
from gateway.config import Settings
from gateway.config import settings as default_settings

SYSTEM_PROMPT = (
    "You are a strictly READ-ONLY Industrial Energy & OT Operations Copilot covering NSW DER "
    "(CSIP-AUS), AEMO NEM dispatch, SunSpec Modbus, IEC 62443 Purdue firewalls, Western Sydney "
    "Data Center EPMS, and Australian SOCI Act compliance. Answer ONLY from the retrieved "
    "telemetry and compliance records. Always cite record IDs (e.g. [EVT-DOE-2026-1430]). "
    "Never issue, simulate, or authorize direct OT actuation or setpoint writes."
)

_RETRIEVER = GroundedRetriever()
_BUDGET = CostBudgetTracker(daily_request_cap=default_settings.ai_daily_request_cap)


def get_budget_tracker() -> CostBudgetTracker:
    return _BUDGET


def build_messages(question: str, chunks: list[RetrievedChunk]) -> list[ChatMessage]:
    """Assemble the real system + grounded context chat messages sent to any LLMClient."""
    context_lines = []
    for chunk in chunks:
        context_lines.append(
            f"[{chunk.id}] {chunk.title} | {chunk.source}\n{chunk.content}"
        )
    context_block = "\n\n".join(context_lines) if context_lines else "(No records retrieved)"
    user_content = (
        f"Retrieved Operational Context:\n{context_block}\n\n"
        f"Operator Question: {question}"
    )
    return [
        ChatMessage(role="system", content=SYSTEM_PROMPT),
        ChatMessage(role="user", content=user_content),
    ]


def ask_copilot(
    question: str,
    *,
    include_prompt_preview: bool = True,
    runtime_settings: Settings | None = None,
    budget: CostBudgetTracker | None = None,
) -> dict[str, Any]:
    """Run guardrails, TF-IDF retrieval, prompt assembly, cost gate, and AI synthesis."""
    cfg = runtime_settings or default_settings
    tracker = budget or _BUDGET

    verdict = evaluate_input_guardrail(question)
    if not verdict.allowed:
        tracker.record_blocked()
        return {
            "answer": (
                f"Request blocked by {verdict.rule_id} ({verdict.owasp_category}): "
                f"{verdict.reason}"
            ),
            "guardrail": {
                "status": verdict.status,
                "rule_id": verdict.rule_id,
                "owasp_category": verdict.owasp_category,
                "reason": verdict.reason,
                "read_only_enforced": True,
            },
            "provider": "guardrail-precheck",
            "model": "deterministic-policy-gate",
            "mode_label": "Blocked Before Inference",
            "mode_reason": verdict.reason,
            "live_api_called": False,
            "actual_cost_usd": 0.0,
            "token_usage": {"prompt_tokens": 0, "completion_tokens": 0},
            "hypothetical_live_cost_usd": {"gemini-2.5-flash": 0.0, "gpt-4o-mini": 0.0},
            "citations": [],
            "tool_trace": [
                {
                    "step": "input_guardrail",
                    "tool": "evaluate_input_guardrail",
                    "status": "BLOCKED",
                    "detail": verdict.rule_id,
                }
            ],
            "prompt_preview": None,
            "budget": tracker.snapshot(),
        }

    chunks = _RETRIEVER.search(verdict.sanitized_question, top_k=3)
    messages = build_messages(verdict.sanitized_question, chunks)

    tool_trace = [
        {
            "step": "input_guardrail",
            "tool": "evaluate_input_guardrail",
            "status": "PASSED",
            "detail": verdict.rule_id,
        }
    ]
    seen_tools: set[str] = set()
    for chunk in chunks:
        if chunk.tool in READ_ONLY_TOOLS and chunk.tool not in seen_tools:
            seen_tools.add(chunk.tool)
            tool_trace.append(
                {
                    "step": "read_only_tool_call",
                    "tool": chunk.tool,
                    "status": "OK",
                    "detail": f"Retrieved {chunk.id} (score={chunk.score:.2f})",
                }
            )

    client, mode_reason = resolve_provider(cfg, tracker)
    result = client.generate(messages, temperature=0.0, max_tokens=cfg.ai_max_output_tokens)
    tracker.record_generation(
        live_api_called=result.live_api_called,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        cost_usd=result.estimated_cost_usd,
    )

    hypothetical_costs = {
        "gemini-2.5-flash": CostBudgetTracker.estimate_cost_usd(
            "gemini-2.5-flash", result.prompt_tokens, result.completion_tokens
        ),
        "gpt-4o-mini": CostBudgetTracker.estimate_cost_usd(
            "gpt-4o-mini", result.prompt_tokens, result.completion_tokens
        ),
    }

    return {
        "answer": result.text,
        "guardrail": {
            "status": verdict.status,
            "rule_id": verdict.rule_id,
            "owasp_category": verdict.owasp_category,
            "reason": verdict.reason,
            "read_only_enforced": True,
        },
        "provider": result.provider,
        "model": result.model,
        "mode_label": "Live Cloud LLM" if result.live_api_called else "Internal Sample AI ($0 API)",
        "mode_reason": mode_reason,
        "live_api_called": result.live_api_called,
        "actual_cost_usd": result.estimated_cost_usd,
        "token_usage": {
            "prompt_tokens": result.prompt_tokens,
            "completion_tokens": result.completion_tokens,
            "latency_ms": result.latency_ms,
        },
        "hypothetical_live_cost_usd": hypothetical_costs,
        "citations": [
            {
                "id": c.id,
                "project": c.project,
                "title": c.title,
                "source": c.source,
                "severity": c.severity,
                "score": c.score,
            }
            for c in chunks
        ],
        "tool_trace": tool_trace,
        "prompt_preview": (
            [
                {"role": m.role, "content": m.content}
                for m in messages
            ]
            if include_prompt_preview
            else None
        ),
        "budget": tracker.snapshot(),
    }


def get_ai_status(
    runtime_settings: Settings | None = None,
    budget: CostBudgetTracker | None = None,
) -> dict[str, Any]:
    cfg = runtime_settings or default_settings
    tracker = budget or _BUDGET
    client, mode_reason = resolve_provider(cfg, tracker)
    return {
        "configured_provider": cfg.llm_provider,
        "active_provider": client.provider_name,
        "active_model": client.model_name,
        "ai_allow_live_calls": cfg.ai_allow_live_calls,
        "mode_reason": mode_reason,
        "registered_adapters": ["sample", "gemini", "openai", "azure"],
        "read_only_tools": sorted(READ_ONLY_TOOLS),
        "max_output_tokens": cfg.ai_max_output_tokens,
        "budget": tracker.snapshot(),
    }
