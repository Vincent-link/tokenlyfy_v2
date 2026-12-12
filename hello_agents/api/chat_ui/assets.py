"""Chat UI assets policy."""

from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple
from hello_agents.trading.recommendation import (
    CandidateDecision,
    RecommendationDecision,
    recommendation_from_decisions,
)
from hello_agents.trading.schemas import MINT_BY_SYMBOL, normalize_swap_intent

from .patterns import (
    _LABELED_MINT,
    _MINT,
    _TOKEN_SYMBOL,
    _TRUSTED_ASSET_REF_TOOLS,
)


def _meta_swap_intent(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    meta = row.get("meta") if isinstance(row, dict) else None
    if not isinstance(meta, dict):
        return None
    return normalize_swap_intent(meta.get("swap_intent"))


def _normalize_asset_ref(value: Any, *, source: str = "") -> Optional[Dict[str, Any]]:
    """只保留可安全跨轮复用的 Solana token 身份与确定性决策字段。"""
    if not isinstance(value, dict):
        return None
    symbol = str(value.get("symbol") or "").strip().upper()
    mint = str(value.get("mint") or "").strip()
    if not symbol or not re.fullmatch(_MINT, mint):
        return None
    ref: Dict[str, Any] = {"symbol": symbol, "mint": mint}
    name = str(value.get("name") or "").strip()
    if name:
        ref["name"] = name[:120]
    if isinstance(value.get("verified"), bool):
        ref["verified"] = value["verified"]
    raw_decision = value.get("decision")
    if isinstance(raw_decision, dict):
        try:
            ref["decision"] = CandidateDecision.model_validate(raw_decision).model_dump(
                mode="json"
            )
        except (TypeError, ValueError):
            # Never persist a model-authored or malformed decision as trusted policy.
            pass
    if source:
        ref["source"] = source
    return ref


def trusted_asset_refs_from_tool_result(
    tool_name: str, result: Any
) -> List[Dict[str, Any]]:
    """从白名单链上工具结果提取可信 symbol/mint，供后续交易草稿复用。

    模型正文不参与这一步；解析失败、工具错误或未知工具一律返回空列表。
    同名候选会全部保留，后续解析器因此能够识别歧义而不是擅自选币。
    """
    name = str(tool_name or "").strip()
    if name not in _TRUSTED_ASSET_REF_TOOLS or not isinstance(result, str):
        return []
    try:
        payload = json.loads(result)
    except (TypeError, json.JSONDecodeError):
        return []
    if not isinstance(payload, dict):
        return []

    candidates: List[Any] = []
    if name == "inspect_solana_token_risk":
        token = payload.get("token")
        if isinstance(token, dict):
            candidates.append(token)
        candidates.extend(
            payload.get("candidates")
            if isinstance(payload.get("candidates"), list)
            else []
        )
    elif name == "discover_solana_assets":
        candidates.extend(
            payload.get("candidates")
            if isinstance(payload.get("candidates"), list)
            else []
        )
    elif name == "compare_solana_tokens":
        candidates.extend(
            payload.get("tokens") if isinstance(payload.get("tokens"), list) else []
        )

    unique: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for candidate in candidates:
        ref = _normalize_asset_ref(candidate, source=name)
        if ref:
            unique[(ref["symbol"], ref["mint"])] = ref
    return list(unique.values())


def _meta_asset_refs(row: Dict[str, Any]) -> List[Dict[str, Any]]:
    meta = row.get("meta") if isinstance(row, dict) else None
    raw_refs = meta.get("asset_refs") if isinstance(meta, dict) else None
    if not isinstance(raw_refs, list):
        return []
    refs: List[Dict[str, Any]] = []
    for value in raw_refs:
        ref = _normalize_asset_ref(
            value,
            source=str(value.get("source") or "") if isinstance(value, dict) else "",
        )
        if ref:
            refs.append(ref)
    return refs


def _legacy_labeled_mints_for_symbol(symbol: str, content: str) -> List[str]:
    """从旧回答的同一段落中恢复 symbol/mint，避免被后续推荐币种串扰。"""
    separators = list(re.finditer(r"\n[ \t]*\n", content))
    found: List[str] = []
    symbol_re = re.compile(
        rf"(?<![A-Za-z0-9]){re.escape(symbol)}(?![A-Za-z0-9])",
        re.I,
    )
    for match in _LABELED_MINT.finditer(content):
        start = 0
        end = len(content)
        for separator in separators:
            if separator.end() <= match.start():
                start = separator.end()
                continue
            if separator.start() >= match.end():
                end = separator.start()
                break
        if symbol_re.search(content[start:end]):
            found.append(match.group(1))
    return list(dict.fromkeys(found))


def _latest_symbol_mint(
    symbol: str,
    rows: List[Dict[str, Any]],
    asset_refs: Optional[List[Dict[str, Any]]] = None,
) -> Optional[str]:
    """从同一会话最近的结构化意图/明确 mint 标签中恢复地址。

    同一条正文出现多个非核心 mint 时拒绝猜测；最终真实 token 元数据仍由
    Jupiter preview 按 exact mint 校验，失败时不会创建订单。
    """
    sym = (symbol or "").strip().upper()
    if not sym:
        return None
    if sym in MINT_BY_SYMBOL:
        return MINT_BY_SYMBOL[sym]

    # 当前钱包快照由服务端链上读取，是非核心持仓代币最可靠的 symbol→mint 来源。
    # 同名多 mint 时必须拒绝猜测，不能退回模型正文挑一个地址。
    matching_refs = {
        str(ref.get("mint") or "").strip()
        for ref in list(asset_refs or [])
        if isinstance(ref, dict)
        and str(ref.get("symbol") or "").strip().upper() == sym
        and re.fullmatch(_MINT, str(ref.get("mint") or "").strip())
    }
    if matching_refs:
        return next(iter(matching_refs)) if len(matching_refs) == 1 else None

    for row in reversed(rows):
        # 新版会话把链上工具返回的身份信息存为结构化元数据。若最新一次查询
        # 返回多个同名候选，立即停止解析，绝不能退回更早的地址或模型正文猜测。
        row_refs = {
            str(ref.get("mint") or "").strip()
            for ref in _meta_asset_refs(row)
            if str(ref.get("symbol") or "").strip().upper() == sym
        }
        if row_refs:
            return next(iter(row_refs)) if len(row_refs) == 1 else None

        structured = _meta_swap_intent(row)
        if structured:
            if structured.get("input_symbol") == sym:
                return str(structured.get("input_mint") or "") or None
            if structured.get("output_symbol") == sym:
                return str(structured.get("output_mint") or "") or None

        content = str(row.get("content") or "")
        labeled = _legacy_labeled_mints_for_symbol(sym, content)
        non_core = [
            mint for mint in labeled if mint not in set(MINT_BY_SYMBOL.values())
        ]
        if len(non_core) == 1:
            return non_core[0]
    return None


def asset_refs_from_wallet_snapshot(snapshot: Any) -> List[Dict[str, str]]:
    """把画像中的嵌套钱包持仓快照压成可信的精确资产引用。"""
    refs: List[Dict[str, str]] = []

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            symbol = str(value.get("symbol") or "").strip().upper()
            mint = str(value.get("mint") or MINT_BY_SYMBOL.get(symbol, "")).strip()
            amount = str(value.get("amount_human") or "").replace(",", "").strip()
            usd = str(value.get("usd_estimate") or "").replace(",", "").strip()
            try:
                amount_value = Decimal(amount)
                amount_is_valid = amount_value.is_finite() and amount_value > 0
            except (InvalidOperation, ValueError):
                amount_is_valid = False
            if (
                symbol
                and re.fullmatch(_TOKEN_SYMBOL, symbol)
                and (amount_is_valid or re.fullmatch(_MINT, mint))
            ):
                ref = {"symbol": symbol}
                if re.fullmatch(_MINT, mint):
                    ref["mint"] = mint
                if amount_is_valid:
                    ref["amount"] = amount
                decimals = value.get("decimals")
                if type(decimals) is int and 0 <= decimals <= 255:
                    ref["decimals"] = str(decimals)
                try:
                    usd_value = Decimal(usd)
                    if usd_value.is_finite() and usd_value >= 0:
                        ref["usd_estimate"] = usd
                except (InvalidOperation, ValueError):
                    pass
                refs.append(ref)
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(snapshot)
    unique = {(row["symbol"], row.get("mint", "")): row for row in refs}
    return list(unique.values())


def _valid_asset_ref(
    raw: Any,
    *,
    require_amount: bool = False,
) -> Optional[Dict[str, str]]:
    """Return a canonical symbol/mint pair, optionally with a positive exact amount."""
    if not isinstance(raw, dict):
        return None
    symbol = str(raw.get("symbol") or "").strip().upper()
    if not symbol or not re.fullmatch(_TOKEN_SYMBOL, symbol):
        return None
    mint = str(raw.get("mint") or MINT_BY_SYMBOL.get(symbol, "")).strip()
    if not re.fullmatch(_MINT, mint):
        return None
    if symbol in MINT_BY_SYMBOL and mint != MINT_BY_SYMBOL[symbol]:
        return None
    row: Dict[str, str] = {"symbol": symbol, "mint": mint}
    amount = (
        str(raw.get("amount") or raw.get("amount_human") or "").replace(",", "").strip()
    )
    if amount:
        try:
            value = Decimal(amount)
            if value.is_finite() and value > 0:
                row["amount"] = amount
        except (InvalidOperation, ValueError):
            pass
    if require_amount and "amount" not in row:
        return None
    usd = str(raw.get("usd_estimate") or "").replace(",", "").strip()
    if usd:
        try:
            usd_value = Decimal(usd)
            if usd_value.is_finite() and usd_value >= 0:
                row["usd_estimate"] = usd
        except (InvalidOperation, ValueError):
            pass
    return row


def _wallet_action_assets(profile: Any) -> List[Dict[str, str]]:
    snapshot = getattr(profile, "wallet_tokens_snapshot", None) if profile else None
    rows = [
        normalized
        for ref in asset_refs_from_wallet_snapshot(snapshot or {})
        if (normalized := _valid_asset_ref(ref, require_amount=True)) is not None
    ]

    def sort_key(row: Dict[str, str]) -> Tuple[Decimal, Decimal, str]:
        try:
            usd = Decimal(row.get("usd_estimate") or "0")
        except (InvalidOperation, ValueError):
            usd = Decimal("0")
        try:
            amount = Decimal(row.get("amount") or "0")
        except (InvalidOperation, ValueError):
            amount = Decimal("0")
        return (-usd, -amount, row["symbol"])

    return sorted(rows, key=sort_key)


def _asset_identity(ref: Dict[str, str], *, include_amount: bool = False) -> str:
    amount = f"{ref['amount']} " if include_amount and ref.get("amount") else ""
    return f"{amount}{ref['symbol']}（mint: {ref['mint']}）"


def _visible_exact_refs(
    refs: List[Dict[str, Any]],
    *,
    sources: set[str],
    assistant_reply: str,
) -> List[Dict[str, str]]:
    """Keep only uniquely-bound assets whose symbol was actually shown to the user."""
    grouped: Dict[str, Dict[str, Dict[str, str]]] = {}
    for raw in refs:
        if str(raw.get("source") or "") not in sources:
            continue
        row = _valid_asset_ref(raw)
        if row is None:
            continue
        grouped.setdefault(row["symbol"], {})[row["mint"]] = row
    visible = _visible_symbols_in_reply(list(grouped), assistant_reply)
    return [
        next(iter(grouped[symbol].values()))
        for symbol in visible
        if len(grouped.get(symbol, {})) == 1
    ]


def _visible_symbols_in_reply(symbols: List[str], reply: str) -> List[str]:
    """Return visible evidence-backed symbols, prioritizing positively framed ones."""

    visible: List[Tuple[int, int, str]] = []
    text = str(reply or "")
    for symbol in symbols:
        match = re.search(
            rf"(?<![A-Za-z0-9]){re.escape(symbol)}(?![A-Za-z0-9])",
            text,
            re.I,
        )
        if match:
            sentence_start = max(
                text.rfind(marker, 0, match.start())
                for marker in ("。", "！", "？", "\n", ";", "；")
            )
            sentence_ends = [
                position
                for marker in ("。", "！", "？", "\n", ";", "；")
                if (position := text.find(marker, match.end())) >= 0
            ]
            sentence_end = min(sentence_ends) if sentence_ends else len(text)
            context = text[sentence_start + 1 : sentence_end]
            preference = 0
            if re.search(r"优先|推荐|重点|更适合|建议观察|可观察", context, re.I):
                preference += 2
            if re.search(r"排除|不建议|避免|不适合|偏低|偏弱", context, re.I):
                preference -= 4
            visible.append((-preference, match.start(), symbol))
    visible.sort(key=lambda row: (row[0], row[1]))
    # A candidate explicitly excluded in the answer must never reappear as the
    # next recommended action merely because the tool returned it.
    return [
        symbol for negative_preference, _, symbol in visible if negative_preference <= 0
    ]


def structured_recommendation_from_refs(
    refs: List[Dict[str, Any]],
    *,
    sources: Optional[set[str]] = None,
) -> Optional[RecommendationDecision]:
    """Build a decision ceiling exclusively from normalized trusted tool refs."""

    decisions: List[CandidateDecision] = []
    for ref in refs:
        if sources is not None and str(ref.get("source") or "") not in sources:
            continue
        raw_decision = ref.get("decision")
        if not isinstance(raw_decision, dict):
            continue
        try:
            decisions.append(CandidateDecision.model_validate(raw_decision))
        except (TypeError, ValueError):
            continue
    return recommendation_from_decisions(decisions)
