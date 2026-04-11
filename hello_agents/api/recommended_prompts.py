"""首页/交易助手推荐问题（可后续改为 DB 或配置）"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

# id, text, category, chains(None=任意), balance_relevant
_RAW: List[Dict[str, Any]] = [
    {
        "id": "portfolio_overview",
        "text": "根据我当前连接的钱包，简要分析持仓与风险",
        "category": "portfolio",
        "chains": None,
        "balance_relevant": True,
    },
    {
        "id": "small_buy",
        "text": "我有约 100 美元等值资产，适合配置哪些链上资产？",
        "category": "strategy",
        "chains": None,
        "balance_relevant": True,
    },
    {
        "id": "gas_tips",
        "text": "当前链上转账 gas 大概多少？如何省 gas？",
        "category": "education",
        "chains": None,
        "balance_relevant": False,
    },
    {
        "id": "balance_check",
        "text": "查一下我在已连接链上的余额摘要",
        "category": "tools",
        "chains": None,
        "balance_relevant": True,
    },
    {
        "id": "preview_swap",
        "text": "我想把部分原生币换成稳定币，需要注意什么？仅给步骤与风险提示，不代签",
        "category": "trading",
        "chains": None,
        "balance_relevant": True,
    },
]


def _balance_looks_small(summary: str) -> bool:
    """极简启发式：余额摘要像「几乎无资产」时视为小额，用于隐藏「100 美元配置」类推荐。"""
    s = (summary or "").strip().lower()
    if not s:
        return True
    if "0.00" in s or s == "0" or "无余额" in s or "无资产" in s or "0 sol" in s or "0 eth" in s:
        return True
    return False


def get_recommended_prompts(
    *,
    connected: Optional[bool] = None,
    balance_summary: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """未传 connected 时返回全部；connected=False 时隐藏依赖钱包的条目。
    已连接且 balance_summary 显示余额极低时，隐藏「约 100 美元配置」类问题。
    """
    out: List[Dict[str, Any]] = []
    for p in _RAW:
        if connected is False and p.get("balance_relevant"):
            continue
        if (
            connected is True
            and balance_summary is not None
            and p.get("id") == "small_buy"
            and _balance_looks_small(balance_summary)
        ):
            continue
        out.append(dict(p))
    return out
