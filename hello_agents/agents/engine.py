"""Small application-facing engine contract; production uses the native loop.

Engine selection is code-injected, never driven by a chat request or environment
variable. Observability is deliberately separate from model/tool transcripts.
"""

from __future__ import annotations

import hashlib
import os
import queue
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Protocol, runtime_checkable


EngineEvent = Dict[str, Any]
EventCallback = Callable[[EngineEvent], None]


@runtime_checkable
class AgentEngine(Protocol):
    system_prompt: str
    last_thinking: str
    last_tool_results: List[Dict[str, str]]

    def run(
        self,
        messages: List[Dict[str, Any]],
        *,
        on_event: Optional[EventCallback] = None,
        **kwargs: Any,
    ) -> str: ...

    def run_stream(
        self,
        messages: List[Dict[str, Any]],
        *,
        on_event: Optional[EventCallback] = None,
        **kwargs: Any,
    ) -> str: ...


EngineFactory = Callable[..., AgentEngine]


def create_native_engine(**kwargs: Any) -> AgentEngine:
    """The only built-in production factory; no external-runtime fallback."""
    from .tool_use_agent import ToolUseAgent

    return ToolUseAgent(**kwargs)


# An observer is untrusted application code: a broken/hung callback must not
# stall the loop or create an unbounded number of notification threads.
_OBSERVER_SLOTS: Optional[threading.BoundedSemaphore] = None
_OBSERVER_SLOTS_LOCK = threading.Lock()
_STOP = object()


def _default_observer_limit() -> int:
    raw_explicit = (os.getenv("TRADING_OBSERVER_MAX_CONCURRENCY") or "").strip()
    if raw_explicit:
        try:
            return max(4, min(int(raw_explicit), 256))
        except ValueError:
            pass
    raw_pool = (os.getenv("API_THREADPOOL_WORKERS") or "").strip()
    if raw_pool:
        try:
            return max(48, min(int(raw_pool), 256))
        except ValueError:
            pass
    return 48


def configure_observer_slots(limit: Optional[int] = None) -> Optional[threading.BoundedSemaphore]:
    """Configure or reset the bounded observer semaphore before requests arrive."""
    global _OBSERVER_SLOTS
    with _OBSERVER_SLOTS_LOCK:
        if limit is None:
            _OBSERVER_SLOTS = None
        else:
            bounded = max(4, min(int(limit), 256))
            _OBSERVER_SLOTS = threading.BoundedSemaphore(bounded)
        return _OBSERVER_SLOTS


def get_observer_slots() -> threading.BoundedSemaphore:
    """Return the active observer semaphore, creating it lazily if unset."""
    global _OBSERVER_SLOTS
    existing = _OBSERVER_SLOTS
    if existing is not None:
        return existing
    with _OBSERVER_SLOTS_LOCK:
        if _OBSERVER_SLOTS is None:
            _OBSERVER_SLOTS = threading.BoundedSemaphore(_default_observer_limit())
        return _OBSERVER_SLOTS


class RunEvents:
    """Ordered, sanitized, best-effort delivery with one generated terminal.

    Fast callbacks are drained before return (at most 50 ms). A saturated observer
    pool, full queue, or stalled callback may lose delivery, never affect execution.
    The application must not use this telemetry channel as a permission gate.
    """

    def __init__(self, callback: Optional[EventCallback], known_tools: set[str]):
        self.run_id = str(uuid.uuid4())
        self.sequence = 0
        self.started_at = time.monotonic()
        self.terminal = False
        self.known_tools = known_tools
        self._queue: queue.Queue[Any] = queue.Queue(maxsize=256)
        self._done = threading.Event()
        slots = get_observer_slots()
        self._active = bool(callback and slots.acquire(blocking=False))
        if self._active:
            def deliver() -> None:
                try:
                    while True:
                        event = self._queue.get()
                        if event is _STOP:
                            return
                        try:
                            callback(event)  # type: ignore[misc]
                        except BaseException:
                            # No callback exception text belongs in logs/events.
                            pass
                finally:
                    slots.release()
                    self._done.set()

            try:
                threading.Thread(target=deliver, name="agent-events", daemon=True).start()
            except Exception:
                self._active = False
                slots.release()

    def emit(
        self,
        event_type: str,
        *,
        tool_name: str = "",
        call_id: str = "",
        status: Optional[str] = None,
        elapsed_ms: Optional[int] = None,
    ) -> None:
        if self.terminal:
            return
        self.sequence += 1
        event: EngineEvent = {
            "type": event_type,
            "run_id": self.run_id,
            "sequence": self.sequence,
        }
        if tool_name:
            event["tool_name"] = tool_name if tool_name in self.known_tools else "unknown"
        if call_id:
            # Provider-controlled IDs are not a safe place to reflect arbitrary
            # text. Keep stable correlation within the run without exposing it.
            event["call_id"] = (
                "call_" + hashlib.sha256(str(call_id).encode()).hexdigest()[:16]
            )
        if status is not None:
            event["status"] = status
        if elapsed_ms is not None:
            event["elapsed_ms"] = max(0, int(elapsed_ms))
        if self._active:
            try:
                self._queue.put_nowait(event)
            except queue.Full:
                pass

    def finish(self, event_type: str, status: str) -> None:
        if self.terminal:
            return
        self.emit(
            event_type,
            status=status,
            elapsed_ms=int((time.monotonic() - self.started_at) * 1000),
        )
        self.terminal = True
        if self._active:
            # Reserve shutdown even if an observer fell behind; no worker should
            # wait forever on an empty queue after its invocation has finished.
            while True:
                try:
                    self._queue.put_nowait(_STOP)
                    break
                except queue.Full:
                    try:
                        self._queue.get_nowait()
                    except queue.Empty:
                        pass
            self._done.wait(timeout=0.05)
