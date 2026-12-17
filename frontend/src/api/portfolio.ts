import { apiGet, apiPost } from './client';
import type {
  CostBasisSaveRequest,
  PortfolioResponse as GeneratedPortfolioResponse,
  WalletActivitiesResponse as GeneratedWalletActivitiesResponse,
} from '../types/api.generated';

export type WalletSyncStatus = 'fresh' | 'cached' | 'partial' | 'error' | 'empty';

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
  account_address?: string;
  title?: string;
  subtitle?: string;
  amount_human?: string;
  amount_raw?: string;
  decimals?: number;
  usd_estimate?: string | null;
  apy_percent?: string | null;
  status?: string;
  account_balance_raw?: string;
  delegated_amount_raw?: string;
  rent_reserve_raw?: string;
  status_is_estimated?: boolean;
  staker_authority?: string;
  withdrawer_authority?: string;
  can_deactivate?: boolean;
  can_withdraw?: boolean;
}

export interface WalletPortfolioResponse
  extends Partial<
    Omit<
      GeneratedPortfolioResponse,
      'ok' | 'connections' | 'by_chain_tokens' | 'by_chain_positions' | 'sync_status' | 'coverage'
    >
  > {
  ok: boolean;
  connections?: { chain_id: string; address: string }[];
  /** 与 by_chain 同 key，代币行（名称、logo 等） */
  by_chain_tokens?: Record<string, PortfolioTokenRow[]>;
  /** 与 by_chain 同 key，值为仓位列表 */
  by_chain_positions?: Record<string, PortfolioPositionRow[]>;
  sync_status?: WalletSyncStatus;
  coverage?: {
    connection_count: number;
    chain_count: number;
    error_count: number;
  };
  error?: string;
}

export function getWalletPortfolio(
  _userId: string,
  options?: { refresh?: boolean; signal?: AbortSignal; timeoutMs?: number },
): Promise<WalletPortfolioResponse> {
  const refresh = options?.refresh !== false;
  return apiGet<WalletPortfolioResponse>(
    '/wallet/portfolio',
    {
      refresh: refresh ? 1 : 0,
    },
    undefined,
    { signal: options?.signal, timeoutMs: options?.timeoutMs },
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

export type PortfolioPnlCoverage = 'complete' | 'partial' | 'unknown';

export interface PortfolioNetworkFees {
  paid_sol: number;
  priced_usd: number;
  total_usd: number | null;
  unknown_count: number;
  unpriced_count: number;
  unknown_basis_count: number;
  paid_count: number;
  disposal_pnl_usd: number;
  known_cost_usd?: number;
  estimated_price_count?: number;
  coverage: PortfolioPnlCoverage;
}

export interface PortfolioClosedPosition {
  mint: string;
  symbol: string;
  realized_pnl_usd: number;
}

export interface PortfolioAnalytics {
  method: 'weighted_average';
  history_transaction_count: number;
  history_complete: boolean;
  disclaimer: string;
  enrichment?: {
    pending_fee_count: number;
    pending_price_count: number;
    unavailable_price_count: number;
    manual_cost_count: number;
    price_source: string;
  };
  coverage?: {
    synced_count: number;
    oldest_block_time?: number | null;
    updated_at?: string | null;
    enriched_count: number;
    analytics_count: number;
    returned_count: number;
    offset: number;
  };
  summary: {
    /** Gross realized P&L across identified disposals, including closed positions. */
    realized_pnl_usd: number;
    unrealized_pnl_usd: number;
    net_pnl_usd?: number | null;
    net_pnl_status?: PortfolioPnlCoverage;
    known_net_pnl_usd?: number | null;
    known_cost_position_value_usd: number;
    noa_assisted_position_value_usd: number;
    external_position_value_usd: number;
  };
  fees?: PortfolioNetworkFees;
  closed_positions?: PortfolioClosedPosition[];
  tokens: PortfolioTokenAnalytics[];
}

export interface WalletActivitiesResponse
  extends Partial<
    Omit<GeneratedWalletActivitiesResponse, 'ok' | 'activities' | 'analytics' | 'sync_status'>
  > {
  ok: boolean;
  activities?: WalletActivityRow[];
  analytics?: PortfolioAnalytics;
  sync?: {
    history_complete: boolean;
    synced_count: number;
    newest_signature?: string | null;
    oldest_signature?: string | null;
    oldest_block_time?: number | null;
    updated_at?: string | null;
    last_error?: string | null;
  };
  sync_warning?: string;
  sync_status?: WalletSyncStatus;
  error?: string;
}

export function getWalletActivities(
  _userId: string,
  limit = 20,
  options?: { signal?: AbortSignal; offset?: number; backfill?: boolean; completeHistory?: boolean },
): Promise<WalletActivitiesResponse> {
  return apiGet<WalletActivitiesResponse>(
    '/wallet/activities',
    {
      limit,
      offset: options?.offset ?? 0,
      backfill: options?.backfill ? 1 : 0,
      complete_history: options?.completeHistory ? 1 : 0,
    },
    undefined,
    options,
  );
}

export interface CostBasisItem {
  signature: string;
  mint: string;
  symbol: string;
  quantity: string;
  time?: string | null;
  cost_usd?: string | null;
  note: string;
}

export function getCostBasisItems(signal?: AbortSignal) {
  return apiGet<{ ok: boolean; items: CostBasisItem[] }>(
    '/wallet/cost-basis',
    undefined,
    undefined,
    { signal },
  );
}

export function saveCostBasis(item: { signature: string; mint: string; cost_usd: string | null; note: string }) {
  const payload: CostBasisSaveRequest = item;
  return apiPost<{ ok: boolean }>('/wallet/cost-basis', payload);
}
