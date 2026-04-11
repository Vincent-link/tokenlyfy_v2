import { useCallback, useEffect, useState } from 'react';
import {
  getWalletPortfolio,
  type PortfolioTokenRow,
} from '../api/portfolio';
import { TokenAvatar } from './TokenAvatar';

function chainLabelFromKey(chainKey: string): string {
  if (chainKey.startsWith('solana')) return 'Solana';
  if (chainKey.includes('eip155:1')) return 'Ethereum';
  if (chainKey.includes('eip155:56')) return 'BSC';
  if (chainKey.includes('eip155:137')) return 'Polygon';
  return '链上';
}

function parseUsdEstimate(s?: string | null): number | undefined {
  if (s == null || s === '') return undefined;
  const v = parseFloat(String(s).replace(/,/g, ''));
  return Number.isFinite(v) ? v : undefined;
}

interface ChatHoldingsPreviewProps {
  userId: string | null;
  /** 递增时触发一次链上刷新（例如用户发完一条消息后） */
  refreshSignal?: number;
}

/** 聊天页内与投资组合页一致的代币行（名称 + Logo），数据来自 /wallet/portfolio */
export function ChatHoldingsPreview({ userId, refreshSignal }: ChatHoldingsPreviewProps) {
  const [byChainTokens, setByChainTokens] = useState<Record<string, PortfolioTokenRow[]>>({});
  const [byChainKeys, setByChainKeys] = useState<string[]>([]);
  const [syncedAt, setSyncedAt] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(
    (refresh: boolean) => {
      if (!userId) return;
      setLoading(true);
      setErr(null);
      getWalletPortfolio(userId, { refresh })
        .then((r) => {
          if (!r.ok) {
            setErr(r.error || '加载失败');
            return;
          }
          const tokens = r.by_chain_tokens || {};
          setByChainTokens(tokens);
          setByChainKeys(Object.keys(r.by_chain || {}).length ? Object.keys(r.by_chain || {}) : Object.keys(tokens));
          setSyncedAt(r.synced_at ?? null);
        })
        .catch((e) => setErr(String(e)))
        .finally(() => setLoading(false));
    },
    [userId],
  );

  useEffect(() => {
    if (!userId) {
      setByChainTokens({});
      setByChainKeys([]);
      setSyncedAt(null);
      return;
    }
    load(false);
  }, [userId, load]);

  useEffect(() => {
    if (!userId || refreshSignal === undefined || refreshSignal === 0) return;
    load(true);
  }, [refreshSignal, userId, load]);

  if (!userId) return null;

  const rowsAll: { chainKey: string; row: PortfolioTokenRow }[] = [];
  const keys = byChainKeys.length ? byChainKeys : Object.keys(byChainTokens);
  for (const ck of keys) {
    const list = byChainTokens[ck];
    if (!Array.isArray(list)) continue;
    for (const row of list) {
      rowsAll.push({ chainKey: ck, row });
    }
  }

  if (loading && rowsAll.length === 0) {
    return (
      <div className="chat-holdings-preview muted small">
        正在加载持仓…
      </div>
    );
  }

  if (!loading && rowsAll.length === 0 && !err) {
    return (
      <div className="chat-holdings-preview muted small">
        {syncedAt ? `上次同步 ${syncedAt}，暂无结构化代币数据。可在「投资组合」页链上刷新。` : '连接钱包后，此处将显示与投资组合一致的持仓（含图标）。'}
      </div>
    );
  }

  return (
    <div className="chat-holdings-preview">
      <div className="chat-holdings-head">
        <span className="chat-holdings-title">当前持仓</span>
        {syncedAt && <span className="chat-holdings-sync subtle small">{loading ? '更新中…' : syncedAt}</span>}
      </div>
      {err && <p className="error-text small">{err}</p>}
      <div className="chat-holdings-list">
        {rowsAll.map(({ chainKey, row }, idx) => {
          const netLabel = chainLabelFromKey(chainKey);
          const u = parseUsdEstimate(row.usd_estimate);
          return (
            <div key={`${chainKey}-${idx}-${row.mint ?? row.symbol}`} className="portfolio-asset-row chat-holdings-row">
              <TokenAvatar src={row.logo_uri} label={row.name || row.symbol} />
              <div className="portfolio-asset-row-main">
                <div className="portfolio-asset-name">{row.name}</div>
                <div className="portfolio-asset-meta">
                  {row.symbol}
                  {netLabel ? ` · ${netLabel}` : ''}
                </div>
              </div>
              <div className="portfolio-asset-row-values">
                <div className="portfolio-asset-usd">{u !== undefined ? `$${u.toFixed(2)}` : '—'}</div>
                <div className="portfolio-asset-amt">
                  {row.amount_human} {row.symbol}
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
