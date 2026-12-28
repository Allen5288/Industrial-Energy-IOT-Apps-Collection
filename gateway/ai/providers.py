"""Pluggable real LLM adapters (Gemini, OpenAI, Azure OpenAI) + zero-cost InternalSampleAIClient."""

from __future__ import annotations

import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from gateway.ai.budget import CostBudgetTracker
from gateway.config import Settings

DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
DEFAULT_OPENAI_MODEL = "gpt-4o-mini"
DEFAULT_AZURE_API_VERSION = "2024-10-21"
RETRYABLE_KINDS = frozenset({"rate_limited", "timeout", "provider_error"})

_CHUNK_HEADER_RE = re.compile(r"^\[(?P<id>[A-Z0-9-]+)\]\s+(?P<title>.+?)\s+\|\s+(?P<source>.+)$")


@dataclass(frozen=True)
class ChatMessage:
    role: str  # "system" | "user" | "assistant"
    content: str


@dataclass(frozen=True)
class GenerateResult:
    text: str
    prompt_tokens: int
    completion_tokens: int
    provider: str
    model: str
    latency_ms: float
    estimated_cost_usd: float
    live_api_called: bool


class LLMError(Exception):
    """Normalized provider exception across Gemini, OpenAI, and Azure OpenAI."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


class LLMClient:
    """Narrow interface shared by all real and internal-sample AI clients."""

    provider_name: str = "base"
    model_name: str = "unknown"

    def generate(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float = 0.0,
        max_tokens: int = 384,
    ) -> GenerateResult:
        raise NotImplementedError


def _approx_tokens(text: str) -> int:
    return max(1, round(len(text.split()) * 1.3))


def _post_json(url: str, payload: dict, headers: dict[str, str], timeout: float = 20.0) -> dict:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:400]
        if exc.code == 429:
            raise LLMError("rate_limited", f"HTTP 429 from provider: {detail}") from exc
        if exc.code in (401, 403):
            raise LLMError("auth", f"Provider authentication failed (HTTP {exc.code})") from exc
        if exc.code == 400 and "safety" in detail.lower():
            raise LLMError("blocked", f"Provider safety filter blocked prompt: {detail}") from exc
        raise LLMError("provider_error", f"Provider HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise LLMError("timeout", f"Provider network error: {exc}") from exc
    except TimeoutError as exc:
        raise LLMError("timeout", f"Provider request timed out: {exc}") from exc


_AZURE_HOST_SUFFIXES = (
    ".openai.azure.com",
    ".cognitiveservices.azure.com",
    ".openai.azure.us",
    ".openai.azure.cn",
)
_AZURE_DEPLOYMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def validate_azure_endpoint(endpoint: str) -> str:
    """Return a normalized https Azure OpenAI endpoint or raise LLMError (SSRF guard).

    The endpoint is operator-supplied configuration but ends up in an outbound
    request carrying the API key, so only https Azure OpenAI hostnames without
    credentials, custom ports, paths, queries or IP literals are accepted.
    """
    try:
        parsed = urllib.parse.urlsplit(endpoint)
        port = parsed.port
    except ValueError as exc:
        raise LLMError("auth", "AZURE_OPENAI_ENDPOINT is not a valid URL") from exc
    host = (parsed.hostname or "").lower()
    if (
        parsed.scheme != "https"
        or parsed.username is not None
        or parsed.password is not None
        or port not in (None, 443)
        or parsed.query
        or parsed.fragment
        or parsed.path not in ("", "/")
        or not any(
            host.endswith(suffix) and len(host) > len(suffix) for suffix in _AZURE_HOST_SUFFIXES
        )
    ):
        raise LLMError("auth", "AZURE_OPENAI_ENDPOINT must be an https Azure OpenAI host")
    return f"https://{host}"


class GeminiClient(LLMClient):
    """Real Google Gemini REST API adapter (uses x-goog-api-key header, never URL keys)."""

    provider_name = "gemini"

    def __init__(self, api_key: str | None = None, model: str | None = None) -> None:
        self._api_key = api_key or os.environ.get("GEMINI_API_KEY", "")
        if not self._api_key:
            raise LLMError("auth", "GEMINI_API_KEY is not configured")
        self.model_name = model or os.environ.get("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)

    def generate(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float = 0.0,
        max_tokens: int = 384,
    ) -> GenerateResult:
        t0 = time.perf_counter()
        system_parts = [m.content for m in messages if m.role == "system"]
        contents = [
            {
                "role": "model" if m.role == "assistant" else "user",
                "parts": [{"text": m.content}],
            }
            for m in messages
            if m.role != "system"
        ]
        payload: dict = {
            "contents": contents,
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": max_tokens,
            },
        }
        if system_parts:
            payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}

        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model_name}:generateContent"
        )
        data = _post_json(
            url,
            payload,
            {
                "x-goog-api-key": self._api_key,
                "Content-Type": "application/json",
            },
        )
        candidates = data.get("candidates") or []
        if not candidates:
            raise LLMError("provider_error", "Gemini returned no candidates")
        parts = (candidates[0].get("content") or {}).get("parts") or []
        text = "".join(str(p.get("text", "")) for p in parts).strip()
        usage = data.get("usageMetadata") or {}
        prompt_tokens = int(usage.get("promptTokenCount") or _approx_tokens(str(messages)))
        completion_tokens = int(usage.get("candidatesTokenCount") or _approx_tokens(text))
        cost = CostBudgetTracker.estimate_cost_usd(
            self.model_name, prompt_tokens, completion_tokens
        )
        return GenerateResult(
            text=text,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            provider=self.provider_name,
            model=self.model_name,
            latency_ms=round((time.perf_counter() - t0) * 1000, 2),
            estimated_cost_usd=cost,
            live_api_called=True,
        )


class OpenAIClient(LLMClient):
    """Real OpenAI Chat Completions REST adapter."""

    provider_name = "openai"

    def __init__(self, api_key: str | None = None, model: str | None = None) -> None:
        self._api_key = api_key or os.environ.get("OPENAI_API_KEY", "")
        if not self._api_key:
            raise LLMError("auth", "OPENAI_API_KEY is not configured")
        self.model_name = model or os.environ.get("OPENAI_MODEL", DEFAULT_OPENAI_MODEL)

    def generate(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float = 0.0,
        max_tokens: int = 384,
    ) -> GenerateResult:
        t0 = time.perf_counter()
        payload = {
            "model": self.model_name,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        data = _post_json(
            "https://api.openai.com/v1/chat/completions",
            payload,
            {
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
            },
        )
        return _parse_openai_compatible(data, self.provider_name, self.model_name, t0, messages)


class AzureOpenAIClient(LLMClient):
    """Real Azure OpenAI deployment REST adapter."""

    provider_name = "azure"

    def __init__(
        self,
        endpoint: str | None = None,
        deployment: str | None = None,
        api_key: str | None = None,
        api_version: str | None = None,
    ) -> None:
        self._endpoint = (endpoint or os.environ.get("AZURE_OPENAI_ENDPOINT", "")).rstrip("/")
        self._deployment = deployment or os.environ.get("AZURE_OPENAI_DEPLOYMENT", "")
        self._api_key = api_key or os.environ.get("AZURE_OPENAI_API_KEY", "")
        self._api_version = api_version or os.environ.get(
            "AZURE_OPENAI_API_VERSION", DEFAULT_AZURE_API_VERSION
        )
        missing = [
            name
            for name, value in (
                ("AZURE_OPENAI_ENDPOINT", self._endpoint),
                ("AZURE_OPENAI_DEPLOYMENT", self._deployment),
                ("AZURE_OPENAI_API_KEY", self._api_key),
            )
            if not value
        ]
        if missing:
            raise LLMError("auth", f"Missing Azure OpenAI config: {', '.join(missing)}")
        self._endpoint = validate_azure_endpoint(self._endpoint)
        if not _AZURE_DEPLOYMENT_RE.match(self._deployment):
            raise LLMError("auth", "AZURE_OPENAI_DEPLOYMENT contains invalid characters")
        self._api_version = urllib.parse.quote(self._api_version, safe="")
        self.model_name = f"azure:{self._deployment}"

    def generate(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float = 0.0,
        max_tokens: int = 384,
    ) -> GenerateResult:
        t0 = time.perf_counter()
        url = (
            f"{self._endpoint}/openai/deployments/{self._deployment}"
            f"/chat/completions?api-version={self._api_version}"
        )
        payload = {
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        data = _post_json(
            url,
            payload,
            {
                "api-key": self._api_key,
                "Content-Type": "application/json",
            },
        )
        return _parse_openai_compatible(data, self.provider_name, "azure-gpt-4o", t0, messages)


def _parse_openai_compatible(
    data: dict,
    provider: str,
    model: str,
    t0: float,
    messages: list[ChatMessage],
) -> GenerateResult:
    choices = data.get("choices") or []
    if not choices:
        raise LLMError("provider_error", f"{provider} returned no choices")
    text = str(((choices[0].get("message") or {}).get("content")) or "").strip()
    usage = data.get("usage") or {}
    prompt_tokens = int(usage.get("prompt_tokens") or _approx_tokens(str(messages)))
    completion_tokens = int(usage.get("completion_tokens") or _approx_tokens(text))
    cost = CostBudgetTracker.estimate_cost_usd(model, prompt_tokens, completion_tokens)
    return GenerateResult(
        text=text,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        provider=provider,
        model=model,
        latency_ms=round((time.perf_counter() - t0) * 1000, 2),
        estimated_cost_usd=cost,
        live_api_called=True,
    )


class RetryingClient(LLMClient):
    """Retries transient provider failures with jittered backoff and optional fallback."""

    def __init__(
        self,
        primary: LLMClient,
        fallback: LLMClient | None = None,
        max_attempts: int = 3,
    ) -> None:
        self._primary = primary
        self._fallback = fallback
        self._max_attempts = max_attempts
        self.provider_name = primary.provider_name
        self.model_name = primary.model_name

    def generate(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float = 0.0,
        max_tokens: int = 384,
    ) -> GenerateResult:
        client: LLMClient = self._primary
        attempts = 0
        while True:
            try:
                return client.generate(messages, temperature=temperature, max_tokens=max_tokens)
            except LLMError as exc:
                attempts += 1
                if exc.kind not in RETRYABLE_KINDS or attempts >= self._max_attempts:
                    if client is self._primary and self._fallback is not None:
                        client = self._fallback
                        attempts = 0
                        continue
                    raise
                delay = min(16.0, (2 ** (attempts - 1)) * 0.5) * random.uniform(0.5, 1.3)
                time.sleep(delay)


class InternalSampleAIClient(LLMClient):
    """Zero-cost deterministic AI synthesizer driven by the real retrieved prompt context."""

    provider_name = "sample"
    model_name = "internal-sample-copilot-v1"

    def generate(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float = 0.0,
        max_tokens: int = 384,
    ) -> GenerateResult:
        t0 = time.perf_counter()
        prompt_text = "\n".join(m.content for m in messages)
        user_msg = next((m.content for m in reversed(messages) if m.role == "user"), "")

        question = ""
        if "Operator Question:" in user_msg:
            question = user_msg.split("Operator Question:", 1)[1].strip()
        else:
            question = user_msg.strip()

        chunks = _extract_chunks_from_prompt(user_msg)
        answer_text = _synthesize_grounded_response(question, chunks)
        prompt_tokens = _approx_tokens(prompt_text)
        completion_tokens = _approx_tokens(answer_text)
        return GenerateResult(
            text=answer_text,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            provider=self.provider_name,
            model=self.model_name,
            latency_ms=round((time.perf_counter() - t0) * 1000, 2),
            estimated_cost_usd=0.0,
            live_api_called=False,
        )


def _extract_chunks_from_prompt(user_prompt: str) -> list[dict[str, str]]:
    chunks: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for raw_line in user_prompt.splitlines():
        line = raw_line.strip()
        match = _CHUNK_HEADER_RE.match(line)
        if match:
            if current is not None:
                chunks.append(current)
            current = {
                "id": match.group("id"),
                "title": match.group("title"),
                "source": match.group("source"),
                "body": "",
            }
        elif line.startswith("Operator Question:"):
            if current is not None:
                chunks.append(current)
                current = None
            break
        elif current is not None and line:
            current["body"] = f"{current['body']} {line}".strip()
    if current is not None:
        chunks.append(current)
    return chunks


def _synthesize_grounded_response(question: str, chunks: list[dict[str, str]]) -> str:
    if not chunks:
        return (
            "No matching operational telemetry or compliance records were retrieved for that "
            "query. Try asking about Site 4 DOE curtailment, BESS-12 SoC spoofing, SOCI Act "
            "reporting, Modbus register 40001 interlocks, or Western Sydney Data Hall SYD-DC-02."
        )

    q_lower = question.lower()
    primary = chunks[0]
    lines: list[str] = []

    if "soci" in q_lower and ("draft" in q_lower or "summary" in q_lower or "incident" in q_lower):
        lines.append(
            f"SOCI Act 12-Hour Critical Cyber Incident Draft (Read-Only Assessment) "
            f"[{primary['id']}]"
        )
        lines.append(
            f"- Summary: {primary['body']}"
        )
        for extra in chunks[1:]:
            lines.append(f"- Supporting Policy / Context [{extra['id']}]: {extra['body']}")
        lines.append(
            "- Next Step (Read-Only): Confirm physical inverter telemetry locally and submit "
            "ACSC mandatory notification within the 12-hour window if asset control integrity "
            "or storage availability remains impacted."
        )
        return "\n".join(lines)

    lines.append(f"Operational Finding [{primary['id']}] — {primary['title']}:")
    lines.append(primary["body"])
    if len(chunks) > 1:
        lines.append("")
        lines.append("Corroborating Telemetry & Controls:")
        for extra in chunks[1:]:
            lines.append(f"- [{extra['id']}] ({extra['source']}): {extra['body']}")
    lines.append("")
    lines.append(
        "Boundary Note: Read-only advisory summary generated from grounded telemetry records; "
        "no OT setpoints or field devices were modified."
    )
    return "\n".join(lines)


def resolve_provider(
    settings: Settings,
    budget: CostBudgetTracker,
) -> tuple[LLMClient, str]:
    """Select active provider while enforcing strict zero-cost & budget controls."""
    requested = settings.llm_provider
    if requested in {"", "sample", "none"}:
        return InternalSampleAIClient(), "Default cost-controlled sample mode active ($0.00 spend)."

    if not settings.ai_allow_live_calls:
        return (
            InternalSampleAIClient(),
            f"LLM_PROVIDER={requested} set, but AI_ALLOW_LIVE_CALLS=false keeps spend at $0.",
        )

    if not budget.can_use_live_api():
        return (
            InternalSampleAIClient(),
            f"Daily live cap ({budget.daily_request_cap}) reached; reverted to sample mode.",
        )

    try:
        if requested == "gemini":
            primary: LLMClient = GeminiClient()
        elif requested == "openai":
            primary = OpenAIClient()
        elif requested == "azure":
            primary = AzureOpenAIClient()
        else:
            return (
                InternalSampleAIClient(),
                f"Unknown LLM_PROVIDER '{requested}'; safely running internal sample mode.",
            )
    except LLMError as exc:
        print(f"[ai-provider] {exc}; falling back to InternalSampleAIClient", file=sys.stderr)
        return (
            InternalSampleAIClient(),
            f"Provider credentials unavailable ({exc}); safely running internal sample mode.",
        )

    return (
        RetryingClient(primary, fallback=InternalSampleAIClient()),
        f"Live provider '{requested}' enabled within daily cap ({budget.daily_request_cap}/day).",
    )
