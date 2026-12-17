from __future__ import annotations

import asyncio

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from hello_agents.api.routers.solana_trading import build_solana_trading_router
from hello_agents.solana_trading.errors import TradingPolicyError
from hello_agents.solana_trading.jupiter import JupiterError


def test_solana_rpc_proxy_auth_allowlist_validation_rate_limit_and_privacy(monkeypatch) -> None:
    class AuthStore:
        def get_session(self, token: str):
            if token == "valid-token":
                return {"user_id": "user-1", "address": "wallet-1"}
            return None

    class StubService:
        def __init__(self) -> None:
            self.calls: list[tuple[str, list]] = []
            self.mode = "ok"

        async def rpc_call(self, method: str, params=None):
            self.calls.append((method, list(params or [])))
            if self.mode == "timeout":
                raise TradingPolicyError("timeout", code="UPSTREAM_TIMEOUT", http_status=504)
            if self.mode == "rate_limit":
                raise JupiterError("rate limited", status_code=429, code="UPSTREAM_RATE_LIMITED", provider="solana_rpc")
            if self.mode == "secret_error":
                raise JupiterError(
                    "upstream https://mainnet.helius-rpc.com/?api-key=TOP-SECRET-KEY failed",
                    status_code=500,
                    code="UPSTREAM_ERROR",
                    provider="solana_rpc",
                )
            return {"context": {"slot": 123}, "value": {"blockhash": "abc"}}

    async def run() -> None:
        monkeypatch.delenv("SOLANA_RPC_PROXY_ALLOW_SEND", raising=False)
        monkeypatch.setenv("SOLANA_RPC_PROXY_RATE_LIMIT_USER", "30")
        monkeypatch.setenv("SOLANA_RPC_PROXY_RATE_LIMIT_IP", "60")

        service = StubService()
        app = FastAPI()
        app.include_router(build_solana_trading_router(service, AuthStore()))

        headers = {"Authorization": "Bearer valid-token"}
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Unauthenticated request returns 401 without hitting service.
            unauth = await client.post("/trading/solana/rpc", json={"jsonrpc": "2.0", "id": 1, "method": "getLatestBlockhash"})
            assert unauth.status_code == 401
            assert service.calls == []

            # 2. Allowlisted read method echoes id and returns result; bool id coerces to None.
            ok_resp = await client.post(
                "/trading/solana/rpc",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 7, "method": "getLatestBlockhash", "params": [{"commitment": "confirmed"}]},
            )
            assert ok_resp.status_code == 200
            assert ok_resp.json() == {
                "jsonrpc": "2.0",
                "id": 7,
                "result": {"context": {"slot": 123}, "value": {"blockhash": "abc"}},
            }
            bool_id_resp = await client.post(
                "/trading/solana/rpc",
                headers=headers,
                json={"jsonrpc": "2.0", "id": True, "method": "getSlot"},
            )
            assert bool_id_resp.status_code == 200
            assert bool_id_resp.json()["id"] is None

            # 3. Disallowed methods & default sendTransaction return 403 -32601 without RPC call.
            calls_before = len(service.calls)
            for forbidden in ("requestAirdrop", "getProgramAccounts", "sendTransaction"):
                bad_method = await client.post(
                    "/trading/solana/rpc",
                    headers=headers,
                    json={"jsonrpc": "2.0", "id": 2, "method": forbidden, "params": []},
                )
                assert bad_method.status_code == 403
                assert bad_method.json()["error"]["code"] == -32601
            assert len(service.calls) == calls_before

            # 4. Explicit opt-in enables sendTransaction forwarding.
            monkeypatch.setenv("SOLANA_RPC_PROXY_ALLOW_SEND", "1")
            send_ok = await client.post(
                "/trading/solana/rpc",
                headers=headers,
                json={"jsonrpc": "2.0", "id": "tx-1", "method": "sendTransaction", "params": ["base64tx"]},
            )
            assert send_ok.status_code == 200
            assert send_ok.json()["id"] == "tx-1"

            # 5. Batch requests, oversized body, >4 params, and >20 getMultipleAccounts rejected cleanly.
            batch = await client.post(
                "/trading/solana/rpc",
                headers=headers,
                json=[{"jsonrpc": "2.0", "id": 1, "method": "getSlot"}],
            )
            assert batch.status_code == 400 and batch.json()["error"]["code"] == -32600

            oversized = await client.post(
                "/trading/solana/rpc",
                headers={**headers, "Content-Type": "application/json"},
                content=b"{" + b" " * 17_000 + b"}",
            )
            assert oversized.status_code == 413 and oversized.json()["error"]["code"] == -32600

            many_params = await client.post(
                "/trading/solana/rpc",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 3, "method": "getSlot", "params": [1, 2, 3, 4, 5]},
            )
            assert many_params.status_code == 400 and many_params.json()["error"]["code"] == -32602

            too_many_accts = await client.post(
                "/trading/solana/rpc",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 4, "method": "getMultipleAccounts", "params": [["A" * 32] * 21]},
            )
            assert too_many_accts.status_code == 400 and too_many_accts.json()["error"]["code"] == -32602

            # 6. Upstream failures map to sanitized 502/429/504 envelopes without leaking secrets.
            service.mode = "secret_error"
            err_502 = await client.post(
                "/trading/solana/rpc",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 9, "method": "getSlot"},
            )
            assert err_502.status_code == 502
            assert "TOP-SECRET-KEY" not in err_502.text and "helius" not in err_502.text

            service.mode = "rate_limit"
            err_429 = await client.post(
                "/trading/solana/rpc",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 10, "method": "getSlot"},
            )
            assert err_429.status_code == 429 and err_429.json()["error"]["code"] == -32029

            service.mode = "timeout"
            err_504 = await client.post(
                "/trading/solana/rpc",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 11, "method": "getSlot"},
            )
            assert err_504.status_code == 504 and err_504.json()["error"]["code"] == -32004

        # 7. Dedicated router with tight user rate limit enforces 429 -32029 on 3rd call.
        monkeypatch.setenv("SOLANA_RPC_PROXY_RATE_LIMIT_USER", "2")
        monkeypatch.setenv("SOLANA_RPC_PROXY_RATE_LIMIT_IP", "50")
        tight_service = StubService()
        tight_app = FastAPI()
        tight_app.include_router(build_solana_trading_router(tight_service, AuthStore()))
        async with AsyncClient(transport=ASGITransport(app=tight_app), base_url="http://test") as client:
            r1 = await client.post("/trading/solana/rpc", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "getSlot"})
            r2 = await client.post("/trading/solana/rpc", headers=headers, json={"jsonrpc": "2.0", "id": 2, "method": "getSlot"})
            r3 = await client.post("/trading/solana/rpc", headers=headers, json={"jsonrpc": "2.0", "id": 3, "method": "getSlot"})
        assert (r1.status_code, r2.status_code, r3.status_code) == (200, 200, 429)
        assert r3.json()["error"]["code"] == -32029

    asyncio.run(run())
