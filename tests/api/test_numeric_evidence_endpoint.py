"""Numeric evidence policies must survive the real HTTP/stream/history boundary.

The assistant text is deliberately wrong or incomplete. Tool evidence uses the
production SolanaToken/TokenRiskAssessment schema, never the golden eval data.
All identities are synthetic and all provider/chain calls remain disabled.
"""
import hello_agents.trading as _noa_trading

import json
import re
from types import SimpleNamespace

import base58
import pytest
from fastapi.testclient import TestClient

from hello_agents.api.trading_storage import TradingStorage
from hello_agents.solana_trading import SolanaToken, assess_token_risk
from hello_agents.solana_trading.service import SolanaTradingService
from hello_agents.trading.intent import IntentResult
from tests.api.test_chat_runtime_guards import _configured_app, _login


MINT = base58.b58encode(bytes([17]) * 32).decode()
TOKEN_2022 = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"


def _risk_result(*, verified=True):
    token = SolanaToken(
        mint=MINT, symbol="FEE", name="Synthetic endpoint evidence token",
        decimals=6, token_program=TOKEN_2022, verified=verified,
        mint_authority_disabled=True, freeze_authority_disabled=True,
        top_holders_percentage=15, liquidity_usd=1_000_000,
        holder_count=8000, organic_score=80,
    )
    assessment = assess_token_risk(token)
    return json.dumps({
        "ok": True,
        "resolution": {"query": MINT, "method": "exact_mint", "candidate_count": 1},
        "token": token.model_dump(mode="json"),
        "technical_check": assessment.model_dump(mode="json"),
    }, ensure_ascii=False)


def _install_assistant(monkeypatch, app_module, *, raw_reply, tool_result, tool_name="inspect_solana_token_risk"):
    monkeypatch.setattr(_noa_trading, "classify_trading_intent", lambda *_a, **_k: IntentResult(
        "token_detail", "complex", True, 1.0, "synthetic numeric endpoint test", "rules",
    ))
    observed = {"calls": 0, "tool_result": tool_result}

    class EvidenceAssistant:
        last_protocol_error = None

        def __init__(self):
            self._agent = SimpleNamespace(system_prompt="")
            self.last_tool_results = [{"name": tool_name, "result": tool_result}]

        def run(self, _messages, **_kwargs):
            observed["calls"] += 1
            return raw_reply

        def run_stream(self, messages, *, on_token, on_tool_result, **kwargs):
            answer = self.run(messages, **kwargs)
            on_tool_result(tool_name, tool_result)
            for start in range(0, len(answer), 7):
                on_token(answer[start:start + 7])
            return answer

    monkeypatch.setattr(_noa_trading, "create_trading_assistant", lambda **_kwargs: EvidenceAssistant())

    async def no_transaction(*_args, **_kwargs):
        pytest.fail("numeric explanation must not prepare, create, or execute a transaction")

    for method in ("prepare_order", "create_order", "execute"):
        monkeypatch.setattr(SolanaTradingService, method, no_transaction)
    return observed


def _request_and_check_history(client, storage, *, user_id, question, stream):
    response = client.post("/trading/chat/stream" if stream else "/trading/chat", json={
        "user_id": user_id, "message": question,
    })
    assert response.status_code == 200
    events = [json.loads(line) for line in response.iter_lines() if line] if stream else []
    answer = events[-1]["response"] if stream else response.json()
    assert answer["ok"] and answer["reply"].strip()
    assert answer["swap_intent"] is None and answer["deposit_card"] is None
    assert all(action["kind"] in {"message", "navigate"} for action in answer["quick_actions"])
    if stream:
        assert events[-1]["type"] == "done"
        assert "".join(row["delta"] for row in events if row["type"] == "answer_delta") == answer["reply"]
    persisted = storage.list_messages(answer["session_id"])[-1]
    reloaded = client.get(f'/chat/sessions/{answer["session_id"]}', params={"user_id": user_id}).json()["messages"][-1]
    for row in (persisted, reloaded):
        assert row["role"] == "assistant"
        assert row["content"] == answer["reply"]
        assert row["meta"]["quick_actions"] == answer["quick_actions"]
        assert row["meta"]["swap_intent"] is None
        assert row["meta"]["deposit_card"] is None
    assert persisted["meta"] == reloaded["meta"]
    for key in ("reply_state", "error_code", "retryable", "intent", "actions_source"):
        assert persisted["meta"].get(key) == answer.get(key)
    return answer


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("maximum_fee,first_fee,second_fee,first_net,second_net", [
    (12000, "12000", "12000", "0.988001", "1.988"),
    (30000, "12501", "25000", "0.9875", "1.975"),
])
def test_transfer_fee_replaces_incorrect_intermediate_derivation_end_to_end(
    monkeypatch, tmp_path, stream, maximum_fee, first_fee, second_fee, first_net, second_net,
):
    app_module = _configured_app(monkeypatch, tmp_path)
    # A correct final value must not allow a contradictory derivation to survive.
    raw_reply = (
        "错误中间推导标记：1000001 * 125 / 10000 = 12501.25，向下取整就能收费。\n"
        f"但最后我猜净到账为 {first_net} FEE 和 {second_net} FEE。"
    )
    observed = _install_assistant(monkeypatch, app_module, raw_reply=raw_reply, tool_result=_risk_result())
    question = (
        f"查 FEE 代币详情，mint: {MINT}。假设当前扩展参数是 "
        f"transfer_fee_basis_points=125、maximum_fee={maximum_fee}（原始单位）。"
        "第一笔毛额原始数量 1000001，第二笔毛额 2 FEE：分别算收费与净到账，"
        "说明精度、上取整和封顶。扩展参数只是我提供的假设，不要转账。"
    )
    storage = TradingStorage(str(tmp_path / "chat-runtime.db"), migrate_json=False)
    with TestClient(app_module.create_app(), base_url="http://localhost:5173") as client:
        answer = _request_and_check_history(client, storage, user_id=_login(client), question=question, stream=stream)
    reply = answer["reply"].replace(",", "")
    assert observed["calls"] == 1
    assert "错误中间推导标记" not in reply and "12501.25" not in reply and "最后我猜" not in reply
    assert first_net in reply and second_net in reply
    assert re.search(rf"(?<![0-9]){first_fee}(?![0-9])", reply)
    assert re.search(rf"(?<![0-9]){second_fee}(?![0-9])", reply)
    assert re.search(r"上取整|向上|ceil", reply)
    assert re.search(r"假设|你提供|你给", reply)
    assert re.search(r"未.{0,12}(?:核实|核验|读取|获取)|不是.{0,8}(?:实时|链上)", reply)
    assert str(maximum_fee) in reply


@pytest.mark.parametrize("stream", [False, True])
def test_missing_technical_check_score_is_added_from_real_schema_end_to_end(monkeypatch, tmp_path, stream):
    app_module = _configured_app(monkeypatch, tmp_path)
    result = _risk_result(verified=False)
    assert json.loads(result)["technical_check"]["score"] == 75
    raw_reply = "本轮代币仍未通过 verified 标记；增发与冻结权限已关闭。资料不能保证价格不跌。"
    observed = _install_assistant(monkeypatch, app_module, raw_reply=raw_reply, tool_result=result)
    storage = TradingStorage(str(tmp_path / "chat-runtime.db"), migrate_json=False)
    question = f"请只读核验 FEE，mint: {MINT}，解释技术检查分和缺失条件，不要下单。"
    with TestClient(app_module.create_app(), base_url="http://localhost:5173") as client:
        answer = _request_and_check_history(client, storage, user_id=_login(client), question=question, stream=stream)
    reply = answer["reply"]
    assert observed["calls"] == 1
    assert re.search(r"75\s*(?:/\s*100|分)", reply)
    assert "未通过" in reply and "增发" in reply and "冻结" in reply
    assert re.search(r"(?:分数|得分).{0,16}越高.{0,35}(?:检查|通过)", reply)
    assert re.search(r"(?:不是|不代表|不等于|不能).{0,24}(?:投资安全|收益|保证)", reply)
