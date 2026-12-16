"""Pydantic v2 API request and response contract models for OpenAPI generation."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


def json_body_openapi(model: type[BaseModel]) -> Dict[str, Any]:
    """Attach a Pydantic model as an OpenAPI requestBody schema without changing runtime error codes."""
    return {
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": model.model_json_schema(),
                }
            },
        }
    }


# ---- Health ----

class HealthResponse(BaseModel):
    status: str
    solana_trading_enabled: bool
    swap_api: str
    database_dialect: str = "sqlite"
    llm_ok: bool
    llm_error: Optional[str] = None


class ReadinessResponse(BaseModel):
    status: Literal["ready", "degraded"]
    checks: Dict[str, Any]


# ---- Auth ----

class WalletNonceRequest(BaseModel):
    address: str
    origin: Optional[str] = None


class WalletNonceResponse(BaseModel):
    ok: bool
    challenge_id: str
    nonce: str
    message: str
    sign_in_input: Dict[str, Any]
    expires_at: str


class WalletConnectionPayload(BaseModel):
    chain_id: str
    address: str


class WalletLinkRequest(BaseModel):
    connections: List[WalletConnectionPayload]
    message: str
    signature: str
    challenge_id: Optional[str] = None


class WalletLinkResponse(BaseModel):
    ok: bool
    user_id: str
    auth_token: Optional[str] = None
    auth_expires_at: str
    connections: List[WalletConnectionPayload]
    summary: str
    sync_status: str


class WalletSessionResponse(BaseModel):
    ok: bool
    user_id: str
    address: Optional[str] = None
    expires_at: Optional[str] = None


# ---- Chat & Sessions ----

class ChatSelectedAssetPayload(BaseModel):
    symbol: str
    mint: str
    name: Optional[str] = None
    logo_uri: Optional[str] = None


class ChatTurnRequest(BaseModel):
    message: str
    user_id: Optional[str] = None
    session_id: Optional[str] = None
    selected_assets: Optional[List[ChatSelectedAssetPayload]] = None


class ChatTurnResponse(BaseModel):
    ok: bool
    reply: str
    session_id: str
    user_id: Optional[str] = None
    quick_actions: List[Dict[str, Any]] = Field(default_factory=list)
    swap_intent: Optional[Dict[str, Any]] = None
    portfolio_card: Optional[Dict[str, Any]] = None
    deposit_card: Optional[Dict[str, Any]] = None
    price_alert_draft: Optional[Dict[str, Any]] = None
    memory_update: Optional[Dict[str, Any]] = None
    stream_mode: Optional[str] = None
    delivery_mode: Optional[str] = None


class TradeStatusRequest(BaseModel):
    session_id: str
    status: Literal["pending", "success", "failed"]
    request_id: Optional[str] = None
    amount: Optional[str] = None
    input_symbol: Optional[str] = None
    output_symbol: Optional[str] = None
    stage: Optional[str] = None
    error_code: Optional[str] = None


class PostSwapSuggestionsRequest(BaseModel):
    session_id: str
    request_id: str


class ChatSessionListResponse(BaseModel):
    ok: bool
    user_id: str
    sessions: List[Dict[str, Any]]


class ChatSessionDetailResponse(BaseModel):
    ok: bool
    session_id: str
    user_id: str
    messages: List[Dict[str, Any]]


# ---- Context, Portfolio, Activities, Recommendations ----

class UserContextResponse(BaseModel):
    ok: bool
    user_id: str
    connected: bool
    wallet_connections: List[Dict[str, Any]]
    balance_summary: Optional[str] = None
    synced_at: Optional[str] = None


class PortfolioResponse(BaseModel):
    ok: bool
    user_id: str
    connections: List[Dict[str, Any]]
    summary: str
    by_chain: Dict[str, str]
    by_chain_positions: Dict[str, Any]
    by_chain_tokens: Dict[str, Any]
    errors: List[str]
    synced_at: Optional[str] = None
    as_of: Optional[str] = None
    from_cache: bool
    sync_status: str
    coverage: Dict[str, int]


class CostBasisSaveRequest(BaseModel):
    signature: str
    mint: str
    cost_usd: Optional[Any] = None
    note: str = ""
    user_id: Optional[str] = None


class WalletActivitiesResponse(BaseModel):
    ok: bool
    user_id: str
    address: Optional[str] = None
    activities: List[Dict[str, Any]]
    analytics: Dict[str, Any]
    from_cache: bool
    sync_status: str
    as_of: Optional[str] = None


class RecommendedPromptsResponse(BaseModel):
    ok: bool
    user_id: Optional[str] = None
    prompts: List[Dict[str, Any]]
    source: str
    cache_hit: bool


# ---- Alerts & Push ----

class PriceAlertCreateRequest(BaseModel):
    mint: str
    symbol: str
    direction: Literal["below", "above"]
    threshold_usd: float
    chain: str = "solana"


class PriceAlertUpdateRequest(BaseModel):
    status: Literal["active", "paused", "cancelled"]


class PushSubscriptionKeys(BaseModel):
    p256dh: str
    auth: str


class PushSubscriptionRequest(BaseModel):
    endpoint: str
    keys: Optional[PushSubscriptionKeys] = None


class PriceAlertListResponse(BaseModel):
    ok: bool
    alerts: List[Dict[str, Any]]


# ---- Memory ----

class MemoryCreateRequest(BaseModel):
    candidate: Optional[Dict[str, Any]] = None
    candidates: Optional[List[Dict[str, Any]]] = None
    session_id: Optional[str] = None
    source_message_id: Optional[int] = None


class MemoryForgetRequest(BaseModel):
    namespace: Optional[str] = None
    query: Optional[str] = None
    memory_ids: Optional[List[str]] = None
    all: Optional[bool] = None
    session_id: Optional[str] = None
    source_message_id: Optional[int] = None


class MemoryProposalDismissRequest(BaseModel):
    session_id: str
    source_message_id: int


class MemoryUpdateRequest(BaseModel):
    content: Optional[str] = None
    structured_value: Optional[Dict[str, Any]] = None
    importance: Optional[float] = None
    expires_at: Optional[str] = None


class MemoryListResponse(BaseModel):
    ok: bool
    memories: List[Dict[str, Any]]
