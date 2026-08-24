"""首页推荐问题：规则构建安全候选，大模型只负责排序与自然语言改写。"""

from __future__ import annotations

import json
import logging
import os
import re
from hashlib import sha256
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence

logger = logging.getLogger(__name__)

_JSON_ARRAY_RE = re.compile(r"\[[\s\S]*\]")
_SYMBOL_RE = re.compile(r"^[A-Za-z0-9$._-]{1,16}$")
_STABLE_SYMBOLS = {"USDC", "USDT", "USD", "PYUSD", "USDS"}
_UNSAFE_ANALYSIS_REWRITE_RE = re.compile(
    r"(?:买入|卖出|购买|抛售|兑换|换成|确认交易|执行交易|buy\b|sell\b|swap\b)",
    re.IGNORECASE,
)

# 冷启动和模型失败时的安全候选；会与动态候选一起排序，而不是全部原样展示。
_RAW: List[Dict[str, Any]] = [
    {
        "id": "discover_solana_assets",
        "text": "用可解释指标帮我找 5 个 Solana 候选资产，并说明筛选理由和主要风险",
        "category": "discovery",
        "chains": ["solana"],
        "balance_relevant": False,
        "priority": 45,
    },
    {
        "id": "portfolio_overview",
        "text": "根据我当前连接的钱包，简要分析持仓与风险",
        "category": "portfolio",
        "chains": None,
        "balance_relevant": True,
        "priority": 50,
    },
    {
        "id": "small_buy",
        "text": "我有约 100 美元等值资产，适合配置哪些链上资产？",
        "category": "strategy",
        "chains": None,
        "balance_relevant": True,
        "priority": 25,
    },
    {
        "id": "gas_tips",
        "text": "当前 Solana 网络费大概多少？怎样预留足够的 SOL？",
        "category": "education",
        "chains": ["solana"],
        "balance_relevant": False,
        "priority": 35,
    },
    {
        "id": "balance_check",
        "text": "查一下我在已连接链上的余额摘要",
        "category": "tools",
        "chains": None,
        "balance_relevant": True,
        "priority": 40,
    },
    {
        "id": "preview_swap",
        "text": "我想把部分原生币换成稳定币，需要注意什么？仅给步骤与风险提示，不代签",
        "category": "trading",
        "chains": None,
        "balance_relevant": True,
        "priority": 30,
    },
    {
        "id": "swap_sol_usdt",
        "text": "用 0.1 SOL 换 USDT，先报价再说明风险（不代签）",
        "category": "trading",
        "chains": ["solana"],
        "balance_relevant": False,
        "priority": 20,
    },
    {
        "id": "swap_sol_jup",
        "text": "用 0.05 SOL 换 JUP，先报价再说明风险（不代签）",
        "category": "trading",
        "chains": ["solana"],
        "balance_relevant": False,
        "priority": 18,
    },
    {
        "id": "explain_noa_sources",
        "text": "哪些交易由 Noa 辅助完成，哪些是钱包外部操作？",
        "category": "history",
        "chains": ["solana"],
        "balance_relevant": True,
        "priority": 42,
    },
    {
        "id": "portfolio_pnl_method",
        "text": "解释我的未实现盈亏和已实现盈亏是怎样计算的",
        "category": "portfolio",
        "chains": ["solana"],
        "balance_relevant": True,
        "priority": 38,
    },
]


def _balance_looks_small(summary: str) -> bool:
    s = (summary or "").strip().lower()
    if not s:
        return True
    return any(
        marker in s
        for marker in ("0.00", "无余额", "无资产", "0 sol", "0 eth")
    ) or s == "0"


def get_recommended_prompts(
    *,
    connected: Optional[bool] = None,
    balance_summary: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """兼容旧调用：返回经过钱包连接与小额余额过滤的静态候选池。"""
    out: List[Dict[str, Any]] = []
    for prompt in _RAW:
        if connected is False and prompt.get("balance_relevant"):
            continue
        if (
            connected is True
            and balance_summary is not None
            and prompt.get("id") == "small_buy"
            and _balance_looks_small(balance_summary)
        ):
            continue
        row = dict(prompt)
        row.pop("priority", None)
        out.append(row)
    return out


def _clean_symbol(value: Any) -> str:
    symbol = str(value or "").strip().upper()
    return symbol if _SYMBOL_RE.fullmatch(symbol) else ""


def _parse_number(value: Any) -> float:
    try:
        return float(str(value or "0").replace(",", ""))
    except (TypeError, ValueError):
        return 0.0


def _wallet_rows(snapshot: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for chain_rows in (snapshot or {}).values():
        if not isinstance(chain_rows, list):
            continue
        for raw in chain_rows:
            if not isinstance(raw, dict):
                continue
            symbol = _clean_symbol(raw.get("symbol"))
            if not symbol:
                continue
            rows.append(
                {
                    "symbol": symbol,
                    "name": str(raw.get("name") or symbol).strip()[:80],
                    "amount": str(raw.get("amount_human") or "").strip()[:40],
                    "usd": _parse_number(raw.get("usd_estimate")),
                    "kind": str(raw.get("kind") or "token"),
                }
            )
    return sorted(rows, key=lambda row: row["usd"], reverse=True)


def _candidate(
    prompt_id: str,
    text: str,
    category: str,
    priority: int,
    reason: str,
    *,
    balance_relevant: bool = True,
    analysis_only: bool = True,
) -> Dict[str, Any]:
    return {
        "id": prompt_id,
        "text": text.strip(),
        "category": category,
        "chains": ["solana"],
        "balance_relevant": balance_relevant,
        "priority": priority,
        "reason": reason.strip(),
        "personalized": True,
        "analysis_only": analysis_only,
    }


def _memory_summary(memories: Sequence[Dict[str, Any]]) -> str:
    parts: List[str] = []
    for memory in memories[:8]:
        if str(memory.get("memory_type") or "") not in {"preference", "constraint"}:
            continue
        content = str(memory.get("content") or "").strip()
        if content and content not in parts:
            parts.append(content[:60])
    return "；".join(parts[:3])


def build_recommendation_candidates(
    *,
    connected: Optional[bool],
    balance_summary: Optional[str],
    wallet_tokens_snapshot: Optional[Dict[str, Any]] = None,
    memories: Optional[Sequence[Dict[str, Any]]] = None,
    events: Optional[Sequence[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """从脱敏后的持仓、记忆和已验证事件构造可解释候选。"""
    candidates: List[Dict[str, Any]] = []
    rows = _wallet_rows(wallet_tokens_snapshot)
    risky_rows = [
        row
        for row in rows
        if row["symbol"] not in _STABLE_SYMBOLS and row["usd"] >= 0.01
    ]
    total_usd = sum(max(0.0, row["usd"]) for row in rows)

    for index, row in enumerate(risky_rows[:3]):
        symbol = row["symbol"]
        candidates.append(
            _candidate(
                f"holding_review_{symbol.lower()}",
                f"分析我持有的 {symbol} 当前盈亏、流动性和主要风险",
                "portfolio",
                112 - index * 4,
                f"当前持有 {symbol}，估值约 ${row['usd']:.2f}",
            )
        )

    if total_usd > 0 and risky_rows:
        top = risky_rows[0]
        share = top["usd"] / total_usd if total_usd else 0.0
        candidates.append(
            _candidate(
                "portfolio_concentration",
                f"检查我的 {top['symbol']} 与其他持仓是否过度集中",
                "risk",
                106 if share >= 0.25 else 82,
                f"最大风险资产占当前已估值资产约 {share:.0%}",
            )
        )

    sol = next((row for row in rows if row["symbol"] == "SOL"), None)
    if sol:
        sol_amount = _parse_number(sol.get("amount"))
        candidates.append(
            _candidate(
                "wallet_gas_reserve",
                "检查我的 SOL 是否足够支付后续交易网络费",
                "tools",
                104 if sol_amount < 0.05 else 70,
                f"当前 SOL 余额约 {sol_amount:.4f}",
            )
        )

    memory_text = _memory_summary(list(memories or []))
    if memory_text:
        candidates.append(
            _candidate(
                "memory_risk_check",
                "按照我保存的风险偏好和单笔限制检查当前持仓",
                "memory",
                109,
                f"已保存偏好：{memory_text}",
            )
        )

    seen_event_ids: set[str] = set()
    for event in list(events or [])[:8]:
        event_type = str(event.get("event_type") or "")
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        input_symbol = _clean_symbol(payload.get("input_symbol"))
        output_symbol = _clean_symbol(payload.get("output_symbol"))
        if not input_symbol or not output_symbol:
            continue
        amount = str(payload.get("amount") or "").strip()[:20]
        pair_id = f"{input_symbol.lower()}_{output_symbol.lower()}"
        if event_type == "swap_success" and "recent_success" not in seen_event_ids:
            candidates.append(
                _candidate(
                    f"recent_success_{pair_id}",
                    f"复盘最近 {amount + ' ' if amount else ''}{input_symbol} → {output_symbol} 交易的当前盈亏和来源",
                    "history",
                    125,
                    "存在最近已验证成功交易，可核对结果与 Noa/外部来源",
                )
            )
            seen_event_ids.add("recent_success")
        elif event_type == "swap_failed" and "recent_failed" not in seen_event_ids:
            candidates.append(
                _candidate(
                    f"recent_failed_{pair_id}",
                    f"解释最近 {input_symbol} → {output_symbol} 失败原因，并给出安全的修正步骤",
                    "history",
                    118,
                    str(payload.get("error") or "最近存在失败交易")[:100],
                )
            )
            seen_event_ids.add("recent_failed")

    for raw in _RAW:
        if connected is False and raw.get("balance_relevant"):
            continue
        if (
            connected is True
            and balance_summary is not None
            and raw.get("id") == "small_buy"
            and _balance_looks_small(balance_summary)
        ):
            continue
        row = dict(raw)
        row.update(
            {
                "reason": "通用安全兜底",
                "personalized": False,
                "analysis_only": row.get("category") != "trading",
            }
        )
        candidates.append(row)

    deduped: List[Dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_texts: set[str] = set()
    for row in sorted(candidates, key=lambda item: int(item.get("priority") or 0), reverse=True):
        prompt_id = str(row.get("id") or "").strip()
        text = str(row.get("text") or "").strip()
        normalized = re.sub(r"\s+", "", text).lower()
        if not prompt_id or not text or prompt_id in seen_ids or normalized in seen_texts:
            continue
        seen_ids.add(prompt_id)
        seen_texts.add(normalized)
        deduped.append(row)
    return deduped


def recommendation_context_hash(
    *,
    wallet_tokens_snapshot: Optional[Dict[str, Any]],
    memories: Sequence[Dict[str, Any]],
    events: Sequence[Dict[str, Any]],
    recent_user_messages: Sequence[str],
) -> str:
    """上下文变化即失效；不把地址、mint 或签名写入 hash 输入。"""
    safe_rows = [
        {
            "symbol": row["symbol"],
            "amount": row["amount"],
            "usd": round(float(row["usd"]), 2),
        }
        for row in _wallet_rows(wallet_tokens_snapshot)
    ]
    safe_memories = [
        {
            "id": str(row.get("id") or ""),
            "updated_at": str(row.get("updated_at") or ""),
            "content": str(row.get("content") or "")[:120],
        }
        for row in memories[:12]
    ]
    safe_events = [
        {
            "key": str(row.get("event_key") or row.get("id") or ""),
            "type": str(row.get("event_type") or ""),
            "occurred_at": str(row.get("occurred_at") or ""),
        }
        for row in events[:12]
    ]
    payload = {
        "tokens": safe_rows,
        "memories": safe_memories,
        "events": safe_events,
        "recent_messages": [str(value)[:160] for value in recent_user_messages[:20]],
        "version": 2,
    }
    return sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _recently_asked(candidate: Dict[str, Any], messages: Sequence[str]) -> bool:
    text = re.sub(r"\s+", "", str(candidate.get("text") or "")).lower()
    recent = {re.sub(r"\s+", "", str(value)).lower() for value in messages if str(value).strip()}
    return text in recent


def _diverse_rules_selection(candidates: Sequence[Dict[str, Any]], limit: int) -> List[Dict[str, Any]]:
    selected: List[Dict[str, Any]] = []
    category_counts: Dict[str, int] = {}
    for row in candidates:
        category = str(row.get("category") or "other")
        if category_counts.get(category, 0) >= 1 and len(selected) < min(limit, 3):
            continue
        selected.append(row)
        category_counts[category] = category_counts.get(category, 0) + 1
        if len(selected) >= limit:
            return selected
    for row in candidates:
        if row not in selected:
            selected.append(row)
        if len(selected) >= limit:
            break
    return selected


def _parse_llm_selection(raw_text: str) -> List[Dict[str, Any]]:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    match = _JSON_ARRAY_RE.search(text)
    parsed = json.loads(match.group(0) if match else text)
    return parsed if isinstance(parsed, list) else []


def _llm_rank_and_rewrite(
    candidates: Sequence[Dict[str, Any]],
    *,
    limit: int,
    llm_invoke: Optional[Callable[[List[Dict[str, str]]], str]],
) -> List[Dict[str, Any]]:
    public_candidates = [
        {
            "id": str(row.get("id")),
            "text": str(row.get("text")),
            "category": str(row.get("category")),
            "reason": str(row.get("reason"))[:120],
        }
        for row in candidates[:14]
    ]
    prompt = f"""请从候选中选出最适合当前用户的 {limit} 个问题，并做简洁自然的中文改写。

候选：
{json.dumps(public_candidates, ensure_ascii=False)}

只输出 JSON 数组，每项严格包含：
- id：必须原样使用候选 id，禁止创造新 id
- text：用户点击后直接发送的问题，12～60 个中文字符

要求：
1. 优先具体的持仓、最近交易、失败原因和已保存风险偏好，避免固定菜单感。
2. 四个问题尽量覆盖不同场景，不要语义重复。
3. 不要声称保证收益，不要自动执行交易，不要把分析问题改成买入、卖出或兑换指令。
4. 不得输出钱包地址、mint、签名或任何候选中没有的数据。
只输出 JSON 数组。"""

    if llm_invoke is None:
        from hello_agents.core.llm import HelloAgentsLLM

        model = (os.getenv("RECOMMENDED_PROMPTS_MODEL_ID") or "").strip() or None
        llm = HelloAgentsLLM(
            model=model,
            temperature=0.2,
            # DeepSeek Flash 也可能返回 reasoning_content；为最终 JSON 预留足够空间。
            max_tokens=max(
                600,
                min(int(os.getenv("RECOMMENDED_PROMPTS_MAX_TOKENS", "1600")), 4000),
            ),
            timeout=int(os.getenv("RECOMMENDED_PROMPTS_LLM_TIMEOUT", "12")),
        )
        llm_invoke = lambda messages: llm.invoke(messages)

    raw = llm_invoke(
        [
            {
                "role": "system",
                "content": "你是 Solana 链上交易助手的推荐问题排序器，只输出合法 JSON。",
            },
            {"role": "user", "content": prompt},
        ]
    )
    allowed = {str(row.get("id")): row for row in candidates}
    selected: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for item in _parse_llm_selection(raw):
        if not isinstance(item, dict):
            continue
        prompt_id = str(item.get("id") or "").strip()
        source = allowed.get(prompt_id)
        if not source or prompt_id in seen:
            continue
        rewritten = str(item.get("text") or "").strip()
        if not 8 <= len(rewritten) <= 96:
            rewritten = str(source.get("text") or "")
        if source.get("analysis_only") and _UNSAFE_ANALYSIS_REWRITE_RE.search(rewritten):
            rewritten = str(source.get("text") or "")
        row = dict(source)
        row["text"] = rewritten
        selected.append(row)
        seen.add(prompt_id)
        if len(selected) >= limit:
            break
    return selected


def generate_personalized_recommendations(
    *,
    connected: Optional[bool],
    balance_summary: Optional[str],
    wallet_tokens_snapshot: Optional[Dict[str, Any]] = None,
    memories: Optional[Sequence[Dict[str, Any]]] = None,
    events: Optional[Sequence[Dict[str, Any]]] = None,
    recent_user_messages: Optional[Sequence[str]] = None,
    recently_shown_ids: Optional[Iterable[str]] = None,
    limit: int = 4,
    use_llm: bool = True,
    llm_invoke: Optional[Callable[[List[Dict[str, str]]], str]] = None,
) -> Dict[str, Any]:
    """返回四条个性化推荐；模型失败不会影响页面。"""
    limit = max(1, min(int(limit), 6))
    messages = list(recent_user_messages or [])
    shown = {str(value) for value in (recently_shown_ids or [])}
    all_candidates = build_recommendation_candidates(
        connected=connected,
        balance_summary=balance_summary,
        wallet_tokens_snapshot=wallet_tokens_snapshot,
        memories=memories,
        events=events,
    )
    fresh = [
        row
        for row in all_candidates
        if str(row.get("id")) not in shown and not _recently_asked(row, messages)
    ]
    cooldown_relaxed = len(fresh) < limit
    if cooldown_relaxed:
        fresh.extend(
            row
            for row in all_candidates
            if row not in fresh and not _recently_asked(row, messages)
        )

    source = "rules"
    selected: List[Dict[str, Any]] = []
    if use_llm and fresh:
        try:
            selected = _llm_rank_and_rewrite(
                fresh,
                limit=limit,
                llm_invoke=llm_invoke,
            )
            if selected:
                source = "llm"
        except Exception as exc:
            logger.warning("recommended prompts LLM failed; using rules: %s", exc)

    existing = {str(row.get("id")) for row in selected}
    for row in _diverse_rules_selection(fresh, limit):
        if str(row.get("id")) not in existing:
            selected.append(row)
            existing.add(str(row.get("id")))
        if len(selected) >= limit:
            break

    public: List[Dict[str, Any]] = []
    for row in selected[:limit]:
        public.append(
            {
                key: value
                for key, value in row.items()
                if key not in {"priority", "analysis_only"}
            }
        )
    return {
        "prompts": public,
        "source": source,
        "cooldown_relaxed": cooldown_relaxed,
        "candidate_count": len(all_candidates),
    }
