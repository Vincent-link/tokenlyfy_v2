"""Persisted Noa user and wallet profile; field names are storage-compatible."""

from dataclasses import dataclass, field
from typing import Any, Dict, List


@dataclass
class UserProfile:
    """用户投研画像（含多链钱包连接与余额快照）"""

    user_id: str
    coins: List[str] = field(default_factory=list)  # 主要关注币种，如 ["BTC", "ETH"]
    timeframe: str = ""  # 短线/中线/长线
    risk_preference: str = ""  # 保守/中性/激进
    notes: str = ""  # 其他备注
    # 多链钱包：连接列表 + 余额快照（key: "chain_id:address", value: 摘要文本）
    wallet_connections: List[Dict[str, str]] = field(
        default_factory=list
    )  # [{"chain_id", "address"}, ...]
    wallet_balance_snapshot: Dict[str, str] = field(
        default_factory=dict
    )  # "chain_id:address" -> summary
    # 与 snapshot 同 key，值为仓位列表（来自 ChainBalance.positions 序列化）
    wallet_positions_snapshot: Dict[str, List[Dict[str, Any]]] = field(
        default_factory=dict
    )
    # 与 snapshot 同 key，值为代币行列表（名称、logo 等，供前端展示）
    wallet_tokens_snapshot: Dict[str, List[Dict[str, Any]]] = field(
        default_factory=dict
    )
    wallet_synced_at: str = ""  # ISO8601，最后同步时间

    def to_summary(self, max_len: int = 400) -> str:
        """生成可注入 prompt 的摘要"""
        parts = []
        if self.coins:
            parts.append(f"主要关注币种：{', '.join(self.coins)}")
        if self.timeframe:
            parts.append(f"偏好周期：{self.timeframe}")
        if self.risk_preference:
            parts.append(f"风险偏好：{self.risk_preference}")
        if self.notes:
            parts.append(f"备注：{self.notes}")
        if self.wallet_balance_snapshot:
            parts.append("多链钱包余额（最近同步）：")
            for k, summary in list(self.wallet_balance_snapshot.items())[:5]:
                parts.append(
                    f"  {k}: {summary[:200]}{'…' if len(summary) > 200 else ''}"
                )
            if self.wallet_synced_at:
                parts.append(f"  同步时间：{self.wallet_synced_at}")
        if not parts:
            return ""
        s = "；".join(parts)
        return s[:max_len] + "…" if len(s) > max_len else s

    def wallet_summary_only(self, max_entries: int = 10) -> str:
        """仅输出多链钱包余额摘要，供交易助手等使用"""
        if not self.wallet_balance_snapshot:
            return ""
        lines = ["用户已连接钱包余额（最近同步）："]
        for i, (key, summary) in enumerate(
            list(self.wallet_balance_snapshot.items())[:max_entries]
        ):
            lines.append(f"  {key}: {summary}")
        if self.wallet_synced_at:
            lines.append(f"  同步时间：{self.wallet_synced_at}")
        return "\n".join(lines)
