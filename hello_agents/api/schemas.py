"""Pydantic v2 API request and response contract models for OpenAPI generation."""

from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Literal, Optional, Tuple
from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

_REGISTERED_OPENAPI_MODELS: Dict[str, type[BaseModel]] = {}


def json_body_openapi(model: type[BaseModel]) -> Dict[str, Any]:
    """Register and attach a Pydantic model via OpenAPI $ref without changing runtime errors."""
    _REGISTERED_OPENAPI_MODELS[model.__name__] = model
    return {
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": {"$ref": f"#/components/schemas/{model.__name__}"},
                }
            },
        }
    }


def register_openapi_schema_customizer(
    app: Any,
    extra_models: Iterable[type[BaseModel]] = (),
) -> None:
    """Populate components.schemas for all registered OpenAPI request/extra models."""
    extra_tuple = tuple(extra_models)
    default_openapi = app.openapi

    def _custom_openapi() -> Dict[str, Any]:
        if getattr(app, "openapi_schema", None):
            return app.openapi_schema
        openapi_schema = default_openapi()
        schemas = openapi_schema.setdefault("components", {}).setdefault("schemas", {})
        for model in list(_REGISTERED_OPENAPI_MODELS.values()) + list(extra_tuple):
            model_schema = model.model_json_schema(
                ref_template="#/components/schemas/{model}"
            )
            defs = model_schema.pop("$defs", None)
            if isinstance(defs, dict):
                for def_name, def_schema in defs.items():
                    schemas.setdefault(def_name, def_schema)
            schemas.setdefault(model.__name__, model_schema)
        app.openapi_schema = openapi_schema
        return openapi_schema

    app.openapi = _custom_openapi


async def read_json_dict(
    req: Optional[Request],
    *,
    max_bytes: int = 65536,
    invalid_error: str = "请求格式无效",
    empty_on_invalid_json: bool = False,
) -> Tuple[Optional[Dict[str, Any]], Optional[JSONResponse]]:
    """Read a bounded JSON object body preserving legacy 400/413 error envelopes."""
    if req is None:
        return ({}, None) if empty_on_invalid_json else (
            None,
            JSONResponse(status_code=400, content={"ok": False, "error": invalid_error}),
        )
    try:
        content_length = int(req.headers.get("content-length") or "0")
    except (TypeError, ValueError):
        content_length = 0
    if content_length > max_bytes:
        return None, JSONResponse(
            status_code=413,
            content={"ok": False, "code": "PAYLOAD_TOO_LARGE", "error": "请求体过大"},
        )
    try:
        raw = await req.body()
    except Exception:
        return ({}, None) if empty_on_invalid_json else (
            None,
            JSONResponse(status_code=400, content={"ok": False, "error": invalid_error}),
        )
    if len(raw) > max_bytes:
        return None, JSONResponse(
            status_code=413,
            content={"ok": False, "code": "PAYLOAD_TOO_LARGE", "error": "请求体过大"},
        )
    try:
        parsed = json.loads(raw or b"{}")
    except (TypeError, ValueError, json.JSONDecodeError):
        if empty_on_invalid_json:
            return {}, None
        return None, JSONResponse(
            status_code=400, content={"ok": False, "error": invalid_error}
        )
    if not isinstance(parsed, dict):
        return None, JSONResponse(
            status_code=400, content={"ok": False, "error": invalid_error}
        )
    return parsed, None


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
    reply_state: Optional[Literal["complete", "recoverable_error"]] = None
    error_code: Optional[str] = None
    retryable: Optional[bool] = None
    reply: str
    session_id: str
    user_id: Optional[str] = None
    quick_actions: List[Dict[str, Any]] = Field(default_factory=list)
    actions_source: Optional[str] = None
    actions_model: Optional[str] = None
    actions_reason: Optional[str] = None
    swap_intent: Optional[Dict[str, Any]] = None
    trade_draft: Optional[Dict[str, Any]] = None
    portfolio_card: Optional[Dict[str, Any]] = None
    deposit_card: Optional[Dict[str, Any]] = None
    price_alert_draft: Optional[Dict[str, Any]] = None
    memory_update: Optional[Dict[str, Any]] = None
    intent: Optional[Dict[str, Any]] = None
    analysis_steps: List[str] = Field(default_factory=list)
    execution_events: List[Dict[str, Any]] = Field(default_factory=list)
    context_usage: Optional[Dict[str, Any]] = None
    assistant_message_id: Optional[int] = None
    stream_mode: Optional[
        Literal[
            "provider_native",
            "deterministic_shortcut",
            "compatibility_fallback",
            "non_stream",
        ]
    ] = None
    delivery_mode: Optional[
        Literal[
            "live_stream",
            "live_stream_reconciled",
            "buffered_verified",
            "deterministic_shortcut",
            "non_stream",
        ]
    ] = None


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
    has_more: bool = False
    next_before_id: Optional[int] = None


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


# ---- Execution Audit ----

class ExecutionAuditPresetsResponse(BaseModel):
    ok: bool
    attribution: str
    presets: List[Dict[str, Any]]


class ExecutionAuditResponse(BaseModel):
    ok: bool = True
    mode: Literal["live_coingecko", "live_geckoterminal", "offline_replay"]
    attribution: str
    input_mint: str
    output_mint: str
    amount_ui: str
    amount_atomic: str
    verdict: Literal["pass", "caution", "block"]
    score: int
    risk_level: Literal["low", "medium", "high", "critical"]
    token: Dict[str, Any]
    top_pool: Optional[Dict[str, Any]] = None
    pools: List[Dict[str, Any]] = Field(default_factory=list)
    security: Optional[Dict[str, Any]] = None
    metrics: Dict[str, Any]
    jupiter_quote_summary: Optional[Dict[str, Any]] = None
    reasons: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    blockers: List[str] = Field(default_factory=list)
    ohlcv_24h: List[Dict[str, Any]] = Field(default_factory=list)
    audited_at: str
    risk_assessment: Optional[Dict[str, Any]] = None
