"""Pure ASGI security headers, payload size guard, and sliding-window rate limiter."""

from __future__ import annotations

import ipaddress
import json
import re
import time
import uuid
from collections import deque

from gateway.config import settings

MAX_BODY_BYTES = settings.max_body_bytes
RATE_LIMIT_WINDOW_SEC = settings.rate_limit_window_sec
RATE_LIMIT_PER_IP_MAX = settings.rate_limit_per_ip_max
WRITE_RATE_LIMIT_MAX = settings.write_rate_limit_max
RATE_LIMIT_GLOBAL_MAX = settings.rate_limit_global_max
MAX_IP_BUCKETS = 2000

_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_SKIP_RATE_LIMIT_PATHS = frozenset({"/healthz", "/health", "/readyz"})

_ip_hits: dict[str, deque[float]] = {}
_write_hits: dict[str, deque[float]] = {}
_global_hits: deque[float] = deque()


def reset_guardrails() -> None:
    """Clear in-memory rate-limit sliding windows (useful for tests)."""
    _ip_hits.clear()
    _write_hits.clear()
    _global_hits.clear()


def _valid_ip(raw: str) -> str | None:
    try:
        return str(ipaddress.ip_address(raw.strip()))
    except ValueError:
        return None


def _extract_client_ip(scope: dict) -> str:
    client = scope.get("client")
    peer = client[0] if client else "unknown"
    if not settings.trust_forwarded_for:
        return peer
    for name, value in scope.get("headers", ()):
        if name.lower() == b"x-forwarded-for":
            raw = value.decode("latin-1")[:1024]
            parts = [p.strip() for p in raw.split(",") if p.strip()]
            if parts:
                # Google Front End appends the verified external client IP last.
                # Anything that is not a literal IP is attacker-controlled: ignore it
                # so it cannot mint unlimited rate-limit buckets.
                return _valid_ip(parts[-1]) or peer
    return peer


def _extract_request_id(scope: dict) -> str:
    for name, value in scope.get("headers", ()):
        if name.lower() == b"x-request-id":
            candidate = value.decode("latin-1").strip()
            if _SAFE_REQUEST_ID_RE.match(candidate):
                return candidate
            break
    return f"iot-{uuid.uuid4().hex[:12]}"


def _prune(queue: deque[float], now: float) -> None:
    cutoff = now - RATE_LIMIT_WINDOW_SEC
    while queue and queue[0] <= cutoff:
        queue.popleft()


def _check_bucket(buckets: dict[str, deque[float]], ip: str, limit: int, now: float) -> bool:
    bucket = buckets.get(ip)
    if bucket is None:
        if len(buckets) >= MAX_IP_BUCKETS:
            cutoff = now - RATE_LIMIT_WINDOW_SEC
            for key in [k for k, q in buckets.items() if not q or q[-1] <= cutoff]:
                buckets.pop(key, None)
            if len(buckets) >= MAX_IP_BUCKETS:
                buckets.pop(next(iter(buckets)), None)
        bucket = deque()
        buckets[ip] = bucket
    else:
        _prune(bucket, now)
    if len(bucket) >= limit:
        return False
    bucket.append(now)
    return True


def _check_rate_limit(ip: str, is_write: bool) -> bool:
    now = time.monotonic()
    _prune(_global_hits, now)
    if len(_global_hits) >= RATE_LIMIT_GLOBAL_MAX:
        return False
    if not _check_bucket(_ip_hits, ip, RATE_LIMIT_PER_IP_MAX, now):
        return False
    if is_write and not _check_bucket(_write_hits, ip, WRITE_RATE_LIMIT_MAX, now):
        return False
    _global_hits.append(now)
    return True


def _security_headers(request_id: str) -> list[tuple[bytes, bytes]]:
    return [
        (b"x-frame-options", b"DENY"),
        (b"x-content-type-options", b"nosniff"),
        (b"referrer-policy", b"strict-origin-when-cross-origin"),
        (b"permissions-policy", b"camera=(), geolocation=(), microphone=()"),
        (b"content-security-policy", b"frame-ancestors 'none'"),
        (b"x-request-id", request_id.encode("ascii")),
    ]


async def _send_json_error(
    send,
    status: int,
    detail: str,
    request_id: str,
    extra_headers: list[tuple[bytes, bytes]] | None = None,
) -> None:
    body = json.dumps({"detail": detail, "request_id": request_id}).encode("utf-8")
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode("ascii")),
        (b"cache-control", b"no-store"),
        *_security_headers(request_id),
    ]
    if extra_headers:
        headers.extend(extra_headers)
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


class SecurityHeadersMiddleware:
    """Outermost ASGI middleware adding security headers and X-Request-Id to every response."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = _extract_request_id(scope)

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                existing = {k.lower() for k, _ in headers}
                for key, val in _security_headers(request_id):
                    if key not in existing:
                        headers.append((key, val))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


class SecurityAndGuardrailMiddleware:
    """Enforce per-IP rate limits and 64 KB payload caps (inside CORSMiddleware)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = scope.get("method", "GET").upper()
        path = scope.get("path", "")
        request_id = _extract_request_id(scope)

        if method == "OPTIONS" or path in _SKIP_RATE_LIMIT_PATHS:
            await self.app(scope, receive, send)
            return

        is_write = method in {"POST", "PUT", "PATCH", "DELETE"}
        client_ip = _extract_client_ip(scope)
        if not _check_rate_limit(client_ip, is_write):
            await _send_json_error(
                send,
                429,
                "Rate limit exceeded — wait before retrying.",
                request_id,
                extra_headers=[(b"retry-after", str(RATE_LIMIT_WINDOW_SEC).encode("ascii"))],
            )
            return

        for name, value in scope.get("headers", ()):
            if name.lower() == b"content-length":
                try:
                    if int(value.decode("ascii")) > MAX_BODY_BYTES:
                        await _send_json_error(
                            send,
                            413,
                            f"Request body exceeds {MAX_BODY_BYTES // 1024} KB gateway limit.",
                            request_id,
                        )
                        return
                except ValueError:
                    pass

        if method in {"POST", "PUT", "PATCH"}:
            buffered: list[dict] = []
            total = 0
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                if message["type"] == "http.request":
                    body = message.get("body", b"")
                    total += len(body)
                    if total > MAX_BODY_BYTES:
                        await _send_json_error(
                            send,
                            413,
                            f"Request body exceeds {MAX_BODY_BYTES // 1024} KB gateway limit.",
                            request_id,
                        )
                        return
                    buffered.append(message)
                    if not message.get("more_body", False):
                        break

            idx = 0

            async def replay_receive():
                nonlocal idx
                if idx < len(buffered):
                    msg = buffered[idx]
                    idx += 1
                    return msg
                return await receive()

            await self.app(scope, replay_receive, send)
            return

        await self.app(scope, receive, send)
