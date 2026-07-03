"""意图路由单元测试"""

from hello_agents.trading.intent_router import classify_trading_intent, resolve_trading_route


def test_classify_tool_action():
    assert classify_trading_intent("查一下我的 SOL 余额") == "tool_action"
    assert classify_trading_intent("把 1 JUP 兑换成 USDC") == "tool_action"


def test_classify_simple_chat():
    assert classify_trading_intent("你好") == "simple_chat"
    assert classify_trading_intent("谢谢！") == "simple_chat"


def test_classify_complex_analysis():
    assert classify_trading_intent("帮我分析一下现在该不该定投 SOL") == "complex_analysis"
    assert classify_trading_intent("从风险和宏观角度对比 SOL 与 ETH 的仓位配置策略") == "complex_analysis"


def test_resolve_route_models():
    tool = resolve_trading_route("查余额", enabled=True)
    assert tool.intent == "tool_action"
    assert tool.use_tools is True
    assert "chat" in tool.model

    complex_route = resolve_trading_route("帮我分析该不该抄底", enabled=True)
    assert complex_route.intent == "complex_analysis"
    assert complex_route.use_tools is False
    assert "reason" in complex_route.model

    simple = resolve_trading_route("你好", enabled=True)
    assert simple.intent == "simple_chat"
    assert simple.use_tools is False
