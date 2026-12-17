"""Public, bounded execution telemetry; never serialize an engine's raw payload."""

from __future__ import annotations

import hashlib
import math
import re
from typing import Any

from .i18n import get_locale, normalize_locale, t


TOOL_LABELS = {
    "get_balance": "钱包余额工具",
    "discover_solana_assets": "资产发现工具",
    "inspect_solana_token_risk": "技术检查工具",
    "compare_solana_tokens": "资产对比工具",
    "preview_tx": "交易预览工具",
}
EVENT_TYPES = frozenset({
    "run_started", "tool_started", "tool_completed", "run_completed",
    "run_cancelled", "run_failed",
})
TERMINAL_TYPES = frozenset({"run_completed", "run_cancelled", "run_failed"})
STATUS_LABELS = {
    "success": "查询完成", "error": "查询失败", "timeout": "查询超时",
    "cancelled": "已取消", "denied": "未获准执行",
}


def tool_label(tool_name: str | None, *, locale: str | None = None) -> str:
    """Return localized display label for an allowlisted tool name."""
    key = f"tool.{tool_name}" if tool_name in TOOL_LABELS else "tool.unknown"
    return t(key, locale=locale)


def status_label(status: str | None, *, locale: str | None = None) -> str:
    """Return localized display label for a tool completion status."""
    key = f"tool_status.{status}" if status in STATUS_LABELS else "tool_status.unconfirmed"
    return t(key, locale=locale)


_ALL_TOOL_PREFIXES: dict[str, str] = {
    t(f"tool.{name}", locale=loc): name
    for name in (*TOOL_LABELS.keys(), "unknown")
    for loc in ("zh", "en")
}


class PublicEngineTrace:
    """One request, one run. Drop malformed, repeated and post-terminal events.

    IDs supplied by providers can contain arbitrary text: public call IDs are
    hashes. No balances, parameters, tool results or exception text cross here.
    This is execution telemetry, not a resumable transaction journal.
    """

    def __init__(self, limit: int = 128):
        self.limit = max(1, min(256, limit))
        self.events: list[dict[str, Any]] = []
        self._run_id: str | None = None
        self._sequence = 0
        self._terminal = False

    def record(self, event: Any) -> dict[str, Any] | None:
        if not isinstance(event, dict) or self._terminal:
            return None
        kind = event.get("type")
        run_id = event.get("run_id")
        sequence = event.get("sequence")
        if not isinstance(kind, str) or kind not in EVENT_TYPES:
            return None
        if not isinstance(run_id, str) or not re.fullmatch(r"[a-fA-F0-9-]{32,36}", run_id):
            return None
        if type(sequence) is not int or not self._sequence < sequence <= 10000:
            return None
        if self._run_id is not None and run_id != self._run_id:
            return None
        clean: dict[str, Any] = {"type": kind, "run_id": run_id, "sequence": sequence}
        if kind.startswith("tool_"):
            name = event.get("tool_name")
            call_id = event.get("call_id")
            if not isinstance(call_id, str) or not call_id or len(call_id) > 256:
                return None
            clean["tool_name"] = name if isinstance(name, str) and name in TOOL_LABELS else "unknown"
            clean["call_id"] = hashlib.sha256(call_id.encode()).hexdigest()[:20]
            if kind == "tool_completed":
                status = event.get("status")
                if not isinstance(status, str) or status not in STATUS_LABELS:
                    return None
                clean["status"] = status
        elapsed = event.get("elapsed_ms")
        if (
            isinstance(elapsed, (int, float))
            and not isinstance(elapsed, bool)
            and 0 <= elapsed <= 86400000
            and math.isfinite(elapsed)
        ):
            clean["elapsed_ms"] = round(elapsed)
        if len(self.events) >= self.limit:
            # Reserve the terminal outcome even if an adapter floods progress.
            if kind not in TERMINAL_TYPES:
                return None
            self.events.pop()
        self._run_id = run_id
        self._sequence = sequence
        self._terminal = kind in TERMINAL_TYPES
        self.events.append(clean)
        return clean

    def summary_lines(self, locale: str | None = None) -> list[str]:
        loc = normalize_locale(locale) if locale is not None else get_locale()
        latest: dict[str, dict[str, Any]] = {}
        for event in self.events:
            if event["type"].startswith("tool_"):
                latest[event["call_id"]] = event
        lines: list[str] = []
        for event in latest.values():
            label = tool_label(event.get("tool_name"), locale=loc)
            status = status_label(event.get("status"), locale=loc)
            elapsed = event.get("elapsed_ms")
            if elapsed is not None:
                suffix = (
                    f" ({elapsed / 1000:.1f}s)"
                    if loc == "en"
                    else f"（{elapsed / 1000:.1f} 秒）"
                )
            else:
                suffix = ""
            lines.append(f"{label} · {status}{suffix}")
        return lines

    def merge_steps(self, steps: list[str], locale: str | None = None) -> list[str]:
        """Replace legacy tool progress with outcomes, retain business stages."""
        lines = self.summary_lines(locale=locale)
        if not lines:
            return list(steps)

        def _canonical_key(text: str) -> str:
            prefix = text.split(" · ", 1)[0]
            return _ALL_TOOL_PREFIXES.get(prefix, prefix)

        keys = {_canonical_key(line) for line in lines}
        output: list[str] = []
        inserted: set[str] = set()
        for step in steps:
            key = _canonical_key(step)
            if key in keys:
                if key not in inserted:
                    output.extend(line for line in lines if _canonical_key(line) == key)
                    inserted.add(key)
            else:
                output.append(step)
        output.extend(line for line in lines if _canonical_key(line) not in inserted)
        return output
