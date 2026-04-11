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
