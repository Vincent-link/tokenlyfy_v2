"""Read-only Solana asset intelligence tools for the trading Agent.

These tools never create, sign or broadcast a transaction.  Their output is
normalised and scored by deterministic code before it reaches the LLM.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, List

import httpx

from hello_agents.solana_trading import (
    JupiterClient,
    SolanaToken,
    assess_token_risk,
)
from hello_agents.tools.base import Tool, ToolParameter


class _SolanaAssetTool(Tool):
    def __init__(self, *, name: str, description: str) -> None:
        super().__init__(name=name, description=description, expandable=False)
        self._jupiter = JupiterClient()

    def _get(self, path: str, params: Dict[str, Any] | None = None) -> Any:
        try:
            retries = max(0, min(int(os.getenv("JUPITER_READ_RETRIES", "2")), 4))
        except ValueError:
            retries = 2
        attempts = retries + 1
        last_error = "网络错误"
        for attempt in range(attempts):
            try:
                response = httpx.get(
                    f"{self._jupiter.tokens_base_url}/{path.lstrip('/')}",
                    params=params,
                    headers=self._jupiter.headers,
                    timeout=self._jupiter.timeout_seconds,
                )
                if response.status_code == 429 or response.status_code >= 500:
                    last_error = f"HTTP {response.status_code}"
                    if attempt + 1 < attempts:
                        time.sleep(0.25 * (2**attempt))
                        continue
                response.raise_for_status()
                return response.json()
            except httpx.HTTPStatusError as exc:
                raise RuntimeError(
                    f"Jupiter Tokens V2 请求失败（HTTP {exc.response.status_code}）"
                ) from exc
            except (httpx.TransportError, ValueError) as exc:
                # 不把请求 URL 或 header 写给模型，避免供应商凭据进入回答。
                last_error = type(exc).__name__
                if attempt + 1 < attempts:
                    time.sleep(0.25 * (2**attempt))
        raise RuntimeError(
            f"Jupiter Tokens V2 暂时不可用（连续 {attempts} 次请求失败：{last_error}）"
        )


class DiscoverSolanaAssetsTool(_SolanaAssetTool):
    def __init__(self) -> None:
        super().__init__(
            name="discover_solana_assets",
            description=(
                "按 Jupiter 自然交易分、交易量或趋势发现 Solana 候选资产。"
                "只返回通过确定性链上技术门槛的候选，不代表投资低风险或收益承诺。"
            ),
        )

    def get_parameters(self) -> List[ToolParameter]:
        return [
            ToolParameter(
                name="category",
                type="string",
                description="toporganicscore、toptraded 或 toptrending",
                required=False,
                default="toporganicscore",
            ),
            ToolParameter(
                name="interval",
                type="string",
                description="5m、1h、6h 或 24h",
                required=False,
                default="1h",
            ),
            ToolParameter(
                name="limit",
                type="integer",
                description="返回候选数量，1 到 10",
                required=False,
                default=5,
            ),
        ]

    def run(self, parameters: Dict[str, Any]) -> str:
        category = str(parameters.get("category") or "toporganicscore").lower()
        interval = str(parameters.get("interval") or "1h").lower()
        if category not in {"toporganicscore", "toptraded", "toptrending"}:
            return "错误：category 仅支持 toporganicscore/toptraded/toptrending"
        if interval not in {"5m", "1h", "6h", "24h"}:
            return "错误：interval 仅支持 5m/1h/6h/24h"
        limit = max(1, min(int(parameters.get("limit") or 5), 10))
        rows = self._get(f"{category}/{interval}", {"limit": max(20, limit * 4)})
        candidates = []
        for raw in rows if isinstance(rows, list) else []:
            if not isinstance(raw, dict):
                continue
            try:
                token = SolanaToken.from_jupiter(raw)
            except (TypeError, ValueError):
                continue
            risk = assess_token_risk(token)
            if not risk.eligible_for_discovery:
                continue
            candidates.append(
                {
                    "mint": token.mint,
                    "symbol": token.symbol,
                    "name": token.name,
                    "price_usd": token.price_usd,
                    "liquidity_usd": token.liquidity_usd,
                    "holder_count": token.holder_count,
                    "organic_score": token.organic_score,
                    "technical_check_score": risk.score,
                    "reasons": risk.reasons[:3],
                }
            )
            if len(candidates) >= limit:
                break
        return json.dumps(
            {
                "disclaimer": "技术检查分不代表市场风险、投资质量、上涨概率或收益承诺",
                "candidates": candidates,
            },
            ensure_ascii=False,
        )


class InspectSolanaTokenRiskTool(_SolanaAssetTool):
    def __init__(self) -> None:
        super().__init__(
            name="inspect_solana_token_risk",
            description="按 mint 查询 Solana token 元数据，并返回不可由 LLM 修改的链上技术检查与告警；该结果不等同于投资风险评级。",
        )

    def get_parameters(self) -> List[ToolParameter]:
        return [
            ToolParameter(
                name="mint",
                type="string",
                description="Solana token mint 地址",
                required=True,
            )
        ]

    def run(self, parameters: Dict[str, Any]) -> str:
        mint = str(parameters.get("mint") or "").strip()
        if not 32 <= len(mint) <= 44:
            return "错误：mint 地址格式无效"
        rows = self._get("search", {"query": mint})
        raw = next(
            (row for row in rows if isinstance(row, dict) and str(row.get("id")) == mint),
            None,
        ) if isinstance(rows, list) else None
        if not raw:
            return "错误：Jupiter Tokens V2 未找到该 mint"
        token = SolanaToken.from_jupiter(raw)
        risk = assess_token_risk(token)
        return json.dumps(
            {
                "token": token.model_dump(mode="json"),
                "technical_check": risk.model_dump(mode="json"),
            },
            ensure_ascii=False,
        )


class CompareSolanaTokensTool(_SolanaAssetTool):
    def __init__(self) -> None:
        super().__init__(
            name="compare_solana_tokens",
            description="按 2 到 5 个 mint 比较流动性、持有人、自然交易分和链上技术检查；不输出投资低风险或自动买入决定。",
        )

    def get_parameters(self) -> List[ToolParameter]:
        return [
            ToolParameter(
                name="mints",
                type="string",
                description="2 到 5 个 mint，以英文逗号分隔",
                required=True,
            )
        ]

    def run(self, parameters: Dict[str, Any]) -> str:
        mints = [part.strip() for part in str(parameters.get("mints") or "").split(",") if part.strip()]
        if not 2 <= len(mints) <= 5 or any(not 32 <= len(mint) <= 44 for mint in mints):
            return "错误：请提供 2 到 5 个有效 mint，以英文逗号分隔"
        rows = self._get("search", {"query": ",".join(mints)})
        result = []
        for raw in rows if isinstance(rows, list) else []:
            if not isinstance(raw, dict):
                continue
            token = SolanaToken.from_jupiter(raw)
            risk = assess_token_risk(token)
            result.append(
                {
                    "mint": token.mint,
                    "symbol": token.symbol,
                    "liquidity_usd": token.liquidity_usd,
                    "holder_count": token.holder_count,
                    "organic_score": token.organic_score,
                    "technical_check_score": risk.score,
                    "technical_check_level": risk.level,
                    "warnings": risk.warnings[:3],
                }
            )
        return json.dumps({"tokens": result}, ensure_ascii=False)
