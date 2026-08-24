"""交易助手意图识别：简单 vs 复杂 / 推理路由。"""

from hello_agents.trading.intent import (
    INTENT_ALLOCATION,
    INTENT_ASSET_DISCOVERY,
    INTENT_BALANCE,
    INTENT_DEPOSIT,
    INTENT_PORTFOLIO,
    INTENT_SWAP,
    INTENT_TOKEN_DETAIL,
    INTENT_TRANSACTION_STATUS,
    INTENT_UNSUPPORTED_TRANSFER,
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


def test_sol_v1_asset_and_status_intents():
    discovery = classify_trading_intent("帮我寻找 5 个 Solana 候选资产", use_llm=False)
    assert discovery.intent == INTENT_ASSET_DISCOVERY
    assert discovery.use_reasoning is True

    detail = classify_trading_intent(
        "请分析 CATE（mint: Ai66LHZG9MCzg1WKdawwqduVAXpNDUuV8M3uyq5ppump）的技术检查",
        use_llm=False,
    )
    assert detail.intent == INTENT_TOKEN_DETAIL

    status = classify_trading_intent("刚才的交易上链了吗？", use_llm=False)
    assert status.intent == INTENT_TRANSACTION_STATUS

    transfer = classify_trading_intent("Send 1 SOL to this wallet", use_llm=False)
    assert transfer.intent == INTENT_UNSUPPORTED_TRANSFER


def test_build_intent_llm_prefers_qwen(monkeypatch):
    """有 DashScope 密钥时意图 LLM 走 qwen-turbo，不占用 DeepSeek 主模型。"""
    from hello_agents.trading import build_intent_llm

    captured = {}

    class _FakeLLM:
        def __init__(self, *args, **kwargs):
            captured.update(kwargs)
            self.model = kwargs.get("model")
            self.provider = kwargs.get("provider")

    monkeypatch.setenv("DASHSCOPE_API_KEY", "sk-dashscope-test")
    monkeypatch.delenv("INTENT_LLM_API_KEY", raising=False)
    monkeypatch.setenv("INTENT_LLM_MODEL_ID", "qwen-turbo")
    monkeypatch.setenv("LLM_API_KEY", "sk-deepseek-should-not-use-for-intent")
    monkeypatch.setenv("LLM_MODEL_ID", "deepseek-v4-flash")
    monkeypatch.setattr("hello_agents.core.llm.HelloAgentsLLM", _FakeLLM)

    llm = build_intent_llm()
    assert llm.model == "qwen-turbo"
    assert captured.get("provider") == "qwen"
    assert "dashscope" in (captured.get("base_url") or "")
    assert captured.get("api_key") == "sk-dashscope-test"


def test_build_intent_llm_fallback_deepseek_flash(monkeypatch):
    """无 DashScope 时回退 DeepSeek flash，不打断聊天。"""
    from hello_agents.trading import build_intent_llm

    captured = {}

    class _FakeLLM:
        def __init__(self, *args, **kwargs):
            captured.update(kwargs)
            self.model = kwargs.get("model")

    monkeypatch.delenv("INTENT_LLM_API_KEY", raising=False)
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    monkeypatch.setenv("LLM_API_KEY", "sk-deepseek-fallback")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("LLM_MODEL_ID", "deepseek-v4-flash")
    monkeypatch.setattr("hello_agents.core.llm.HelloAgentsLLM", _FakeLLM)

    llm = build_intent_llm()
    assert llm.model == "deepseek-v4-flash"
    assert captured.get("provider") == "deepseek"
    assert captured.get("api_key") == "sk-deepseek-fallback"


def test_llm_classify_uses_build_intent_llm(monkeypatch):
    """模糊意图走 build_intent_llm，失败时仍可规则/启发式兜底。"""

    class _FakeIntentLLM:
        def invoke(self, messages):
            return (
                '{"intent":"general_qa","complexity":"simple",'
                '"use_reasoning":false,"confidence":0.77,"reason":"模糊闲聊"}'
            )

    monkeypatch.setenv("TRADING_INTENT_LLM", "1")
    monkeypatch.setattr(
        "hello_agents.trading.config.build_intent_llm",
        lambda: _FakeIntentLLM(),
    )

    res = classify_trading_intent("嗯那啥随便问问", use_llm=True)
    assert res.source == "llm"
    assert res.use_reasoning is False
    assert res.confidence == 0.77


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
