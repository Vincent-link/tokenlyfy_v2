import { apiGet } from './client.ts';
import type {
  ExecutionAuditPresetsResponse as GeneratedExecutionAuditPresetsResponse,
  ExecutionAuditResponse as GeneratedExecutionAuditResponse,
} from '../types/api.generated';

export interface ExecutionAuditPreset {
  id: string;
  label: string;
  description: string;
  input_mint: string;
  output_mint: string;
  amount: string;
  scenario: string | null;
  expected_verdict: string;
}

export interface CoinGeckoTokenSnapshot {
  mint: string;
  symbol: string;
  name: string;
  decimals: number;
  image_url?: string;
  coingecko_coin_id?: string | null;
  price_usd?: number | null;
  fdv_usd?: number | null;
  market_cap_usd?: number | null;
  total_reserve_usd?: number | null;
  volume_24h_usd?: number | null;
}

export interface CoinGeckoPoolSnapshot {
  address: string;
  name: string;
  dex_id: string;
  reserve_usd?: number | null;
  pool_created_at?: string | null;
  volume_1h_usd?: number | null;
  volume_24h_usd?: number | null;
  price_change_1h_pct?: number | null;
  price_change_24h_pct?: number | null;
  buys_1h?: number | null;
  sells_1h?: number | null;
  buys_24h?: number | null;
  sells_24h?: number | null;
  unique_traders_24h?: number | null;
  base_token_price_usd?: number | null;
}

export interface CoinGeckoTokenSecurity {
  gt_score?: number | null;
  gt_score_details?: Record<string, number>;
  holder_count?: number | null;
  top_10_holders_pct?: number | null;
  mint_authority_active?: boolean | null;
  freeze_authority_active?: boolean | null;
  is_honeypot?: boolean | null;
  developer_holding_pct?: number | null;
  coingecko_coin_id?: string | null;
}

export interface OhlcvCandle {
  timestamp: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume_usd: number;
}

export interface ExecutionQualityMetrics {
  order_size_usd?: number | null;
  coingecko_reference_price_usd?: number | null;
  jupiter_effective_price_usd?: number | null;
  quote_vs_coingecko_deviation_bps?: number | null;
  jupiter_price_impact_pct?: number | null;
  top_pool_reserve_usd?: number | null;
  total_reserve_usd?: number | null;
  order_to_top_pool_pct?: number | null;
  pool_age_hours?: number | null;
  volume_24h_usd?: number | null;
  buys_24h?: number | null;
  sells_24h?: number | null;
  buy_sell_ratio_24h?: number | null;
  unique_traders_24h?: number | null;
  realized_vol_24h_pct?: number | null;
  max_drawdown_24h_pct?: number | null;
  vwap_24h_usd?: number | null;
  recommended_slippage_bps: number;
}

export interface ExecutionQualityAuditResponse
  extends Omit<
    GeneratedExecutionAuditResponse,
    | 'ok'
    | 'token'
    | 'top_pool'
    | 'pools'
    | 'security'
    | 'metrics'
    | 'jupiter_quote_summary'
    | 'reasons'
    | 'warnings'
    | 'blockers'
    | 'ohlcv_24h'
  > {
  ok: boolean;
  error?: string;
  code?: string;
  token: CoinGeckoTokenSnapshot;
  top_pool?: CoinGeckoPoolSnapshot | null;
  pools: CoinGeckoPoolSnapshot[];
  security?: CoinGeckoTokenSecurity | null;
  metrics: ExecutionQualityMetrics;
  jupiter_quote_summary?: {
    checked_with_jupiter?: boolean;
    router?: string;
    swap_mode?: string;
    out_amount_ui?: number | null;
    price_impact_pct?: number | null;
    route_labels?: string[];
    reason?: string;
  } | null;
  reasons: string[];
  warnings: string[];
  blockers: string[];
  ohlcv_24h: OhlcvCandle[];
}

export interface ExecutionAuditPresetsResponse
  extends Omit<GeneratedExecutionAuditPresetsResponse, 'presets'> {
  presets: ExecutionAuditPreset[];
}

export async function fetchExecutionAuditPresets(options?: {
  signal?: AbortSignal;
}): Promise<ExecutionAuditPresetsResponse> {
  return apiGet<ExecutionAuditPresetsResponse>('/solana/execution-audit/presets', undefined, undefined, {
    signal: options?.signal,
    timeoutMs: 10_000,
  });
}

export async function fetchExecutionAudit(
  params: {
    outputMint: string;
    inputMint?: string;
    amount?: string;
    scenario?: string | null;
  },
  options?: { signal?: AbortSignal },
): Promise<ExecutionQualityAuditResponse> {
  const query: Record<string, string> = {
    output_mint: params.outputMint.trim(),
  };
  if (params.inputMint) query.input_mint = params.inputMint.trim();
  if (params.amount) query.amount = params.amount.trim();
  if (params.scenario) query.scenario = params.scenario;
  return apiGet<ExecutionQualityAuditResponse>('/solana/execution-audit', query, undefined, {
    signal: options?.signal,
    timeoutMs: 18_000,
  });
}
