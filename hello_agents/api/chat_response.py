"""Display compatibility for replies saved before tool protocol validation."""

from __future__ import annotations

from typing import Any

from hello_agents.agents.tool_use_agent import (
    TOOL_PROTOCOL_RECOVERY_REPLY,
    is_tool_protocol_artifact,
)


def repair_protocol_artifact_history(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Expose old protocol-only replies as retryable errors without rewriting storage."""
    result = []
    for message in messages:
        content = message.get("content")
        if message.get("role") != "assistant" or not isinstance(content, str) or not is_tool_protocol_artifact(content):
            result.append(message)
            continue
        meta = message.get("meta")
        result.append({
            **message,
            "content": TOOL_PROTOCOL_RECOVERY_REPLY,
            "meta": {
                **(meta if isinstance(meta, dict) else {}),
                "reply_state": "recoverable_error",
                "error_code": "TOOL_EVIDENCE_UNAVAILABLE",
                "retryable": True,
                "quick_actions": [],
                "swap_intent": None,
                "trade_draft": None,
                "deposit_card": None,
                "price_alert_draft": None,
                "actions_source": "deterministic_fallback",
                "actions_model": None,
                "actions_reason": "tool_protocol_unavailable",
            },
        })
    return result
