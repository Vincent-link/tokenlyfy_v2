import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiRequestAbortedError } from '../api/client';
import { getWalletPortfolio, type WalletPortfolioResponse } from '../api/portfolio';
import type { ChatPortfolioCardPayload } from '../api/chat';
import { chatPortfolioSummary, portfolioUsd } from '../lib/chatPortfolio';
import type { ChatSelectedAsset } from '../lib/chatAssets';
import { useAuthContext, useRefreshSignals } from '../context/TradingContext';
import { formatNumberLocale } from '../i18n';
import { useI18n } from '../i18n/I18nContext';
import { TokenAvatar } from './TokenAvatar';
import { solanaAddressFromUserId } from './portfolio/format';
import styles from './ChatPortfolioCard.module.css';

export function ChatPortfolioCard({ value, isHistory, onDetails, onDeposit, onSell, disabled = false }: {
  value: ChatPortfolioCardPayload;
  isHistory?: boolean;
  onDetails: () => void;
  onDeposit?: () => void;
  onSell?: (asset: ChatSelectedAsset) => void;
  disabled?: boolean;
}) {
  const { locale, pick } = useI18n();
  const { userId, authReady } = useAuthContext();
  const { portfolioRefreshTick } = useRefreshSignals();
  const [data, setData] = useState<WalletPortfolioResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [errorKind, setErrorKind] = useState<'sync' | 'load' | null>(null);
  const [expanded, setExpanded] = useState(false);
  const [copyStatus, setCopyStatus] = useState<'idle' | 'copied' | 'error'>('idle');
  const lastRefreshTick = useRef(portfolioRefreshTick);
  const request = useRef<AbortController | null>(null);
  const copyTimerRef = useRef<number | null>(null);
  const mountedRef = useRef(true);
  const allowed = authReady && !!userId && value?.owner_id === userId && value?.chain === 'solana';
  const depositAddress = solanaAddressFromUserId(userId);
  const activeAddressRef = useRef(depositAddress);
  activeAddressRef.current = depositAddress;

  const clearCopyState = useCallback(() => {
    if (copyTimerRef.current !== null) {
      window.clearTimeout(copyTimerRef.current);
      copyTimerRef.current = null;
    }
    setCopyStatus('idle');
  }, []);

  const load = useCallback(async (refresh: boolean) => {
    if (!allowed || !userId) return;
    request.current?.abort(new ApiRequestAbortedError('manual'));
    const controller = new AbortController();
    request.current = controller;
    setLoading(true);
    setErrorKind(null);
    try {
      const result = await getWalletPortfolio(userId, { refresh, signal: controller.signal, timeoutMs: 30_000 });
      if (controller.signal.aborted) return;
      if (!result.ok || result.user_id !== userId) throw new Error('portfolio_unavailable');
      setData(result);
      if (result.sync_status === 'error') setErrorKind('sync');
    } catch {
      if (!controller.signal.aborted) setErrorKind('load');
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }, [allowed, userId]);

  useEffect(() => {
    setData(null);
    setExpanded(false);
    clearCopyState();
    void load(!isHistory);
    return () => { request.current?.abort(new ApiRequestAbortedError('manual')); };
  }, [clearCopyState, load, isHistory]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
        copyTimerRef.current = null;
      }
    };
  }, []);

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
    ? date.toLocaleString(formatNumberLocale(locale), { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })
    : '';
  const address = current?.connections?.find((connection) => connection.chain_id.startsWith('solana'))?.address;
  const headerAddress = depositAddress || address;
  const scheduleCopyReset = () => {
    if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
    copyTimerRef.current = window.setTimeout(() => {
      if (!mountedRef.current) return;
      setCopyStatus('idle');
      copyTimerRef.current = null;
    }, 1800);
  };
  const copyAddress = async () => {
    const targetAddress = depositAddress;
    const clipboard =
      typeof navigator !== 'undefined'
        ? navigator.clipboard
        : typeof window !== 'undefined'
          ? window.navigator?.clipboard
          : undefined;
    if (!targetAddress) return;
    if (!clipboard?.writeText) {
      setCopyStatus('error');
      scheduleCopyReset();
      return;
    }
    try {
      await clipboard.writeText(targetAddress);
      if (!mountedRef.current || activeAddressRef.current !== targetAddress) return;
      setCopyStatus('copied');
      scheduleCopyReset();
    } catch {
      if (!mountedRef.current || activeAddressRef.current !== targetAddress) return;
      setCopyStatus('error');
      scheduleCopyReset();
    }
  };
  const error =
    errorKind === 'sync'
      ? pick('暂时无法同步，请稍后重试。', 'Unable to sync right now — please retry shortly.')
      : errorKind === 'load'
        ? pick('持仓暂时无法加载，请稍后重试。', 'Could not load holdings — please retry shortly.')
        : '';

  return (
    <section className="chat-portfolio-card" aria-label={pick('钱包持仓', 'Wallet holdings')} aria-busy={loading}>
      <header className="chat-portfolio-header">
        <div>
          <strong>{pick('我的持仓', 'My Holdings')}</strong>
          <span>Solana{headerAddress ? ` · ${headerAddress.slice(0, 4)}…${headerAddress.slice(-4)}` : ''}</span>
        </div>
        <button
          type="button"
          disabled={loading}
          onClick={() => void load(true)}
          aria-label={pick('刷新持仓', 'Refresh holdings')}
        >
          {loading ? pick('同步中…', 'Syncing…') : pick('↻ 刷新', '↻ Refresh')}
        </button>
      </header>
      <div className="chat-portfolio-status" role="status">
        {error ||
          (loading
            ? pick('正在读取钱包资产…', 'Loading wallet balances…')
            : current?.sync_status === 'partial'
              ? pick('部分数据暂未同步', 'Partially synced')
              : current?.from_cache
                ? pick('已保存的持仓快照', 'Cached snapshot')
                : pick('已同步链上余额', 'Synced on-chain balances'))}
        {time && <span> · {time}</span>}
      </div>
      {error && current && (
        <div className="chat-portfolio-note">
          {pick('以下保留上次可用快照，尚未更新。', 'Showing last available snapshot until sync succeeds.')}
        </div>
      )}
      {isHistory && (
        <div className="chat-portfolio-note">
          {pick(
            '此卡片读取钱包最新可用快照，非对话当时的持仓。',
            'Shows your latest available wallet snapshot rather than historical balances at chat time.',
          )}
        </div>
      )}
      {visible.length > 0 ? (
        <ul className="chat-portfolio-tokens" aria-label={pick('代币持仓', 'Token holdings')}>
          {visible.map((token) => (
            <li key={token.id} className="chat-portfolio-token">
              <TokenAvatar src={token.logo_uri} label={token.symbol} />
              <div className="chat-portfolio-token-name">
                <strong title={token.name}>{token.symbol}</strong>
                <span>Solana</span>
                {onSell && token.sellAsset && (
                  <button
                    type="button"
                    className={styles.sellButton}
                    disabled={disabled || loading}
                    aria-label={pick(
                      `卖出 ${token.sellAsset.symbol}，地址 ${token.sellAsset.mint}`,
                      `Sell ${token.sellAsset.symbol}, mint ${token.sellAsset.mint}`,
                    )}
                    title={pick(
                      `选择 ${token.sellAsset.symbol}，下一步确认数量和接收资产`,
                      `Select ${token.sellAsset.symbol} and choose amount & output token next`,
                    )}
                    onClick={() => onSell(token.sellAsset!)}
                  >
                    {pick('卖出', 'Sell')}
                  </button>
                )}
              </div>
              <div className="chat-portfolio-token-value">
                <strong>{token.amount_human}</strong>
                <span>{portfolioUsd(token.valueUsd)}</span>
              </div>
            </li>
          ))}
        </ul>
      ) : (
        !loading && !error && (
          <div className="chat-portfolio-empty">
            <p className="chat-portfolio-empty-text">
              {current?.sync_status === 'cached' && !current?.synced_at && !current?.as_of
                ? pick('暂无持仓快照，请刷新读取链上资产。', 'No snapshot cached yet — click Refresh to sync.')
                : pick('未查询到可用代币持仓。', 'No available token balances found.')}
            </p>
            {depositAddress && (
              <>
                <div className="chat-portfolio-empty-actions">
                  {onDeposit && (
                    <button
                      type="button"
                      className="chat-portfolio-deposit-btn"
                      onClick={onDeposit}
                    >
                      {pick('充值 SOL / USDC', 'Deposit SOL / USDC')}
                    </button>
                  )}
                  <button
                    type="button"
                    className="chat-portfolio-copy-btn"
                    onClick={() => void copyAddress()}
                    aria-label={
                      copyStatus === 'copied'
                        ? pick('已复制 Solana 地址', 'Solana address copied')
                        : copyStatus === 'error'
                          ? pick('复制地址失败，请点击充值查看地址', 'Copy failed — open Deposit to view address')
                          : pick('复制 Solana 地址', 'Copy Solana address')
                    }
                    title={pick(
                      `复制当前 Solana 收款地址：${depositAddress}`,
                      `Copy current Solana deposit address: ${depositAddress}`,
                    )}
                  >
                    {copyStatus === 'copied'
                      ? pick('已复制地址 ✓', 'Address Copied ✓')
                      : copyStatus === 'error'
                        ? pick('复制失败，请手动复制', 'Copy failed — copy manually')
                        : pick('复制充值地址', 'Copy Deposit Address')}
                  </button>
                </div>
                <p className="chat-portfolio-empty-hint">
                  {pick(
                    '仅支持通过 Solana（SOL / SPL）网络向当前绑定地址充值。',
                    'Deposit via the Solana (SOL / SPL) network only to your bound address.',
                  )}
                </p>
              </>
            )}
          </div>
        )
      )}
      {summary.rows.length > 5 && (
        <button
          type="button"
          className="chat-portfolio-expand"
          aria-expanded={expanded}
          onClick={() => setExpanded((previous) => !previous)}
        >
          {expanded
            ? pick('收起 ↑', 'Collapse ↑')
            : pick(`查看全部 ${summary.rows.length} 种资产 ↓`, `Show all ${summary.rows.length} tokens ↓`)}
        </button>
      )}
      {summary.rows.length > 0 && (
        <div className="chat-portfolio-total">
          <span>{pick('已计价代币合计', 'Priced Tokens Total')}</span>
          <strong>{portfolioUsd(summary.totalUsd)}</strong>
        </div>
      )}
      {summary.unpricedCount > 0 && (
        <div className="chat-portfolio-note">
          {pick(
            `${summary.unpricedCount} 种资产暂未计价，未计入合计。`,
            `${summary.unpricedCount} unpriced asset(s) excluded from total.`,
          )}
        </div>
      )}
      {summary.positionCount > 0 && (
        <div className="chat-portfolio-note">
          {pick(
            `另有 ${summary.positionCount} 个链上仓位，详情中查看；不计入上方可用代币。`,
            `${summary.positionCount} additional on-chain position(s) shown in full portfolio; excluded above.`,
          )}
        </div>
      )}
      <button type="button" className="chat-portfolio-details" onClick={onDetails}>
        {pick('查看完整投资组合与盈亏', 'Open Full Portfolio & PnL')} <span aria-hidden>↗</span>
      </button>
    </section>
  );
}
