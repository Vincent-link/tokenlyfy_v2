from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


def test_nginx_api_proxy_is_configured_for_chat_streaming() -> None:
    required_directives = (
        "proxy_buffering off;",
        "proxy_request_buffering off;",
        "proxy_read_timeout 180s;",
        "proxy_send_timeout 180s;",
        "add_header X-Accel-Buffering no always;",
    )

    for relative_path in (
        "deploy/nginx.conf",
        "deploy/nginx.https.conf.template",
    ):
        config = (REPOSITORY_ROOT / relative_path).read_text(encoding="utf-8")
        assert "client_max_body_size 16k;" in config
        api_location = config.split("location /api/ {", maxsplit=1)[1].split("}", maxsplit=1)[0]
        assert "proxy_set_header X-Forwarded-For $remote_addr;" in api_location
        assert "$proxy_add_x_forwarded_for" not in api_location
        for directive in required_directives:
            assert directive in api_location, f"{relative_path} is missing {directive}"

    compose = (REPOSITORY_ROOT / "compose.yaml").read_text(encoding="utf-8")
    assert "TRUSTED_PROXY_CIDRS:" in compose


def test_nginx_and_api_reject_unknown_host_headers() -> None:
    http_config = (REPOSITORY_ROOT / "deploy/nginx.conf").read_text(
        encoding="utf-8"
    )
    https_config = (
        REPOSITORY_ROOT / "deploy/nginx.https.conf.template"
    ).read_text(encoding="utf-8")
    compose = (REPOSITORY_ROOT / "compose.yaml").read_text(encoding="utf-8")
    https_compose = (REPOSITORY_ROOT / "compose.https.yaml").read_text(
        encoding="utf-8"
    )

    for config in (http_config, https_config):
        assert "listen 8080 default_server;" in config
        assert 'server_name "";' in config
        assert "return 444;" in config
        assert "server_name ${APP_DOMAIN};" in config
        assert "proxy_set_header Host $server_name;" in config

    assert "listen 8443 ssl default_server;" in https_config
    assert "https://${APP_DOMAIN}$request_uri" in https_config
    assert "https://$host$request_uri" not in https_config
    assert "TRUSTED_HOSTS: ${TRUSTED_HOSTS:-localhost,127.0.0.1}" in compose
    assert "APP_DOMAIN: ${APP_DOMAIN:-localhost}" in compose
    assert (
        "TRUSTED_HOSTS: ${TRUSTED_HOSTS:-${APP_DOMAIN:?set APP_DOMAIN to the "
        "public DNS name},localhost,127.0.0.1}"
    ) in https_compose


def test_https_compose_uses_domain_template_instead_of_hardcoded_certificate() -> None:
    compose = (REPOSITORY_ROOT / "compose.https.yaml").read_text(encoding="utf-8")
    template = (REPOSITORY_ROOT / "deploy/nginx.https.conf.template").read_text(
        encoding="utf-8"
    )

    assert "APP_DOMAIN: ${APP_DOMAIN:?" in compose
    assert "nginx.https.conf.template:/etc/nginx/templates/default.conf.template:ro" in compose
    assert "server_name ${APP_DOMAIN};" in template
    assert "/etc/letsencrypt/live/${APP_DOMAIN}/fullchain.pem" in template
    assert "noa-ip" not in template
    assert not (REPOSITORY_ROOT / "deploy/nginx.https.conf").exists()


def test_https_compose_defaults_all_trade_execution_stages_to_closed() -> None:
    base_compose = (REPOSITORY_ROOT / "compose.yaml").read_text(encoding="utf-8")
    https_compose = (REPOSITORY_ROOT / "compose.https.yaml").read_text(
        encoding="utf-8"
    )

    for name in (
        "SOLANA_TRADING_ENABLED",
        "SOLANA_TRADE_PIPELINE_V2",
        "SOLANA_PREPARE_ENABLED",
        "SOLANA_SUBMIT_ENABLED",
        "SOLANA_RECONCILE_ENABLED",
    ):
        expected = f"{name}: ${{{name}:-0}}"
        assert base_compose.count(expected) == 2
        assert https_compose.count(expected) == 2


def test_compose_exposes_bounded_chat_runtime_tuning() -> None:
    compose = (REPOSITORY_ROOT / "compose.yaml").read_text(encoding="utf-8")
    expected_defaults = {
        "TRADING_CHAT_MAX_MESSAGE_BYTES": "8192",
        "TRADING_CHAT_MAX_BODY_BYTES": "16384",
        "TRADING_CHAT_DEADLINE_SECONDS": "90",
        "TRADING_CHAT_STREAM_QUEUE_CAPACITY": "128",
        "TRADING_CHAT_HEARTBEAT_SECONDS": "8",
        "TRADING_CHAT_RATE_LIMIT_USER": "20",
        "TRADING_CHAT_RATE_LIMIT_IP": "60",
        "TRADING_CHAT_RATE_WINDOW_SECONDS": "60",
    }

    for name, default in expected_defaults.items():
        assert f"{name}: ${{{name}:-{default}}}" in compose


def test_compose_exposes_expensive_endpoint_rate_limits() -> None:
    compose = (REPOSITORY_ROOT / "compose.yaml").read_text(encoding="utf-8")
    env_example = (REPOSITORY_ROOT / ".env.example").read_text(encoding="utf-8")
    expected_defaults = {
        "EXPENSIVE_ENDPOINT_RATE_WINDOW_SECONDS": "60",
        "WALLET_PORTFOLIO_REFRESH_RATE_LIMIT_USER": "6",
        "WALLET_PORTFOLIO_REFRESH_RATE_LIMIT_IP": "30",
        "WALLET_ACTIVITIES_SYNC_RATE_LIMIT_USER": "8",
        "WALLET_ACTIVITIES_SYNC_RATE_LIMIT_IP": "40",
        "WALLET_ACTIVITIES_BACKFILL_RATE_LIMIT_USER": "2",
        "WALLET_ACTIVITIES_BACKFILL_RATE_LIMIT_IP": "10",
        "RECOMMENDED_PROMPTS_GENERATION_RATE_LIMIT_USER": "4",
        "RECOMMENDED_PROMPTS_GENERATION_RATE_LIMIT_IP": "20",
    }

    for name, default in expected_defaults.items():
        assert f"{name}: ${{{name}:-{default}}}" in compose
        assert f"{name}={default}" in env_example


def test_certbot_bootstrap_and_renewal_are_separate_portable_flows() -> None:
    compose = (REPOSITORY_ROOT / "compose.https.yaml").read_text(encoding="utf-8")

    assert "  certbot-bootstrap:" in compose
    assert "      - tls-bootstrap" in compose
    assert "LETSENCRYPT_EMAIL: ${LETSENCRYPT_EMAIL:?" in compose
    assert "--standalone" in compose
    assert '"${APP_HTTP_PORT:-80}:8080"' in compose
    assert "--preferred-profile" not in compose


def test_production_error_boundary_does_not_render_raw_exception_fields() -> None:
    app_source = (REPOSITORY_ROOT / "frontend/src/App.tsx").read_text(encoding="utf-8")

    assert "{this.state.error.message}" not in app_source
    assert "{this.state.error.stack}" not in app_source
    assert "buildErrorPresentation(this.state.error, import.meta.env.DEV, locale)" in app_source


def test_https_compose_runs_nginx_entrypoint_and_healthcheck_sends_app_domain() -> None:
    https_compose = (REPOSITORY_ROOT / "compose.https.yaml").read_text(encoding="utf-8")
    frontend_dockerfile = (REPOSITORY_ROOT / "deploy/frontend.Dockerfile").read_text(
        encoding="utf-8"
    )
    dockerignore = (REPOSITORY_ROOT / ".dockerignore").read_text(encoding="utf-8")
    https_template = (REPOSITORY_ROOT / "deploy/nginx.https.conf.template").read_text(
        encoding="utf-8"
    )

    assert "exec /docker-entrypoint.sh nginx -g 'daemon off;'" in https_compose
    assert '--header="Host: ${APP_DOMAIN:-localhost}"' in frontend_dockerfile
    assert "**/.env" in dockerignore
    assert "**/.env.*" in dockerignore
    assert "!frontend/.env.example" in dockerignore
    api_location = https_template.split("location /api/ {", maxsplit=1)[1].split("}", maxsplit=1)[0]
    assert "Strict-Transport-Security" in api_location


def test_deposit_qr_is_rendered_locally_and_sw_favicon_exists() -> None:
    for rel in (
        "frontend/src/components/DepositModal.tsx",
        "frontend/src/components/ChatDepositCard.tsx",
        "frontend/src/lib/depositQr.ts",
    ):
        source = (REPOSITORY_ROOT / rel).read_text(encoding="utf-8")
        assert "api.qrserver.com" not in source
    assert (REPOSITORY_ROOT / "frontend/public/favicon.svg").is_file()
