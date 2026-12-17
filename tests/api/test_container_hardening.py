from pathlib import Path
import re


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


def _service_block(compose_source: str, service: str) -> str:
    marker = f"  {service}:\n"
    assert marker in compose_source
    remainder = compose_source.split(marker, maxsplit=1)[1]
    next_service = re.search(r"\n  (?=\S)", remainder)
    return remainder if next_service is None else remainder[: next_service.start()]


def test_api_image_and_runtime_drop_root_and_linux_capabilities() -> None:
    dockerfile = (REPOSITORY_ROOT / "deploy/api.Dockerfile").read_text(
        encoding="utf-8"
    )
    compose = (REPOSITORY_ROOT / "compose.yaml").read_text(encoding="utf-8")

    assert "USER 10001:10001" in dockerfile
    assert "--shell /usr/sbin/nologin" in dockerfile

    for service in ("api", "worker"):
        block = _service_block(compose, service)
        assert 'user: "10001:10001"' in block
        assert "init: true" in block
        assert "read_only: true" in block
        assert "no-new-privileges:true" in block
        assert "cap_drop:\n      - ALL" in block
        assert "/tmp:rw,noexec,nosuid,nodev" in block
        assert "stop_grace_period:" in block
        assert "mem_limit:" in block
        assert "cpus:" in block
        assert "pids_limit:" in block
        assert "max-size:" in block
        assert "max-file:" in block

    assert "tokenlyfy_data:/app/memory_data" in _service_block(compose, "api")
    assert "tokenlyfy_data:/app/memory_data" in _service_block(compose, "worker")
    assert "healthcheck:" in _service_block(compose, "worker")
    assert "--healthcheck" in _service_block(compose, "worker")


def test_redis_is_bounded_ephemeral_rate_limit_state() -> None:
    compose = (REPOSITORY_ROOT / "compose.yaml").read_text(encoding="utf-8")
    block = _service_block(compose, "redis")

    assert "--save\n      - \"\"" in block
    assert "--appendonly\n      - \"no\"" in block
    assert "--maxmemory-policy\n      - volatile-lru" in block
    assert "read_only: true" in block
    assert "no-new-privileges:true" in block
    assert "cap_drop:\n      - ALL" in block
    assert "tokenlyfy_data" not in block


def test_frontend_uses_runtime_template_with_read_only_root_filesystem() -> None:
    dockerfile = (REPOSITORY_ROOT / "deploy/frontend.Dockerfile").read_text(
        encoding="utf-8"
    )
    compose = (REPOSITORY_ROOT / "compose.yaml").read_text(encoding="utf-8")
    block = _service_block(compose, "frontend")

    assert "deploy/nginx.conf /etc/nginx/templates/default.conf.template" in dockerfile
    assert "read_only: true" in block
    assert "NGINX_ENVSUBST_FILTER: ^APP_DOMAIN$" in block
    assert "/etc/nginx/conf.d:rw,nosuid,nodev" in block
    assert "/var/cache/nginx:rw,noexec,nosuid,nodev" in block
    assert "no-new-privileges:true" in block
    assert "cap_drop:\n      - ALL" in block
    for capability in ("CHOWN", "KILL", "SETGID", "SETUID"):
        assert f"      - {capability}" in block


def test_certbot_has_only_explicit_writable_paths() -> None:
    compose = (REPOSITORY_ROOT / "compose.https.yaml").read_text(encoding="utf-8")

    for service in ("certbot", "certbot-bootstrap"):
        block = _service_block(compose, service)
        assert "read_only: true" in block
        assert "/var/lib/letsencrypt:rw,noexec,nosuid,nodev" in block
        assert "/var/log/letsencrypt:rw,noexec,nosuid,nodev" in block
        assert "no-new-privileges:true" in block
        assert "cap_drop:\n      - ALL" in block
        assert "certbot_certs:/etc/letsencrypt" in block

    assert "certbot_www:/var/www/certbot" in _service_block(compose, "certbot")


def test_tls_bootstrap_is_explicit_one_shot_and_needs_no_bind_capability() -> None:
    compose = (REPOSITORY_ROOT / "compose.https.yaml").read_text(encoding="utf-8")
    block = _service_block(compose, "certbot-bootstrap")

    assert "profiles:\n      - tls-bootstrap" in block
    assert 'restart: "no"' in block
    assert "APP_DOMAIN: ${APP_DOMAIN:?" in block
    assert "LETSENCRYPT_EMAIL: ${LETSENCRYPT_EMAIL:?" in block
    assert "- --standalone" in block
    assert '- "8080"' in block
    assert '"${APP_HTTP_PORT:-80}:8080"' in block
    assert "cap_add:" not in block


def test_postgres_compose_override_is_hardened_and_runs_migrations() -> None:
    dockerfile = (REPOSITORY_ROOT / "deploy/api.Dockerfile").read_text(encoding="utf-8")
    compose_pg = (REPOSITORY_ROOT / "compose.postgres.yaml").read_text(encoding="utf-8")

    assert "alembic.ini" in dockerfile
    assert "COPY migrations ./migrations" in dockerfile

    pg_block = _service_block(compose_pg, "postgres")
    assert "user: postgres" in pg_block
    assert "init: true" in pg_block
    assert "read_only: true" in pg_block
    assert "no-new-privileges:true" in pg_block
    assert "cap_drop:\n      - ALL" in pg_block
    assert "/run/postgresql:rw,noexec,nosuid,nodev" in pg_block
    assert "POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:?" in pg_block
    assert "pg_isready" in pg_block
    assert "noa_postgres_data:/var/lib/postgresql/data" in pg_block

    migrate_block = _service_block(compose_pg, "db-migrate")
    assert 'restart: "no"' in migrate_block
    assert 'user: "10001:10001"' in migrate_block
    assert "read_only: true" in migrate_block
    assert "no-new-privileges:true" in migrate_block
    assert "cap_drop:\n      - ALL" in migrate_block
    assert '["alembic", "upgrade", "head"]' in migrate_block

    api_block = _service_block(compose_pg, "api")
    assert "service_completed_successfully" in api_block
    assert "API_THREADPOOL_WORKERS:" in api_block
    assert "HTTP_MAX_CONNECTIONS:" in api_block


def test_production_env_example_passes_preflight_when_secrets_filled() -> None:
    from dotenv import dotenv_values
    from scripts.preflight_production import validate

    raw = {
        key: value or ""
        for key, value in dotenv_values(REPOSITORY_ROOT / ".env.production.example").items()
    }
    # Template ships with placeholder secrets and must fail preflight as-is.
    raw_errors, _ = validate(raw, "controlled-beta")
    assert raw_errors

    # Replacing only domain/placeholder secrets must pass controlled-beta cleanly.
    filled = dict(raw)
    filled.update(
        {
            "APP_DOMAIN": "noa.acme.test",
            "APP_ORIGIN": "https://noa.acme.test",
            "TRUSTED_HOSTS": "noa.acme.test,localhost,127.0.0.1",
            "WALLET_AUTH_ALLOWED_ORIGINS": "https://noa.acme.test",
            "TRADING_CORS_ORIGINS": "https://noa.acme.test",
            "LLM_API_KEY": "sk-live-synthetic-dashscope-key-123456",
            "DASHSCOPE_API_KEY": "sk-live-synthetic-dashscope-key-123456",
            "SOLANA_RPC_URL": "https://mainnet.helius-rpc.com/?api-key=synthetic-rpc-key-123456",
            "JUPITER_API_KEY": "jup-synthetic-api-key-123456",
            "POSTGRES_PASSWORD": "strong-synthetic-postgres-password-123456",
        }
    )
    errors, warnings = validate(filled, "controlled-beta")
    assert errors == []
    assert warnings == []


def test_http_and_threadpool_limits_are_configurable_and_bounded(monkeypatch) -> None:
    from hello_agents.api.app import configured_threadpool_workers
    from hello_agents.infrastructure.http_client import get_http_limits

    monkeypatch.setenv("HTTP_MAX_CONNECTIONS", "250")
    monkeypatch.setenv("HTTP_MAX_KEEPALIVE_CONNECTIONS", "90")
    monkeypatch.setenv("HTTP_KEEPALIVE_EXPIRY_SECONDS", "45")
    limits = get_http_limits()
    assert limits.max_connections == 250
    assert limits.max_keepalive_connections == 90
    assert limits.keepalive_expiry == 45.0

    # Keepalive cannot exceed max_connections, and extremes clamp cleanly.
    monkeypatch.setenv("HTTP_MAX_CONNECTIONS", "5000")
    monkeypatch.setenv("HTTP_MAX_KEEPALIVE_CONNECTIONS", "9999")
    clamped = get_http_limits()
    assert clamped.max_connections == 1000
    assert clamped.max_keepalive_connections == 1000

    monkeypatch.setenv("API_THREADPOOL_WORKERS", "64")
    assert configured_threadpool_workers() == 64
    monkeypatch.setenv("API_THREADPOOL_WORKERS", "999")
    assert configured_threadpool_workers() == 256
    monkeypatch.setenv("API_THREADPOOL_WORKERS", "invalid")
    assert configured_threadpool_workers() == 32


def test_compose_forwards_gemini_keys_fast_model_and_context_windows() -> None:
    compose = (REPOSITORY_ROOT / "compose.yaml").read_text(encoding="utf-8")
    api_block = _service_block(compose, "api")
    for env_name in (
        "GEMINI_API_KEY:",
        "GOOGLE_API_KEY:",
        "LLM_FAST_MODEL_ID:",
        "TRADING_CONTEXT_WINDOW:",
        "TRADING_GEMINI_CONTEXT_WINDOW:",
    ):
        assert env_name in api_block


def test_compose_avoids_cross_vendor_model_defaults_and_fixes_demo_audit_envs(monkeypatch) -> None:
    compose = (REPOSITORY_ROOT / "compose.yaml").read_text(encoding="utf-8")
    api_block = _service_block(compose, "api")
    worker_block = _service_block(compose, "worker")

    assert "LLM_REASONING_MODEL_ID: ${LLM_REASONING_MODEL_ID:-}" in api_block
    assert "INTENT_LLM_MODEL_ID: ${INTENT_LLM_MODEL_ID:-}" in api_block
    assert "FOLLOW_UP_LLM_MODEL_ID: ${FOLLOW_UP_LLM_MODEL_ID:-}" in api_block
    assert "SOLANA_ORDER_TTL_SECONDS:" in worker_block
    assert "WORKER_HEARTBEAT_PATH:" in worker_block

    for var in (
        "LLM_REASONING_MODEL_ID",
        "INTENT_LLM_MODEL_ID",
        "FOLLOW_UP_LLM_MODEL_ID",
        "INTENT_LLM_BASE_URL",
        "INTENT_LLM_API_KEY",
        "FOLLOW_UP_LLM_BASE_URL",
        "FOLLOW_UP_LLM_API_KEY",
        "LLM_API_KEY",
    ):
        monkeypatch.setenv(var, "")
    monkeypatch.setenv("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
    monkeypatch.setenv("GEMINI_API_KEY", "AQ.Ab8_synthetic_gemini_key_12345")
    monkeypatch.setenv("LLM_MODEL_ID", "gemini-3.8-flash")
    monkeypatch.setenv("FOLLOW_UP_LLM_ENABLED", "1")

    from hello_agents.api import follow_up_suggestions
    from hello_agents.trading import config as trading_config

    assert trading_config.get_intent_llm_model_id() == "gemini-3.5-flash-lite"
    assert trading_config.get_reasoning_model_id() == "gemini-3.8-flash"
    selector_cfg = follow_up_suggestions._selector_config()
    assert selector_cfg is not None
    assert selector_cfg["model"] == "gemini-3.5-flash-lite"

    hackathon_df = (REPOSITORY_ROOT / "deploy/hackathon.Dockerfile").read_text(encoding="utf-8")
    render_yaml = (REPOSITORY_ROOT / "render.yaml").read_text(encoding="utf-8")
    assert 'VITE_ENABLE_EXECUTION_AUDIT="1"' in hackathon_df
    assert "EXECUTION_AUDIT_ENABLED=1" in hackathon_df
    assert "EXECUTION_AUDIT_ENABLED" in render_yaml


def test_compose_isolates_redis_locks_and_configures_multiworker_postgres_budget() -> None:
    compose = (REPOSITORY_ROOT / "compose.yaml").read_text(encoding="utf-8")
    compose_pg = (REPOSITORY_ROOT / "compose.postgres.yaml").read_text(encoding="utf-8")

    locks_block = _service_block(compose, "redis-locks")
    assert "--maxmemory-policy\n      - noeviction" in locks_block
    assert "read_only: true" in locks_block
    assert "no-new-privileges:true" in locks_block
    assert "cap_drop:\n      - ALL" in locks_block

    api_block = _service_block(compose, "api")
    assert "CHAT_TURN_REDIS_URL: ${CHAT_TURN_REDIS_URL:-redis://redis-locks:6379/0}" in api_block
    assert "redis-locks:" in api_block

    pg_api_block = _service_block(compose_pg, "api")
    pg_worker_block = _service_block(compose_pg, "worker")
    assert "PG_POOL_MAX_SIZE: ${PG_POOL_MAX_SIZE:-12}" in pg_api_block
    assert "PROMETHEUS_MULTIPROC_DIR: ${PROMETHEUS_MULTIPROC_DIR:-/tmp/noa-metrics}" in pg_api_block
    assert "redis-locks:" in pg_api_block
    assert "PG_POOL_MAX_SIZE: ${WORKER_PG_POOL_MAX_SIZE:-6}" in pg_worker_block


def test_dockerfile_and_compose_enforce_native_rust_verifier() -> None:
    dockerfile = (REPOSITORY_ROOT / "deploy/api.Dockerfile").read_text(encoding="utf-8")
    compose = (REPOSITORY_ROOT / "compose.yaml").read_text(encoding="utf-8")

    assert "import noa_tx_verifier" in dockerfile
    assert "REQUIRE_NATIVE_RUST=1" in dockerfile
    for service in ("api", "worker"):
        block = _service_block(compose, service)
        assert "REQUIRE_NATIVE_RUST: ${REQUIRE_NATIVE_RUST:-1}" in block
