"""Targeted regression tests for Wave 2 backend, Solana, and portfolio fixes."""

from __future__ import annotations

import asyncio
import importlib
from pathlib import Path
from types import SimpleNamespace

import base58
from fastapi import FastAPI
from fastapi.testclient import TestClient
from nacl.signing import SigningKey
import pytest

from hello_agents.api.context_budget import build_rolling_summary
from hello_agents.api.portfolio_analytics import SOL_MINT, calculate_portfolio_analytics
from hello_agents.api.services.chat_shortcuts import resolve_concept_intent_fallback
from hello_agents.api.services.concepts import _CONCEPT_TOPIC_LABELS
from hello_agents.api.solana_activities import (
    _wallet_asset_deltas,
    fetch_solana_activities,
)
from hello_agents.api.trading_storage import TradingStorage
from hello_agents.core.deepseek_env import apply_deepseek_model_aliases
from hello_agents.solana_trading import JupiterClient, SolanaTradingService, TradeIntentStore
from hello_agents.api.routers.solana_trading import build_solana_trading_router
from hello_agents.solana_trading.models import SwapOrderRequest
from hello_agents.solana_trading.validation_common import (
    _normalize_loaded_addresses,
    verify_confirmed_transaction,
)
from hello_agents.trading.agent import _provider_thinking_kwargs
from hello_agents.trading.config import get_max_turns, get_reasoning_max_turns
from hello_agents.trading.intent import INTENT_CONCEPT, INTENT_RISK, IntentResult


USDT_MINT = "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
CATE_MINT = "Ai66LHZG9MCzg1WKdawwqduVAXpNDUuV8M3uyq5ppump"


def test_submitting_lease_protects_inflight_intent_from_reconcile_and_mark_unknown(
    tmp_path: Path,
) -> None:
    storage = TradingStorage(str(tmp_path / "lease.db"), migrate_json=False)
    store = TradeIntentStore(storage, submitting_lease_seconds=30.0)
    store.create(
        request_id="req-lease-1",
        user_id="user-1",
        wallet_address=CATE_MINT,
        input_mint=SOL_MINT,
        output_mint=USDC_MINT,
        amount="1000000",
        order={"requestId": "req-lease-1", "transaction": "AAAA"},
    )
    assert store.mark_submitting(
        "req-lease-1",
        "user-1",
        CATE_MINT,
        signed_transaction="AAAA",
    )
    # Within the active lease window, reconcile must neither list nor demote it.
    assert store.list_reconcilable(limit=10) == []
    assert store.mark_submission_retry("req-lease-1", "user-1", CATE_MINT) is False
    store.mark_unknown("req-lease-1", "user-1", CATE_MINT, respect_lease=True)
    current = store.get_owned("req-lease-1", "user-1", CATE_MINT)
    assert current is not None and current["state"] == "submitting"


def test_normalize_loaded_addresses_and_proof_verification_handles_none() -> None:
    assert _normalize_loaded_addresses(None) == {"writable": [], "readonly": []}
    assert _normalize_loaded_addresses({"writable": None, "readonly": ["a"]}) == {
        "writable": [],
        "readonly": ["a"],
    }

    class _FakeClient:
        async def _rpc(self, _method: str, _params: list) -> dict:
            return {
                "result": {
                    "transaction": ["tx_b64"],
                    "meta": {"err": None, "loadedAddresses": None},
                }
            }

    verified = asyncio.run(
        verify_confirmed_transaction(
            client=_FakeClient(),
            proof={"messageHash": "hash-1", "loadedAddresses": {"writable": [], "readonly": []}},
            signature="sig-1",
            message_hash_fn=lambda _raw: "hash-1",
            check_effects_fn=lambda _p, _m: None,
            require_fn=lambda cond, *_args, **_kw: (_ for _ in ()).throw(ValueError("bad")) if not cond else None,
        )
    )
    assert verified is True


def test_context_budget_rolling_summary_avoids_duplicate_pinned_headers() -> None:
    s1, st1 = build_rolling_summary(
        "",
        [{"role": "user", "content": "用 USDC 换 SOL，只问不下单"}],
        token_budget=1200,
    )
    s2, st2 = build_rolling_summary(
        s1,
        [{"role": "assistant", "content": "手续费说明"}],
        token_budget=1200,
        previous_state=st1,
    )
    s3, _ = build_rolling_summary(
        s2,
        [{"role": "user", "content": "再查下 JUP"}],
        token_budget=1200,
        previous_state=st2,
    )
    assert s3.count("【当前目标】") == 1
    assert s3.count("【涉及资产】") == 1


def test_concept_fallback_avoids_locking_multi_asset_comparison_and_has_topic_labels() -> None:
    assert "stake_withdrawal" in _CONCEPT_TOPIC_LABELS
    assert "transaction_execution" in _CONCEPT_TOPIC_LABELS

    intent = IntentResult(
        intent=INTENT_CONCEPT,
        complexity="complex",
        use_reasoning=True,
        confidence=0.8,
        reason="concept",
        source="llm",
    )
    rerouted = resolve_concept_intent_fallback("帮我比较两个代币的手续费和滑点", intent)
    assert rerouted.intent == INTENT_RISK


def test_deepseek_env_aliases_do_not_rewrite_dotenv_by_default(tmp_path: Path, monkeypatch) -> None:
    dotenv_path = tmp_path / ".env"
    original = "LLM_MODEL_ID=deepseek-chat\n"
    dotenv_path.write_text(original, encoding="utf-8")
    monkeypatch.setenv("LLM_MODEL_ID", "deepseek-chat")
    notes = apply_deepseek_model_aliases(env_file=dotenv_path)
    assert notes
    assert dotenv_path.read_text(encoding="utf-8") == original


def test_base58_validation_on_swap_order_and_token_risk_endpoint() -> None:
    with pytest.raises(ValueError, match="Base58"):
        SwapOrderRequest(
            input_mint="invalid-mint-0OIl-not-base58-at-all-1234",
            output_mint=USDC_MINT,
            amount="1000",
        )

    class _NoopService:
        async def token(self, _mint: str):
            raise AssertionError("service.token should not be called for invalid Base58 mint")

    app = FastAPI()
    app.include_router(build_solana_trading_router(_NoopService(), object()))
    with TestClient(app) as client:
        resp = client.get("/trading/solana/tokens/not-a-valid-base58-0OIl-123456789012/risk")
        assert resp.status_code == 400
        assert resp.json()["code"] == "REQUEST_INVALID"


def test_qwen_non_dashscope_proxy_omits_enable_thinking_and_min_turns_at_least_two(monkeypatch) -> None:
    proxy_qwen = SimpleNamespace(
        provider="qwen",
        model="qwen3.5-plus",
        base_url="https://openrouter.ai/api/v1",
    )
    assert _provider_thinking_kwargs(proxy_qwen, enable_thinking=False) == {}

    monkeypatch.setenv("TRADING_MAX_TURNS", "1")
    monkeypatch.setenv("TRADING_REASONING_MAX_TURNS", "1")
    assert get_max_turns() == 2
    assert get_reasoning_max_turns() == 2


def test_logout_delete_cookie_respects_https_and_sessions_use_auth_uid(
    tmp_path: Path, monkeypatch
) -> None:
    import hello_agents.api.configuration as cfg
    import hello_agents.api.services.wallet as wallet_svc

    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "auth-cookie.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "https://app.noa.example")
    monkeypatch.setenv("WALLET_AUTH_COOKIE_SECURE", "1")
    monkeypatch.setattr(cfg, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(wallet_svc, "_sync_wallet_profile", lambda *_a, **_kw: None)

    app_module = importlib.import_module("hello_agents.api.app")
    app = app_module.create_app()
    sk = SigningKey.generate()
    address = base58.b58encode(bytes(sk.verify_key)).decode()
    with TestClient(app, base_url="https://app.noa.example") as client:
        nonce = client.post(
            "/wallet/auth/nonce",
            json={"address": address, "origin": "https://app.noa.example"},
            headers={"Origin": "https://app.noa.example"},
        ).json()
        sig = base58.b58encode(sk.sign(nonce["message"].encode()).signature).decode()
        client.post(
            "/wallet/link",
            json={
                "connections": [{"chain_id": "solana", "address": address}],
                "message": nonce["message"],
                "signature": sig,
                "challenge_id": nonce["challenge_id"],
            },
            headers={"Origin": "https://app.noa.example"},
        )
        res = client.post(
            "/wallet/auth/logout",
            headers={"Origin": "https://app.noa.example"},
        )
        assert res.status_code == 200
        set_cookie = res.headers.get("set-cookie", "").lower()
        assert "tokenlyfy_session=" in set_cookie
        assert "secure" in set_cookie


def test_ata_creation_rent_and_native_staking_preserve_swap_and_cost_basis() -> None:
    address = "Ezyvc33YNxnoqT4d3oXAg9JexrxpN1uHZGww3zmN9az5"
    ata = "4k3Dyjzvzp8eMZWUXbBCjEvwSkkk59S5iCNLY3QrkX6R"
    tx = {
        "transaction": {"message": {"accountKeys": [address, ata]}},
        "meta": {
            "err": None,
            "fee": 5_000,
            "preBalances": [1_000_000_000, 0],
            "postBalances": [997_955_720, 2_039_280],
            "preTokenBalances": [
                {
                    "accountIndex": 2,
                    "owner": address,
                    "mint": USDT_MINT,
                    "uiTokenAmount": {"uiAmountString": "10", "decimals": 6},
                }
            ],
            "postTokenBalances": [
                {
                    "accountIndex": 2,
                    "owner": address,
                    "mint": USDT_MINT,
                    "uiTokenAmount": {"uiAmountString": "0", "decimals": 6},
                },
                {
                    "accountIndex": 1,
                    "owner": address,
                    "mint": CATE_MINT,
                    "uiTokenAmount": {"uiAmountString": "100", "decimals": 6},
                },
            ],
        },
    }
    deltas = _wallet_asset_deltas(tx, address)
    assert SOL_MINT not in deltas
    assert float(deltas[USDT_MINT]) == pytest.approx(-10.0)
    assert float(deltas[CATE_MINT]) == pytest.approx(100.0)

    activities = [
        {
            "signature": "buy-sol",
            "type": "Swap",
            "status": "Success",
            "source": "noa_assisted",
            "block_time": 1,
            "fee_evidence_version": 1,
            "wallet_fee_lamports": 0,
            "asset_deltas": [
                {"mint": USDT_MINT, "symbol": "USDT", "amount": "-200"},
                {"mint": SOL_MINT, "symbol": "SOL", "amount": "2"},
            ],
        },
        {
            "signature": "stake-sol",
            "type": "Stake",
            "status": "Success",
            "source": "external",
            "block_time": 2,
            "fee_evidence_version": 1,
            "wallet_fee_lamports": 0,
            "asset_deltas": [{"mint": SOL_MINT, "symbol": "SOL", "amount": "-1"}],
        },
        {
            "signature": "withdraw-stake",
            "type": "Stake",
            "status": "Success",
            "source": "external",
            "block_time": 3,
            "fee_evidence_version": 1,
            "wallet_fee_lamports": 0,
            "asset_deltas": [{"mint": SOL_MINT, "symbol": "SOL", "amount": "1"}],
        },
    ]
    analytics = calculate_portfolio_analytics(
        [{"mint": SOL_MINT, "symbol": "SOL", "amount_human": "2", "usd_estimate": "240"}],
        activities,
    )
    sol_row = analytics["tokens"][0]
    assert sol_row["cost_basis_status"] == "complete"
    assert sol_row["average_cost_usd"] == 100.0
    assert sol_row["unrealized_pnl_usd"] == 40.0


def test_activity_sync_until_bridges_more_than_50_new_signatures_and_preserves_incomplete_flag() -> None:
    calls = []

    def fake_rpc(method: str, params: list):
        calls.append((method, params))
        opts = params[1]
        assert method == "getSignaturesForAddress"
        assert opts.get("until") == "prev-newest"
        if "before" not in opts:
            return [{"signature": f"new-{i}", "err": None, "blockTime": 2000 - i} for i in range(50)]
        assert opts["before"] == "new-49"
        return [
            {"signature": f"new-{i}", "err": None, "blockTime": 2000 - i}
            for i in range(50, 65)
        ] + [{"signature": "prev-newest", "err": None, "blockTime": 1000}]

    rows = fetch_solana_activities(
        CATE_MINT,
        rpc=fake_rpc,
        limit=50,
        enrich_limit=0,
        until="prev-newest",
        max_pages=5,
    )
    assert len(calls) == 2
    assert len(rows) == 65
    assert rows[0]["signature"] == "new-0"
    assert rows[-1]["signature"] == "new-64"


def test_execution_audit_uses_async_rate_limiter(monkeypatch) -> None:
    import hello_agents.api.configuration as cfg
    import hello_agents.api.services.wallet as wallet_svc

    monkeypatch.setenv("EXECUTION_AUDIT_ENABLED", "1")
    monkeypatch.setattr(cfg, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(wallet_svc, "_sync_wallet_profile", lambda *_a, **_kw: None)

    app_module = importlib.import_module("hello_agents.api.app")
    app = app_module.create_app()

    class _AsyncLimiter:
        def __init__(self) -> None:
            self.calls: list[str] = []

        async def allow_async(self, key: str, *, limit: int, window_seconds: int) -> bool:
            self.calls.append(f"{key}:{limit}:{window_seconds}")
            return False

    limiter = _AsyncLimiter()
    app.state.services.rate_limiter = limiter
    with TestClient(app) as client:
        res = client.get(
            "/solana/execution-audit",
            params={"output_mint": CATE_MINT, "amount": "1", "scenario": "thin_pool_trap"},
        )
        assert res.status_code == 429
        assert limiter.calls
