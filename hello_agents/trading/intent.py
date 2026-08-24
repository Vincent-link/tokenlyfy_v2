"""交易助手意图识别：规则快路径 + 轻量 Qwen（回退 DeepSeek flash）。

正式回复模型由 build_trading_llm 按 use_reasoning 选择 flash / pro；
本模块的 LLM 路径仅用于模糊意图分类，不调用推理模型。
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# 意图类别
INTENT_GREETING = "greeting"
INTENT_BALANCE = "balance_query"
INTENT_DEPOSIT = "deposit"
INTENT_SWAP = "swap"
INTENT_QUOTE = "quote"
INTENT_ASSET_DISCOVERY = "asset_discovery"
INTENT_TOKEN_DETAIL = "token_detail"
INTENT_TRANSACTION_STATUS = "transaction_status"
INTENT_UNSUPPORTED_TRANSFER = "unsupported_transfer"
INTENT_PORTFOLIO = "portfolio_analysis"
INTENT_ALLOCATION = "allocation_advice"
INTENT_RISK = "risk_research"
INTENT_STRATEGY = "strategy_planning"
INTENT_GENERAL = "general_qa"

COMPLEX_INTENTS = frozenset(
    {
        INTENT_PORTFOLIO,
        INTENT_ALLOCATION,
        INTENT_RISK,
        INTENT_STRATEGY,
        INTENT_ASSET_DISCOVERY,
        INTENT_TOKEN_DETAIL,
    }
)

_GREETING = re.compile(r"^(你好|您好|hi|hello|hey|在吗|早上好|晚安)[\s!！。.~～]*$", re.I)
_BALANCE = re.compile(
    r"(余额|查一下.*钱|有多少\s*(sol|usdc|钱)|balance|asset\s*summary|钱包.*多少)",
    re.I,
)
_DEPOSIT = re.compile(r"(充值|二维码|收款地址|怎么充|如何充|deposit|top\s*up)", re.I)
_SWAP = re.compile(
    r"(换|兑换|兑成|买|购买|买入|buy|swap|exchange).{0,24}(sol|usdc|usdt|jup)|"
    r"(sol|usdc|usdt|jup).{0,24}(换|兑换|兑成|买|购买|买入|buy|swap)",
    re.I,
)
_QUOTE = re.compile(r"(报价|询价|price\s*quote|quote|预计到账|价格影响)", re.I)
_DISCOVERY = re.compile(r"(发现|寻找|筛选|推荐).{0,18}(候选|资产|代币|token|币)|(热门|趋势).{0,10}(资产|代币|token|币)", re.I)
_TOKEN_DETAIL = re.compile(r"(mint\s*[:：]|合约权限|技术检查|token\s*detail|代币详情|这个币)", re.I)
_TX_STATUS = re.compile(r"(交易状态|交易进度|是否到账|上链了吗|确认了吗|transaction\s*status)", re.I)
_TRANSFER = re.compile(r"(发送|转账|转给|send|transfer).{0,20}(sol|usdc|usdt|jup|钱包|地址)", re.I)
_PORTFOLIO = re.compile(
    r"(持仓|组合|portfolio|仓位结构|资产分布|我的币|分析.*(钱包|资产|持仓))",
    re.I,
)
_ALLOCATION = re.compile(
    r"(配置|分配|仓位建议|怎么配|调仓|再平衡|diversif|allocation|投多少|比例)",
    re.I,
)
_RISK = re.compile(
    r"(风险|值不值得|能不能买|抄底|高估|低估|会不会归零|靠谱吗|骗局|rug|安全吗)",
    re.I,
)
_STRATEGY = re.compile(
    r"(策略|计划|下一步怎么|长期|短期|gas|手续费|补充\s*sol|怎么处理|怎么办|方案)",
    re.I,
)
_COMPLEX_HINT = re.compile(
    r"(为什么|如何|怎么|对比|权衡|利弊|详细|深入|分析|评估|建议|规划|如果|假如|多步)",
    re.I,
)


@dataclass
class IntentResult:
    intent: str
    complexity: str  # "simple" | "complex"
    use_reasoning: bool
    confidence: float
    reason: str
    source: str  # rules | llm | fallback

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _rule_classify(message: str) -> Optional[IntentResult]:
    text = (message or "").strip()
    if not text:
        return IntentResult(
            intent=INTENT_GENERAL,
            complexity="simple",
            use_reasoning=False,
            confidence=0.4,
            reason="空消息",
            source="rules",
        )
    if _GREETING.match(text):
        return IntentResult(
            INTENT_GREETING, "simple", False, 0.95, "寒暄问候", "rules"
        )
    if _DEPOSIT.search(text) and len(text) < 40:
        return IntentResult(
            INTENT_DEPOSIT, "simple", False, 0.9, "充值/收款", "rules"
        )
    if _TX_STATUS.search(text):
        return IntentResult(
            INTENT_TRANSACTION_STATUS, "simple", False, 0.9, "查询交易状态", "rules"
        )
    if _TRANSFER.search(text):
        return IntentResult(
            INTENT_UNSUPPORTED_TRANSFER, "simple", False, 0.9, "首版暂不支持转账", "rules"
        )
    if _DISCOVERY.search(text):
        return IntentResult(
            INTENT_ASSET_DISCOVERY, "complex", True, 0.9, "发现候选资产", "rules"
        )
    if _TOKEN_DETAIL.search(text):
        return IntentResult(
            INTENT_TOKEN_DETAIL, "complex", True, 0.88, "具体资产技术与市场风险", "rules"
        )
    # 明确金额的兑换 → 简单执行意图
    if (
        _SWAP.search(text)
        and re.search(r"\d+(?:\.\d+)?", text)
        and not _RISK.search(text)
        and len(text) < 80
    ):
        return IntentResult(
            INTENT_SWAP, "simple", False, 0.88, "明确兑换指令", "rules"
        )
    if _BALANCE.search(text) and not _COMPLEX_HINT.search(text) and len(text) < 60:
        return IntentResult(
            INTENT_BALANCE, "simple", False, 0.85, "余额查询", "rules"
        )
    if _QUOTE.search(text):
        return IntentResult(
            INTENT_QUOTE, "simple", False, 0.84, "查询交易报价", "rules"
        )

    # 高置信复杂类
    if _ALLOCATION.search(text):
        return IntentResult(
            INTENT_ALLOCATION, "complex", True, 0.86, "资产配置/调仓建议", "rules"
        )
    if _PORTFOLIO.search(text) and (
        _COMPLEX_HINT.search(text) or "分析" in text or len(text) > 16
    ):
        return IntentResult(
            INTENT_PORTFOLIO, "complex", True, 0.85, "持仓/组合分析", "rules"
        )
    if _RISK.search(text) and (_COMPLEX_HINT.search(text) or len(text) > 20):
        return IntentResult(
            INTENT_RISK, "complex", True, 0.84, "风险/买卖研判", "rules"
        )
    if _STRATEGY.search(text) and (_COMPLEX_HINT.search(text) or len(text) > 18):
        return IntentResult(
            INTENT_STRATEGY, "complex", True, 0.8, "策略/多路径规划", "rules"
        )
    return None


def _llm_classify(message: str, history: Optional[List[Dict[str, str]]] = None) -> Optional[IntentResult]:
    if os.getenv("TRADING_INTENT_LLM", "1").lower() in ("0", "false", "no"):
        return None
    try:
        from hello_agents.trading.config import build_intent_llm

        hist = ""
        for row in (history or [])[-3:]:
            role = str(row.get("role") or "")
            content = str(row.get("content") or "").strip()[:200]
            if role and content:
                hist += f"{role}: {content}\n"
        prompt = f"""判断用户交易助手问题的意图与复杂度。只输出 JSON 对象，不要其它文字。
字段：
- intent: greeting|balance_query|deposit|swap|quote|asset_discovery|token_detail|transaction_status|unsupported_transfer|portfolio_analysis|allocation_advice|risk_research|strategy_planning|general_qa
- complexity: simple|complex
- use_reasoning: true/false（complex 分析/规划/权衡类应为 true；查余额、充值、明确兑换指令为 false）
- confidence: 0~1
- reason: 短中文理由

规则：需要多步推理、持仓诊断、配置建议、风险研判、Gas/资金路径权衡 → complex + use_reasoning=true。
单步工具操作（查余额、展示充值、带明确金额的兑换）→ simple。

近期对话：
{hist or "(无)"}

用户问题：
{(message or "").strip()[:800]}
"""
        # 轻量 Qwen（或回退 DeepSeek flash）；正式回复仍由 build_trading_llm 选 flash/pro
        llm = build_intent_llm()
        payload = [{"role": "user", "content": prompt}]
        try:
            raw = (llm.invoke(payload, response_format={"type": "json_object"}) or "").strip()
        except Exception:
            raw = (llm.invoke(payload) or "").strip()
        if not raw:
            raw = (llm.invoke(payload) or "").strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\s*", "", raw)
            raw = re.sub(r"\s*```$", "", raw)
        m = re.search(r"\{[\s\S]*\}", raw)
        data = json.loads(m.group(0) if m else raw)
        intent = str(data.get("intent") or INTENT_GENERAL).strip()
        allowed = {
            INTENT_GREETING, INTENT_BALANCE, INTENT_DEPOSIT, INTENT_SWAP, INTENT_QUOTE,
            INTENT_ASSET_DISCOVERY, INTENT_TOKEN_DETAIL, INTENT_TRANSACTION_STATUS,
            INTENT_UNSUPPORTED_TRANSFER, INTENT_PORTFOLIO, INTENT_ALLOCATION,
            INTENT_RISK, INTENT_STRATEGY, INTENT_GENERAL,
        }
        if intent not in allowed:
            intent = INTENT_GENERAL
        complexity = str(data.get("complexity") or "simple").strip().lower()
        if complexity not in ("simple", "complex"):
            complexity = "complex" if intent in COMPLEX_INTENTS else "simple"
        use_reasoning = bool(data.get("use_reasoning"))
        if complexity == "complex":
            use_reasoning = True
        conf = float(data.get("confidence") or 0.7)
        reason = str(data.get("reason") or "LLM 意图识别").strip()[:80]
        return IntentResult(
            intent=intent,
            complexity=complexity,
            use_reasoning=use_reasoning,
            confidence=max(0.0, min(1.0, conf)),
            reason=reason or "LLM 意图识别",
            source="llm",
        )
    except Exception as e:
        logger.warning("intent LLM classify failed: %s", e)
        return None


def classify_trading_intent(
    message: str,
    *,
    history: Optional[List[Dict[str, str]]] = None,
    use_llm: bool = True,
) -> IntentResult:
    """
    对用户消息做意图识别。
    先规则快路径，模糊时可选 LLM；最终决定是否 use_reasoning。
    """
    ruled = _rule_classify(message)
    if ruled and ruled.confidence >= 0.82:
        return ruled

    if use_llm:
        llm_res = _llm_classify(message, history=history)
        if llm_res:
            return llm_res

    if ruled:
        return ruled

    # 启发式兜底：长问句 / 多问号 / 分析词 → 复杂
    text = (message or "").strip()
    if len(text) >= 40 or _COMPLEX_HINT.search(text) or text.count("？") + text.count("?") >= 2:
        return IntentResult(
            INTENT_GENERAL,
            "complex",
            True,
            0.55,
            "较长或分析型问题，默认走推理",
            "fallback",
        )
    return IntentResult(
        INTENT_GENERAL,
        "simple",
        False,
        0.5,
        "默认简单路径",
        "fallback",
    )
