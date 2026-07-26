"""交易助手意图识别：简单 vs 复杂 / 推理路由。"""

from hello_agents.trading.intent import (
    INTENT_ALLOCATION,
    INTENT_BALANCE,
    INTENT_DEPOSIT,
    INTENT_PORTFOLIO,
    INTENT_SWAP,
    classify_trading_intent,
)


def test_simple_balance_and_deposit():
    bal = classify_trading_intent("查一下我的余额", use_llm=False)
    assert bal.intent == INTENT_BALANCE
    assert bal.use_reasoning is False
    assert bal.complexity == "simple"

    dep = classify_trading_intent("展示充值二维码", use_llm=False)
    assert dep.intent == INTENT_DEPOSIT
    assert dep.use_reasoning is False


def test_simple_swap_with_amount():
    swap = classify_trading_intent("用 0.05 SOL 换 USDC", use_llm=False)
    assert swap.intent == INTENT_SWAP
    assert swap.use_reasoning is False


def test_complex_portfolio_and_allocation():
    port = classify_trading_intent("请详细分析一下我的持仓结构和风险", use_llm=False)
    assert port.intent == INTENT_PORTFOLIO
    assert port.use_reasoning is True
    assert port.complexity == "complex"

    alloc = classify_trading_intent("我想调整投资配置，怎么分配 SOL 和 USDC 比较好", use_llm=False)
    assert alloc.intent == INTENT_ALLOCATION
    assert alloc.use_reasoning is True


def test_complex_gas_strategy():
    s = classify_trading_intent("SOL 不够手续费，下一步怎么办，给我几个方案", use_llm=False)
    assert s.use_reasoning is True
    assert s.complexity == "complex"


def test_create_assistant_routing(monkeypatch):
    from hello_agents.trading import build_trading_llm, create_trading_assistant

    class _FakeLLM:
        def __init__(self, *args, **kwargs):
            self.model = kwargs.get("model") or (args[0] if args else None)
            self.temperature = kwargs.get("temperature")

    monkeypatch.setenv("LLM_MODEL_ID", "fast-model")
    monkeypatch.setenv("LLM_REASONING_MODEL_ID", "reason-model")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://example.com/v1")
    monkeypatch.setattr("hello_agents.core.llm.HelloAgentsLLM", _FakeLLM)

    fast = build_trading_llm(use_reasoning=False)
    slow = build_trading_llm(use_reasoning=True)
    assert fast.model == "fast-model"
    assert slow.model == "reason-model"

    agent = create_trading_assistant(llm=_FakeLLM(model="reason-model"), use_reasoning=True)
    assert "复杂分析模式" in (agent._agent.system_prompt or "")
