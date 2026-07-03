"""交易助手意图路由：规则分类 + chat/reason 模型选择（零额外 LLM 调用）。"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Literal, Optional

TradingIntentKind = Literal["tool_action", "simple_chat", "complex_analysis"]

_TOOL_TRIG = re.compile(
    r"余额|查账|查余额|账户|资产|持仓|组合|投资组合|portfolio|"
    r"兑换|换币|swap|交易|转账|发送|充值|deposit|"
    r"签名|确认兑换|预览|quote|建仓|构建|"
    r"有多少|还剩|"
    r"连接钱包|钱包地址|收款",
    re.I,
)
_COMPLEX_TRIG = re.compile(
    r"分析|策略|建议|该不该|是否该|值不值得|风险|"
    r"宏观|定投|抄底|追高|仓位|配置|分散|"
    r"比较|对比|为什么|怎么看待|怎么看|展望|"
    r"长期|短期|中线|止盈|止损|"
    r"利弊|优缺点|评估|研判",
    re.I,
)
_SIMPLE_TRIG = re.compile(
    r"^(你好|您好|hi|hello|hey|谢谢|感谢|再见|拜拜|"
    r"什么是\s*tokenlyfy|怎么用|如何使用|帮助|help)[\s!！?？。]*$",
    re.I,
)


@dataclass(frozen=True)
class TradingRoute:
    intent: TradingIntentKind
    model: str
    max_turns: int
    use_tools: bool
    tool_choice: str | dict


def intent_routing_enabled() -> bool:
    v = os.getenv("TRADING_INTENT_ROUTING", "1").lower()
    return v in ("1", "true", "yes")


def get_chat_model() -> str:
    return (
        os.getenv("LLM_MODEL_CHAT")
        or os.getenv("LLM_MODEL_ID")
        or "deepseek-chat"
    ).strip()


def get_reason_model() -> str:
    return (
        os.getenv("LLM_MODEL_REASON")
        or "deepseek-reasoner"
    ).strip()


def classify_trading_intent(message: str) -> TradingIntentKind:
    """规则意图分类，不调用 LLM。"""
    text = (message or "").strip()
    if not text:
        return "simple_chat"
    if _SIMPLE_TRIG.match(text):
        return "simple_chat"
    # 复杂分析优先于工具：避免「分析 SOL 该不该买」被代币名误判为查余额
    if _COMPLEX_TRIG.search(text):
        return "complex_analysis"
    if _TOOL_TRIG.search(text):
        return "tool_action"
    if len(text) >= 40:
        return "complex_analysis"
    return "tool_action"


def resolve_trading_route(
    message: str,
    *,
    enabled: Optional[bool] = None,
) -> TradingRoute:
    """根据意图返回模型与 tool-use 策略。"""
    if enabled is None:
        enabled = intent_routing_enabled()
    chat_model = get_chat_model()
    reason_model = get_reason_model()

    if not enabled:
        return TradingRoute(
            intent="tool_action",
            model=chat_model,
            max_turns=_default_max_turns(),
            use_tools=True,
            tool_choice="auto",
        )

    intent = classify_trading_intent(message)
    if intent == "simple_chat":
        return TradingRoute(
            intent=intent,
            model=chat_model,
            max_turns=2,
            use_tools=False,
            tool_choice="none",
        )
    if intent == "complex_analysis":
        return TradingRoute(
            intent=intent,
            model=reason_model,
            max_turns=1,
            use_tools=False,
            tool_choice="none",
        )
    return TradingRoute(
        intent="tool_action",
        model=chat_model,
        max_turns=_default_max_turns(),
        use_tools=True,
        tool_choice="auto",
    )


def _default_max_turns() -> int:
    try:
        return max(1, min(15, int(os.getenv("TRADING_MAX_TURNS", "10"))))
    except ValueError:
        return 10
