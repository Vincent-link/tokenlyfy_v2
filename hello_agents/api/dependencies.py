"""Resources shared by HTTP routers, assembled once at application startup."""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Callable
from .trading_storage import TradingStorage, TradingProfileAdapter
from .memory_service import MemoryService
from .price_alerts import WebPushService
from .wallet_auth import WalletAuthStore
from .rate_limit import RateLimiter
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
    execute_chat_turn: ChatExecutor = field(init=False)
    chat_rate_limit_response: Callable[..., Any] = field(init=False)
    expensive_endpoint_rate_limit_response: Callable[..., Any] = field(init=False)
    chat_problem_response: Callable[..., Any] = field(init=False)
