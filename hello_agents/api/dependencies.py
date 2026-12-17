"""Resources shared by HTTP routers, assembled once at application startup."""

from __future__ import annotations
import asyncio
from dataclasses import dataclass, field
import time
from typing import Any, Callable
import weakref
import hello_agents.api.configuration as configuration_module
from .trading_storage import TradingStorage, TradingProfileAdapter
from .memory_service import MemoryService
from .price_alerts import WebPushService
from .wallet_auth import WalletAuthStore
from .rate_limit import RateLimiter
from .settings import AppSettings
from .chat_runtime import (
    ChatRuntimeConfig,
    ExpensiveEndpointRateLimitConfig,
    RedisSessionTurnRegistry,
    SessionTurnRegistry,
)
from hello_agents.solana_trading import SolanaTradingService, TradeIntentStore
from .services.chat_types import ChatExecutor


@dataclass
class ApplicationServices:
    storage: TradingStorage
    profile_store: TradingProfileAdapter
    memory_service: MemoryService
    push_service: WebPushService
    auth_store: WalletAuthStore
    trade_intents: TradeIntentStore
    solana_trading: SolanaTradingService
    rate_limiter: RateLimiter
    chat_runtime: ChatRuntimeConfig
    expensive_rate_limits: ExpensiveEndpointRateLimitConfig
    chat_turns: SessionTurnRegistry | RedisSessionTurnRegistry
    auth_lookup_timeout_seconds: float
    production: bool
    llm_probe_error: str | None
    coingecko_client: Any = None
    llm_runtime_error: str | None = None
    llm_runtime_error_at: float = 0.0
    llm_probe_checked_at: float = 0.0
    settings: AppSettings | None = None
    _llm_probe_locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = field(
        default_factory=weakref.WeakKeyDictionary,
        init=False,
        repr=False,
    )
    execute_chat_turn: ChatExecutor = field(init=False)
    chat_rate_limit_response: Callable[..., Any] = field(init=False)
    expensive_endpoint_rate_limit_response: Callable[..., Any] = field(init=False)
    chat_problem_response: Callable[..., Any] = field(init=False)

    def get_llm_probe_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        lock = self._llm_probe_locks.get(loop)
        if lock is None:
            lock = asyncio.Lock()
            self._llm_probe_locks[loop] = lock
        return lock

    def record_llm_runtime_failure(self, exc: BaseException) -> None:
        err = configuration_module.classify_llm_runtime_readiness_error(exc)
        if err:
            self.llm_runtime_error = err
            self.llm_runtime_error_at = time.monotonic()

    def record_llm_runtime_success(self) -> None:
        self.llm_runtime_error = None
        self.llm_runtime_error_at = 0.0
