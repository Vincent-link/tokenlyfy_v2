"""Read-only CoinGecko Onchain pre-trade execution audit tool for the trading Agent.

Never creates, signs, or broadcasts transactions. All execution-quality metrics
and risk verdicts are computed deterministically before reaching the LLM.
"""

from __future__ import annotations

import asyncio
import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List

from hello_agents.coingecko import (
    CoinGeckoError,
    CoinGeckoOnchainClient,
    audit_execution_quality,
    build_thin_pool_trap_replay,
)
from hello_agents.coingecko.execution_audit import SOL_MINT
from hello_agents.tools.base import Tool, ToolParameter

_MINT_RE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")


def _run_async(coro: Any) -> Any:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


class AuditSolanaExecutionQualityTool(Tool):
    """Deterministic CoinGecko Onchain pre-trade liquidity, volatility & risk audit."""

    def __init__(self, client: CoinGeckoOnchainClient | None = None) -> None:
        super().__init__(
            name="audit_solana_execution_quality",
            description=(
                "使用 CoinGecko Solana Onchain API 审计长尾代币的交易前执行质量与风险："
                "检查池子深度占比、24h OHLCV 已实现波动率与最大回撤、买卖失衡、池龄、"
                "持仓集中度与安全权限，返回确定性 pass/caution/block 结论和建议滑点。"
                "只读工具，绝不构造或签署任何交易。"
            ),
            expandable=False,
        )
        self._injected_client = client

    def get_parameters(self) -> List[ToolParameter]:
        return [
            ToolParameter(
                name="output_mint",
                type="string",
                description="要审计的目标 Solana 代币 mint 地址（Base58，32–44 字符）",
                required=True,
            ),
            ToolParameter(
                name="amount",
                type="string",
                description="计划支付的输入代币数量（十进制，例如 '2' 表示 2 SOL）",
                required=False,
                default="2",
            ),
            ToolParameter(
                name="input_mint",
                type="string",
                description="支付代币 mint 地址，默认原生 SOL",
                required=False,
                default=SOL_MINT,
            ),
            ToolParameter(
                name="scenario",
                type="string",
                description="可选离线压力演示场景：thin_pool_trap",
                required=False,
            ),
        ]

    def run(self, parameters: Dict[str, Any]) -> str:
        scenario = str(parameters.get("scenario") or "").strip().lower()
        amount_ui = str(parameters.get("amount") or "2").strip()
        if scenario == "thin_pool_trap":
            audit = build_thin_pool_trap_replay(amount_ui=amount_ui)
            return json.dumps(audit.model_dump(mode="json"), ensure_ascii=False)

        output_mint = str(parameters.get("output_mint") or "").strip()
        input_mint = str(parameters.get("input_mint") or SOL_MINT).strip()
        if not _MINT_RE.match(output_mint) or not _MINT_RE.match(input_mint):
            return json.dumps(
                {
                    "ok": False,
                    "code": "INVALID_MINT",
                    "error": "input_mint and output_mint must be valid Solana Base58 mint addresses.",
                },
                ensure_ascii=False,
            )
        try:
            amount_dec = Decimal(amount_ui)
            if not amount_dec.is_finite() or amount_dec <= 0:
                raise ValueError("non-positive amount")
        except (InvalidOperation, ValueError):
            return json.dumps(
                {
                    "ok": False,
                    "code": "INVALID_AMOUNT",
                    "error": "amount must be a positive decimal number.",
                },
                ensure_ascii=False,
            )

        async def _execute() -> Dict[str, Any]:
            client = self._injected_client or CoinGeckoOnchainClient()
            owns_client = self._injected_client is None
            try:
                token, pools, security, ohlcv = await client.fetch_solana_market_bundle(
                    output_mint
                )
                input_token = await client.fetch_token(input_mint)
                amount_atomic = str(int(amount_dec * (Decimal(10) ** input_token.decimals)))
                audit = audit_execution_quality(
                    input_mint=input_mint,
                    output_mint=output_mint,
                    amount_ui=amount_ui,
                    amount_atomic=amount_atomic,
                    input_price_usd=input_token.price_usd,
                    token=token,
                    pools=pools,
                    security=security,
                    ohlcv_24h=ohlcv,
                    source_mode=client.source_mode,
                )
                return audit.model_dump(mode="json")
            finally:
                if owns_client:
                    await client.aclose()

        try:
            result = _run_async(_execute())
            return json.dumps(result, ensure_ascii=False)
        except CoinGeckoError as exc:
            return json.dumps(
                {"ok": False, "code": exc.code, "error": str(exc)},
                ensure_ascii=False,
            )
