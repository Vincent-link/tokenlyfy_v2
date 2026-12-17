"""Read-only Solana asset intelligence tools for the trading Agent.

These tools never create, sign or broadcast a transaction.  Their output is
normalised and scored by deterministic code before it reaches the LLM.
"""

from __future__ import annotations

import copy
import json
import math
import os
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal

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

_BASE58_MINT_RE = re.compile(r"[1-9A-HJ-NP-Za-km-z]{32,44}")
_ACTION_MEANINGS: Dict[str, str] = {
    "recommend": "满足本次用户约束，仍须交易前刷新报价并由用户确认",
    "observe": "证据不足或质量未达推荐层，只能观察/补查",
    "avoid": "候选触发身份、权限、集中度或执行成本约束",
    "no_trade": "当前用户预算或候选集合不支持交易",
}


def _decision_constraint_parameters() -> List[ToolParameter]:
    return [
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


def _iter_jupiter_tokens(rows: Any) -> List[tuple[Dict[str, Any], SolanaToken]]:
    tokens: List[tuple[Dict[str, Any], SolanaToken]] = []
    for raw in rows if isinstance(rows, list) else []:
        if not isinstance(raw, dict):
            continue
        try:
            tokens.append((raw, SolanaToken.from_jupiter(raw)))
        except (TypeError, ValueError):
            continue
    return tokens


def _attach_recommendations(
    items: List[Dict[str, Any]],
    parameters: Dict[str, Any],
    *,
    observed_at: datetime,
) -> Dict[str, Any]:
    constraints = _decision_constraints(parameters, as_of=observed_at)
    recommendation = evaluate_recommendations(
        [evidence_from_token_payload(item, observed_at=observed_at) for item in items],
        constraints,
    )
    decisions = {item.mint: item for item in recommendation.candidates}
    for item in items:
        decision = decisions.get(str(item.get("mint") or ""))
        if decision is not None:
            item["decision"] = decision.model_dump(mode="json")
    return recommendation.model_dump(mode="json")


def _sleep_backoff(attempt: int, deadline: float) -> bool:
    sleep_for = min(0.25 * (2**attempt), max(0.0, deadline - time.monotonic()))
    if sleep_for > 0:
        time.sleep(sleep_for)
        return True
    return False


_ASSET_CACHE_MAX_ENTRIES = 128
_AssetCacheKey = tuple[str, str, tuple[tuple[str, str], ...]]
_ASSET_CACHE_LOCK = threading.Lock()
_ASSET_CACHE: Dict[_AssetCacheKey, tuple[float, Any]] = {}


@dataclass
class _InflightAssetFetch:
    event: threading.Event
    value: Any = None
    error: BaseException | None = None
    done: bool = False


_ASSET_INFLIGHT: Dict[_AssetCacheKey, _InflightAssetFetch] = {}


def clear_solana_asset_cache() -> None:
    """Reset the shared in-process Jupiter Tokens V2 read cache (tests/diagnostics)."""

    with _ASSET_CACHE_LOCK:
        _ASSET_CACHE.clear()
        for key in [k for k, entry in _ASSET_INFLIGHT.items() if entry.done]:
            _ASSET_INFLIGHT.pop(key, None)


def _non_negative_env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        parsed = float(raw.strip())
    except ValueError:
        return default
    if not math.isfinite(parsed) or parsed < 0:
        return default
    return parsed


def _asset_cache_ttl_seconds(normalized_path: str) -> float:
    if normalized_path == "search":
        return _non_negative_env_float("SOLANA_SEARCH_CACHE_TTL_SECONDS", 30.0)
    return _non_negative_env_float("SOLANA_DISCOVERY_CACHE_TTL_SECONDS", 45.0)


def _asset_cache_key(
    base_url: str,
    normalized_path: str,
    params: Dict[str, Any] | None,
) -> _AssetCacheKey:
    items: List[tuple[str, str]] = []
    for k, v in sorted((params or {}).items(), key=lambda item: str(item[0])):
        if v is None:
            continue
        key_str = str(k)
        if normalized_path == "search" and key_str == "query":
            raw_q = str(v).strip()
            parts = [part.strip() for part in raw_q.split(",") if part.strip()]
            if len(parts) > 1 and all(_BASE58_MINT_RE.fullmatch(part) for part in parts):
                norm_v = ",".join(sorted(dict.fromkeys(parts)))
            elif _BASE58_MINT_RE.fullmatch(raw_q):
                norm_v = raw_q
            else:
                norm_v = raw_q.lower()
        else:
            norm_v = str(v).strip()
        items.append((key_str, norm_v))
    return (base_url, normalized_path, tuple(items))


def _retry_after_seconds(headers: Any) -> float | None:
    if headers is None or not hasattr(headers, "get"):
        return None
    raw = headers.get("retry-after")
    if raw is None:
        raw = headers.get("Retry-After")
    if raw is None:
        return None
    try:
        parsed = float(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) and parsed >= 0 else None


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
        request_path = path.lstrip("/")
        normalized_path = request_path.strip().lower()
        ttl = _asset_cache_ttl_seconds(normalized_path)
        cache_key = _asset_cache_key(self._tokens_base_url, normalized_path, params)
        with _ASSET_CACHE_LOCK:
            if ttl > 0:
                cached = _ASSET_CACHE.get(cache_key)
                if cached is not None:
                    fetched_mono, cached_payload = cached
                    if time.monotonic() - fetched_mono <= ttl:
                        return copy.deepcopy(cached_payload)
            existing = _ASSET_INFLIGHT.get(cache_key)
            if existing is not None:
                inflight = existing
                owner = False
            else:
                inflight = _InflightAssetFetch(event=threading.Event())
                _ASSET_INFLIGHT[cache_key] = inflight
                owner = True

        if not owner:
            inflight.event.wait(timeout=max(0.5, self._timeout_seconds))
            if not inflight.done:
                raise RuntimeError("Jupiter Tokens V2 暂时不可用（等待并发请求超时）")
            if inflight.error is not None:
                if isinstance(inflight.error, RuntimeError):
                    raise RuntimeError(str(inflight.error))
                raise inflight.error
            return copy.deepcopy(inflight.value)

        try:
            payload = self._fetch_uncached(request_path, params)
            cached_copy = copy.deepcopy(payload)
        except BaseException as exc:
            inflight.error = exc
            inflight.done = True
            with _ASSET_CACHE_LOCK:
                if _ASSET_INFLIGHT.get(cache_key) is inflight:
                    _ASSET_INFLIGHT.pop(cache_key, None)
            inflight.event.set()
            raise

        inflight.value = cached_copy
        inflight.done = True
        with _ASSET_CACHE_LOCK:
            if _ASSET_INFLIGHT.get(cache_key) is inflight:
                _ASSET_INFLIGHT.pop(cache_key, None)
            if ttl > 0:
                if len(_ASSET_CACHE) >= _ASSET_CACHE_MAX_ENTRIES and cache_key not in _ASSET_CACHE:
                    oldest_key = min(_ASSET_CACHE, key=lambda k: _ASSET_CACHE[k][0])
                    _ASSET_CACHE.pop(oldest_key, None)
                _ASSET_CACHE[cache_key] = (time.monotonic(), cached_copy)
        inflight.event.set()
        return copy.deepcopy(cached_copy)

    def _fetch_uncached(self, request_path: str, params: Dict[str, Any] | None = None) -> Any:
        try:
            retries = max(0, min(int(os.getenv("JUPITER_READ_RETRIES", "2")), 4))
        except ValueError:
            retries = 2
        try:
            raw_429_retries = int(os.getenv("JUPITER_READ_429_RETRIES", "0"))
        except ValueError:
            raw_429_retries = 0
        rate_limit_retries = max(0, min(raw_429_retries, min(2, retries)))
        attempts = retries + 1
        deadline = time.monotonic() + max(0.5, self._timeout_seconds)
        last_error = "网络错误"
        rate_limit_retries_used = 0
        for attempt in range(attempts):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                last_error = "TimeoutExceeded"
                break
            try:
                response = http_get(
                    f"{self._tokens_base_url}/{request_path}",
                    params=params,
                    headers=self._headers,
                    timeout=min(self._timeout_seconds, remaining),
                )
                if response.status_code == 429:
                    last_error = "HTTP 429"
                    if rate_limit_retries_used < rate_limit_retries and attempt + 1 < attempts:
                        rate_limit_retries_used += 1
                        retry_after = _retry_after_seconds(getattr(response, "headers", None))
                        if retry_after is not None:
                            max_wait = min(5.0, max(0.0, deadline - time.monotonic()))
                            if retry_after <= max_wait:
                                if retry_after > 0:
                                    time.sleep(retry_after)
                                continue
                        elif _sleep_backoff(attempt, deadline):
                            continue
                    response.raise_for_status()
                if response.status_code >= 500:
                    last_error = f"HTTP {response.status_code}"
                    if attempt + 1 < attempts and _sleep_backoff(attempt, deadline):
                        continue
                    if attempt + 1 < attempts:
                        break
                response.raise_for_status()
                return response.json()
            except httpx.HTTPStatusError as exc:
                raise RuntimeError(
                    f"Jupiter Tokens V2 请求失败（HTTP {exc.response.status_code}）"
                ) from exc
            except (httpx.TransportError, ValueError) as exc:
                # 不把请求 URL 或 header 写给模型，避免供应商凭据进入回答。
                last_error = type(exc).__name__
                if attempt + 1 < attempts and _sleep_backoff(attempt, deadline):
                    continue
                if attempt + 1 < attempts:
                    break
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
            *_decision_constraint_parameters(),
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
        candidates: List[Dict[str, Any]] = []
        observed_at = datetime.now(timezone.utc)
        for _raw, token in _iter_jupiter_tokens(rows):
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
        recommendation = _attach_recommendations(
            candidates, parameters, observed_at=observed_at
        )
        return json.dumps(
            {
                "disclaimer": (
                    "结构化决策只评估身份、权限、用户金额下执行成本、集中度和数据完整性；"
                    "单位价格不参与排名，也不保证可退出、上涨或盈利"
                ),
                "action_meanings": _ACTION_MEANINGS,
                "recommendation": recommendation,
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

    candidates = _iter_jupiter_tokens(rows)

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
    if _BASE58_MINT_RE.fullmatch(query):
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
            *_decision_constraint_parameters(),
        ]

    def run(self, parameters: Dict[str, Any]) -> str:
        raw_mints = [part.strip() for part in str(parameters.get("mints") or "").split(",") if part.strip()]
        mints = list(dict.fromkeys(raw_mints))
        if not 2 <= len(mints) <= 5 or any(
            not _BASE58_MINT_RE.fullmatch(mint) for mint in mints
        ):
            return "错误：请提供 2 到 5 个有效 mint，以英文逗号分隔"
        rows = self._get("search", {"query": ",".join(mints)})
        result: List[Dict[str, Any]] = []
        observed_at = datetime.now(timezone.utc)
        for _raw, token in _iter_jupiter_tokens(rows):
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
        recommendation = _attach_recommendations(
            result, parameters, observed_at=observed_at
        )
        return json.dumps(
            {
                "disclaimer": (
                    "缺少用户金额下双向可执行报价时只能观察，不按单位价格或技术分直接推荐"
                ),
                "action_meanings": _ACTION_MEANINGS,
                "recommendation": recommendation,
                "tokens": result,
            },
            ensure_ascii=False,
        )


def _decision_constraints(
    parameters: Dict[str, Any],
    *,
    as_of: datetime,
) -> DecisionConstraints:
    raw_risk = str(parameters.get("risk_tolerance") or "balanced").strip().lower()
    risk_tolerance: Literal["conservative", "balanced", "speculative"]
    if raw_risk == "conservative":
        risk_tolerance = "conservative"
    elif raw_risk == "speculative":
        risk_tolerance = "speculative"
    else:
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
