import { apiGet } from './client';

/** 与后端 serialize_portfolio_token_rows 对齐 */
export interface PortfolioTokenRow {
  kind: 'native' | 'token';
  symbol: string;
  name: string;
  amount_human: string;
  usd_estimate?: string | null;
  logo_uri?: string | null;
  mint?: string | null;
}

/** 与后端 PortfolioPosition 对齐 */
export interface PortfolioPositionRow {
  kind?: string;
  title?: string;
  subtitle?: string;
  amount_human?: string;
  amount_raw?: string;
  decimals?: number;
  usd_estimate?: string | null;
  apy_percent?: string | null;
  status?: string;
}

export interface WalletPortfolioResponse {
  ok: boolean;
  user_id?: string;
  connections?: { chain_id: string; address: string }[];
  summary?: string;
  by_chain?: Record<string, string>;
  /** 与 by_chain 同 key，代币行（名称、logo 等） */
  by_chain_tokens?: Record<string, PortfolioTokenRow[]>;
  /** 与 by_chain 同 key，值为仓位列表 */
  by_chain_positions?: Record<string, PortfolioPositionRow[]>;
  errors?: string[];
  synced_at?: string | null;
  from_cache?: boolean;
  error?: string;
}

export function getWalletPortfolio(
  userId: string,
  options?: { refresh?: boolean },
): Promise<WalletPortfolioResponse> {
  const refresh = options?.refresh !== false;
  return apiGet<WalletPortfolioResponse>(
    '/wallet/portfolio',
    {
      user_id: userId,
      refresh: refresh ? 1 : 0,
    },
    { 'x-user-id': userId },
  );
}

/** Phase 2.4：Solana 近期链上活动 */
export interface WalletActivityRow {
  id: string;
  type: string;
  detail: string;
  status: string;
  signature: string;
  explorer_url: string;
  block_time?: number | null;
  time?: string | null;
  err?: boolean;
  source?: 'noa_assisted' | 'external' | 'imported' | 'mixed';
  source_label?: string;
  asset_deltas?: { mint: string; symbol: string; amount: string }[];
  fee_lamports?: number;
}

export interface PortfolioTokenAnalytics {
  mint: string;
  symbol: string;
  source: 'noa_assisted' | 'external' | 'imported' | 'mixed';
  cost_basis_status: 'complete' | 'partial' | 'unknown' | 'not_applicable';
  known_quantity: number;
  unknown_quantity: number;
  average_cost_usd?: number | null;
  current_price_usd?: number | null;
  cost_basis_usd?: number | null;
  unrealized_pnl_usd?: number | null;
  realized_pnl_usd: number;
  pnl_percent?: number | null;
}

export interface PortfolioAnalytics {
  method: 'weighted_average';
  history_transaction_count: number;
  history_complete: boolean;
  disclaimer: string;
  summary: {
    realized_pnl_usd: number;
    unrealized_pnl_usd: number;
    known_cost_position_value_usd: number;
    noa_assisted_position_value_usd: number;
    external_position_value_usd: number;
  };
  tokens: PortfolioTokenAnalytics[];
}

export interface WalletActivitiesResponse {
  ok: boolean;
  user_id?: string;
  address?: string | null;
  activities?: WalletActivityRow[];
  analytics?: PortfolioAnalytics;
  error?: string;
}

export function getWalletActivities(
  userId: string,
  limit = 20,
  options?: { signal?: AbortSignal },
): Promise<WalletActivitiesResponse> {
  return apiGet<WalletActivitiesResponse>(
    '/wallet/activities',
    { user_id: userId, limit },
    { 'x-user-id': userId },
    options,
  );
}
