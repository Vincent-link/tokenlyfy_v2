"""Authority explanations must follow one exact mint's successful evidence."""
import hello_agents.api.follow_up_suggestions as _noa_api_follow_up_suggestions
import hello_agents.trading as _noa_trading

from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from hello_agents.trading.authority_policy import build_authority_evidence_reply


MINT = "94pjqVDwM5ekNvBj2SWCUHe1UsAM85gqwB5HrPyM19N7"
OTHER = "HvJp79izukU21DeWqKHCRYaE7PnAsHCKimNhiT9XGGLG"
QUESTION = (
    f"检查 AUTH 的合约权限，mint: {MINT}。当前结果能证明增发和冻结都关了吗？"
    "还能直接证明我这个 token account 没有普通 delegate 授权吗？"
    "若信息不够，告诉我该补哪类证据，不要替我撤销授权。"
)


def evidence(mint_disabled=False, freeze_disabled=False, verified=True):
    return [{"name": "inspect_solana_token_risk", "result": {
        "ok": True,
        "resolution": {"query": MINT, "method": "exact_mint", "candidate_count": 1},
        "token": {
            "mint": MINT, "symbol": "AUTH", "verified": verified,
            "mint_authority_disabled": mint_disabled,
            "freeze_authority_disabled": freeze_disabled,
        },
        "technical_check": {"score": 60, "warnings": ["仍保留增发权限", "仍保留冻结权限"]},
    }}]


@pytest.mark.parametrize("mint_value", [True, False, None])
@pytest.mark.parametrize("freeze_value", [True, False, None])
def test_disabled_flags_are_independent_and_null_is_unknown(mint_value, freeze_value):
    reply = build_authority_evidence_reply(QUESTION, evidence(mint_value, freeze_value))
    assert reply and MINT in reply
    for label, field, value in (
        ("增发", "mint_authority_disabled", mint_value),
        ("冻结", "freeze_authority_disabled", freeze_value),
    ):
        line = next(line for line in reply.splitlines() if f"`{field}=" in line)
        assert f"{field}={json.dumps(value)}" in line
        assert ({True: f"{label}权限已关闭", False: f"{label}权限仍保留", None: f"{label}权限状态未知"}[value]) in line
    assert "无法证明你当前有或没有普通 delegate 授权" in reply
    assert "没有撤销或恢复授权、创建交易、签名或广播" in reply


@pytest.mark.parametrize("verified", [True, False, None])
def test_verified_only_echoes_marker_without_defining_routing_or_safety(verified):
    reply = build_authority_evidence_reply(QUESTION, evidence(verified=verified))
    assert f"verified={json.dumps(verified)}" in reply
    assert "结果没有给出验证标准" in reply
    assert "不能据此推断可交易路由、权限已关闭或投资安全" in reply
    assert "列入可路由资产列表" not in reply


def test_unknown_verified_and_json_production_result_are_supported_without_inventing_metadata():
    rows = evidence()
    del rows[0]["result"]["token"]["verified"]
    rows[0]["result"] = json.dumps(rows[0]["result"], ensure_ascii=False)
    reply = build_authority_evidence_reply(QUESTION, rows)
    assert "verified=未提供" in reply
    assert "任意代币持有人都能执行" in reply  # explicit negative statement


def test_token_account_is_not_assumed_to_be_ata_or_already_queried():
    reply = build_authority_evidence_reply(QUESTION + "普通 token account 一定是 ATA 吗？", evidence())
    assert "不是所有 token account 都是 ATA" in reply
    assert "同一 mint 的多个 token account" in reply
    assert "钱包地址、mint 和 Token Program" in reply
    assert "不能据此推导出所有普通 token account" in reply
    assert "本轮没有该账户的 owner、delegate 和 delegatedAmount 数据" in reply
    assert "工具不支持账户字段时需明确说明" in reply


@pytest.mark.parametrize("question", [
    f"查询 mint: {MINT} 的当前价格",
    f"解释 mint: {MINT} 的增发和冻结权限",  # no account-delegate question
    f"请核验 mint: {MINT} 对应 token account 的 owner、delegate、delegatedAmount",  # account-only lookup
    "mint authority、freeze authority 与 delegate 能证明什么？",  # no exact mint
    QUESTION.replace(MINT, "AUTH"),
    QUESTION.replace(MINT, "1" * 33),  # decodes to 33 bytes
    QUESTION + f"同时检查另一个 mint: {OTHER}",
    QUESTION + "顺便查钱包余额",
    QUESTION + "请替我撤销授权",
    QUESTION + "请恢复授权",
    QUESTION + "请关闭权限",
    QUESTION + "请发起签名",
    QUESTION + "Revoke the delegate now",
    QUESTION + "不要撤销，但是请恢复授权",
    QUESTION + "不要撤销但请恢复授权",
])
def test_unrelated_multimint_or_effectful_request_falls_through(question):
    assert build_authority_evidence_reply(question, evidence()) is None


def test_english_evidence_question_and_explicit_negative_operation():
    question = f"Check mint authority and freeze authority for mint: {MINT}. Does this prove my account has no delegate? Do not revoke."
    assert build_authority_evidence_reply(question, evidence())


@pytest.mark.parametrize("field", ["mint_authority_disabled", "freeze_authority_disabled"])
@pytest.mark.parametrize("value", ["false", "true", 0, 1, {}, []])
def test_malformed_permission_values_are_not_truthy_or_falsy_inferred(field, value):
    rows = evidence()
    rows[0]["result"]["token"][field] = value
    assert build_authority_evidence_reply(QUESTION, rows) is None


@pytest.mark.parametrize("field", ["mint_authority_disabled", "freeze_authority_disabled"])
def test_missing_permission_fields_fall_through(field):
    rows = evidence()
    del rows[0]["result"]["token"][field]
    assert build_authority_evidence_reply(QUESTION, rows) is None


@pytest.mark.parametrize("change", [
    lambda row: row.update(status="error"),
    lambda row: row.update(status={"malformed": True}),
    lambda row: row.update(status="pending"),
    lambda row: row.update(ok=False),
    lambda row: row.update(error="query failed"),
    lambda row: row.update(name="compare_solana_tokens"),
    lambda row: row.update(result="not JSON"),
    lambda row: row["result"].update(ok=False),
    lambda row: row["result"].update(errors=["partial RPC failure"]),
    lambda row: row["result"].update(technical_check={"ok": False}),
    lambda row: row["result"].update(tokens=[{"mint": MINT}, {"mint": OTHER}]),
    lambda row: row["result"].update(candidates=[{"mint": MINT}]),
    lambda row: row["result"].update(token_account={"delegate": None}),
    lambda row: row["result"]["token"].update(mint=OTHER),
    lambda row: row["result"]["token"].update(delegate=None),
    lambda row: row["result"]["token"].update(verified="true"),
    lambda row: row["result"]["resolution"].update(query=OTHER),
    lambda row: row["result"]["resolution"].update(method="verified_exact_symbol"),
    lambda row: row["result"]["resolution"].update(candidate_count=2),
    lambda row: row["result"].pop("resolution"),
])
def test_failed_partial_ambiguous_or_wrong_identity_evidence_is_not_used(change):
    rows = evidence()
    change(rows[0])
    assert build_authority_evidence_reply(QUESTION, rows) is None


def test_failed_typed_result_and_multiple_tools_do_not_get_hidden():
    class FailedResult(str):
        status = "error"
    rows = evidence()
    rows[0]["result"] = FailedResult(json.dumps(rows[0]["result"]))
    assert build_authority_evidence_reply(QUESTION, rows) is None
    for extra in (evidence(), [{"name": "get_balance", "result": "错误：RPC 失败"}]):
        assert build_authority_evidence_reply(QUESTION, evidence() + extra) is None
    assert build_authority_evidence_reply(QUESTION, []) is None
    assert build_authority_evidence_reply(QUESTION, None) is None


def test_read_only_recovery_action_keeps_exact_mint_and_does_not_loop_mint_template():
    from hello_agents.api.follow_up_suggestions import build_follow_up_candidates
    rows = evidence()
    original = deepcopy(rows)
    reply = build_authority_evidence_reply(QUESTION, rows)
    actions = build_follow_up_candidates(
        user_message=QUESTION, assistant_reply=reply, intent_name="token_detail",
        asset_refs=[{"symbol": "AUTH", "mint": MINT, "source": "inspect_solana_token_risk", "evidence_origin": "current_turn"}],
    )
    action = next(action for action in actions if action["id"] == f"delegate_evidence:{MINT}")
    assert MINT in action["message"]
    assert "缺账户地址时先向我索取" in action["message"]
    assert "工具不支持时说明，严格只读" in action["message"]
    assert build_authority_evidence_reply(action["message"], rows) is None
    assert rows == original


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("evidence_state", [
    "success", "failed", "partial", "wrong_mint", "missing_permissions", "multiple_tokens",
])
def test_real_chat_endpoint_authority_evidence_rewrites_only_supported_answers(
    monkeypatch, tmp_path, stream, evidence_state,
):
    from fastapi.testclient import TestClient

    from hello_agents.api.trading_storage import TradingStorage
    from hello_agents.trading.intent import IntentResult
    from tests.api.test_chat_runtime_guards import _configured_app, _login

    app_module = _configured_app(monkeypatch, tmp_path)
    monkeypatch.setenv("FOLLOW_UP_LLM_ENABLED", "0")
    monkeypatch.setattr(
        _noa_trading, "classify_trading_intent",
        lambda *_args, **_kwargs: IntentResult(
            "token_detail", "complex", True, 1.0, "frozen authority evidence", "rules",
        ),
    )
    rows = evidence()
    payload = rows[0]["result"]
    if evidence_state == "failed":
        payload.update(ok=False, error="RPC unavailable")
    elif evidence_state == "partial":
        payload.update(errors=["partial RPC failure"])
    elif evidence_state == "wrong_mint":
        payload["token"]["mint"] = OTHER
    elif evidence_state == "missing_permissions":
        del payload["token"]["freeze_authority_disabled"]
    elif evidence_state == "multiple_tokens":
        payload["tokens"] = [{"mint": MINT}, {"mint": OTHER}]
    # Production last_tool_results carry serialized JSON returned by the tool.
    rows[0]["result"] = json.dumps(payload, ensure_ascii=False)
    untouched = deepcopy(rows)
    bad_draft = (
        "UNVERIFIED_AUTHORITY_DRAFT：所有 token account 都是 ATA；"
        "verified 表示已列入可路由资产列表；你的账户已确认没有 delegate。"
    )
    fallback = "本轮权限证据不完整，暂不能确认账户级 delegate 状态，请先核对对应账户的数据。"
    draft = bad_draft if evidence_state == "success" else fallback
    expected = build_authority_evidence_reply(QUESTION, rows) if evidence_state == "success" else fallback
    calls = []

    class FrozenAuthorityAssistant:
        def __init__(self):
            self._agent = SimpleNamespace(system_prompt="", last_tool_results=deepcopy(rows))

        def run(self, messages, **_kwargs):
            calls.append(messages)
            return draft

        def run_stream(self, messages, *, on_token, on_tool_call, on_tool_result, **kwargs):
            on_tool_call("inspect_solana_token_risk")
            on_tool_result("inspect_solana_token_risk", rows[0]["result"])
            answer = self.run(messages, **kwargs)
            for offset in range(0, len(answer), 9):
                on_token(answer[offset:offset + 9])
            return answer

    monkeypatch.setattr(_noa_trading, "create_trading_assistant", lambda **_kwargs: FrozenAuthorityAssistant())
    planned_replies = []
    original_planner = _noa_api_follow_up_suggestions.plan_contextual_follow_up_actions

    async def record_planner(**kwargs):
        planned_replies.append(kwargs["assistant_reply"])
        return await original_planner(**kwargs)

    monkeypatch.setattr(_noa_api_follow_up_suggestions, "plan_contextual_follow_up_actions", record_planner)
    storage = TradingStorage(str(tmp_path / "chat-runtime.db"), migrate_json=False)
    with TestClient(app_module.create_app(), base_url="http://localhost:5173") as client:
        uid = _login(client)  # Local generated, unfunded signing identity; no chain access.
        response = client.post("/trading/chat/stream" if stream else "/trading/chat", json={
            "user_id": uid, "message": QUESTION,
        })
        assert response.status_code == 200
        events = [json.loads(line) for line in response.iter_lines() if line] if stream else []
        result = events[-1]["response"] if stream else response.json()
        assert result["ok"] is True
        assert len(calls) == 1
        assert result["reply"] == expected
        assert planned_replies == [expected]
        assert result["swap_intent"] is None
        assert "UNVERIFIED_AUTHORITY_DRAFT" not in response.text
        if evidence_state == "success":
            assert "无法证明你当前有或没有普通 delegate 授权" in result["reply"]
            assert "不是所有 token account 都是 ATA" in result["reply"]
            assert "不能据此推断可交易路由" in result["reply"]
        else:
            assert "该快照标记" not in result["reply"]
            assert "verified=" not in result["reply"]
        if stream:
            assert events[-1]["type"] == "done"
            assert "".join(event["delta"] for event in events if event["type"] == "answer_delta") == expected
            assert result["stream_mode"] == "provider_native"
        saved = storage.list_messages(result["session_id"])
        assert saved[-1]["role"] == "assistant"
        assert saved[-1]["content"] == expected
        assert saved[-1]["meta"]["quick_actions"] == result["quick_actions"]
        history = client.get(f'/chat/sessions/{result["session_id"]}', params={"user_id": uid}).json()
        assert history["messages"][-1]["content"] == expected
    assert rows == untouched
