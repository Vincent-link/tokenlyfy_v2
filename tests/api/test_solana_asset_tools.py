from __future__ import annotations

import json

from hello_agents.trading.tools.solana_assets import InspectSolanaTokenRiskTool


def _token(
    mint: str,
    symbol: str,
    name: str,
    *,
    verified: bool = False,
    liquidity: float = 1_000,
) -> dict:
    return {
        "id": mint,
        "symbol": symbol,
        "name": name,
        "decimals": 6,
        "isVerified": verified,
        "liquidity": liquidity,
        "holderCount": 100,
        "audit": {
            "mintAuthorityDisabled": True,
            "freezeAuthorityDisabled": True,
        },
    }


def test_risk_tool_resolves_unique_verified_exact_symbol(monkeypatch):
    rows = [
        _token("A" * 32, "ZEC", "Zcash", verified=True, liquidity=4_500_000),
        _token("B" * 32, "ZEC", "Zcash", liquidity=3_000),
        _token("C" * 32, "ZEC", "zero effort coin", liquidity=2_000),
    ]
    tool = InspectSolanaTokenRiskTool()
    monkeypatch.setattr(tool, "_get", lambda _path, _params=None: rows)

    result = json.loads(tool.run({"token": "ZEC"}))

    assert result["ok"] is True
    assert result["token"]["mint"] == "A" * 32
    assert result["token"]["verified"] is True
    assert result["resolution"]["method"] == "verified_exact_symbol"
    assert result["resolution"]["candidate_count"] == 3


def test_risk_tool_does_not_guess_between_equally_credible_symbols(monkeypatch):
    rows = [
        _token("A" * 32, "SAME", "Same One", verified=True),
        _token("B" * 32, "SAME", "Same Two", verified=True),
    ]
    tool = InspectSolanaTokenRiskTool()
    monkeypatch.setattr(tool, "_get", lambda _path, _params=None: rows)

    result = json.loads(tool.run({"token": "SAME"}))

    assert result["ok"] is False
    assert result["code"] == "AMBIGUOUS_TOKEN"
    assert [row["mint"] for row in result["candidates"]] == ["A" * 32, "B" * 32]


def test_risk_tool_full_mint_requires_exact_match(monkeypatch):
    requested_mint = "D" * 32
    tool = InspectSolanaTokenRiskTool()
    monkeypatch.setattr(
        tool,
        "_get",
        lambda _path, _params=None: [_token("E" * 32, requested_mint, "Lookalike")],
    )

    result = json.loads(tool.run({"token": requested_mint}))

    assert result["ok"] is False
    assert result["code"] == "TOKEN_NOT_FOUND"


def test_risk_tool_accepts_legacy_mint_parameter(monkeypatch):
    mint = "F" * 32
    tool = InspectSolanaTokenRiskTool()
    monkeypatch.setattr(tool, "_get", lambda _path, _params=None: [_token(mint, "TOK", "Token")])

    result = json.loads(tool.run({"mint": mint}))

    assert result["ok"] is True
    assert result["resolution"]["method"] == "exact_mint"


def test_risk_tool_returns_structured_not_found(monkeypatch):
    tool = InspectSolanaTokenRiskTool()
    monkeypatch.setattr(tool, "_get", lambda _path, _params=None: [])

    result = json.loads(tool.run({"token": "UNKNOWN"}))

    assert result == {
        "ok": False,
        "code": "TOKEN_NOT_FOUND",
        "error": "Jupiter Tokens V2 未找到匹配的 Solana token",
        "query": "UNKNOWN",
    }
