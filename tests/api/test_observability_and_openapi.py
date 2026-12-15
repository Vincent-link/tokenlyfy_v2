"""Tests for structured JSON logging, trace_id propagation, /metrics, dynamic /health/ready, and OpenAPI."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from fastapi.testclient import TestClient

import hello_agents.api.configuration as configuration_module
from hello_agents.api import app as app_module
from hello_agents.observability.metrics import normalize_metric_path
from hello_agents.observability.structured_logging import (
    JsonLogFormatter,
    bind_trace_id,
    reset_trace_id,
)


def _create_client(monkeypatch, tmp_path) -> TestClient:
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "obs.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setattr(configuration_module, "_probe_llm_api_key", lambda: None)
    return TestClient(app_module.create_app())


def test_no_router_uses_implicit_current_request_contextvar():
    root = Path(__file__).resolve().parents[2] / "hello_agents" / "api"
    for path in list((root / "routers").glob("*.py")) + [root / "app.py"]:
        text = path.read_text(encoding="utf-8")
        assert "_current_request" not in text, f"Found _current_request in {path}"


def test_openapi_contains_pydantic_schemas_for_core_routes(monkeypatch, tmp_path):
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "openapi.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setattr(configuration_module, "_probe_llm_api_key", lambda: None)

    schema = app_module.create_app().openapi()
    paths = schema["paths"]
    assert "requestBody" in paths["/trading/chat"]["post"]
    assert "requestBody" in paths["/wallet/auth/nonce"]["post"]
    assert "requestBody" in paths["/wallet/link"]["post"]
    assert "requestBody" in paths["/alerts"]["post"]
    assert "requestBody" in paths["/memory"]["post"]
    assert "ChatTurnResponse" in schema["components"]["schemas"]
    assert "PortfolioResponse" in schema["components"]["schemas"]
    assert "WalletNonceResponse" in schema["components"]["schemas"]


def test_trace_id_header_and_prometheus_metrics_endpoint(monkeypatch, tmp_path):
    with _create_client(monkeypatch, tmp_path) as client:
        resp = client.get("/health/live", headers={"X-Request-Id": "trace-abc-1234"})
        assert resp.status_code == 200
        assert resp.headers["X-Request-Id"] == "trace-abc-1234"

        resp2 = client.get("/health/live", headers={"X-Request-Id": "bad\nheader"})
        assert resp2.status_code == 200
        assert len(resp2.headers["X-Request-Id"]) == 32

        metrics = client.get("/metrics")
        assert metrics.status_code == 200
        assert "noa_http_requests_total" in metrics.text
        assert "noa_http_request_duration_seconds_bucket" in metrics.text
        assert "noa_db_pool_connections" in metrics.text

        monkeypatch.setenv("METRICS_AUTH_TOKEN", "secret-scrape-token")
        assert client.get("/metrics").status_code == 401
        ok = client.get("/metrics", headers={"Authorization": "Bearer secret-scrape-token"})
        assert ok.status_code == 200


def test_health_ready_probes_redis_when_enabled(monkeypatch, tmp_path):
    with _create_client(monkeypatch, tmp_path) as client:
        limiter = client.app.state.services.rate_limiter
        limiter._redis_url = "redis://fake:6379/0"

        async def broken_ping():
            return False

        limiter.ping_async = broken_ping
        degraded = client.get("/health/ready")
        assert degraded.status_code == 503
        assert degraded.json()["checks"]["redis"] is False

        async def healthy_ping():
            return True

        limiter.ping_async = healthy_ping
        ready = client.get("/health/ready")
        assert ready.status_code == 200
        assert ready.json()["checks"]["redis"] is True


def test_json_log_formatter_and_metric_path_normalization():
    trace_id, token = bind_trace_id("req-987654321")
    try:
        formatter = JsonLogFormatter()
        record = logging.LogRecord(
            name="hello_agents.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="hello %s",
            args=("world",),
            exc_info=None,
        )
        parsed = json.loads(formatter.format(record))
        assert parsed["trace_id"] == trace_id
        assert parsed["message"] == "hello world"
        assert parsed["level"] == "INFO"
    finally:
        reset_trace_id(token)

    assert normalize_metric_path(
        "/chat/sessions/550e8400-e29b-41d4-a716-446655440000"
    ) == "/chat/sessions/:id"
    assert normalize_metric_path(
        "/trading/solana/tokens/So11111111111111111111111111111111111111112/risk"
    ) == "/trading/solana/tokens/:address/risk"
