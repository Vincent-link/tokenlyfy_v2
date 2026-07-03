"""链上资产配置建议：结构化输出模板与快捷按钮（Elsa 风格 Phase A）。"""

from __future__ import annotations

import re
from typing import Any, Dict, List

# 用户消息或助手回复命中配置场景时展示的快捷按钮
ALLOCATION_QUICK_ACTIONS: List[Dict[str, str]] = [
    {"id": "view_allocation", "label": "查看推荐分配"},
    {"id": "build_solana", "label": "使用 Solana 构建"},
    {"id": "stable_only", "label": "只要稳定币"},
    {"id": "more_aggressive", "label": "更激进配置"},
]

DEFAULT_QUICK_ACTIONS: List[Dict[str, str]] = [
    {"id": "deposit_qr", "label": "✨ 展示充值二维码"},
    {"id": "adjust_amount", "label": "✨ 调整投资金额"},
    {"id": "portfolio", "label": "✨ 查看投资组合"},
]

# 快捷按钮对应的用户 follow-up 文案（前端点击时发送）
QUICK_ACTION_USER_MESSAGES: Dict[str, str] = {
    "view_allocation": "请用表格列出推荐分配比例（含各档位名称与美元金额），并简要说明含义。",
    "build_solana": (
        "请按当前推荐分配，给出在 Solana 上的具体建仓步骤（先留 gas 与稳定币缓冲，再配置主仓）。"
        "若适合单笔示范，可调用 preview_tx 生成一笔 SOL→USDC 或 USDC→目标币的兑换预览。"
    ),
    "stable_only": "请把配置方案改为「只要稳定币（USDC）」，重新给出分配比例、风险说明与操作步骤。",
    "more_aggressive": (
        "请给出更激进的链上资产配置方案（提高中小盘/主题敞口），"
        "用表格列出比例，并明确额外波动与回撤风险。"
    ),
    "adjust_amount": "我想调整投资金额，请根据我说明的新金额重新给出分配建议。",
}

_ALLOCATION_TRIG = re.compile(
    r"配置|分配|投资组合|仓位|定投|建仓|构建组合|"
    r"\d+\s*美?元|美元等值|适合配置|怎么配|资产推荐|"
    r"更激进|稳定币|推荐分配|风险偏|"
    r"大盘|中盘|小盘|meme|DEGEN",
    re.I,
)

_ALLOCATION_REPLY_MARKERS = re.compile(
    r"分配比例|推荐分配|风险[/／]时长|操作建议|免责声明|"
    r"稳定币|主仓|大盘|中盘|小盘|止损",
    re.I,
)


def is_allocation_context(user_message: str) -> bool:
    """用户是否在问资产配置 / 组合建议。"""
    t = (user_message or "").strip()
    if not t:
        return False
    if t in QUICK_ACTION_USER_MESSAGES.values():
        return True
    for msg in QUICK_ACTION_USER_MESSAGES.values():
        if t == msg or t.startswith(msg[:20]):
            return True
    return bool(_ALLOCATION_TRIG.search(t))


def looks_like_allocation_reply(reply: str) -> bool:
    """助手回复是否已是结构化配置建议（用于挂上配置类快捷按钮）。"""
    if not reply or len(reply) < 80:
        return False
    hits = len(_ALLOCATION_REPLY_MARKERS.findall(reply))
    return hits >= 2 or ("|" in reply and "分配" in reply)


def allocation_system_append(budget_hint: str = "") -> str:
    """注入交易助手 system 的补充段：强制 Elsa 式结构化输出。"""
    budget_line = ""
    if budget_hint:
        budget_line = f"\n- 用户预算参考：{budget_hint}（若未明确金额，可结合持仓总市值估算并说明假设）。"
    return f"""【资产配置建议格式 — 必须遵守】
当用户询问「如何配置」「分配比例」「N 美元买什么」或点击配置类快捷按钮时，按以下 Markdown 结构回复（章节标题保持一致）：{budget_line}

1. **分配摘要**（表格）
   | 档位 | 比例 | 方向（Solana 示例） | 金额（USD） |
   |------|------|---------------------|-------------|
   默认平衡型参考：大盘/主仓（SOL 或 BTC 叙事）约 50%；中盘/主题约 30%；稳定币（USDC）约 10%；小盘/投机约 10%。
   须根据用户金额换算美元数；若持仓已存在，说明「新增资金」与「存量调整」的区别。

2. **风险/时长说明**
   - 保守：提高 USDC 比例，降低小盘敞口。
   - 激进：提高中盘/主题比例，波动更大。
   - 短期（<6 月）与长期（>1 年）的差异各写一句。

3. **操作建议（步骤）**
   1. 确认风险偏好与目标金额。
   2. 默认链为 **Solana**（与当前 Phantom 钱包一致）；说明应用内可在投资组合页查看持仓。
   3. 执行顺序：保留 SOL 作 gas → 稳定币缓冲 → 再配置主仓/主题；非稳定币可提示用户自设止损纪律（不构成投资建议）。
   4. 若用户要求「构建」且金额明确，可对**单笔**示范调用 preview_tx（swap），由前端展示确认兑换卡片；不要声称已自动下单。

4. **免责声明**（简短）
   内容为 AI 生成的链上操作参考，不构成投资建议；请自行确认网络、代币合约与金额后再签名。

- 回复末尾不要重复列出快捷按钮名称（界面会自动展示）。
- 结合 system 中已有余额/持仓摘要，避免编造用户没有的资产。"""


def infer_budget_from_message(message: str) -> str:
    m = re.search(r"(\d+(?:\.\d+)?)\s*美?元", message or "", re.I)
    if m:
        return f"约 {m.group(1)} 美元"
    m2 = re.search(r"\$\s*(\d+(?:\.\d+)?)", message or "")
    if m2:
        return f"约 {m2.group(1)} 美元"
    return ""


def pick_quick_actions(user_message: str, assistant_reply: str = "") -> List[Dict[str, str]]:
    """根据对话上下文选择快捷按钮组。"""
    if is_allocation_context(user_message) or looks_like_allocation_reply(assistant_reply):
        return list(ALLOCATION_QUICK_ACTIONS)
    return list(DEFAULT_QUICK_ACTIONS)
