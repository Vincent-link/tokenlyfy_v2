"""多链余额统一数据类型"""

from __future__ import annotations

from enum import Enum
from typing import List, Dict, Any, Optional

from pydantic import BaseModel, Field


def mask_wallet_address(address: str) -> str:
    """Return a non-reversible display label without exposing a full wallet address."""
    value = (address or "").strip()
    if len(value) < 16:
        return "已连接钱包"
    return f"{value[:4]}…{value[-4:]}"


class ChainId(str, Enum):
    """链标识：CAIP-2 风格（eip155:chain_id）或 solana"""
    SOLANA = "solana"
    ETHEREUM = "eip155:1"
    BSC = "eip155:56"
    POLYGON = "eip155:137"


# 兼容前端/API 的字符串形式
CHAIN_ID_TO_STR: Dict[ChainId, str] = {
    ChainId.SOLANA: "solana",
    ChainId.ETHEREUM: "eip155:1",
    ChainId.BSC: "eip155:56",
    ChainId.POLYGON: "eip155:137",
}


def parse_chain_id(s: str) -> ChainId | None:
    """从字符串解析 ChainId，不支持则返回 None"""
    try:
        return ChainId(s)
    except ValueError:
        return None


class NativeBalance(BaseModel):
    """原生代币余额（如 SOL、ETH、BNB、MATIC）"""
    symbol: str = Field(description="符号，如 SOL, ETH")
    amount_raw: str = Field(description="原始整数/字符串，最小单位")
    amount_human: str = Field(description="人类可读数量")
    decimals: int = Field(default=18, description="精度")
    usd_estimate: Optional[str] = Field(
        default=None, description="可选美元估值字符串，如 0.51"
    )
    logo_uri: Optional[str] = Field(default=None, description="展示用图标 URL")


class TokenBalance(BaseModel):
    """ERC20/SPL 等代币余额"""
    mint: str = Field(description="合约/铸件地址")
    symbol: str = Field(default="", description="符号，可能为空")
    name: str = Field(default="", description="名称，可能为空")
    decimals: int = Field(default=18)
    amount_raw: str = Field(description="原始数量")
    amount_human: str = Field(description="人类可读数量")
    usd_estimate: Optional[str] = Field(
        default=None, description="可选美元估值字符串"
    )
    logo_uri: Optional[str] = Field(default=None, description="展示用图标 URL")


class PortfolioPosition(BaseModel):
    """链上仓位（原生质押、流动性质押等）"""
    kind: str = Field(default="staking", description="staking | liquid | other")
    account_address: str = Field(
        default="", description="仓位账户地址；原生质押时为 stake account"
    )
    title: str = Field(default="SOL", description="主标题符号")
    subtitle: str = Field(default="", description="副标题，如 Solana · 质押")
    amount_raw: str = Field(default="", description="最小单位数量")
    amount_human: str = Field(default="", description="人类可读数量")
    decimals: int = Field(default=9)
    usd_estimate: Optional[str] = Field(default=None, description="美元估值")
    apy_percent: Optional[str] = Field(default=None, description="年化收益率，如 5.57")
    status: str = Field(default="", description="active / Inactive 等")
    account_balance_raw: str = Field(
        default="", description="仓位账户总 lamports；Inactive 时用于展示可提取余额"
    )
    delegated_amount_raw: str = Field(default="", description="委托记录数量，不等于当前有效质押或账户总余额")
    rent_reserve_raw: str = Field(default="", description="账户租金储备 lamports")
    status_is_estimated: bool = Field(default=False, description="状态仅由 epoch 推断，操作前需模拟核实")
    staker_authority: str = Field(default="", description="原生质押的 staker authority")
    withdrawer_authority: str = Field(default="", description="原生质押的 withdrawer authority")
    can_deactivate: bool = Field(default=False, description="当前钱包是否有解除质押权限")
    can_withdraw: bool = Field(default=False, description="当前钱包是否有提取权限")


class ChainBalance(BaseModel):
    """单链下某地址的余额快照"""
    chain_id: ChainId
    address: str
    native: NativeBalance
    tokens: List[TokenBalance] = Field(default_factory=list)
    positions: List[PortfolioPosition] = Field(
        default_factory=list, description="质押等仓位（当前主要为 Solana）"
    )
    fetched_at: str = Field(default="", description="ISO8601 或空")

    def to_summary(self, max_tokens: int = 40) -> str:
        """简短摘要，供 Agent/前端展示"""
        lines = [
            f"[{self.chain_id.value}] {mask_wallet_address(self.address)}",
        ]
        nat = f"  原生: {self.native.amount_human} {self.native.symbol}"
        if self.native.usd_estimate:
            nat += f"  (~${self.native.usd_estimate})"
        lines.append(nat)
        for t in self.tokens[:max_tokens]:
            label = (t.symbol or "").strip()
            if not label:
                label = t.mint[:8] + "…" if len(t.mint) > 8 else t.mint
            row = f"  - {t.amount_human} {label}"
            if t.usd_estimate:
                row += f"  (~${t.usd_estimate})"
            lines.append(row)
        if len(self.tokens) > max_tokens:
            lines.append(f"  ... 共 {len(self.tokens)} 种代币")
        if self.positions:
            lines.append("  仓位:")
            for pos in self.positions:
                row = f"  · {pos.title} {pos.amount_human} SOL"
                if pos.usd_estimate:
                    row += f"  (~${pos.usd_estimate})"
                apy_s = pos.apy_percent if pos.apy_percent else "—"
                row += f"  APY {apy_s}"
                if pos.status:
                    row += f"  {pos.status}"
                if pos.subtitle:
                    row += f"  [{pos.subtitle}]"
                lines.append(row)
        return "\n".join(lines)


class Connection(BaseModel):
    """单条链+地址连接"""
    chain_id: ChainId
    address: str


class AggregatedBalance(BaseModel):
    """多链多地址聚合结果"""
    connections: List[Connection] = Field(default_factory=list)
    by_chain: Dict[str, ChainBalance] = Field(default_factory=dict)
    errors: List[str] = Field(default_factory=list)

    def to_summary(self) -> str:
        """多链摘要"""
        parts = []
        for conn in self.connections:
            key = f"{conn.chain_id.value}:{conn.address}"
            bal = self.by_chain.get(key)
            if bal:
                parts.append(bal.to_summary())
            else:
                parts.append(
                    f"[{conn.chain_id.value}] {mask_wallet_address(conn.address)}: "
                    "未获取到余额"
                )
        if self.errors:
            parts.append("错误: " + "; ".join(self.errors[:5]))
        return "\n\n".join(parts) if parts else "无连接"
