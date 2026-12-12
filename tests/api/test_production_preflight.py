from __future__ import annotations

from scripts.preflight_production import validate


def _safe_config() -> dict[str, str]:
    return {
        "APP_ENV": "production",
        "APP_ORIGIN": "https://noa.example.org",
        "TRUSTED_HOSTS": "noa.example.org,localhost,127.0.0.1",
        "WALLET_AUTH_ALLOWED_ORIGINS": "https://noa.example.org",
        "TRADING_CORS_ORIGINS": "https://noa.example.org",
        "TRUSTED_PROXY_CIDRS": "172.16.0.0/12",
        "WALLET_AUTH_COOKIE_SECURE": "1",
        "WALLET_AUTH_EXPOSE_BEARER_TOKEN": "0",
        "TRADING_DEV_AUTH_BYPASS_SIGNATURE": "0",
        "RATE_LIMIT_REDIS_URL": "redis://redis:6379/0",
        "LLM_BASE_URL": "https://llm.example.org/v1",
        "LLM_API_KEY": "secret-value-with-enough-entropy",
        "SOLANA_RPC_URL": "https://tenant.rpc-provider.example/rpc",
        "SOLANA_MAX_ORDER_USD": "20",
        "SOLANA_MAX_PRICE_IMPACT_PCT": "1",
        "SOLANA_TRADING_ENABLED": "0",
        "PRICE_ALERT_MONITOR_ENABLED": "0",
    }


def test_controlled_beta_accepts_trading_kill_switch() -> None:
    errors, warnings = validate(_safe_config(), "controlled-beta")
    assert errors == []
    assert warnings == []


def test_public_trading_requires_explicit_execution_and_legal_gates() -> None:
    errors, _ = validate(_safe_config(), "public-trading")
    assert any("SOLANA_TRADING_ENABLED" in error for error in errors)
    assert any("JUPITER_API_KEY" in error for error in errors)
    assert any("许可证" in error for error in errors)


def test_public_trading_remains_blocked_without_semantic_validation() -> None:
    config = _safe_config()
    config.update(
        {
            "SOLANA_TRADING_ENABLED": "1",
            "SOLANA_TRADE_PIPELINE_V2": "1",
            "SOLANA_PREPARE_ENABLED": "1",
            "SOLANA_SUBMIT_ENABLED": "1",
            "SOLANA_RECONCILE_ENABLED": "1",
            "JUPITER_API_KEY": "jupiter-secret-value",
            "PRODUCTION_LICENSE_APPROVED": "1",
        }
    )
    errors, _ = validate(config, "public-trading", semantic_validation_available=False)
    assert errors == ["交易提交暂不可用：独立交易指令语义校验尚未完成"]


def test_public_trading_can_pass_after_semantic_capability_is_implemented() -> None:
    config = _safe_config()
    config.update(
        {
            "SOLANA_TRADING_ENABLED": "1",
            "SOLANA_TRADE_PIPELINE_V2": "1",
            "SOLANA_PREPARE_ENABLED": "1",
            "SOLANA_SUBMIT_ENABLED": "1",
            "SOLANA_RECONCILE_ENABLED": "1",
            "JUPITER_API_KEY": "jupiter-secret-value",
            "PRODUCTION_LICENSE_APPROVED": "1",
        }
    )
    errors, _ = validate(
        config,
        "public-trading",
        semantic_validation_available=True,
    )
    assert errors == []


def test_rejects_public_rpc_nan_limits_and_insecure_origin() -> None:
    config = _safe_config()
    config.update(
        {
            "APP_ORIGIN": "http://example.org/path",
            "WALLET_AUTH_ALLOWED_ORIGINS": "*",
            "SOLANA_RPC_URL": "https://api.mainnet-beta.solana.com",
            "SOLANA_MAX_ORDER_USD": "nan",
            "SOLANA_MAX_PRICE_IMPACT_PCT": "inf",
        }
    )
    errors, _ = validate(config, "controlled-beta")
    assert len(errors) >= 5


def test_does_not_accept_placeholder_secrets() -> None:
    config = _safe_config()
    config["LLM_API_KEY"] = "your-api-key-here"
    errors, _ = validate(config, "controlled-beta")
    assert any("LLM API key" in error for error in errors)


def test_trading_cors_must_be_safe_and_include_app_origin() -> None:
    for value in (
        "",
        "http://noa.example.org",
        "https://other.example.org",
        "https://noa.example.org/path",
        "https://user:pass@noa.example.org",
        "https://*.example.org",
        "https://noa.example.org:bad",
    ):
        config = _safe_config()
        config["TRADING_CORS_ORIGINS"] = value
        errors, _ = validate(config, "controlled-beta")
        assert any("TRADING_CORS_ORIGINS" in error for error in errors)

    config = _safe_config()
    config["TRADING_CORS_ORIGINS"] = (
        "https://noa.example.org,https://admin.noa.example.org"
    )
    errors, _ = validate(config, "controlled-beta")
    assert errors == []


def test_trusted_hosts_require_exact_public_host_and_app_origin() -> None:
    for value in (
        "",
        "*",
        "*.example.org",
        "https://noa.example.org",
        "noa.example.org:443",
        "localhost,127.0.0.1",
        "other.example.org",
    ):
        config = _safe_config()
        config["TRUSTED_HOSTS"] = value
        errors, _ = validate(config, "controlled-beta")
        assert any("TRUSTED_HOSTS" in error for error in errors)

    config = _safe_config()
    config["TRUSTED_HOSTS"] = "NOA.EXAMPLE.ORG,localhost,127.0.0.1"
    errors, _ = validate(config, "controlled-beta")
    assert errors == []


def test_trusted_proxy_cidrs_are_parsed_and_never_allow_universal_trust() -> None:
    config = _safe_config()
    config.pop("TRUSTED_PROXY_CIDRS")
    errors, warnings = validate(config, "controlled-beta")
    assert errors == []
    assert any("TRUSTED_PROXY_CIDRS 未配置" in warning for warning in warnings)

    for value in (",", "not-a-cidr", "0.0.0.0/0", "::/0", "172.16.0.0/12,bad"):
        config = _safe_config()
        config["TRUSTED_PROXY_CIDRS"] = value
        errors, _ = validate(config, "controlled-beta")
        assert any("TRUSTED_PROXY_CIDRS" in error for error in errors)


def test_enabled_price_monitor_requires_vapid_secrets_and_valid_subject() -> None:
    config = _safe_config()
    config["PRICE_ALERT_MONITOR_ENABLED"] = "1"
    errors, _ = validate(config, "controlled-beta")
    assert any("WEB_PUSH_VAPID_PRIVATE_KEY" in error for error in errors)
    assert any("WEB_PUSH_VAPID_PUBLIC_KEY" in error for error in errors)
    assert any("WEB_PUSH_VAPID_SUBJECT" in error for error in errors)

    for subject in (
        "http://noa.example.org/push",
        "mailto:not-an-email",
        "https://user:pass@noa.example.org/contact",
    ):
        config = _safe_config()
        config.update(
            {
                "PRICE_ALERT_MONITOR_ENABLED": "1",
                "WEB_PUSH_VAPID_PRIVATE_KEY": "private-secret-value",
                "WEB_PUSH_VAPID_PUBLIC_KEY": "public-secret-value",
                "WEB_PUSH_VAPID_SUBJECT": subject,
            }
        )
        errors, _ = validate(config, "controlled-beta")
        assert any("WEB_PUSH_VAPID_SUBJECT" in error for error in errors)

    for subject in ("mailto:ops@noa.example.org", "https://noa.example.org/contact"):
        config = _safe_config()
        config.update(
            {
                "PRICE_ALERT_MONITOR_ENABLED": "1",
                "WEB_PUSH_VAPID_PRIVATE_KEY": "private-secret-value",
                "WEB_PUSH_VAPID_PUBLIC_KEY": "public-secret-value",
                "WEB_PUSH_VAPID_SUBJECT": subject,
            }
        )
        errors, _ = validate(config, "controlled-beta")
        assert errors == []


def test_any_trading_profile_requires_jupiter_key_when_master_is_enabled() -> None:
    config = _safe_config()
    config["SOLANA_TRADING_ENABLED"] = "1"
    errors, warnings = validate(config, "controlled-beta", semantic_validation_available=True)
    assert any("JUPITER_API_KEY" in error for error in errors)
    assert warnings


def test_master_kill_switch_rejects_enabled_execution_stages() -> None:
    for flag in (
        "SOLANA_TRADE_PIPELINE_V2",
        "SOLANA_PREPARE_ENABLED",
        "SOLANA_SUBMIT_ENABLED",
        "SOLANA_RECONCILE_ENABLED",
    ):
        config = _safe_config()
        config[flag] = "1"
        errors, _ = validate(config, "controlled-beta", semantic_validation_available=True)
        assert any("阶段开关" in error and flag in error for error in errors)


def test_submit_is_blocked_without_semantic_validation_in_every_profile() -> None:
    config = _safe_config()
    config.update(
        {
            "SOLANA_TRADING_ENABLED": "1",
            "SOLANA_SUBMIT_ENABLED": "1",
            "JUPITER_API_KEY": "jupiter-secret-value",
        }
    )
    errors, _ = validate(config, "controlled-beta", semantic_validation_available=False)
    assert errors == ["交易提交暂不可用：独立交易指令语义校验尚未完成"]
