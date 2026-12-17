/* eslint-disable */
/**
 * AUTO-GENERATED from FastAPI OpenAPI schema by scripts/generate_api_types.py.
 * Do not hand-edit; run `.venv/bin/python scripts/generate_api_types.py` to refresh.
 */

export interface ChatSelectedAssetPayload {
  symbol: string;
  mint: string;
  name?: string | null;
  logo_uri?: string | null;
}

export interface ChatSessionDetailResponse {
  ok: boolean;
  session_id: string;
  user_id: string;
  messages: Array<Record<string, unknown>>;
  has_more?: boolean;
  next_before_id?: number | null;
}

export interface ChatSessionListResponse {
  ok: boolean;
  user_id: string;
  sessions: Array<Record<string, unknown>>;
}

export interface ChatTurnRequest {
  message: string;
  user_id?: string | null;
  session_id?: string | null;
  selected_assets?: Array<ChatSelectedAssetPayload> | null;
}

export interface ChatTurnResponse {
  ok: boolean;
  reply_state?: "complete" | "recoverable_error" | null;
  error_code?: string | null;
  retryable?: boolean | null;
  reply: string;
  session_id: string;
  user_id?: string | null;
  quick_actions?: Array<Record<string, unknown>>;
  actions_source?: string | null;
  actions_model?: string | null;
  actions_reason?: string | null;
  swap_intent?: Record<string, unknown> | null;
  trade_draft?: Record<string, unknown> | null;
  portfolio_card?: Record<string, unknown> | null;
  deposit_card?: Record<string, unknown> | null;
  price_alert_draft?: Record<string, unknown> | null;
  memory_update?: Record<string, unknown> | null;
  intent?: Record<string, unknown> | null;
  analysis_steps?: Array<string>;
  execution_events?: Array<Record<string, unknown>>;
  context_usage?: Record<string, unknown> | null;
  assistant_message_id?: number | null;
  stream_mode?: "provider_native" | "deterministic_shortcut" | "compatibility_fallback" | "non_stream" | null;
  delivery_mode?: "live_stream" | "live_stream_reconciled" | "buffered_verified" | "deterministic_shortcut" | "non_stream" | null;
}

export interface CostBasisSaveRequest {
  signature: string;
  mint: string;
  cost_usd?: unknown | null;
  note?: string;
  user_id?: string | null;
}

export interface ExecutionAuditPresetsResponse {
  ok: boolean;
  attribution: string;
  presets: Array<Record<string, unknown>>;
}

export interface ExecutionAuditResponse {
  ok?: boolean;
  mode: "live_coingecko" | "live_geckoterminal" | "offline_replay";
  attribution: string;
  input_mint: string;
  output_mint: string;
  amount_ui: string;
  amount_atomic: string;
  verdict: "pass" | "caution" | "block";
  score: number;
  risk_level: "low" | "medium" | "high" | "critical";
  token: Record<string, unknown>;
  top_pool?: Record<string, unknown> | null;
  pools?: Array<Record<string, unknown>>;
  security?: Record<string, unknown> | null;
  metrics: Record<string, unknown>;
  jupiter_quote_summary?: Record<string, unknown> | null;
  reasons?: Array<string>;
  warnings?: Array<string>;
  blockers?: Array<string>;
  ohlcv_24h?: Array<Record<string, unknown>>;
  audited_at: string;
  risk_assessment?: Record<string, unknown> | null;
}

export interface HTTPValidationError {
  detail?: Array<ValidationError>;
}

export interface HealthResponse {
  status: string;
  solana_trading_enabled: boolean;
  swap_api: string;
  database_dialect?: string;
  llm_ok: boolean;
  llm_error?: string | null;
}

export interface MemoryCreateRequest {
  candidate?: Record<string, unknown> | null;
  candidates?: Array<Record<string, unknown>> | null;
  session_id?: string | null;
  source_message_id?: number | null;
}

export interface MemoryForgetRequest {
  namespace?: string | null;
  query?: string | null;
  memory_ids?: Array<string> | null;
  all?: boolean | null;
  session_id?: string | null;
  source_message_id?: number | null;
}

export interface MemoryListResponse {
  ok: boolean;
  memories: Array<Record<string, unknown>>;
}

export interface MemoryProposalDismissRequest {
  session_id: string;
  source_message_id: number;
}

export interface MemoryUpdateRequest {
  content?: string | null;
  structured_value?: Record<string, unknown> | null;
  importance?: number | null;
  expires_at?: string | null;
}

export interface PortfolioResponse {
  ok: boolean;
  user_id: string;
  connections: Array<Record<string, unknown>>;
  summary: string;
  by_chain: Record<string, string>;
  by_chain_positions: Record<string, unknown>;
  by_chain_tokens: Record<string, unknown>;
  errors: Array<string>;
  synced_at?: string | null;
  as_of?: string | null;
  from_cache: boolean;
  sync_status: string;
  coverage: Record<string, number>;
}

export interface PostSwapSuggestionsRequest {
  session_id: string;
  request_id: string;
}

export interface PriceAlertCreateRequest {
  mint: string;
  symbol: string;
  direction: "below" | "above";
  threshold_usd: number;
  chain?: string;
}

export interface PriceAlertListResponse {
  ok: boolean;
  alerts: Array<Record<string, unknown>>;
}

export interface PriceAlertUpdateRequest {
  status: "active" | "paused" | "cancelled";
}

export interface PushSubscriptionKeys {
  p256dh: string;
  auth: string;
}

export interface PushSubscriptionRequest {
  endpoint: string;
  keys?: PushSubscriptionKeys | null;
}

export interface ReadinessResponse {
  status: "ready" | "degraded";
  checks: Record<string, unknown>;
}

export interface RecommendedPromptsResponse {
  ok: boolean;
  user_id?: string | null;
  prompts: Array<Record<string, unknown>>;
  source: string;
  cache_hit: boolean;
}

export interface SwapExecutionRequest {
  request_id: string;
  signed_transaction: string;
}

export interface SwapOrderRequest {
  input_mint: string;
  output_mint: string;
  amount: string;
  slippage_bps?: number | null;
}

export interface TradeStatusRequest {
  session_id: string;
  status: "pending" | "success" | "failed";
  request_id?: string | null;
  amount?: string | null;
  input_symbol?: string | null;
  output_symbol?: string | null;
  stage?: string | null;
  error_code?: string | null;
}

export interface UserContextResponse {
  ok: boolean;
  user_id: string;
  connected: boolean;
  wallet_connections: Array<Record<string, unknown>>;
  balance_summary?: string | null;
  synced_at?: string | null;
}

export interface ValidationError {
  loc: Array<string | number>;
  msg: string;
  type: string;
  input?: unknown;
  ctx?: Record<string, unknown>;
}

export interface WalletActivitiesResponse {
  ok: boolean;
  user_id: string;
  address?: string | null;
  activities: Array<Record<string, unknown>>;
  analytics: Record<string, unknown>;
  from_cache: boolean;
  sync_status: string;
  as_of?: string | null;
}

export interface WalletConnectionPayload {
  chain_id: string;
  address: string;
}

export interface WalletLinkRequest {
  connections: Array<WalletConnectionPayload>;
  message: string;
  signature: string;
  challenge_id?: string | null;
}

export interface WalletLinkResponse {
  ok: boolean;
  user_id: string;
  auth_token?: string | null;
  auth_expires_at: string;
  connections: Array<WalletConnectionPayload>;
  summary: string;
  sync_status: string;
}

export interface WalletNonceRequest {
  address: string;
  origin?: string | null;
}

export interface WalletNonceResponse {
  ok: boolean;
  challenge_id: string;
  nonce: string;
  message: string;
  sign_in_input: Record<string, unknown>;
  expires_at: string;
}

export interface WalletSessionResponse {
  ok: boolean;
  user_id: string;
  address?: string | null;
  expires_at?: string | null;
}

export type ApiPath =
  | "/alerts"
  | "/alerts/notifications"
  | "/alerts/notifications/read-all"
  | "/alerts/notifications/{notification_id}/read"
  | "/alerts/push/config"
  | "/alerts/push/subscriptions"
  | "/alerts/{alert_id}"
  | "/chat/sessions"
  | "/chat/sessions/{session_id}"
  | "/health"
  | "/health/live"
  | "/health/ready"
  | "/memory"
  | "/memory/context-preview"
  | "/memory/forget"
  | "/memory/proposal-dismiss"
  | "/memory/{memory_id}"
  | "/prompts/recommended"
  | "/solana/execution-audit"
  | "/solana/execution-audit/presets"
  | "/trading/chat"
  | "/trading/chat/post-swap-suggestions"
  | "/trading/chat/stream"
  | "/trading/chat/trade-status"
  | "/trading/solana/discover"
  | "/trading/solana/rpc"
  | "/trading/solana/swap/execute"
  | "/trading/solana/swap/intents"
  | "/trading/solana/swap/intents/{request_id}"
  | "/trading/solana/swap/intents/{request_id}/reconcile"
  | "/trading/solana/swap/order"
  | "/trading/solana/swap/prepare"
  | "/trading/solana/swap/preview"
  | "/trading/solana/tokens/search"
  | "/trading/solana/tokens/{mint}/risk"
  | "/user/context"
  | "/wallet/activities"
  | "/wallet/auth/logout"
  | "/wallet/auth/nonce"
  | "/wallet/auth/session"
  | "/wallet/cost-basis"
  | "/wallet/link"
  | "/wallet/portfolio";
