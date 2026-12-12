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


def test_redis_is_bounded_ephemeral_rate_limit_state() -> None:
    compose = (REPOSITORY_ROOT / "compose.yaml").read_text(encoding="utf-8")
    block = _service_block(compose, "redis")

    assert "--save\n      - \"\"" in block
    assert "--appendonly\n      - \"no\"" in block
    assert "--maxmemory-policy\n      - noeviction" in block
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
