import hello_agents.api.chat_runtime as _noa_api_chat_runtime
import hello_agents.api.configuration as _noa_api_configuration
import hello_agents.api.services.wallet as _noa_api_services_wallet
import hello_agents.trading as _noa_trading
import importlib
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import base58
from fastapi.testclient import TestClient
from nacl.signing import SigningKey

from hello_agents.api.chat_runtime import (
    BoundedEventBuffer,
    ChatRuntimeConfig,
    SessionTurnRegistry,
    client_ip_for_rate_limit,
    load_chat_runtime_config,
    public_chat_error,
)
from hello_agents.trading.intent import IntentResult


def _login(client: TestClient) -> str:
    signing_key = SigningKey.generate()
    address = base58.b58encode(bytes(signing_key.verify_key)).decode()
    nonce = client.post(
        "/wallet/auth/nonce",
        json={"address": address, "origin": "http://localhost:5173"},
        headers={"Origin": "http://localhost:5173"},
    ).json()
    signature = base58.b58encode(
        signing_key.sign(nonce["message"].encode()).signature
    ).decode()
    response = client.post(
        "/wallet/link",
        json={
            "connections": [{"chain_id": "solana", "address": address}],
            "message": nonce["message"],
            "signature": signature,
            "challenge_id": nonce["challenge_id"],
        },
        headers={"Origin": "http://localhost:5173"},
    )
    assert response.status_code == 200
    client.headers.update({"Origin": "http://localhost:5173"})
    return response.json()["user_id"]


def _configured_app(monkeypatch, tmp_path):
    app_module = importlib.import_module("hello_agents.api.app")
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "chat-runtime.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        _noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", lambda *_args, **_kwargs: None
    )
    return app_module


def _install_blocking_assistant(
    monkeypatch, app_module, started: threading.Event, release: threading.Event
):
    monkeypatch_intent = IntentResult(
        "asset_discovery", "simple", False, 0.9, "runtime test", "rules"
    )
    monkeypatch.setattr(
        _noa_trading,
        "classify_trading_intent",
        lambda *_args, **_kwargs: monkeypatch_intent,
    )

    class BlockingAssistant:
        class Inner:
            system_prompt = ""
            last_tool_results = []

        _agent = Inner()

        def run(self, _messages, *, cancel_check=None):
            started.set()
            while not release.wait(0.01):
                if cancel_check and cancel_check():
                    return "cancelled"
            return "completed"

    monkeypatch.setattr(
        _noa_trading, "create_trading_assistant", lambda **_kwargs: BlockingAssistant()
    )


def test_chat_runtime_config_is_bounded(monkeypatch):
    monkeypatch.setenv("TRADING_CHAT_MAX_MESSAGE_BYTES", "999999")
    monkeypatch.setenv("TRADING_CHAT_MAX_BODY_BYTES", "1")
    monkeypatch.setenv("TRADING_CHAT_DEADLINE_SECONDS", "9999")
    monkeypatch.setenv("TRADING_CHAT_HEARTBEAT_SECONDS", "30")

    config = load_chat_runtime_config()

    assert config.max_message_bytes == 32 * 1024
    assert config.max_body_bytes >= config.max_message_bytes + 1024
    assert config.deadline_seconds == 180
    assert config.heartbeat_seconds == 8


def test_turn_registry_rejects_overlap_and_token_guards_release():
    registry = SessionTurnRegistry()
    first = registry.acquire("session-1")

    assert first
    assert registry.acquire("session-1") is None
    registry.release("session-1", "stale-token")
    assert registry.acquire("session-1") is None
    registry.release("session-1", first)
    assert registry.acquire("session-1")


def test_client_ip_only_trusts_explicit_proxy_network():
    config = ChatRuntimeConfig(trusted_proxy_cidrs=("172.16.0.0/12",))
    trusted_request = SimpleNamespace(
        client=SimpleNamespace(host="172.19.0.4"),
        headers={"x-real-ip": "203.0.113.42"},
    )
    untrusted_request = SimpleNamespace(
        client=SimpleNamespace(host="198.51.100.9"),
        headers={"x-real-ip": "203.0.113.42"},
    )
    malformed_request = SimpleNamespace(
        client=SimpleNamespace(host="172.19.0.4"),
        headers={"x-real-ip": "forged, 203.0.113.42"},
    )

    assert client_ip_for_rate_limit(trusted_request, config) == "203.0.113.42"
    assert client_ip_for_rate_limit(untrusted_request, config) == "198.51.100.9"
    assert client_ip_for_rate_limit(malformed_request, config) == "172.19.0.4"


def test_bounded_buffer_drops_overflow_but_keeps_terminal_event():
    buffer = BoundedEventBuffer(2)
    assert buffer.offer({"type": "status", "message": "one"}) is True
    assert buffer.offer({"type": "status", "message": "two"}) is True
    assert buffer.offer({"type": "status", "message": "overflow"}) is False

    buffer.close_with({"type": "done", "response": {"ok": True}})

    events = [buffer.queue.get_nowait(), buffer.queue.get_nowait()]
    assert events[-1]["type"] == "done"
    assert buffer.offer({"type": "status", "message": "late"}) is False


def test_unknown_error_is_not_exposed():
    error = public_chat_error(RuntimeError("secret=/srv/private api-key=abc"))

    assert error == {
        "type": "error",
        "code": "CHAT_SERVICE_UNAVAILABLE",
        "error": "对话服务暂时不可用，请稍后重试",
    }
    assert "secret" not in json.dumps(error)


def test_chat_rejects_malformed_and_oversized_requests(tmp_path, monkeypatch):
    app_module = _configured_app(monkeypatch, tmp_path)
    monkeypatch.setenv("TRADING_CHAT_MAX_MESSAGE_BYTES", "1024")
    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")
    user_id = _login(client)

    malformed = client.post(
        "/trading/chat",
        content=b"{",
        headers={"Content-Type": "application/json"},
    )
    oversized = client.post(
        "/trading/chat",
        json={"message": "x" * 1025, "user_id": user_id},
    )

    assert malformed.status_code == 400
    assert malformed.json()["code"] == "INVALID_JSON"
    assert oversized.status_code == 413
    assert oversized.json()["code"] == "CHAT_MESSAGE_TOO_LONG"


def test_chat_rate_limit_is_shared_by_regular_and_stream_routes(tmp_path, monkeypatch):
    app_module = _configured_app(monkeypatch, tmp_path)
    monkeypatch.setattr(_noa_trading, "classify_trading_intent", lambda *_a, **_k:
                        IntentResult("concept_explanation", "simple", False, 1, "fixture", "llm", semantics={}))
    monkeypatch.setenv("TRADING_CHAT_RATE_LIMIT_USER", "1")
    monkeypatch.setenv("TRADING_CHAT_RATE_LIMIT_IP", "10")
    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")
    user_id = _login(client)

    first = client.post(
        "/trading/chat",
        json={"message": "Solana finalized 确认是什么意思？", "user_id": user_id},
    )
    second = client.post(
        "/trading/chat/stream",
        json={"message": "Solana confirmed 是什么意思？", "user_id": user_id},
    )

    assert first.status_code == 200
    assert second.status_code == 429
    assert second.json()["code"] == "CHAT_RATE_LIMITED"
    assert second.headers["retry-after"] == "60"


def test_regular_chat_deadline_returns_504_and_cancels_late_work(tmp_path, monkeypatch):
    app_module = _configured_app(monkeypatch, tmp_path)
    config = ChatRuntimeConfig(deadline_seconds=0.05, heartbeat_seconds=0.01)
    monkeypatch.setattr(_noa_api_chat_runtime, "load_chat_runtime_config", lambda: config)
    started = threading.Event()
    release = threading.Event()
    _install_blocking_assistant(monkeypatch, app_module, started, release)
    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")
    user_id = _login(client)

    response = client.post(
        "/trading/chat",
        json={"message": "分析运行时超时保护", "user_id": user_id},
    )
    release.set()

    assert started.is_set()
    assert response.status_code == 504
    assert response.json() == {
        "ok": False,
        "code": "CHAT_TIMEOUT",
        "error": "请求处理超时，请稍后重试",
    }


def test_same_session_concurrent_turn_is_rejected_with_409(tmp_path, monkeypatch):
    app_module = _configured_app(monkeypatch, tmp_path)
    monkeypatch.setattr(_noa_trading, "classify_trading_intent", lambda *_a, **_k:
                        IntentResult("concept_explanation", "simple", False, 1, "fixture", "llm", semantics={}))
    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")
    user_id = _login(client)
    seed = client.post(
        "/trading/chat",
        json={"message": "Solana finalized 确认是什么意思？", "user_id": user_id},
    )
    assert seed.status_code == 200
    session_id = seed.json()["session_id"]

    started = threading.Event()
    release = threading.Event()
    _install_blocking_assistant(monkeypatch, app_module, started, release)

    def first_turn():
        return client.post(
            "/trading/chat",
            json={
                "message": "第一个耗时请求",
                "user_id": user_id,
                "session_id": session_id,
            },
        )

    with ThreadPoolExecutor(max_workers=1) as executor:
        pending = executor.submit(first_turn)
        assert started.wait(2)
        overlap = client.post(
            "/trading/chat",
            json={
                "message": "不应与前一轮并发",
                "user_id": user_id,
                "session_id": session_id,
            },
        )
        release.set()
        completed = pending.result(timeout=3)

    assert overlap.status_code == 409
    assert overlap.json()["code"] == "CHAT_TURN_IN_PROGRESS"
    assert completed.status_code == 200


def test_stream_deadline_ends_with_structured_error(tmp_path, monkeypatch):
    app_module = _configured_app(monkeypatch, tmp_path)
    config = ChatRuntimeConfig(deadline_seconds=0.05, heartbeat_seconds=0.01)
    monkeypatch.setattr(_noa_api_chat_runtime, "load_chat_runtime_config", lambda: config)
    started = threading.Event()
    release = threading.Event()
    _install_blocking_assistant(monkeypatch, app_module, started, release)
    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")
    user_id = _login(client)

    with client.stream(
        "POST",
        "/trading/chat/stream",
        json={"message": "测试流式截止时间", "user_id": user_id},
    ) as response:
        events = [json.loads(line) for line in response.iter_lines() if line]
    release.set()

    assert response.status_code == 200
    assert started.is_set()
    assert events[-1] == {
        "type": "error",
        "code": "CHAT_TIMEOUT",
        "error": "请求处理超时，请稍后重试",
    }
