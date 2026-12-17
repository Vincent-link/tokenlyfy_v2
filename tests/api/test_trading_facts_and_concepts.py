"""Concept routing and source-scoped protocol fact registry tests."""

from __future__ import annotations

from datetime import date
import json

import pytest

from hello_agents.trading.fact_registry import (
    DEFAULT_REGISTRY_PATH,
    FactRegistryError,
    build_system_fact_context,
    find_relevant_facts,
    load_fact_registry,
    markdown_citation,
)
from hello_agents.trading.intent import (
    INTENT_BALANCE,
    INTENT_CONCEPT,
    INTENT_TOKEN_DETAIL,
    INTENT_TRANSACTION_STATUS,
    INTENT_UNSUPPORTED_TRANSFER,
    classify_trading_intent,
    is_conceptual_question,
)
from hello_agents.trading.prompts import TRADING_SYSTEM_PROMPT


@pytest.mark.parametrize(
    "question",
    [
        "How does safe token approval flow actually work when markets get noisy?",
        "Given safe token approval flow, should I act now or wait for one more confirmation?",
        "Between safe token approval flow and revoke stale approvals regularly, which one has clearer risk boundaries?",
        "Which needs more active management, a wallet popup permission or safe token approval flow?",
        "What is the difference between processed, confirmed and finalized?",
        "How do Solana base fee and priority fee work?",
        "What does Jupiter quote price impact mean?",
        "Solana 的 processed、confirmed、finalized 有什么区别？",
        "Token delegate 授权机制是什么？",
        "Token-2022 永久委托和普通委托有什么区别？",
        "Solana 手续费怎么算？",
        "Solana 网络费由谁支付？",
        "Jupiter quote 里的 price impact 是什么意思？",
        "解释 Jupiter ExactIn 和 ExactOut 的区别",
    ],
)
def test_protocol_education_questions_take_deterministic_no_tool_intent(question):
    assert is_conceptual_question(question) is True
    result = classify_trading_intent(question, use_llm=False)
    assert result.intent == INTENT_CONCEPT
    assert result.source == "rules"
    assert result.confidence >= 0.95
    assert result.complexity == "simple"
    assert result.use_reasoning is False
    assert "无需实时链上数据" in result.reason


def test_concept_classifier_failure_does_not_fall_back_to_text_rules(monkeypatch):
    calls = []
    def unavailable_model():
        calls.append(True)
        raise RuntimeError("synthetic classifier outage")

    monkeypatch.setenv("TRADING_INTENT_LLM", "1")
    monkeypatch.setattr("hello_agents.trading.config.build_intent_llm", unavailable_model)
    result = classify_trading_intent(
        "How does safe token approval flow actually work?", use_llm=True
    )
    assert calls == [True]
    assert result.intent == "general_qa"
    assert result.source == "fallback"
    assert result.semantics["request_mode"] == "consultation"
    assert result.semantics["swap"] is None


@pytest.mark.parametrize(
    ("question", "expected_intent"),
    [
        ("为什么我的交易失败了？", INTENT_TRANSACTION_STATUS),
        ("解释最近 USDC 换 JUP 失败的原因", INTENT_TRANSACTION_STATUS),
        ("查我的最新钱包余额", INTENT_BALANCE),
        ("查一下 ZEC 的详细风险", INTENT_TOKEN_DETAIL),
        ("查一下 SAFE token 的技术检查", INTENT_TOKEN_DETAIL),
        ("把 Ethereum 上的 1 USDC 换成 ETH", INTENT_UNSUPPORTED_TRANSFER),
    ],
)
def test_live_or_asset_specific_questions_do_not_take_concept_route(
    question, expected_intent
):
    assert is_conceptual_question(question) is False
    result = classify_trading_intent(question, use_llm=False)
    assert result.intent == expected_intent


@pytest.mark.parametrize(
    "question",
    [
        "为什么我的交易 confirmed 以后还没到账？",
        "What is the current confirmation status of this transaction?",
        "解释这笔交易签名 4ReKprwf3WdLHRrzp4ctPWNBsQDPL3VZz3MmoZfcGJMJ 的状态",
    ],
)
def test_concrete_transaction_context_is_excluded_from_static_facts(question):
    assert is_conceptual_question(question) is False


def test_checked_in_registry_is_versioned_and_official():
    registry = load_fact_registry()
    assert registry.schema_version == 1
    assert registry.content_version == "2026.12.12-v3"
    assert registry.generated_at == date(2026, 12, 12)
    assert len(registry.facts) >= 6
    assert len({fact.id for fact in registry.facts}) == len(registry.facts)

    for fact in registry.facts:
        assert fact.scope
        assert fact.qualifiers_zh
        assert fact.source.url.startswith("https://")
        assert fact.source.verified_at <= registry.generated_at
        assert fact.source.product_version
        assert fact.source.lifecycle in {"current", "legacy", "deprecated"}


@pytest.mark.parametrize(
    ("query", "expected_id"),
    [
        ("safe token approval flow", "solana.token.delegate"),
        ("Token-2022 permanent delegate", "solana.token.permanent_delegate"),
        ("processed confirmed finalized", "solana.confirmation.levels"),
        ("Solana priority fee", "solana.transaction.fees"),
        ("Jupiter quote route plan", "jupiter.metis-v1.quote-semantics"),
        ("Jupiter platformFeeBps", "jupiter.metis-v1.integrator-fees"),
    ],
)
def test_registry_finds_relevant_protocol_fact_without_an_llm(query, expected_id):
    found = find_relevant_facts(query)
    assert found
    assert found[0].id == expected_id


def test_registry_does_not_guess_unreviewed_or_token_specific_facts():
    assert find_relevant_facts("ZEC 明天会涨多少") == ()
    assert find_relevant_facts("SAFE token 的价格风险") == ()


def test_reference_validation_is_scope_and_freshness_aware():
    registry = load_fact_registry()
    current = registry.validate_reference(
        "solana.token.delegate",
        scope="solana/token-program",
        as_of=date(2026, 9, 7),
    )
    assert current.valid is True
    assert current.status == "current"

    wrong_scope = registry.validate_reference(
        "solana.token.delegate",
        scope="ethereum/erc20",
        as_of=date(2026, 9, 7),
    )
    assert wrong_scope.valid is False
    assert wrong_scope.status == "scope_mismatch"
    assert "不能用于 ethereum/erc20" in wrong_scope.warning

    stale = registry.validate_reference(
        "solana.transaction.fees",
        as_of=date(2027, 4, 1),
    )
    assert stale.valid is False
    assert stale.status == "stale"
    assert "需要重新核验" in stale.warning

    legacy = registry.validate_reference(
        "jupiter.metis-v1.quote-semantics",
        scope="jupiter/metis-swap-api-v1/quote",
        as_of=date(2026, 9, 7),
    )
    assert legacy.valid is True
    assert legacy.status == "legacy"
    assert "Metis Swap API v1" in legacy.warning

    missing = registry.validate_reference("not.a.real.fact")
    assert missing.valid is False
    assert missing.status == "missing"


def test_markdown_citation_uses_canonical_official_source():
    fact = load_fact_registry().get("solana.confirmation.levels")
    assert fact is not None
    citation = markdown_citation(fact)
    assert citation == (
        "[Transaction Confirmation & Expiration | Solana]"
        "(https://solana.com/developers/cookbook/transactions/confirmation)"
    )


def test_system_prompt_includes_fact_version_scope_sources_and_no_tool_contract():
    context = build_system_fact_context()
    assert "官方事实注册表 2026.12.12-v3" in context
    assert "scope: solana/token-program" in context
    assert "source: https://solana.com/docs/core/fees/fee-structure" in context
    assert "jupiter/metis-swap-api-v1/quote" in context
    assert "legacy" in context
    assert "不得调用余额、资产发现、代币风险或交易工具" in context
    assert "固定确认秒数" in context
    assert "事实闭集" in context
    assert "绝对不可逆" in context

    assert context in TRADING_SYSTEM_PROMPT
    assert "普通描述词（例如英文 safe、token、risk）" in TRADING_SYSTEM_PROMPT
    assert "问题只是在询问协议机制、术语或安全流程" in TRADING_SYSTEM_PROMPT
    assert "概念回答不要生成余额查询" in TRADING_SYSTEM_PROMPT
    assert "至少核对 confirmed 且 status.err 为 null" in TRADING_SYSTEM_PROMPT

    expired_context = build_system_fact_context(as_of=date(2027, 6, 1))
    assert "[solana.token.delegate]" not in expired_context
    assert "[solana.transaction.fees]" not in expired_context


def _write_registry_variant(tmp_path, mutate):
    payload = json.loads(DEFAULT_REGISTRY_PATH.read_text(encoding="utf-8"))
    mutate(payload)
    path = tmp_path / "facts.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("mutate", "error_text"),
    [
        (lambda payload: payload.update(content_version="latest"), "YYYY.MM.DD-vN"),
        (
            lambda payload: payload["facts"][0]["source"].update(
                url="http://example.com/untrusted"
            ),
            "官方 HTTPS",
        ),
        (
            lambda payload: payload["facts"].append(dict(payload["facts"][0])),
            "重复 id",
        ),
        (
            lambda payload: payload["facts"][0]["source"].update(
                verified_at="2099-01-01"
            ),
            "不能晚于",
        ),
    ],
)
def test_registry_validation_fails_closed_for_unsafe_metadata(
    tmp_path, mutate, error_text
):
    path = _write_registry_variant(tmp_path, mutate)
    with pytest.raises(FactRegistryError, match=error_text):
        load_fact_registry(path)


def test_concept_mismatch_fallback_protects_non_protocol_prompts():
    from hello_agents.api.services.chat_shortcuts import resolve_concept_intent_fallback
    from hello_agents.trading.intent import INTENT_GENERAL, INTENT_RISK, IntentResult

    def fake_concept() -> IntentResult:
        return IntentResult(
            INTENT_CONCEPT,
            "simple",
            False,
            0.9,
            "flash concept",
            "llm",
        )

    # 1. Verified official protocol facts remain INTENT_CONCEPT.
    verified = resolve_concept_intent_fallback(
        "Solana 的 processed、confirmed、finalized 有什么区别？",
        fake_concept(),
    )
    assert verified.intent == INTENT_CONCEPT

    # 2. Genuine uncovered protocol mechanism query still fails closed as INTENT_CONCEPT.
    uncovered_protocol = resolve_concept_intent_fallback(
        "Solana 区块哈希是什么机制？",
        fake_concept(),
    )
    assert is_conceptual_question("Solana 区块哈希是什么机制？") is True
    assert find_relevant_facts("Solana 区块哈希是什么机制？") == ()
    assert uncovered_protocol.intent == INTENT_CONCEPT

    # 3. Token comparison mislabeled as concept_explanation -> risk_research (complex/reasoning).
    compare = resolve_concept_intent_fallback("帮我比较两个代币", fake_concept())
    assert compare.intent == INTENT_RISK
    assert compare.complexity == "complex"
    assert compare.use_reasoning is True

    # 4. General product/trading prompts mislabeled as concept_explanation -> general_qa.
    for prompt in ("技术检查分高就安全吗？", "小额兑换会不会不划算？"):
        rerouted = resolve_concept_intent_fallback(prompt, fake_concept())
        assert rerouted.intent == INTENT_GENERAL
        assert rerouted.complexity == "simple"
        assert rerouted.use_reasoning is False
