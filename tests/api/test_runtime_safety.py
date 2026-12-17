import hello_agents.api.configuration as _noa_api_configuration
import hello_agents.solana_trading.capabilities as _noa_solana_trading_capabilities
import hello_agents.solana_trading.rust_accelerator as _noa_rust_accelerator
import pytest
from fastapi.testclient import TestClient

from hello_agents.api import app as app_module
from hello_agents.api import rate_limit as rate_limit_module


def _runtime_env(monkeypatch, tmp_path):
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "runtime.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setenv("TRADING_DEV_AUTH_BYPASS_SIGNATURE", "0")
    monkeypatch.setenv("LLM_BASE_URL", "https://llm.example.test/v1")
    monkeypatch.setenv("LLM_API_KEY", "test-secret-with-enough-entropy")
    monkeypatch.setenv("SOLANA_RPC_URL", "https://tenant.rpc.example.test/rpc")
    monkeypatch.setenv("SOLANA_TRADING_ENABLED", "0")
    monkeypatch.setenv("SOLANA_TRADE_PIPELINE_V2", "0")
    monkeypatch.setenv("SOLANA_PREPARE_ENABLED", "0")
    monkeypatch.setenv("SOLANA_SUBMIT_ENABLED", "0")
    monkeypatch.setenv("SOLANA_RECONCILE_ENABLED", "0")
    monkeypatch.setenv("TRUSTED_HOSTS", "example.test,localhost,127.0.0.1")
    monkeypatch.setattr(_noa_rust_accelerator, "NATIVE_RUST_AVAILABLE", True)


def test_production_rejects_insecure_wallet_origin(monkeypatch, tmp_path):
    _runtime_env(monkeypatch, tmp_path)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("WALLET_AUTH_ALLOWED_ORIGINS", "http://example.test")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://example.test")
    monkeypatch.setenv("WALLET_AUTH_COOKIE_SECURE", "1")

    with pytest.raises(RuntimeError, match="HTTPS origin"):
        app_module.create_app()


@pytest.mark.parametrize(
    ("wallet_origin", "cors_origin"),
    [
        ("https://trusted.example@evil.example", "https://example.test"),
        ("https://example.test/path", "https://example.test"),
        ("https://example.test", "https://evil.example/path"),
        ("https://example.test", "*"),
    ],
)
def test_production_rejects_non_origin_urls(
    monkeypatch, tmp_path, wallet_origin, cors_origin
):
    _runtime_env(monkeypatch, tmp_path)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("WALLET_AUTH_ALLOWED_ORIGINS", wallet_origin)
    monkeypatch.setenv("TRADING_CORS_ORIGINS", cors_origin)
    monkeypatch.setenv("WALLET_AUTH_COOKIE_SECURE", "1")

    with pytest.raises(RuntimeError, match="HTTPS origin"):
        app_module.create_app()


@pytest.mark.parametrize("enabled", ["1", "true", "TRUE", "yes", "YES"])
def test_production_rejects_development_signature_bypass(monkeypatch, tmp_path, enabled):
    _runtime_env(monkeypatch, tmp_path)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("WALLET_AUTH_ALLOWED_ORIGINS", "https://example.test")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "https://example.test")
    monkeypatch.setenv("WALLET_AUTH_COOKIE_SECURE", "1")
    monkeypatch.setenv("TRADING_DEV_AUTH_BYPASS_SIGNATURE", enabled)

    with pytest.raises(RuntimeError, match="禁止启用"):
        app_module.create_app()


@pytest.mark.parametrize("enabled", ["1", "true", "TRUE", "yes", "YES"])
def test_production_rejects_browser_bearer_token_exposure(monkeypatch, tmp_path, enabled):
    _runtime_env(monkeypatch, tmp_path)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("WALLET_AUTH_ALLOWED_ORIGINS", "https://example.test")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "https://example.test")
    monkeypatch.setenv("WALLET_AUTH_COOKIE_SECURE", "1")
    monkeypatch.setenv("WALLET_AUTH_EXPOSE_BEARER_TOKEN", enabled)

    with pytest.raises(RuntimeError, match="Bearer Token"):
        app_module.create_app()


@pytest.mark.parametrize("disabled", ["0", "false", "FALSE", "no", "NO"])
def test_production_rejects_insecure_session_cookie(monkeypatch, tmp_path, disabled):
    _runtime_env(monkeypatch, tmp_path)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("WALLET_AUTH_ALLOWED_ORIGINS", "https://example.test")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "https://example.test")
    monkeypatch.setenv("WALLET_AUTH_COOKIE_SECURE", disabled)

    with pytest.raises(RuntimeError, match="Secure"):
        app_module.create_app()


@pytest.mark.parametrize(
    "trusted_hosts",
    ["", "*", "*.example.test", "https://example.test", "example.test:443"],
)
def test_production_rejects_missing_wildcard_or_non_host_allowlist(
    monkeypatch, tmp_path, trusted_hosts
):
    _runtime_env(monkeypatch, tmp_path)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("WALLET_AUTH_ALLOWED_ORIGINS", "https://example.test")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "https://example.test")
    monkeypatch.setenv("WALLET_AUTH_COOKIE_SECURE", "1")
    if trusted_hosts:
        monkeypatch.setenv("TRUSTED_HOSTS", trusted_hosts)
    else:
        monkeypatch.delenv("TRUSTED_HOSTS", raising=False)

    with pytest.raises(RuntimeError, match="TRUSTED_HOSTS"):
        app_module.create_app()


def test_production_rejects_loopback_only_trusted_hosts(monkeypatch, tmp_path):
    _runtime_env(monkeypatch, tmp_path)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("WALLET_AUTH_ALLOWED_ORIGINS", "https://example.test")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "https://example.test")
    monkeypatch.setenv("WALLET_AUTH_COOKIE_SECURE", "1")
    monkeypatch.setenv("TRUSTED_HOSTS", "localhost,127.0.0.1")

    with pytest.raises(RuntimeError, match="实际对外服务主机名"):
        app_module.create_app()


def test_trusted_host_middleware_rejects_unknown_host_without_redirect(
    monkeypatch, tmp_path
):
    _runtime_env(monkeypatch, tmp_path)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("WALLET_AUTH_ALLOWED_ORIGINS", "https://example.test")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "https://example.test")
    monkeypatch.setenv("WALLET_AUTH_COOKIE_SECURE", "1")
    monkeypatch.setenv("RATE_LIMIT_REDIS_URL", "redis://127.0.0.1:6379/0")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(
        rate_limit_module,
        "create_rate_limiter",
        lambda: rate_limit_module.SlidingWindowRateLimiter(),
    )

    with TestClient(app_module.create_app(), base_url="https://example.test") as client:
        assert client.get("/health/live").status_code == 200
        rejected = client.get(
            "/health/live",
            headers={"host": "attacker.example"},
            follow_redirects=False,
        )

    assert rejected.status_code == 400
    assert rejected.headers.get("location") is None
    assert rejected.text == "Invalid host header"


def test_production_requires_shared_rate_limiter(monkeypatch, tmp_path):
    _runtime_env(monkeypatch, tmp_path)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("WALLET_AUTH_ALLOWED_ORIGINS", "https://example.test")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "https://example.test")
    monkeypatch.setenv("WALLET_AUTH_COOKIE_SECURE", "1")
    monkeypatch.setenv("WALLET_AUTH_EXPOSE_BEARER_TOKEN", "0")
    monkeypatch.delenv("RATE_LIMIT_REDIS_URL", raising=False)

    with pytest.raises(RuntimeError, match="RATE_LIMIT_REDIS_URL"):
        app_module.create_app()


def test_production_requires_explicit_trade_switches_and_dedicated_rpc(monkeypatch, tmp_path):
    # A developer's .env must not silently refill the deliberately absent flag.
    monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: None)
    _runtime_env(monkeypatch, tmp_path)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("WALLET_AUTH_ALLOWED_ORIGINS", "https://example.test")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "https://example.test")
    monkeypatch.setenv("WALLET_AUTH_COOKIE_SECURE", "1")
    monkeypatch.delenv("SOLANA_SUBMIT_ENABLED", raising=False)

    with pytest.raises(RuntimeError, match="SOLANA_SUBMIT_ENABLED"):
        app_module.create_app()

    monkeypatch.setenv("SOLANA_SUBMIT_ENABLED", "0")
    monkeypatch.setenv("SOLANA_RPC_URL", "https://api.mainnet-beta.solana.com")
    with pytest.raises(RuntimeError, match="公共 RPC"):
        app_module.create_app()


def test_production_requires_jupiter_key_only_when_trading_is_enabled(monkeypatch, tmp_path):
    _runtime_env(monkeypatch, tmp_path)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("WALLET_AUTH_ALLOWED_ORIGINS", "https://example.test")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "https://example.test")
    monkeypatch.setenv("WALLET_AUTH_COOKIE_SECURE", "1")
    monkeypatch.setenv("SOLANA_TRADING_ENABLED", "1")
    monkeypatch.setenv("JUPITER_API_KEY", "replace-me")

    with pytest.raises(RuntimeError, match="JUPITER_API_KEY"):
        app_module.create_app()


def test_production_rejects_submission_until_semantic_validation_exists(monkeypatch, tmp_path):
    monkeypatch.setattr(_noa_solana_trading_capabilities, "SEMANTIC_TRANSACTION_VALIDATION_AVAILABLE", False)
    _runtime_env(monkeypatch, tmp_path)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("WALLET_AUTH_ALLOWED_ORIGINS", "https://example.test")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "https://example.test")
    monkeypatch.setenv("WALLET_AUTH_COOKIE_SECURE", "1")
    monkeypatch.setenv("SOLANA_TRADING_ENABLED", "1")
    monkeypatch.setenv("SOLANA_SUBMIT_ENABLED", "1")
    monkeypatch.setenv("JUPITER_API_KEY", "valid-jupiter-key-for-tests")

    with pytest.raises(RuntimeError, match="语义校验"):
        app_module.create_app()


def test_production_disables_api_docs_and_hides_readiness_details(monkeypatch, tmp_path):
    _runtime_env(monkeypatch, tmp_path)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("WALLET_AUTH_ALLOWED_ORIGINS", "https://example.test")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "https://example.test")
    monkeypatch.setenv("WALLET_AUTH_COOKIE_SECURE", "1")
    monkeypatch.setenv("RATE_LIMIT_REDIS_URL", "redis://127.0.0.1:6379/0")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: "secret provider detail")
    monkeypatch.setattr(
        rate_limit_module,
        "create_rate_limiter",
        lambda: rate_limit_module.SlidingWindowRateLimiter(),
    )

    with TestClient(app_module.create_app(), base_url="https://example.test") as client:
        assert client.get("/docs").status_code == 404
        deps = client.get("/health/dependencies")
        ready = client.get("/health/ready")

    assert deps.status_code == 503
    assert deps.json()["checks"] == {"database": True, "llm": False}
    assert ready.status_code == 200
    assert ready.json()["checks"] == {"database": True, "llm": False}


def test_liveness_and_readiness_are_independent(monkeypatch, tmp_path):
    _runtime_env(monkeypatch, tmp_path)
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: "missing LLM key")

    with TestClient(app_module.create_app(), base_url="http://example.test") as client:
        live = client.get("/health/live")
        deps = client.get("/health/dependencies")
        ready = client.get("/health/ready")

    assert live.status_code == 200
    assert live.json() == {"status": "ok"}
    assert deps.status_code == 503
    assert deps.json()["checks"] == {
        "database": True,
        "llm": False,
        "llm_error": "missing LLM key",
    }
    assert ready.status_code == 200
    assert ready.json()["checks"] == {
        "database": True,
        "llm": False,
        "llm_error": "missing LLM key",
    }


def test_llm_probe_prefers_dashscope_key_for_dashscope_endpoint(monkeypatch):
    captured = {}

    class _Response:
        status_code = 200
        text = ""

    def fake_get(url, *, headers, timeout):
        captured.update(url=url, headers=headers, timeout=timeout)
        return _Response()

    monkeypatch.setenv("LLM_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1")
    monkeypatch.setenv("LLM_API_KEY", "old-provider-key")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "dashscope-key")
    monkeypatch.setattr(_noa_api_configuration, "http_get", fake_get)

    assert _noa_api_configuration._probe_llm_api_key() is None
    assert captured["url"].endswith("/compatible-mode/v1/models")
    assert captured["headers"]["Authorization"] == "Bearer dashscope-key"


def test_friendly_llm_error_names_configured_provider(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1")

    message = _noa_api_configuration._friendly_llm_error(Exception("401 invalid api key"))

    assert "阿里云百炼" in message
    assert "DASHSCOPE_API_KEY" in message
    assert "DeepSeek" not in message


def test_llm_probe_and_unknown_error_never_echo_provider_secrets(monkeypatch):
    class _Response:
        status_code = 500
        text = "upstream failure token=must-not-leak"

    monkeypatch.setenv("LLM_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "configured-key-for-test")
    monkeypatch.setattr(_noa_api_configuration, "http_get", lambda *_args, **_kwargs: _Response())

    probe_error = _noa_api_configuration._probe_llm_api_key()
    friendly_error = _noa_api_configuration._friendly_llm_error(
        RuntimeError("request failed https://provider.invalid/?token=must-not-leak")
    )

    assert probe_error == "OpenAI模型服务探测失败（HTTP 500）"
    assert friendly_error == "OpenAI服务暂时不可用，请稍后重试。"
    assert "must-not-leak" not in probe_error
    assert "must-not-leak" not in friendly_error

    def fail_get(*_args, **_kwargs):
        raise RuntimeError("connection failed token=must-not-leak")

    monkeypatch.setattr(_noa_api_configuration, "http_get", fail_get)
    transport_error = _noa_api_configuration._probe_llm_api_key()
    assert transport_error == "OpenAI模型服务探测请求失败"
    assert "must-not-leak" not in transport_error


def test_gemini_probe_classifies_403_402_400_without_leaking_body(monkeypatch):
    for key in ("GOOGLE_API_KEY", "GEMINI_API_KEY", "LLM_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-test-key")

    provider, preferred, names = _noa_api_configuration._configured_llm_provider()
    assert provider == "Google Gemini"
    assert preferred == "GEMINI_API_KEY"
    assert names == ("GOOGLE_API_KEY", "GEMINI_API_KEY", "LLM_API_KEY")

    for status, body, expected in (
        (403, "PERMISSION_DENIED: API key reported as leaked secret=xyz", "API Key 无效或已过期"),
        (402, "PAYMENT_REQUIRED secret=xyz", "计费与额度"),
        (400, "FAILED_PRECONDITION: billing not enabled secret=xyz", "计费与额度"),
        (400, "API key not valid. Please pass a valid API key. secret=xyz", "API Key 无效或已过期"),
    ):
        class _Resp:
            status_code = status
            text = body

        monkeypatch.setattr(_noa_api_configuration, "http_get", lambda *_a, **_k: _Resp())
        err = _noa_api_configuration._probe_llm_api_key()
        assert err is not None
        assert expected in err
        assert "secret=xyz" not in err


def test_health_ready_breaks_healthy_latch_on_runtime_failure_and_ttl(monkeypatch, tmp_path):
    _runtime_env(monkeypatch, tmp_path)
    monkeypatch.setenv("APP_ENV", "development")
    probe_calls = {"count": 0}

    def fake_probe():
        probe_calls["count"] += 1
        return None if probe_calls["count"] == 1 else "Google Gemini API Key 无效或已过期"

    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", fake_probe)

    app = app_module.create_app()
    with TestClient(app, base_url="http://example.test") as client:
        assert client.get("/health/dependencies").status_code == 200
        assert client.get("/health/ready").status_code == 200

        # Runtime billing/auth failure degrades /health/dependencies even while /models is 200,
        # while /health/ready keeps infra readiness up and reports checks.llm=False.
        app.state.services.record_llm_runtime_failure(RuntimeError("400 FAILED_PRECONDITION: billing"))
        degraded_deps = client.get("/health/dependencies")
        degraded_ready = client.get("/health/ready")
        assert degraded_deps.status_code == 503
        assert degraded_deps.json()["checks"]["llm"] is False
        assert degraded_ready.status_code == 200
        assert degraded_ready.json()["checks"]["llm"] is False

        # Successful inference clears runtime error.
        app.state.services.record_llm_runtime_success()
        assert client.get("/health/dependencies").status_code == 200

    # Healthy TTL expiry triggers periodic re-probe to catch revoked keys.
    monkeypatch.setenv("LLM_HEALTH_REPROBE_SECONDS", "1")
    probe_calls["count"] = 0
    app2 = app_module.create_app()
    with TestClient(app2, base_url="http://example.test") as client2:
        assert client2.get("/health/dependencies").status_code == 200
        # Simulate healthy TTL elapsed by overriding monotonic temporarily.
        import hello_agents.api.routers.health as health_module
        real_monotonic = health_module.time.monotonic
        offset = {"delta": 0.0}
        monkeypatch.setattr(health_module.time, "monotonic", lambda: real_monotonic() + offset["delta"])
        offset["delta"] = 5.0
        revoked = client2.get("/health/dependencies")
        assert revoked.status_code == 503
        assert revoked.json()["checks"]["llm"] is False
        ready_after = client2.get("/health/ready")
        assert ready_after.status_code == 200
        assert ready_after.json()["checks"]["llm"] is False


def test_health_ready_does_not_block_on_slow_llm_probe(monkeypatch, tmp_path):
    import threading
    import time

    _runtime_env(monkeypatch, tmp_path)
    monkeypatch.setenv("APP_ENV", "development")
    release_probe = threading.Event()
    started = threading.Event()

    def blocked_probe():
        started.set()
        release_probe.wait(timeout=2.0)
        return None

    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", blocked_probe)
    try:
        with TestClient(app_module.create_app(), base_url="http://example.test") as client:
            t0 = time.monotonic()
            ready = client.get("/health/ready")
            elapsed = time.monotonic() - t0
            assert ready.status_code == 200
            assert ready.json()["checks"]["database"] is True
            assert elapsed < 0.5
    finally:
        release_probe.set()


def test_wallet_auth_settings_read_after_module_import(monkeypatch, tmp_path):
    from hello_agents.api import wallet_auth as wallet_auth_module

    _runtime_env(monkeypatch, tmp_path)
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("WALLET_AUTH_IDLE_TTL_MINUTES", "15")
    monkeypatch.setenv("WALLET_AUTH_SESSION_TTL_DAYS", "3")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)

    app = app_module.create_app()
    assert app.state.services.settings.wallet_auth_idle_ttl_minutes == 15
    assert wallet_auth_module.get_session_idle_ttl_minutes(app.state.services.settings) == 15
    assert wallet_auth_module.get_session_ttl_days(app.state.services.settings) == 3


def test_native_rust_verifier_enforcement_in_production_and_submit(monkeypatch, tmp_path):
    _runtime_env(monkeypatch, tmp_path)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("WALLET_AUTH_ALLOWED_ORIGINS", "https://example.test")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "https://example.test")
    monkeypatch.setenv("WALLET_AUTH_COOKIE_SECURE", "1")
    monkeypatch.setenv("RATE_LIMIT_REDIS_URL", "redis://127.0.0.1:6379/0")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(
        rate_limit_module,
        "create_rate_limiter",
        lambda: rate_limit_module.SlidingWindowRateLimiter(),
    )

    # 1. Production fails closed when REQUIRE_NATIVE_RUST is unset and Rust module is absent.
    monkeypatch.delenv("REQUIRE_NATIVE_RUST", raising=False)
    monkeypatch.setattr(_noa_rust_accelerator, "NATIVE_RUST_AVAILABLE", False)
    with pytest.raises(RuntimeError, match="noa_tx_verifier"):
        app_module.create_app()

    # 2. Explicit REQUIRE_NATIVE_RUST=0 allows startup only while SOLANA_SUBMIT_ENABLED=0.
    monkeypatch.setenv("REQUIRE_NATIVE_RUST", "0")
    app_module.create_app()

    # 3. Real trade submission refuses pure-Python fallback even when REQUIRE_NATIVE_RUST=0.
    monkeypatch.setenv("SOLANA_TRADING_ENABLED", "1")
    monkeypatch.setenv("SOLANA_SUBMIT_ENABLED", "1")
    monkeypatch.setenv("JUPITER_API_KEY", "valid-jupiter-key-for-tests")
    with pytest.raises(RuntimeError, match="noa_tx_verifier"):
        app_module.create_app()

    # 4. Development also refuses startup when REQUIRE_NATIVE_RUST=1 without the wheel.
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("REQUIRE_NATIVE_RUST", "1")
    with pytest.raises(RuntimeError, match="noa_tx_verifier"):
        app_module.create_app()

    # 5. Invalid REQUIRE_NATIVE_RUST value fails closed.
    monkeypatch.setenv("REQUIRE_NATIVE_RUST", "maybe")
    with pytest.raises(RuntimeError, match="REQUIRE_NATIVE_RUST"):
        app_module.create_app()
