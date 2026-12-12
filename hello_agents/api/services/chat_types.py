"""Internal contracts for the chat pipeline and its event callbacks."""

from __future__ import annotations

from typing import Any, Awaitable, Callable, Protocol

ChatResult = dict[str, Any]
CancelCheck = Callable[[], bool] | None
EventSink = Callable[[dict[str, Any]], Awaitable[None]] | None
StatusSink = Callable[[str], Awaitable[None]]


class EmitEvent(Protocol):
    async def __call__(self, kind: str, **payload: Any) -> None: ...


class ChatExecutor(Protocol):
    async def __call__(
        self,
        *,
        user_id: str,
        message: str,
        session_id: str,
        on_event: EventSink = None,
        cancel_check: CancelCheck = None,
        selected_assets: list[dict[str, str]] | None = None,
    ) -> ChatResult: ...
