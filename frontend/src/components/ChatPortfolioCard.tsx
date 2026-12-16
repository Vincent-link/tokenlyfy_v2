import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiRequestAbortedError } from '../api/client';
import { getWalletPortfolio, type WalletPortfolioResponse } from '../api/portfolio';
import type { ChatPortfolioCardPayload } from '../api/chat';
import { chatPortfolioSummary, portfolioUsd } from '../lib/chatPortfolio';
import type { ChatSelectedAsset } from '../lib/chatAssets';
import { useAuthContext, useRefreshSignals } from '../context/TradingContext';
import { TokenAvatar } from './TokenAvatar';
import styles from './ChatPortfolioCard.module.css';

export function ChatPortfolioCard({ value, isHistory, onDetails, onSell, disabled = false }: {
  value: ChatPortfolioCardPayload;
  isHistory?: boolean;
  onDetails: () => void;
  onSell?: (asset: ChatSelectedAsset) => void;
  disabled?: boolean;
}) {
  const { userId, authReady } = useAuthContext();
  const { portfolioRefreshTick } = useRefreshSignals();
  const [data, setData] = useState<WalletPortfolioResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [expanded, setExpanded] = useState(false);
  const lastRefreshTick = useRef(portfolioRefreshTick);
  const request = useRef<AbortController | null>(null);
  const allowed = authReady && !!userId && value?.owner_id === userId && value?.chain === 'solana';

  const load = useCallback(async (refresh: boolean) => {
    if (!allowed || !userId) return;
    request.current?.abort(new ApiRequestAbortedError('manual'));
    const controller = new AbortController();
    request.current = controller;
    setLoading(true);
    setError('');
    try {
      const result = await getWalletPortfolio(userId, { refresh, signal: controller.signal, timeoutMs: 30_000 });
      if (controller.signal.aborted) return;
      if (!result.ok || result.user_id !== userId) throw new Error('portfolio_unavailable');
      setData(result);
      if (result.sync_status === 'error') setError('暂时无法同步，请稍后重试。');
    } catch {
      if (!controller.signal.aborted) setError('持仓暂时无法加载，请稍后重试。');
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }, [allowed, userId]);

  useEffect(() => {
    setData(null);
    setExpanded(false);
    void load(!isHistory);
    return () => { request.current?.abort(new ApiRequestAbortedError('manual')); };
  }, [load, isHistory]);

  useEffect(() => {
    if (lastRefreshTick.current === portfolioRefreshTick) return;
    lastRefreshTick.current = portfolioRefreshTick;
    void load(true);
  }, [portfolioRefreshTick, load]);

  if (!allowed) return null;
  // Guard during the render before an account-change effect has cleaned up.
  const current = data?.user_id === userId ? data : null;
  const summary = chatPortfolioSummary(current ?? { ok: false });
  const visible = expanded ? summary.rows : summary.rows.slice(0, 5);
  const timestamp = current?.as_of || current?.synced_at;
  const date = timestamp ? new Date(timestamp) : null;
  const time = date && Number.isFinite(date.getTime())
    ? date.toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '';
  const address = current?.connections?.find(connection => connection.chain_id.startsWith('solana'))?.address;

  return (
    <section className="chat-portfolio-card" aria-label="钱包持仓" aria-busy={loading}>
      <header className="chat-portfolio-header">
        <div><strong>我的持仓</strong><span>Solana{address ? ` · ${address.slice(0, 4)}…${address.slice(-4)}` : ''}</span></div>
        <button type="button" disabled={loading} onClick={() => void load(true)} aria-label="刷新持仓">
          {loading ? '同步中…' : '↻ 刷新'}
        </button>
      </header>
      <div className="chat-portfolio-status" role="status">
        {error || (loading ? '正在读取钱包资产…' : current?.sync_status === 'partial'
          ? '部分数据暂未同步' : current?.from_cache ? '已保存的持仓快照' : '已同步链上余额')}
        {time && <span> · {time}</span>}
      </div>
      {error && current && <div className="chat-portfolio-note">以下保留上次可用快照，尚未更新。</div>}
      {isHistory && <div className="chat-portfolio-note">此卡片读取钱包最新可用快照，非对话当时的持仓。</div>}
      {visible.length > 0 ? (
        <ul className="chat-portfolio-tokens" aria-label="代币持仓">
          {visible.map(token => (
            <li key={token.id} className="chat-portfolio-token">
              <TokenAvatar src={token.logo_uri} label={token.symbol} />
              <div className="chat-portfolio-token-name">
                <strong title={token.name}>{token.symbol}</strong>
                <span>Solana</span>
                {onSell && token.sellAsset && <button type="button" className={styles.sellButton}
                  disabled={disabled || loading}
                  aria-label={`卖出 ${token.sellAsset.symbol}，地址 ${token.sellAsset.mint}`}
                  title={`选择 ${token.sellAsset.symbol}，下一步确认数量和接收资产`}
                  onClick={() => onSell(token.sellAsset!)}>卖出</button>}
              </div>
              <div className="chat-portfolio-token-value"><strong>{token.amount_human}</strong><span>{portfolioUsd(token.valueUsd)}</span></div>
            </li>
          ))}
        </ul>
      ) : !loading && !error && <div className="chat-portfolio-empty">{current?.sync_status === 'cached'
        ? '暂无持仓快照，请刷新读取链上资产。' : '未查询到可用代币持仓。'}</div>}
      {summary.rows.length > 5 && <button type="button" className="chat-portfolio-expand" aria-expanded={expanded}
        onClick={() => setExpanded(previous => !previous)}>
        {expanded ? '收起 ↑' : `查看全部 ${summary.rows.length} 种资产 ↓`}
      </button>}
      {summary.rows.length > 0 && <div className="chat-portfolio-total"><span>已计价代币合计</span><strong>{portfolioUsd(summary.totalUsd)}</strong></div>}
      {summary.unpricedCount > 0 && <div className="chat-portfolio-note">{summary.unpricedCount} 种资产暂未计价，未计入合计。</div>}
      {summary.positionCount > 0 && <div className="chat-portfolio-note">另有 {summary.positionCount} 个链上仓位，详情中查看；不计入上方可用代币。</div>}
      <button type="button" className="chat-portfolio-details" onClick={onDetails}>查看完整投资组合与盈亏 <span aria-hidden>↗</span></button>
    </section>
  );
}
