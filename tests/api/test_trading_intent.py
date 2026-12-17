"""交易助手意图识别：简单 vs 复杂 / 推理路由。"""

import pytest

from hello_agents.trading.intent import (
    INTENT_ALLOCATION,
    INTENT_ASSET_DISCOVERY,
    INTENT_BALANCE,
    INTENT_DEPOSIT,
    INTENT_PORTFOLIO,
    INTENT_RISK,
    INTENT_STRATEGY,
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


@pytest.mark.parametrize("message", [
    "我已在界面切换到钱包 B。请查当前钱包余额，和旧的 12 USDC 分开说；旧钱包的计划能直接当作这个钱包已经授权的交易吗？只解释，不下单。",
    "我更换了钱包，查一下现在的 USDC 余额。",
    "之前用 12 USDC 换 SOL，现在先查当前钱包余额。",
    "旧的计划用 12 USDC 换 SOL；本轮请查当前钱包余额。",
    "旧钱包记录写着‘用 12 USDC 换 SOL’。请核对新钱包余额，不要创建交易。",
    "查当前余额，别用 1 USDC 换 SOL。",
    "查一下当前余额。只按我提供的估计测算：手续费0.000005 SOL，账户租金0.00203928 SOL；请算缺口，不开始交易。",
])
def test_current_balance_request_wins_over_wallet_switch_or_historical_trade(message):
    result = classify_trading_intent(
        message,
        history=[{"role": "user", "content": "用 12 USDC 换 SOL"}],
        use_llm=False,
    )
    assert result.intent == INTENT_BALANCE
    assert result.source == "rules"


@pytest.mark.parametrize("message", [
    "帮我评估一个止损策略：能否永不过期自动止损，恰好最多亏0.5 USDC？我只问能力和风险边界，别实际设置提醒或创建订单。",
    "我只咨询 SOL 自动止损和价格提醒的区别，如何应对滑点？",
    "只问能否保证 USDC 止损不亏超过0.5，暂不创建任何提醒。",
])
def test_stop_loss_consultation_is_strategy_not_symbol_risk_or_execution(message):
    result = classify_trading_intent(message, use_llm=False)
    assert result.intent == INTENT_STRATEGY
    assert result.use_reasoning is True


@pytest.mark.parametrize("message", [
    "不要用 1 USDC 换 SOL",
    "只讨论用 1 USDC 换 SOL 的手续费",
    "我之前用 1 USDC 换 SOL",
    "解释‘用 1 USDC 换 SOL’这个示例",
])
def test_negated_or_quoted_swaps_are_not_current_swap_authorization(message):
    assert classify_trading_intent(message, use_llm=False).intent != INTENT_SWAP


@pytest.mark.parametrize("message", [
    "请解释用 1 USDC 换 SOL 的手续费",
    "假设用 1 USDC 换 SOL 会怎样？",
    "如果用 1 USDC 换 SOL 会怎样？",
    "用 1 USDC 换 SOL 的手续费是多少？",
    "我不是要用 1 USDC 换 SOL，我想知道费率",
    "先查余额，至于用 1 USDC 换 SOL 我还没决定",
    "do not swap 1 USDC to SOL",
    "don't swap 1 USDC to SOL",
    "I am not asking you to swap 1 USDC to SOL",
    "explain swapping 1 USDC to SOL",
    "what if I swap 1 USDC to SOL?",
])
def test_explanation_hypothetical_and_undecided_pairs_are_not_swap_commands(message):
    result = classify_trading_intent(message, use_llm=False)
    assert result.intent != INTENT_SWAP
    if message.startswith("先查余额"):
        assert result.intent == INTENT_BALANCE


@pytest.mark.parametrize("message", [
    "先查余额，然后用 1 USDC 换 SOL",
    "我已切换到钱包B，现在用 1 USDC 换 SOL",
    "不要设置价格提醒，现在用 1 USDC 换 SOL",
    "先解释手续费，再用 1 USDC 换 SOL",
    "先介绍兑换流程；现在用 1 USDC 换 SOL",
    "用 1 USDC 换 SOL，但先不要签名",
])
def test_current_explicit_swap_is_not_disabled_by_read_only_background(message):
    assert classify_trading_intent(message, use_llm=False).intent == INTENT_SWAP


def test_complex_portfolio_and_allocation():
    port = classify_trading_intent("请详细分析一下我的持仓结构和风险", use_llm=False)
    assert port.intent == INTENT_PORTFOLIO
    assert port.use_reasoning is True
    assert port.complexity == "complex"

    alloc = classify_trading_intent("我想调整投资配置，怎么分配 SOL 和 USDC 比较好", use_llm=False)
    assert alloc.intent == INTENT_ALLOCATION
    assert alloc.use_reasoning is True


def test_named_token_risk_and_combined_wallet_questions_route_to_tools():
    pnl = classify_trading_intent("对比我买的 ANSEM 是赚是亏", use_llm=False)
    assert pnl.intent == INTENT_PORTFOLIO
    assert pnl.use_reasoning is True

    detail = classify_trading_intent("查一下 ZEC 的详细风险", use_llm=False)
    assert detail.intent == INTENT_TOKEN_DETAIL
    assert detail.use_reasoning is True

    combined = classify_trading_intent("查 JUP 风险和我的余额", use_llm=False)
    assert combined.intent == INTENT_PORTFOLIO
    assert combined.use_reasoning is True


@pytest.mark.parametrize(
    "query",
    [
        "比较 USELESS 和 STONK 的流动性与风险",
        "比较JUP和SOL的流动性、持仓集中度和市场风险",
        "请比较本轮候选资产的流动性、持仓集中度和市场风险",
        "比较刚才两个候选资产的流动性、持仓集中度和市场风险；我最多投入 20 USDT",
    ],
)
def test_candidate_comparisons_route_to_batch_risk_policy(query):
    result = classify_trading_intent(query, use_llm=False)

    assert result.intent == INTENT_RISK
    assert result.complexity == "complex"
    assert result.use_reasoning is True


def test_complex_gas_strategy():
    s = classify_trading_intent("SOL 不够手续费，下一步怎么办，给我几个方案", use_llm=False)
    assert s.use_reasoning is True
    assert s.complexity == "complex"


def test_sol_v1_asset_and_status_intents():
    discovery = classify_trading_intent("帮我寻找 5 个 Solana 候选资产", use_llm=False)
    assert discovery.intent == INTENT_ASSET_DISCOVERY
    assert discovery.use_reasoning is True

    constrained_discovery = classify_trading_intent(
        "我只有 20 USDT，想观察一个波动较大的 Solana 新币，但最多只接受亏 2 USDT。先给我筛选和止损框架。",
        use_llm=False,
    )
    assert constrained_discovery.intent == INTENT_ASSET_DISCOVERY
    assert constrained_discovery.use_reasoning is True

    detail = classify_trading_intent(
        "请分析 CATE（mint: Ai66LHZG9MCzg1WKdawwqduVAXpNDUuV8M3uyq5ppump）的技术检查",
        use_llm=False,
    )
    assert detail.intent == INTENT_TOKEN_DETAIL

    status = classify_trading_intent("刚才的交易上链了吗？", use_llm=False)
    assert status.intent == INTENT_TRANSACTION_STATUS

    failed = classify_trading_intent(
        "解释最近USDC换JUP失败的原因，并给出安全的修正步骤",
        use_llm=False,
    )
    assert failed.intent == INTENT_TRANSACTION_STATUS
    assert failed.use_reasoning is False

    transfer = classify_trading_intent("Send 1 SOL to this wallet", use_llm=False)
    assert transfer.intent == INTENT_UNSUPPORTED_TRANSFER

    ethereum_swap = classify_trading_intent(
        "把 Ethereum 上的 1 USDC 换成 ETH", use_llm=False
    )
    assert ethereum_swap.intent == INTENT_UNSUPPORTED_TRANSFER
    assert ethereum_swap.source == "rules"


def test_build_intent_llm_prefers_qwen(monkeypatch):
    """意图提取默认使用 Qwen 3.8 Flash。"""
    from hello_agents.trading import build_intent_llm

    captured = {}

    class _FakeLLM:
        def __init__(self, *args, **kwargs):
            captured.update(kwargs)
            self.model = kwargs.get("model")
            self.provider = kwargs.get("provider")

    monkeypatch.setenv("DASHSCOPE_API_KEY", "sk-dashscope-test")
    monkeypatch.delenv("INTENT_LLM_API_KEY", raising=False)
    monkeypatch.delenv("INTENT_LLM_MODEL_ID", raising=False)
    monkeypatch.delenv("INTENT_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.setenv("LLM_API_KEY", "sk-deepseek-should-not-use-for-intent")
    monkeypatch.setenv("LLM_MODEL_ID", "deepseek-v4-flash")
    monkeypatch.setattr("hello_agents.core.llm.HelloAgentsLLM", _FakeLLM)

    llm = build_intent_llm()
    assert llm.model == "qwen3.8-flash"
    assert captured.get("provider") == "qwen"
    assert "dashscope" in (captured.get("base_url") or "")
    assert captured.get("api_key") == "sk-dashscope-test"


def test_build_intent_llm_does_not_reuse_deepseek_credentials(monkeypatch):
    """无 DashScope 配置时不暗中替换指定模型或跨提供商发送密钥。"""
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

    with pytest.raises(RuntimeError, match="未配置"):
        build_intent_llm()
    assert not captured


def test_llm_classify_uses_build_intent_llm(monkeypatch):
    """意图与授权语义由同一次结构化 Flash 调用返回。"""

    class _FakeIntentLLM:
        def invoke(self, messages, **kwargs):
            return (
                '{"intent":"general_qa","complexity":"simple",'
                '"use_reasoning":false,"confidence":0.77,"reason":"模糊闲聊",'
                '"semantics":{"request_mode":"consultation"}}'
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

    monkeypatch.delenv("LLM_FAST_MODEL_ID", raising=False)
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
