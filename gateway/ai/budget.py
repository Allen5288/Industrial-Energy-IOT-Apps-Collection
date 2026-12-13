"""Cost-control budget circuit breaker and live-provider price comparison."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

# Indicative USD prices per 1M tokens for transparent engineering cost comparison.
MODEL_RATES_PER_1M_TOKENS: dict[str, dict[str, float]] = {
    "internal-sample": {"input": 0.0, "output": 0.0},
    "gemini-2.5-flash": {"input": 0.15, "output": 0.60},
    "gpt-4o-mini": {"input": 0.15, "output": 0.60},
    "azure-gpt-4o": {"input": 2.50, "output": 10.00},
}


class CostBudgetTracker:
    """Enforces daily request caps and tracks actual vs hypothetical API spend."""

    def __init__(self, daily_request_cap: int = 100) -> None:
        self.daily_request_cap = max(0, daily_request_cap)
        self.reset()

    def reset(self, daily_request_cap: int | None = None) -> None:
        if daily_request_cap is not None:
            self.daily_request_cap = max(0, daily_request_cap)
        self.date_utc = datetime.now(UTC).strftime("%Y-%m-%d")
        self.total_requests = 0
        self.live_requests = 0
        self.sample_requests = 0
        self.blocked_requests = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.actual_cost_usd = 0.0

    def _rollover_if_new_day(self) -> None:
        today = datetime.now(UTC).strftime("%Y-%m-%d")
        if today != self.date_utc:
            self.reset()

    def can_use_live_api(self) -> bool:
        self._rollover_if_new_day()
        return self.live_requests < self.daily_request_cap

    @staticmethod
    def estimate_cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float:
        rates = MODEL_RATES_PER_1M_TOKENS.get(model, MODEL_RATES_PER_1M_TOKENS["gemini-2.5-flash"])
        cost = (prompt_tokens * rates["input"] + completion_tokens * rates["output"]) / 1_000_000
        return round(cost, 6)

    @classmethod
    def cost_per_100_queries(
        cls,
        prompt_tokens: int = 320,
        completion_tokens: int = 160,
    ) -> dict[str, float]:
        return {
            model: round(cls.estimate_cost_usd(model, prompt_tokens, completion_tokens) * 100, 4)
            for model in MODEL_RATES_PER_1M_TOKENS
        }

    def record_blocked(self) -> None:
        self._rollover_if_new_day()
        self.total_requests += 1
        self.blocked_requests += 1

    def record_generation(
        self,
        *,
        live_api_called: bool,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: float,
    ) -> None:
        self._rollover_if_new_day()
        self.total_requests += 1
        if live_api_called:
            self.live_requests += 1
        else:
            self.sample_requests += 1
        self.prompt_tokens += prompt_tokens
        self.completion_tokens += completion_tokens
        self.actual_cost_usd = round(self.actual_cost_usd + cost_usd, 6)

    def snapshot(self) -> dict[str, Any]:
        self._rollover_if_new_day()
        return {
            "date_utc": self.date_utc,
            "daily_live_request_cap": self.daily_request_cap,
            "live_requests_today": self.live_requests,
            "live_requests_remaining": max(0, self.daily_request_cap - self.live_requests),
            "sample_requests_today": self.sample_requests,
            "blocked_requests_today": self.blocked_requests,
            "total_requests_today": self.total_requests,
            "prompt_tokens_today": self.prompt_tokens,
            "completion_tokens_today": self.completion_tokens,
            "actual_cost_usd": self.actual_cost_usd,
            "estimated_cost_per_100_queries_usd": self.cost_per_100_queries(),
        }
