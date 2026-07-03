"""交易助手对话气泡的快捷操作、充值卡片与交易卡片（与前端 Chat 对齐）。"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from hello_agents.trading.allocation import (
    allocation_system_append,
    infer_budget_from_message,
    is_allocation_context,
    pick_quick_actions,
)
from hello_agents.trading.allocation import (
    allocation_system_append,
    infer_budget_from_message,
    is_allocation_context,
    pick_quick_actions,
)
from hello_agents.trading.solana_cluster import get_cluster, is_devnet
from hello_agents.trading.solana_mints import resolve_mint, token_decimals
from hello_agents.trading.tools.transaction import TX_CARD_MARKER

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
            net = "Solana Devnet" if is_devnet() else "Solana"
            return {
                "address": addr,
                "chain_label": "Solana（SOL / SPL）",
                "network": net,
                "cluster": get_cluster(),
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
        "cluster": get_cluster(),
    }


def user_wants_deposit_card(user_message: str) -> bool:
    t = user_message.strip()
    if t in ("展示充值二维码", "✨ 展示充值二维码"):
        return True
    return bool(_DEPOSIT_TRIG.search(user_message))


def build_deposit_card_reply(profile: Any) -> str:
    """用户请求充值二维码时的固定话术（前端会自动渲染卡片，无需 LLM）。"""
    rows = list(getattr(profile, "wallet_connections", None) or []) if profile else []
    if not rows:
        return (
            "请先在页面右上角连接 Phantom 钱包，连接后再点击「展示充值二维码」，"
            "系统会在下方自动展示您的收款地址与扫码图。"
        )
    dep = pick_deposit_address(rows)
    if not dep:
        return "暂未读取到有效收款地址，请重新连接钱包后再试。"
    net = dep.get("network") or dep.get("chain_label") or "当前链"
    return (
        f"下方已为您展示 **{net}** 充值二维码与收款地址。\n\n"
        "请使用 Phantom 扫码，或复制地址后充值。"
        f"请仅通过 **{dep.get('chain_label', net)}** 网络转入；错链资产可能无法找回。"
    )


_SWAP_PREVIEW_TRIG = re.compile(
    r"兑换预览|预览已生成|确认兑换|卖出.*买入|将\s*[\d.]+\s*\w+\s*(?:兑换|换为|换成|→|->)",
    re.I | re.S,
)
_SELL_RE = re.compile(
    r"卖出[：:\s]*\*{0,2}\s*([\d.]+)\s*([A-Za-z][A-Za-z0-9]*)\s*\*{0,2}",
    re.I,
)
_BUY_RE = re.compile(
    r"买入[：:\s]*\*{0,2}\s*([A-Za-z][A-Za-z0-9]*)\s*\*{0,2}",
    re.I,
)
_ARROW_SWAP_RE = re.compile(
    r"([\d.]+)\s*([A-Za-z][A-Za-z0-9]*)\s*(?:→|->|兑换为|换为|换成|兑换)\s*([A-Za-z][A-Za-z0-9]*)",
    re.I,
)


def _parse_swap_symbols_from_reply(reply: str) -> Optional[tuple[str, str, str]]:
    """从助手正文解析 (amount, input_symbol, output_symbol)。"""
    plain = re.sub(r"\*+", "", reply)
    sell = _SELL_RE.search(plain)
    buy = _BUY_RE.search(plain)
    if sell and buy:
        return sell.group(1), sell.group(2).upper(), buy.group(1).upper()
    arrow = _ARROW_SWAP_RE.search(plain)
    if arrow:
        return arrow.group(1), arrow.group(2).upper(), arrow.group(3).upper()
    return None


def infer_swap_tx_card_from_reply(
    reply: str,
    profile: Any = None,
) -> Optional[Dict[str, Any]]:
    """当助手写了兑换预览但未附带 __TX_CARD__ 时，从正文推断交易卡片。"""
    if not reply or not _SWAP_PREVIEW_TRIG.search(reply):
        return None
    parsed = _parse_swap_symbols_from_reply(reply)
    if not parsed:
        return None
    amount, inp_sym, out_sym = parsed
    inp_mint = resolve_mint(inp_sym)
    out_mint = resolve_mint(out_sym)
    if not inp_mint or not out_mint:
        return None
    from_addr: Optional[str] = None
    rows = list(getattr(profile, "wallet_connections", None) or []) if profile else []
    dep = pick_deposit_address(rows) if rows else None
    if dep:
        from_addr = dep["address"]
    return {
        "type": "swap",
        "chain_id": "solana",
        "input_symbol": inp_sym,
        "output_symbol": out_sym,
        "input_mint": inp_mint,
        "output_mint": out_mint,
        "input_amount": amount,
        "input_decimals": token_decimals(inp_mint),
        "summary": f"将 {amount} {inp_sym} 兑换为 {out_sym}",
        "from_address": from_addr,
    }


def parse_tx_card_from_reply(reply: str) -> Tuple[str, Optional[Dict[str, Any]]]:
    """从助手回复中剥离 __TX_CARD__ JSON，返回 (展示用正文, 交易卡片)。"""
    if not reply or TX_CARD_MARKER not in reply:
        return reply, None
    head, _, tail = reply.partition(TX_CARD_MARKER)
    raw = tail.strip()
    try:
        card = json.loads(raw)
        if isinstance(card, dict) and card.get("type"):
            return head.rstrip(), card
    except json.JSONDecodeError:
        pass
    return reply, None


def compute_trading_chat_ui(
    profile: Any,
    user_message: str,
    *,
    assistant_reply: str = "",
) -> Dict[str, Any]:
    """返回 quick_actions、deposit_card（服务端已知地址，与画像绑定）。"""
    out: Dict[str, Any] = {"quick_actions": [], "deposit_card": None, "tx_card": None}
    rows = list(getattr(profile, "wallet_connections", None) or [])
    if not rows:
        return out
    out["quick_actions"] = pick_quick_actions(user_message, assistant_reply)
    if user_wants_deposit_card(user_message):
        dep = pick_deposit_address(rows)
        if dep:
            out["deposit_card"] = dep
    return out
