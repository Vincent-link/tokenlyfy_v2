"""Expose omitted Noa technical-check facts without inventing investment advice.

Only the production inspect tool's structured result is evidence. Model prose,
token metadata, Jupiter verified markers and evaluation aliases are not scores.
"""

from __future__ import annotations

import json
import re
from typing import Any, Iterable

import base58


_LEVELS = {"low", "medium", "high", "critical"}
_MINT = re.compile(r"[1-9A-HJ-NP-Za-km-z]{32,44}")
_PUBLIC_KEY_IN_TEXT = re.compile(r"(?<![A-Za-z0-9])[1-9A-HJ-NP-Za-km-z]{32,44}(?![A-Za-z0-9])")


def _unsupported_evidence(value: dict[str, Any]) -> bool:
    # Scope/partial markers are outside the complete inspect success contract.
    # Never reinterpret them, or quietly ignore an error alongside valid fields.
    return (
        "scope" in value
        or "scope_status" in value
        or bool(value.get("partial"))
        or bool(value.get("error"))
        or bool(value.get("errors"))
        or ("ok" in value and value["ok"] is not True)
        or (value.get("status") is not None and value["status"] != "success")
    )


def _inspect_payload(row: Any) -> dict[str, Any] | None:
    if not isinstance(row, dict) or row.get("name") != "inspect_solana_token_risk":
        return None
    if _unsupported_evidence(row):
        return None
    payload = row.get("result")
    status = getattr(payload, "status", None)
    if status is not None and status != "success":
        return None
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (ValueError, TypeError):
            return None
    if not isinstance(payload, dict) or payload.get("ok") is not True or _unsupported_evidence(payload):
        return None
    if any(payload.get(field) for field in ("tokens", "candidates", "token_accounts", "token_account")):
        return None
    token, technical = payload.get("token"), payload.get("technical_check")
    if not isinstance(token, dict) or not isinstance(technical, dict):
        return None
    if _unsupported_evidence(token) or _unsupported_evidence(technical):
        return None
    mint = token.get("mint")
    if not isinstance(mint, str) or not _MINT.fullmatch(mint):
        return None
    try:
        if len(base58.b58decode(mint)) != 32:
            return None
    except (ValueError, TypeError):
        return None
    score, level = technical.get("score"), technical.get("level")
    if type(score) is not int or not 0 <= score <= 100:
        return None
    if not isinstance(level, str) or level not in _LEVELS:
        return None
    if "resolution" in payload:
        resolution = payload["resolution"]
        if not isinstance(resolution, dict) or _unsupported_evidence(resolution):
            return None
        if type(resolution.get("candidate_count")) is not int or resolution["candidate_count"] != 1:
            return None
        if resolution.get("method") == "exact_mint" and resolution.get("query") != mint:
            return None
        if resolution.get("method") not in {
            "exact_mint",
            "exact_symbol",
            "exact_name",
            "unique_exact_symbol",
            "unique_exact_name",
            "verified_exact_symbol",
            "verified_exact_name",
        }:
            return None
    return payload


def _already_visible(reply: str, mint: str, score: int, level: str) -> bool:
    # Deliberately require an affirmative, provenance-labelled statement, not
    # a loose occurrence of 75, "medium", quoted JSON, or a negated score.
    canonical = f"Noa链上技术检查：{score}/100（{level}）；不是收益或投资安全评级".casefold()
    for paragraph in re.split(r"\n\s*\n", reply):
        if set(_PUBLIC_KEY_IN_TEXT.findall(paragraph)) != {mint}:
            continue
        normalized = re.sub(r"[\s*`_]", "", paragraph)
        if mint not in normalized:
            continue
        normalized = normalized.translate(str.maketrans(":();", "：（）；")).casefold()
        if canonical not in normalized:
            continue
        prefix = normalized.split(canonical, 1)[0]
        if re.search(r"不是|并非|错误|举例|假设|上次|历史|[\"“‘]|\bnot\b", prefix, re.I):
            continue
        if re.search(r"错误|不对|不准确|不是本次", normalized.split(canonical, 1)[1]):
            continue
        return True
    return False


def enforce_risk_evidence_summary(reply: str, tool_results: Iterable[dict[str, Any]]) -> str:
    """Append one single-mint technical fact block, or preserve ``reply`` exactly.

    Repeated byte/format-equivalent payloads are harmless; any disagreement or
    additional tool/scope/failed result leaves the original answer untouched.
    No score is recalculated and no model/user text is used as score evidence.
    """
    # Enrichment must not turn an absent model answer into apparent success;
    # the API's empty-answer guard owns that recoverable error.
    if not isinstance(reply, str) or not reply.strip():
        return reply
    try:
        rows = list(tool_results)
    except TypeError:
        return reply
    if not rows:
        return reply
    payloads = [_inspect_payload(row) for row in rows]
    if any(payload is None for payload in payloads):
        return reply
    payload = payloads[0]
    if any(other != payload for other in payloads[1:]):
        return reply
    mint = payload["token"]["mint"]
    score, level = payload["technical_check"]["score"], payload["technical_check"]["level"]
    if _already_visible(reply, mint, score, level):
        return reply
    summary = (
        f"本轮工具事实（mint: `{mint}`）：\n"
        f"Noa链上技术检查：{score}/100（{level}）；不是收益或投资安全评级。\n"
        "分数越高表示通过本项目技术检查的程度越高，不等于更高投资风险，也不保证投资安全。"
        "这是 Noa 规则的技术检查分，不是 Jupiter 官方风险评分；verified 标记不能替代该评分或证明收益。"
    )
    return f"{reply.rstrip()}\n\n{summary}"
