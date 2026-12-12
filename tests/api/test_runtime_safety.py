import hello_agents.api.configuration as _noa_api_configuration
import hello_agents.solana_trading.capabilities as _noa_solana_trading_capabilities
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
        ready = client.get("/health/ready")

    assert ready.status_code == 503
    assert ready.json()["checks"] == {"database": True, "llm": False}


def test_liveness_and_readiness_are_independent(monkeypatch, tmp_path):
    _runtime_env(monkeypatch, tmp_path)
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: "missing LLM key")

    with TestClient(app_module.create_app(), base_url="http://example.test") as client:
        live = client.get("/health/live")
        ready = client.get("/health/ready")

    assert live.status_code == 200
    assert live.json() == {"status": "ok"}
    assert ready.status_code == 503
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
    monkeypatch.setattr(_noa_api_configuration.requests, "get", fake_get)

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
    monkeypatch.setattr(_noa_api_configuration.requests, "get", lambda *_args, **_kwargs: _Response())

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

    monkeypatch.setattr(_noa_api_configuration.requests, "get", fail_get)
    transport_error = _noa_api_configuration._probe_llm_api_key()
    assert transport_error == "OpenAI模型服务探测请求失败"
    assert "must-not-leak" not in transport_error
