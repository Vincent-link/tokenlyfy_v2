"""Offline regressions for receipt authority and request/event-loop isolation."""
from __future__ import annotations

import asyncio
import json
import threading
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import base58
import pytest
from starlette.requests import Request

from hello_agents.api.chat_runtime import ChatRuntimeConfig, SessionTurnRegistry
from hello_agents.api.request_context import _current_request
from hello_agents.api.routers.chat import build as build_chat
from hello_agents.api.routers.trade_status import build as build_status
from hello_agents.api.trading_storage import TradingStorage
from hello_agents.api.wallet_auth import WalletAuthStore
from hello_agents.solana_trading.constants import SOL_MINT, USDC_MINT
from hello_agents.solana_trading.storage import TradeIntentStore


async def unlimited(*_args, **_kwargs):
    return None


@pytest.fixture
def services(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADING_REQUIRE_WALLET", "0")
    storage = TradingStorage(str((tmp_path / "flow.db").resolve()), migrate_json=False)
    auth = WalletAuthStore(storage)
    token = auth.create_session("user-A", "wallet-A")["auth_token"]
    storage.create_session("session-A", "user-A")
    storage.create_session("session-B", "user-B")

    async def turn(**kwargs):
        return {"ok": True, "reply": "offline", "session_id": kwargs["session_id"]}

    return SimpleNamespace(
        storage=storage, auth_store=auth, token=token, memory_service=None,
        trade_intents=TradeIntentStore(storage), chat_runtime=ChatRuntimeConfig(),
        chat_turns=SessionTurnRegistry(), profile_store=None, execute_chat_turn=turn,
        auth_lookup_timeout_seconds=0.05, chat_rate_limit_response=unlimited,
        chat_problem_response=lambda problem: None,
    )


async def invoke(services, path, body):
    encoded = json.dumps(body).encode()

    async def receive():
        return {"type": "http.request", "body": encoded, "more_body": False}

    request = Request({"type": "http", "method": "POST", "path": path, "headers": [
        (b"authorization", ("Bearer " + services.token).encode()),
        (b"content-type", b"application/json"),
    ]}, receive)
    routes = (build_status if "post-swap" in path else build_chat)(services).routes
    endpoint = next(route.endpoint for route in routes if route.path == path)
    context = _current_request.set(request)
    try:
        return await endpoint()
    finally:
        _current_request.reset(context)


def create_intent(services, state="confirmed", uid="user-A", wallet="wallet-A"):
    request_id = "verified-intent"
    store = services.trade_intents
    store.create(request_id=request_id, user_id=uid, wallet_address=wallet,
                 input_mint=SOL_MINT, output_mint=USDC_MINT, amount="100000000",
                 input_symbol="SOL", output_symbol="USDC", input_decimals=9,
                 output_decimals=6, order={"requestId": request_id})
    if state == "confirmed":
        assert store.mark_submitting(request_id, uid, wallet)
        assert store.mark_confirmed(request_id, uid, wallet,
            signature=base58.b58encode(bytes(range(64))).decode(), confirmation_status="confirmed")
    return request_id


POST_SWAP = "/trading/chat/post-swap-suggestions"


@pytest.mark.parametrize("body", [[], {}, {"session_id": "session-A", "amount": "1", "input_symbol": "SOL", "output_symbol": "USDC", "output_amount": "999"}])
def test_follow_up_cannot_assert_success_without_a_verified_intent(services, body):
    response = asyncio.run(invoke(services, POST_SWAP, body))
    assert response.status_code == 400
    assert services.storage.list_messages("session-A") == []


@pytest.mark.parametrize("state,uid,wallet,session,expected", [
    ("created", "user-A", "wallet-A", "session-A", 409),
    ("confirmed", "user-B", "wallet-B", "session-A", 400),
    ("confirmed", "user-A", "wallet-B", "session-A", 400),
    ("confirmed", "user-A", "wallet-A", "session-B", 403),
])
def test_follow_up_requires_confirmed_owner_wallet_and_session(services, state, uid, wallet, session, expected):
    request_id = create_intent(services, state, uid, wallet)
    response = asyncio.run(invoke(services, POST_SWAP, {"session_id": session, "request_id": request_id}))
    assert response.status_code == expected
    assert services.storage.list_messages(session) == []


def test_follow_up_ignores_client_facts_and_is_idempotent_under_concurrent_retries(services):
    request_id = create_intent(services)
    body = {"session_id": "session-A", "request_id": request_id,
            "amount": "999", "input_symbol": "FAKE", "output_symbol": "FAKE",
            "output_amount": "999", "signature": "fake-signature"}

    async def run():
        return await asyncio.gather(*(invoke(services, POST_SWAP, body) for _ in range(4)))

    replies = [json.loads(response.body) for response in asyncio.run(run())]
    assert all(payload["ok"] for payload in replies)
    assert len({payload["assistant_message_id"] for payload in replies}) == 1
    assert "0.1 SOL" in replies[0]["reply"]
    assert "USDC" in replies[0]["reply"]
    assert "999" not in replies[0]["reply"] and "FAKE" not in replies[0]["reply"]
    assert "fake-signature" not in replies[0]["reply"]
    assert len(services.storage.list_messages("session-A")) == 1


def test_read_only_auth_and_existing_chat_can_proceed_during_an_unrelated_write_lock(services):
    async def run():
        with services.storage.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            # A global purge here used to wait on the writer on every request.
            response = await asyncio.wait_for(invoke(services, "/trading/chat", {
                "session_id": "session-A", "message": "offline check",
            }), timeout=0.5)
            assert response.status_code == 200
    asyncio.run(run())


@pytest.mark.parametrize("path", ["/trading/chat", "/trading/chat/stream"])
def test_slow_auth_has_a_bounded_503_and_does_not_block_event_loop(services, path):
    release = threading.Event()

    def slow_lookup(_token):
        release.wait(1)
        return {"user_id": "user-A", "address": "wallet-A"}

    services.auth_store = SimpleNamespace(get_session=slow_lookup)

    async def run():
        ticks = 0
        async def heartbeat():
            nonlocal ticks
            for _ in range(10):
                await asyncio.sleep(0.005)
                ticks += 1
        try:
            response, _ = await asyncio.gather(invoke(services, path, {"message": "hello"}), heartbeat())
            assert response.status_code == 503
            assert json.loads(response.body)["code"] == "AUTH_SERVICE_UNAVAILABLE"
            assert ticks == 10
        finally:
            release.set()
    asyncio.run(run())


def test_idle_expired_session_cannot_be_revived_by_touch_without_cleanup(services):
    stale = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
    with services.storage.connect() as conn:
        conn.execute("UPDATE wallet_auth_sessions SET last_seen_at = ?", (stale,))
    assert services.auth_store.get_session(services.token, touch=True) is None
    with services.storage.connect() as conn:
        assert conn.execute("SELECT last_seen_at FROM wallet_auth_sessions").fetchone()[0] == stale
