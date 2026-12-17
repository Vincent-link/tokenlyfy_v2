"""Dynamic context budgeting and rolling session summaries for the trading assistant."""

from __future__ import annotations

from .chat_assets import message_with_asset_context, selected_assets_from_meta

import json
import os
import re
from dataclasses import asdict, dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


def estimate_tokens(value: Any) -> int:
    """Conservative dependency-free token estimate for mixed Chinese/English text."""
    if value is None:
        return 0
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if not value:
        return 0
    ascii_chars = sum(1 for char in value if ord(char) < 128)
    non_ascii_chars = len(value) - ascii_chars
    return max(1, (ascii_chars + 3) // 4 + non_ascii_chars)


_SMALL_TOKEN_RE = re.compile(r"(?:^|[-_/:.])(?:mini|nano|turbo)(?:$|[-_/:.])")


def resolve_context_window(model_id: Optional[str] = None) -> int:
    explicit = (os.getenv("TRADING_CONTEXT_WINDOW") or "").strip()
    if explicit:
        try:
            return max(8_192, int(explicit))
        except ValueError:
            pass
    model = (model_id or os.getenv("LLM_MODEL_ID") or "").lower()
    configured = {
        "small": int(os.getenv("TRADING_SMALL_CONTEXT_WINDOW", "32768")),
        "default": int(os.getenv("TRADING_DEFAULT_CONTEXT_WINDOW", "65536")),
        "large": int(os.getenv("TRADING_LARGE_CONTEXT_WINDOW", "131072")),
    }
    if "flash-lite" in model:
        return configured["small"]
    if "gemini" in model:
        gemini_explicit = (os.getenv("TRADING_GEMINI_CONTEXT_WINDOW") or "").strip()
        if gemini_explicit:
            try:
                return max(8_192, int(gemini_explicit))
            except ValueError:
                pass
        return configured["large"]
    if any(name in model for name in ("pro", "reason", "long", "128k", "200k")):
        return configured["large"]
    if _SMALL_TOKEN_RE.search(model):
        return configured["small"]
    return configured["default"]


@dataclass(frozen=True)
class ContextBudget:
    context_window: int
    reserved_output: int
    fixed_prompt: int
    working_memory: int
    recent_messages: int
    session_summary: int
    long_term_memory: int
    safety_margin: int

    def to_dict(self) -> Dict[str, int]:
        return asdict(self)


class ContextBudgetManager:
    """Allocate model context by tokens instead of a fixed number of turns."""

    def __init__(self, context_window: Optional[int] = None):
        self.context_window = context_window or resolve_context_window()

    def allocate(self) -> ContextBudget:
        total = max(8_192, self.context_window)
        reserved_output = max(2_048, int(total * 0.30))
        usable = total - reserved_output
        return ContextBudget(
            context_window=total,
            reserved_output=reserved_output,
            fixed_prompt=max(1_024, int(usable * 0.20)),
            working_memory=max(1_024, int(usable * 0.20)),
            recent_messages=max(2_048, int(usable * 0.30)),
            session_summary=max(768, int(usable * 0.10)),
            long_term_memory=max(768, int(usable * 0.15)),
            safety_margin=max(512, int(usable * 0.05)),
        )

    @classmethod
    def for_model(cls, model_id: Optional[str]) -> "ContextBudgetManager":
        return cls(resolve_context_window(model_id))


def select_recent_messages(
    messages: Sequence[Dict[str, Any]],
    token_budget: int,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Return (older, recent), preserving chronological order and complete tail turns."""
    if not messages:
        return [], []
    selected: List[Dict[str, Any]] = []
    used = 0
    for message in reversed(messages):
        cost = estimate_tokens(message.get("content")) + 8
        if selected and used + cost > token_budget:
            break
        selected.append(message)
        used += cost
    selected.reverse()
    split_at = len(messages) - len(selected)
    return list(messages[:split_at]), selected


_SYMBOL_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]{1,9})(?![A-Za-z0-9])")
_CONSTRAINT_MARKERS = (
    "不要",
    "不买",
    "不碰",
    "只做",
    "只看",
    "必须",
    "不超过",
    "至少",
    "风险偏好",
    "记住",
)


def _compact_line(role: str, content: str, max_chars: int = 240) -> str:
    text = re.sub(r"\s+", " ", content or "").strip()
    if len(text) > max_chars:
        text = text[:max_chars].rstrip() + "…"
    label = "用户" if role == "user" else "助手"
    return f"- {label}：{text}"


_PINNED_HEADER_RE = re.compile(
    r"^(?:【当前目标】|【已识别关键约束】|【涉及资产】|【未完成事项】)"
)


def _extract_raw_transcript(previous_summary: str) -> str:
    """Recover raw transcript lines from a legacy summary that lacked state['transcript']."""
    if not previous_summary:
        return ""
    transcript_lines: List[str] = []
    in_pinned_block = False
    for line in previous_summary.splitlines():
        if _PINNED_HEADER_RE.match(line):
            in_pinned_block = True
            continue
        if in_pinned_block:
            if line.startswith("- ") and not line.startswith("- 用户：") and not line.startswith("- 助手："):
                continue
            in_pinned_block = False
        transcript_lines.append(line)
    return "\n".join(transcript_lines).strip()


def build_rolling_summary(
    previous_summary: str,
    messages: Iterable[Dict[str, Any]],
    token_budget: int,
    previous_state: Optional[Dict[str, Any]] = None,
) -> Tuple[str, Dict[str, Any]]:
    """Build a deterministic, bounded summary without another latency-sensitive LLM call."""
    prior_state = previous_state or {}
    lines: List[str] = []
    prior_transcript = str(prior_state.get("transcript") or "").strip()
    if not prior_transcript and previous_summary:
        prior_transcript = _extract_raw_transcript(previous_summary.strip())
    if prior_transcript:
        lines.append(prior_transcript)
    constraints: List[str] = [str(value) for value in prior_state.get("constraints") or []]
    symbols: List[str] = [str(value) for value in prior_state.get("selected_assets") or []]
    pending_actions: List[str] = [str(value) for value in prior_state.get("pending_actions") or []]
    current_goal = str(prior_state.get("current_goal") or "")
    for message in messages:
        content = str(message.get("content") or "").strip()
        if not content:
            continue
        role = str(message.get("role") or "assistant")
        lines.append(_compact_line(role, content))
        if role == "user":
            current_goal = re.sub(r"\s+", " ", content)[:240]
            if any(marker in content for marker in ("下一步", "之后", "稍后", "还要", "待处理")):
                pending_actions.append(current_goal)
        if role == "user" and any(marker in content for marker in _CONSTRAINT_MARKERS):
            constraints.append(re.sub(r"\s+", " ", content)[:240])
        for symbol in _SYMBOL_RE.findall(content):
            if symbol not in {"USD", "USDT", "USDC", "API", "JSON", "SOLANA"} and symbol not in symbols:
                symbols.append(symbol)
    max_chars = max(600, token_budget * 2)
    constraints = list(dict.fromkeys(value for value in constraints if value))[-12:]
    symbols = list(dict.fromkeys(value for value in symbols if value))[-20:]
    pending_actions = list(dict.fromkeys(value for value in pending_actions if value))[-8:]
    pinned: List[str] = []
    if current_goal:
        pinned.append("【当前目标】" + current_goal)
    if constraints:
        pinned.append("【已识别关键约束】\n" + "\n".join(f"- {value}" for value in constraints))
    if symbols:
        pinned.append("【涉及资产】" + ", ".join(symbols))
    if pending_actions:
        pinned.append("【未完成事项】\n" + "\n".join(f"- {value}" for value in pending_actions))
    pinned_text = "\n".join(pinned)
    transcript = "\n".join(lines)
    transcript_budget = max(200, max_chars - len(pinned_text) - 20)
    if len(transcript) > transcript_budget:
        transcript = "【更早会话摘要】\n" + transcript[-(transcript_budget - 12) :]
    summary = "\n".join(value for value in (pinned_text, transcript) if value)
    state = {
        "constraints": constraints[-12:],
        "selected_assets": symbols[-20:],
        "current_goal": current_goal,
        "pending_actions": pending_actions,
        "transcript": transcript,
        "summary_version": 2,
    }
    return summary, state


def prepare_session_context(
    storage: Any,
    session_id: str,
    *,
    model_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Select recent messages and persist a rolling summary for messages that fell out."""
    budget = ContextBudgetManager.for_model(model_id).allocate()
    current = storage.get_session_summary(session_id) or {}
    summarized_through = int(current.get("summarized_through_message_id") or 0)
    rows = storage.list_messages(
        session_id,
        after_id=summarized_through if summarized_through > 0 else None,
        limit=500,
        latest=True,
    )
    # 旧会话可能把模型生成的“下一步你可以”菜单持久化在正文中。菜单不是
    # 会话事实，也不能再次进入模型上下文，否则占位符动作会递归污染后续回答。
    from .trading_chat_ui import strip_inline_action_section

    rows = [
        {
            **row,
            "content": strip_inline_action_section(str(row.get("content") or "")),
        }
        if str(row.get("role") or "") == "assistant"
        else row
        for row in rows
    ]
    older, recent = select_recent_messages(rows, budget.recent_messages)
    new_older = [row for row in older if int(row.get("id") or 0) > summarized_through]
    summary = str(current.get("summary") or "")
    state = current.get("state") or {}
    if new_older:
        summary, state = build_rolling_summary(
            summary,
            new_older,
            budget.session_summary,
            previous_state=state,
        )
        summarized_through = max(int(row.get("id") or 0) for row in new_older)
        storage.upsert_session_summary(
            session_id,
            summary=summary,
            state=state,
            summarized_through_message_id=summarized_through,
            token_count=estimate_tokens(summary),
        )
    return {
        "messages": [{"role": row["role"], "content": message_with_asset_context(
            row["content"], selected_assets_from_meta(row.get("meta")) if row["role"] == "user" else [],
        )} for row in recent],
        # Action selection needs entity references and recent action IDs, kept
        # separate from the primary model's plain-text conversation history.
        "action_history": [
            {key: row[key] for key in ("role", "content", "meta", "created_at") if key in row}
            for row in recent[-8:]
        ],
        "summary": summary,
        "state": state,
        "budget": budget.to_dict(),
        "total_messages": len(rows),
        "recent_messages": len(recent),
        "summarized_messages": len(older),
    }
