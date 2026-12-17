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
    monkeypatch.setenv("TRUSTED_HOSTS", "testserver,localhost,127.0.0.1")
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
    assert (
        paths["/trading/chat"]["post"]["requestBody"]["content"]["application/json"]["schema"]["$ref"]
        == "#/components/schemas/ChatTurnRequest"
    )
    assert "requestBody" in paths["/wallet/auth/nonce"]["post"]
    assert "requestBody" in paths["/wallet/link"]["post"]
    assert "requestBody" in paths["/alerts"]["post"]
    assert "requestBody" in paths["/memory"]["post"]
    for schema_name in (
        "ChatTurnRequest",
        "ChatTurnResponse",
        "WalletNonceRequest",
        "WalletNonceResponse",
        "WalletLinkRequest",
        "PriceAlertCreateRequest",
        "MemoryCreateRequest",
        "PortfolioResponse",
        "SwapOrderRequest",
    ):
        assert schema_name in schema["components"]["schemas"]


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


def test_metrics_exposes_llm_calls_tokens_and_bounds_model_cardinality(monkeypatch, tmp_path):
    from hello_agents.observability.metrics import MetricsRegistry

    reg = MetricsRegistry()
    reg.observe_llm_call(
        provider="gemini",
        model="gemini-4-neon",
        status="ok",
        finish_reason="stop",
        duration_seconds=0.42,
        prompt_tokens=100,
        completion_tokens=40,
        reasoning_tokens=25,
    )
    for idx in range(70):
        reg.observe_llm_call(provider="gemini", model=f"extra-model-{idx}", status="ok")
    text = reg.render_prometheus()
    assert 'noa_llm_calls_total{provider="gemini",model="gemini-4-neon",status="ok",finish_reason="stop"} 1' in text
    assert 'noa_llm_tokens_total{provider="gemini",model="gemini-4-neon",kind="reasoning"} 25' in text
    assert 'noa_llm_call_duration_seconds_count{provider="gemini",model="gemini-4-neon"} 1' in text
    assert 'model="__other__"' in text

    with _create_client(monkeypatch, tmp_path) as client:
        metrics_resp = client.get("/metrics")
        assert metrics_resp.status_code == 200
        assert "noa_llm_calls_total" in metrics_resp.text


def test_metrics_multiproc_aggregates_live_pids_and_prunes_dead_pids(tmp_path, monkeypatch):
    import json
    import os
    from hello_agents.observability import metrics as metrics_module
    from hello_agents.observability.metrics import MetricsRegistry

    mp_dir = tmp_path / "prom-multiproc"
    mp_dir.mkdir(parents=True)
    monkeypatch.setenv("PROMETHEUS_MULTIPROC_DIR", str(mp_dir))

    # Write a peer snapshot under a live PID (parent process) and a dead PID snapshot.
    live_peer_pid = os.getppid() if os.getppid() != os.getpid() else os.getpid()
    if live_peer_pid == os.getpid():
        live_peer_pid = os.getpid() + 1000001
        monkeypatch.setattr(metrics_module, "_pid_is_dead", lambda pid: pid == 99999999)
    peer_file = mp_dir / f"pid-{live_peer_pid}.json"
    peer_file.write_text(
        json.dumps(
            {
                "pid": live_peer_pid,
                "http_requests": [["GET", "/health", "200", 3]],
                "rate_limit_rejected": [["chat-ip", 2]],
            }
        ),
        encoding="utf-8",
    )
    dead_file = mp_dir / "pid-99999999.json"
    dead_file.write_text(
        json.dumps(
            {
                "pid": 99999999,
                "http_requests": [["GET", "/dead", "500", 9]],
            }
        ),
        encoding="utf-8",
    )

    reg = MetricsRegistry()
    reg.observe_http_request(method="GET", path="/health", status_code=200, duration_seconds=0.05)
    rendered = reg.render_prometheus()

    assert 'noa_http_requests_total{method="GET",path="/health",status="200"} 4' in rendered
    assert 'noa_rate_limit_rejected_total{bucket="chat-ip"} 2' in rendered
    assert f'noa_worker_info{{pid="{os.getpid()}"}} 1' in rendered
    assert f'noa_worker_info{{pid="{live_peer_pid}"}} 1' in rendered
    assert "/dead" not in rendered
    assert not dead_file.exists()
    assert peer_file.exists()

    own_file = mp_dir / f"pid-{os.getpid()}.json"
    assert own_file.exists()
    reg.cleanup_process_file()
    assert not own_file.exists()
