"""Read-only Solana asset intelligence tools for the trading Agent.

These tools never create, sign or broadcast a transaction.  Their output is
normalised and scored by deterministic code before it reaches the LLM.
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List

import httpx

from hello_agents.infrastructure.http_client import http_get
from hello_agents.solana_trading import (
    SolanaToken,
    assess_token_risk,
)
from hello_agents.trading.recommendation import (
    DecisionConstraints,
    evaluate_recommendations,
    evidence_from_token_payload,
)
from hello_agents.tools.base import Tool, ToolParameter


class _SolanaAssetTool(Tool):
    def __init__(self, *, name: str, description: str) -> None:
        super().__init__(name=name, description=description, expandable=False)
        api_key = os.getenv("JUPITER_API_KEY", "").strip()
        self._tokens_base_url = (
            os.getenv("JUPITER_TOKENS_V2_URL") or "https://api.jup.ag/tokens/v2"
        ).rstrip("/")
        self._headers = {"x-api-key": api_key} if api_key else {}
        try:
            self._timeout_seconds = float(os.getenv("JUPITER_TIMEOUT_SECONDS", "15") or "15")
        except ValueError:
            self._timeout_seconds = 15.0

    def _get(self, path: str, params: Dict[str, Any] | None = None) -> Any:
        try:
            retries = max(0, min(int(os.getenv("JUPITER_READ_RETRIES", "2")), 4))
        except ValueError:
            retries = 2
        attempts = retries + 1
        last_error = "网络错误"
        for attempt in range(attempts):
            try:
                response = http_get(
                    f"{self._tokens_base_url}/{path.lstrip('/')}",
                    params=params,
                    headers=self._headers,
                    timeout=self._timeout_seconds,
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
                "返回的 decision.action 是确定性上限：observe/avoid/no_trade 不得被描述成推荐买入。"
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
            ToolParameter(
                name="trade_amount_usd",
                type="number",
                description="用户计划投入的美元金额；未知时省略，候选只能进入观察层",
                required=False,
            ),
            ToolParameter(
                name="risk_tolerance",
                type="string",
                description="用户已确认的风险偏好：conservative、balanced 或 speculative",
                required=False,
                default="balanced",
            ),
            ToolParameter(
                name="max_trade_amount_usd",
                type="number",
                description="用户已确认的单笔美元上限；未知时省略",
                required=False,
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
        observed_at = datetime.now(timezone.utc)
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
                    "verified": token.verified,
                    "mint_authority_disabled": token.mint_authority_disabled,
                    "freeze_authority_disabled": token.freeze_authority_disabled,
                    "top_holders_percentage": token.top_holders_percentage,
                    "data_observed_at": observed_at.isoformat(),
                    "reasons": risk.reasons[:3],
                }
            )
            if len(candidates) >= limit:
                break
        constraints = _decision_constraints(parameters, as_of=observed_at)
        recommendation = evaluate_recommendations(
            [
                evidence_from_token_payload(candidate, observed_at=observed_at)
                for candidate in candidates
            ],
            constraints,
        )
        decisions = {item.mint: item for item in recommendation.candidates}
        for candidate in candidates:
            decision = decisions.get(str(candidate.get("mint") or ""))
            if decision is not None:
                candidate["decision"] = decision.model_dump(mode="json")
        return json.dumps(
            {
                "disclaimer": (
                    "结构化决策只评估身份、权限、用户金额下执行成本、集中度和数据完整性；"
                    "单位价格不参与排名，也不保证可退出、上涨或盈利"
                ),
                "action_meanings": {
                    "recommend": "满足本次用户约束，仍须交易前刷新报价并由用户确认",
                    "observe": "证据不足或质量未达推荐层，只能观察/补查",
                    "avoid": "候选触发身份、权限、集中度或执行成本约束",
                    "no_trade": "当前用户预算或候选集合不支持交易",
                },
                "recommendation": recommendation.model_dump(mode="json"),
                "candidates": candidates,
            },
            ensure_ascii=False,
        )


class InspectSolanaTokenRiskTool(_SolanaAssetTool):
    def __init__(self) -> None:
        super().__init__(
            name="inspect_solana_token_risk",
            description=(
                "按 mint、代币符号或名称查询 Solana token 元数据，并返回不可由 LLM 修改的"
                "链上技术检查与告警；唯一已验证的精确符号匹配会自动解析，同名歧义会返回候选，"
                "该结果不等同于投资风险评级。"
            ),
        )

    def get_parameters(self) -> List[ToolParameter]:
        return [
            ToolParameter(
                name="token",
                type="string",
                description="Solana token 的 mint 地址、symbol（如 ZEC）或完整名称",
                required=True,
            )
        ]

    def run(self, parameters: Dict[str, Any]) -> str:
        # ``mint`` is kept as a hidden compatibility fallback for historical tool calls.
        query = str(parameters.get("token") or parameters.get("mint") or "").strip()
        if not query or len(query) > 100:
            return "错误：请提供有效的 Solana token mint、符号或名称"
        rows = self._get("search", {"query": query})
        raw, resolution = _resolve_token_query(query, rows)
        if resolution.get("code") == "AMBIGUOUS_TOKEN":
            return json.dumps(resolution, ensure_ascii=False)
        if not raw:
            return json.dumps(
                {
                    "ok": False,
                    "code": "TOKEN_NOT_FOUND",
                    "error": "Jupiter Tokens V2 未找到匹配的 Solana token",
                    "query": query,
                },
                ensure_ascii=False,
            )
        token = SolanaToken.from_jupiter(raw)
        risk = assess_token_risk(token)
        return json.dumps(
            {
                "ok": True,
                "resolution": resolution,
                "token": token.model_dump(mode="json"),
                "technical_check": risk.model_dump(mode="json"),
            },
            ensure_ascii=False,
        )


def _resolve_token_query(
    query: str,
    rows: Any,
) -> tuple[Dict[str, Any] | None, Dict[str, Any]]:
    """Resolve a Jupiter search result without silently choosing a symbol look-alike.

    A full mint always requires an exact match.  For human-readable input we only
    auto-select an exact symbol/name match when it is unique, or when exactly one
    such candidate carries Jupiter's verified marker.  All other collisions are
    returned to the model as an explicit choice instead of being guessed.
    """

    candidates: List[tuple[Dict[str, Any], SolanaToken]] = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        try:
            candidates.append((row, SolanaToken.from_jupiter(row)))
        except (TypeError, ValueError):
            continue

    exact_mint = next(
        ((row, token) for row, token in candidates if token.mint == query),
        None,
    )
    if exact_mint:
        return exact_mint[0], {
            "query": query,
            "method": "exact_mint",
            "candidate_count": len(candidates),
        }

    # An address-looking query is an explicit identity, not a fuzzy symbol.
    # Never reinterpret a missing mint as a token name/symbol look-alike.
    if re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{32,44}", query):
        return None, {"query": query, "method": "mint_not_found", "candidate_count": 0}

    normalized = query.casefold()
    exact_symbol = [item for item in candidates if item[1].symbol.casefold() == normalized]
    exact_name = [item for item in candidates if item[1].name.casefold() == normalized]
    matches = exact_symbol or exact_name
    match_kind = "symbol" if exact_symbol else "name"
    verified = [item for item in matches if item[1].verified]

    if len(verified) == 1:
        return verified[0][0], {
            "query": query,
            "method": f"verified_exact_{match_kind}",
            "candidate_count": len(matches),
        }
    if len(matches) == 1:
        return matches[0][0], {
            "query": query,
            "method": f"unique_exact_{match_kind}",
            "candidate_count": 1,
        }
    if len(matches) > 1:
        ranked = sorted(
            matches,
            key=lambda item: (
                item[1].verified,
                item[1].liquidity_usd or 0.0,
                item[1].holder_count or 0,
            ),
            reverse=True,
        )
        return None, {
            "ok": False,
            "code": "AMBIGUOUS_TOKEN",
            "error": "找到多个同名 Solana token，无法安全地自动选择",
            "query": query,
            "candidates": [
                {
                    "mint": token.mint,
                    "symbol": token.symbol,
                    "name": token.name,
                    "verified": token.verified,
                    "liquidity_usd": token.liquidity_usd,
                }
                for _, token in ranked[:5]
            ],
        }

    return None, {"query": query, "method": "not_found", "candidate_count": 0}


class CompareSolanaTokensTool(_SolanaAssetTool):
    def __init__(self) -> None:
        super().__init__(
            name="compare_solana_tokens",
            description=(
                "按 2 到 5 个 mint 比较流动性、持有人、自然交易分和链上技术检查；"
                "不输出投资低风险或自动买入决定。返回的 decision.action 是确定性上限："
                "observe/avoid/no_trade 不得被描述成推荐买入。"
            ),
        )

    def get_parameters(self) -> List[ToolParameter]:
        return [
            ToolParameter(
                name="mints",
                type="string",
                description="2 到 5 个 mint，以英文逗号分隔",
                required=True,
            ),
            ToolParameter(
                name="trade_amount_usd",
                type="number",
                description="用户计划投入的美元金额；未知时省略，候选只能进入观察层",
                required=False,
            ),
            ToolParameter(
                name="risk_tolerance",
                type="string",
                description="用户已确认的风险偏好：conservative、balanced 或 speculative",
                required=False,
                default="balanced",
            ),
            ToolParameter(
                name="max_trade_amount_usd",
                type="number",
                description="用户已确认的单笔美元上限；未知时省略",
                required=False,
            ),
        ]

    def run(self, parameters: Dict[str, Any]) -> str:
        raw_mints = [part.strip() for part in str(parameters.get("mints") or "").split(",") if part.strip()]
        mints = list(dict.fromkeys(raw_mints))
        if not 2 <= len(mints) <= 5 or any(
            not re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{32,44}", mint) for mint in mints
        ):
            return "错误：请提供 2 到 5 个有效 mint，以英文逗号分隔"
        rows = self._get("search", {"query": ",".join(mints)})
        result = []
        observed_at = datetime.now(timezone.utc)
        for raw in rows if isinstance(rows, list) else []:
            if not isinstance(raw, dict):
                continue
            try:
                token = SolanaToken.from_jupiter(raw)
            except (TypeError, ValueError):
                continue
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
                    "verified": token.verified,
                    "mint_authority_disabled": token.mint_authority_disabled,
                    "freeze_authority_disabled": token.freeze_authority_disabled,
                    "top_holders_percentage": token.top_holders_percentage,
                    "data_observed_at": observed_at.isoformat(),
                    "warnings": risk.warnings[:3],
                }
            )
        constraints = _decision_constraints(parameters, as_of=observed_at)
        recommendation = evaluate_recommendations(
            [evidence_from_token_payload(item, observed_at=observed_at) for item in result],
            constraints,
        )
        decisions = {item.mint: item for item in recommendation.candidates}
        for item in result:
            decision = decisions.get(str(item.get("mint") or ""))
            if decision is not None:
                item["decision"] = decision.model_dump(mode="json")
        return json.dumps(
            {
                "disclaimer": (
                    "缺少用户金额下双向可执行报价时只能观察，不按单位价格或技术分直接推荐"
                ),
                "action_meanings": {
                    "recommend": "满足本次用户约束，仍须交易前刷新报价并由用户确认",
                    "observe": "证据不足或质量未达推荐层，只能观察/补查",
                    "avoid": "候选触发身份、权限、集中度或执行成本约束",
                    "no_trade": "当前用户预算或候选集合不支持交易",
                },
                "recommendation": recommendation.model_dump(mode="json"),
                "tokens": result,
            },
            ensure_ascii=False,
        )


def _decision_constraints(
    parameters: Dict[str, Any],
    *,
    as_of: datetime,
) -> DecisionConstraints:
    risk_tolerance = str(parameters.get("risk_tolerance") or "balanced").strip().lower()
    if risk_tolerance not in {"conservative", "balanced", "speculative"}:
        risk_tolerance = "balanced"
    return DecisionConstraints(
        trade_amount_usd=_positive_optional_float(parameters.get("trade_amount_usd")),
        max_trade_amount_usd=_positive_optional_float(
            parameters.get("max_trade_amount_usd")
        ),
        risk_tolerance=risk_tolerance,
        as_of=as_of,
    )


def _positive_optional_float(value: Any) -> float | None:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None
