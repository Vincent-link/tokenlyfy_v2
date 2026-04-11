"""交易助手对话气泡的快捷操作与充值卡片（与前端 Chat 对齐）。"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

_DEPOSIT_TRIG = re.compile(
    r"充值|二维码|收款|deposit|top\s*up|add\s*funds|展示\s*充值|怎么\s*充|如何\s*充",
    re.I,
)


def _chain_label(chain_id: str) -> str:
    c = (chain_id or "").lower()
    if "solana" in c or c == "solana":
        return "Solana（SOL / SPL）"
    if "eip155:1" in c or c.endswith(":1"):
        return "Ethereum"
    if ":56" in c:
        return "BSC"
    if ":137" in c:
        return "Polygon"
    return "EVM"


def _network_short(chain_id: str) -> str:
    lab = _chain_label(chain_id)
    return lab.split("（")[0] if "（" in lab else lab


def pick_deposit_address(connections: List[Dict[str, Any]]) -> Optional[Dict[str, str]]:
    """从已绑定连接中选收款地址：优先 Solana。"""
    if not connections:
        return None
    for row in connections:
        if not isinstance(row, dict):
            continue
        cid = str(row.get("chain_id", "")).strip()
        addr = str(row.get("address", "")).strip()
        if addr and ("solana" in cid.lower() or cid == "solana"):
            return {
                "address": addr,
                "chain_label": "Solana（SOL / SPL）",
                "network": "Solana",
            }
    row = connections[0]
    if not isinstance(row, dict):
        return None
    addr = str(row.get("address", "")).strip()
    cid = str(row.get("chain_id", "")).strip()
    if not addr:
        return None
    cl = _chain_label(cid)
    return {
        "address": addr,
        "chain_label": cl,
        "network": _network_short(cid),
    }


def user_wants_deposit_card(user_message: str) -> bool:
    t = user_message.strip()
    if t in ("展示充值二维码", "✨ 展示充值二维码"):
        return True
    return bool(_DEPOSIT_TRIG.search(user_message))


def compute_trading_chat_ui(profile: Any, user_message: str) -> Dict[str, Any]:
    """返回 quick_actions、deposit_card（服务端已知地址，与画像绑定）。"""
    out: Dict[str, Any] = {"quick_actions": [], "deposit_card": None}
    rows = list(getattr(profile, "wallet_connections", None) or [])
    if not rows:
        return out
    out["quick_actions"] = [
        {"id": "deposit_qr", "label": "✨ 展示充值二维码"},
        {"id": "adjust_amount", "label": "✨ 调整投资金额"},
        {"id": "portfolio", "label": "✨ 查看投资组合"},
    ]
    if user_wants_deposit_card(user_message):
        dep = pick_deposit_address(rows)
        if dep:
            out["deposit_card"] = dep
    return out
