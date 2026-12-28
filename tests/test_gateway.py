"""Integration and security middleware tests for the unified Cloud Run gateway."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from gateway import main as gateway_main
from gateway import middleware

ROOT = Path(__file__).resolve().parent.parent


def _assert_security_headers(headers) -> None:
    assert headers.get("x-frame-options") == "DENY"
    assert headers.get("x-content-type-options") == "nosniff"
    assert headers.get("referrer-policy") == "strict-origin-when-cross-origin"
    assert headers.get("permissions-policy") == "camera=(), geolocation=(), microphone=()"
    assert headers.get("content-security-policy") == "frame-ancestors 'none'"
    assert headers.get("x-request-id")


def test_health_ready_root_and_catalog() -> None:
    middleware.reset_guardrails()
    with TestClient(gateway_main.app) as client:
        root_resp = client.get("/")
        assert root_resp.status_code == 200
        assert root_resp.json()["catalog"] == "/api/v1/catalog"
        _assert_security_headers(root_resp.headers)

        hz = client.get("/healthz", headers={"X-Request-Id": "probe-trace-01"})
        assert hz.status_code == 200
        assert hz.json()["status"] == "ok"
        assert hz.json()["service"] == "industrial-energy-iot-gateway"
        assert hz.headers.get("x-request-id") == "probe-trace-01"
        _assert_security_headers(hz.headers)

        h_alias = client.get("/health")
        assert h_alias.status_code == 200

        rz = client.get("/readyz")
        assert rz.status_code == 200
        rz_body = rz.json()
        assert rz_body["status"] == "ready"
        assert "01-csip-aus-doe-enforcer" in rz_body["active_modules"]
        assert "02-aemo-nsw1-battery-optimizer" in rz_body["active_modules"]
        assert "10-guarded-ai-ot-copilot" in rz_body["active_modules"]

        cat = client.get("/api/v1/catalog")
        assert cat.status_code == 200
        cat_body = cat.json()
        assert cat_body["total_projects"] == 10
        assert cat_body["live_count"] == 5
        assert cat_body["planned_count"] == 5
        assert cat_body["cost_target_usd_month"] == 0.0
        ids = [p["id"] for p in cat_body["projects"]]
        assert ids == [f"p{i:02d}" for i in range(1, 11)]


def test_strict_cors_and_options_security_headers() -> None:
    middleware.reset_guardrails()
    with TestClient(gateway_main.app) as client:
        good_opt = client.options(
            "/api/v1/catalog",
            headers={
                "Origin": "https://allen5288.github.io",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert good_opt.status_code == 200
        assert good_opt.headers.get("access-control-allow-origin") == "https://allen5288.github.io"
        _assert_security_headers(good_opt.headers)

        local_opt = client.options(
            "/api/v1/ai/ask",
            headers={
                "Origin": "http://localhost:8080",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert local_opt.status_code == 200
        assert local_opt.headers.get("access-control-allow-origin") == "http://localhost:8080"

        evil_opt = client.options(
            "/api/v1/catalog",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert "access-control-allow-origin" not in evil_opt.headers
        _assert_security_headers(evil_opt.headers)


def test_payload_limit_413_content_length_and_streaming() -> None:
    middleware.reset_guardrails()
    with TestClient(gateway_main.app) as client:
        oversized = b'{"question":"' + (b"a" * 70_000) + b'"}'
        resp = client.post(
            "/api/v1/ai/ask",
            content=oversized,
            headers={
                "Origin": "https://allen5288.github.io",
                "Content-Type": "application/json",
            },
        )
        assert resp.status_code == 413
        assert resp.headers.get("access-control-allow-origin") == "https://allen5288.github.io"
        _assert_security_headers(resp.headers)

        # Streaming chunked generator omits Content-Length so capped_receive enforces the limit.
        def _chunked_payload():
            yield b'{"question":"'
            yield b"b" * 70_000
            yield b'"}'

        stream_resp = client.post(
            "/api/v1/ai/ask",
            content=_chunked_payload(),
            headers={
                "Origin": "https://allen5288.github.io",
                "Content-Type": "application/json",
            },
        )
        assert stream_resp.status_code == 413
        assert (
            stream_resp.headers.get("access-control-allow-origin") == "https://allen5288.github.io"
        )
        _assert_security_headers(stream_resp.headers)


def test_rate_limit_prevents_xff_spoofing(monkeypatch) -> None:
    middleware.reset_guardrails()
    monkeypatch.setattr(middleware, "RATE_LIMIT_PER_IP_MAX", 3)
    with TestClient(gateway_main.app) as client:
        for idx in range(3):
            ok = client.get(
                "/api/v1/catalog",
                headers={
                    "X-Forwarded-For": f"10.0.0.{idx}, 203.0.113.9",
                    "Origin": "https://allen5288.github.io",
                },
            )
            assert ok.status_code == 200

        blocked = client.get(
            "/api/v1/catalog",
            headers={
                "X-Forwarded-For": "8.8.8.8, 203.0.113.9",
                "Origin": "https://allen5288.github.io",
            },
        )
        assert blocked.status_code == 429
        assert blocked.headers.get("retry-after") == str(middleware.RATE_LIMIT_WINDOW_SEC)
        assert blocked.headers.get("access-control-allow-origin") == "https://allen5288.github.io"
        _assert_security_headers(blocked.headers)


def test_production_import_without_pytest() -> None:
    script = (
        "import importlib.abc, sys\n"
        "class _BlockPytest(importlib.abc.MetaPathFinder):\n"
        "    def find_spec(self, fullname, path, target=None):\n"
        "        if fullname == 'pytest' or fullname.startswith('pytest.'):\n"
        "            raise ImportError('simulated production container without pytest')\n"
        "sys.meta_path.insert(0, _BlockPytest())\n"
        "sys.modules.pop('pytest', None)\n"
        "import gateway.main as gw\n"
        "assert '01-csip-aus-doe-enforcer' in gw.ACTIVE_PROJECT_MODULES\n"
        "assert '02-aemo-nsw1-battery-optimizer' in gw.ACTIVE_PROJECT_MODULES\n"
        "assert '10-guarded-ai-ot-copilot' in gw.ACTIVE_PROJECT_MODULES\n"
    )
    res = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr + res.stdout


def test_xff_rejects_non_ip_and_loopback_regex_off_cloud_run() -> None:
    assert middleware._extract_client_ip(
        {"headers": [(b"x-forwarded-for", b"1.2.3.4, not-an-ip")], "client": ("9.9.9.9", 1)}
    ) == "9.9.9.9"
    assert middleware._extract_client_ip(
        {"headers": [(b"x-forwarded-for", b"1.1.1.1, 203.0.113.9")], "client": ("9.9.9.9", 1)}
    ) == "203.0.113.9"


def test_azure_endpoint_allowlist() -> None:
    import pytest

    from gateway.ai import providers

    assert (
        providers.validate_azure_endpoint("https://example.openai.azure.com/")
        == "https://example.openai.azure.com"
    )
    for bad in (
        "http://example.openai.azure.com",
        "https://evil.example",
        "https://example.openai.azure.com.evil.example",
        "https://user@example.openai.azure.com",
        "https://example.openai.azure.com:8443",
        "https://169.254.169.254",
        "https://openai.azure.com",
    ):
        with pytest.raises(providers.LLMError):
            providers.validate_azure_endpoint(bad)
