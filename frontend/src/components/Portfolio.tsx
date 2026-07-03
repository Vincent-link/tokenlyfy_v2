import { useCallback, useEffect, useState } from 'react';
import {
  getWalletPortfolio,
  type PortfolioPositionRow,
  type PortfolioTokenRow,
} from '../api/portfolio';
import { useTradingContext } from '../context/TradingContext';
import { useActiveWalletConnection } from '../hooks/useActiveWallet';
import {
  isDustRow,
  parseChainSummaryText,
  sumUsd,
  type ParsedAssetRow,
} from '../lib/parsePortfolio';
import { DepositModal } from './DepositModal';
import { SwapPanel } from './SwapPanel';
import { TokenAvatar } from './TokenAvatar';

const DUST_USD = 1;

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

function sumUsdStructured(rows: PortfolioTokenRow[]): number {
  return rows.reduce((s, r) => s + (parseUsdEstimate(r.usd_estimate) ?? 0), 0);
}

export function Portfolio() {
  const { userId, syncWalletNow } = useTradingContext();
  const wallet = useActiveWalletConnection();
  const [summary, setSummary] = useState<string>('');
  const [byChain, setByChain] = useState<Record<string, string>>({});
  const [byChainTokens, setByChainTokens] = useState<Record<string, PortfolioTokenRow[]>>({});
  const [byChainPositions, setByChainPositions] = useState<
    Record<string, PortfolioPositionRow[]>
  >({});
  const [errors, setErrors] = useState<string[]>([]);
  const [syncedAt, setSyncedAt] = useState<string | null>(null);
  const [fromCache, setFromCache] = useState<boolean>(true);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [depositOpen, setDepositOpen] = useState(false);
  const [showSwap, setShowSwap] = useState(false);
  const [showDust, setShowDust] = useState(false);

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
          setSummary(r.summary || '');
          setByChain(r.by_chain || {});
          setByChainTokens(r.by_chain_tokens || {});
          setByChainPositions(r.by_chain_positions || {});
          setErrors(r.errors || []);
          setSyncedAt(r.synced_at ?? null);
          setFromCache(r.from_cache ?? true);
        })
        .catch((e) => setErr(String(e)))
        .finally(() => setLoading(false));
    },
    [userId],
  );

  useEffect(() => {
    if (!userId) {
      setSummary('');
      setByChain({});
      setByChainTokens({});
      setByChainPositions({});
      setErrors([]);
      setSyncedAt(null);
      return;
    }
    let cancelled = false;
    (async () => {
      await syncWalletNow();
      if (!cancelled) load(true);
    })();
    return () => {
      cancelled = true;
    };
  }, [userId, syncWalletNow, load]);

  const filterRows = useCallback(
    (rows: ParsedAssetRow[]) => {
      if (showDust) return rows;
      return rows.filter((r) => !isDustRow(r, DUST_USD));
    },
    [showDust],
  );

  const filterStructuredTokenRows = useCallback(
    (rows: PortfolioTokenRow[]) => {
      if (showDust) return rows;
      return rows.filter((r) => {
        if (r.kind === 'native') return true;
        const u = parseUsdEstimate(r.usd_estimate);
        if (u === undefined) return true;
        return u >= DUST_USD;
      });
    },
    [showDust],
  );

  if (!userId) {
    return (
      <div className="panel muted dark-panel">
        <p>请先连接钱包并同步，以查看资产组合。</p>
        <p className="subtle">请安装 Phantom 扩展并点击右上角「连接 Phantom」。</p>
      </div>
    );
  }

  const chainEntries = Object.entries(byChain);
  const canDeposit = wallet.address && wallet.ecosystem;

  return (
    <div className="panel portfolio-page dark-panel">
      <div className="panel-toolbar portfolio-toolbar">
        <h2 className="panel-title">投资组合</h2>
        <div className="portfolio-actions">
          <button type="button" disabled={loading} onClick={() => load(true)}>
            {loading ? '刷新中…' : '链上刷新'}
          </button>
          <button type="button" disabled={loading} onClick={() => load(false)}>
            缓存
          </button>
          <button type="button" className="btn-accent" disabled={!canDeposit} onClick={() => setDepositOpen(true)}>
            充值二维码
          </button>
          <button type="button" className="btn-accent" onClick={() => setShowSwap((s) => !s)}>
            {showSwap ? '收起兑换' : '兑换'}
          </button>
        </div>
      </div>
      {err && <p className="error-text">{err}</p>}
      <p className="muted small">
        同步时间：{syncedAt || '—'} {fromCache ? '（缓存）' : '（已拉链）'}
      </p>
      {errors.length > 0 && (
        <div className="warn-box dark-warn">
          <strong>提示：</strong>
          {errors.join('；')}
        </div>
      )}

      {showSwap && (
        <div className="portfolio-swap-wrap">
          {wallet.ecosystem ? (
            <SwapPanel ecosystem={wallet.ecosystem} />
          ) : (
            <p className="muted">请先连接 Phantom 钱包，以打开 Solana 兑换引导。</p>
          )}
        </div>
      )}

      <div className="portfolio-tokens-toolbar">
        <h3 className="portfolio-section-title">代币</h3>
        <label className="portfolio-dust-toggle">
          <input type="checkbox" checked={showDust} onChange={(e) => setShowDust(e.target.checked)} />
          <span>显示尘埃代币</span>
          <span className="subtle small">（美元价值低于 {DUST_USD}）</span>
        </label>
      </div>

      {chainEntries.length === 0 && !loading && (
        <pre className="portfolio-fallback">{summary || '暂无链上数据，请确认已连接钱包并刷新。'}</pre>
      )}

      <div className="asset-chain-grid">
        {chainEntries.map(([chainKey, text]) => {
          const parsed = parseChainSummaryText(text);
          const rows = filterRows(parsed.rows);
          const totalUsd = sumUsd(rows);
          const hasUsd = rows.some((r) => r.usd !== undefined);
          const netLabel = chainLabelFromKey(chainKey);
          const positions = byChainPositions[chainKey] ?? [];
          const posUsdTotal = positions.reduce((s, p) => {
            const u = p.usd_estimate ? parseFloat(p.usd_estimate.replace(/,/g, '')) : NaN;
            return s + (Number.isFinite(u) ? u : 0);
          }, 0);
          const hasPosUsd = positions.some((p) => p.usd_estimate);

          const structured = byChainTokens[chainKey];
          const useFriendly = Array.isArray(structured) && structured.length > 0;
          const structuredFiltered = useFriendly ? filterStructuredTokenRows(structured) : [];
          const totalStructuredUsd = sumUsdStructured(structuredFiltered);
          const hasStructUsd = structuredFiltered.some((r) => parseUsdEstimate(r.usd_estimate) !== undefined);

          const showLegacyTable = !useFriendly && rows.length > 0;
          const showEmptyRaw = !useFriendly && rows.length === 0 && positions.length === 0;

          return (
            <div key={chainKey} className="asset-chain-card">
              <div className="asset-chain-head">
                <span className="asset-chain-name">{parsed.title || chainKey}</span>
              </div>
              {useFriendly ? (
                <div className="portfolio-asset-list">
                  {structuredFiltered.map((row, idx) => {
                    const u = parseUsdEstimate(row.usd_estimate);
                    return (
                      <div key={`${chainKey}-tok-${idx}-${row.mint ?? row.symbol}`} className="portfolio-asset-row">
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
                  {hasStructUsd && (
                    <div className="portfolio-asset-total">
                      <span>总计</span>
                      <span className="portfolio-asset-total-usd">${totalStructuredUsd.toFixed(2)}</span>
                    </div>
                  )}
                </div>
              ) : showLegacyTable ? (
                <>
                  <div className="portfolio-table-wrap">
                    <table className="portfolio-asset-table">
                      <thead>
                        <tr>
                          <th scope="col">代币</th>
                          <th scope="col">余额</th>
                          <th scope="col">价值 (USD)</th>
                        </tr>
                      </thead>
                      <tbody>
                        {rows.map((row) => (
                          <tr key={row.id}>
                            <td>
                              <div className="portfolio-cell-token">
                                <div className="asset-row-icon sm" aria-hidden>
                                  {(row.label || '?').slice(0, 2).toUpperCase()}
                                </div>
                                <div>
                                  <div className="asset-row-label">{row.label}</div>
                                  <div className="asset-row-sub chain-pill">{netLabel}</div>
                                </div>
                              </div>
                            </td>
                            <td className="portfolio-cell-num">{row.balance ?? row.sub ?? '—'}</td>
                            <td className="portfolio-cell-num">
                              {row.usd !== undefined ? `$${row.usd.toFixed(2)}` : '—'}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                      {hasUsd && (
                        <tfoot>
                          <tr>
                            <td colSpan={2} className="portfolio-total-label">
                              总计
                            </td>
                            <td className="portfolio-cell-num portfolio-total-usd">${totalUsd.toFixed(2)}</td>
                          </tr>
                        </tfoot>
                      )}
                    </table>
                  </div>
                </>
              ) : showEmptyRaw ? (
                <pre className="asset-raw">{text}</pre>
              ) : null}

              {positions.length > 0 && (
                <div className="portfolio-positions-block">
                  <h4 className="portfolio-subsection-title">仓位</h4>
                  <div className="portfolio-table-wrap">
                    <table className="portfolio-asset-table portfolio-positions-table">
                      <thead>
                        <tr>
                          <th scope="col">仓位</th>
                          <th scope="col">数量</th>
                          <th scope="col">价值 (USD)</th>
                          <th scope="col">APY</th>
                          <th scope="col">状态</th>
                        </tr>
                      </thead>
                      <tbody>
                        {positions.map((p, i) => (
                          <tr key={`${chainKey}-pos-${i}`}>
                            <td>
                              <div className="portfolio-cell-token">
                                <div className="asset-row-icon sm" aria-hidden>
                                  {(p.title || '?').slice(0, 2).toUpperCase()}
                                </div>
                                <div>
                                  <div className="asset-row-label">{p.title || 'SOL'}</div>
                                  {p.subtitle ? (
                                    <div className="asset-row-sub">{p.subtitle}</div>
                                  ) : (
                                    <div className="asset-row-sub chain-pill">{netLabel} · 质押</div>
                                  )}
                                </div>
                              </div>
                            </td>
                            <td className="portfolio-cell-num">
                              {p.amount_human != null ? `${p.amount_human} SOL` : '—'}
                            </td>
                            <td className="portfolio-cell-num">
                              {p.usd_estimate != null && p.usd_estimate !== ''
                                ? `$${parseFloat(p.usd_estimate.replace(/,/g, '')).toFixed(2)}`
                                : '—'}
                            </td>
                            <td className="portfolio-cell-num">
                              {p.apy_percent != null && p.apy_percent !== '' ? `${p.apy_percent}%` : '—'}
                            </td>
                            <td>
                              <span
                                className={
                                  p.status === 'Active'
                                    ? 'position-status position-status-active'
                                    : 'position-status'
                                }
                              >
                                {p.status || '—'}
                              </span>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                      {hasPosUsd && (
                        <tfoot>
                          <tr>
                            <td colSpan={2} className="portfolio-total-label">
                              仓位合计
                            </td>
                            <td className="portfolio-cell-num portfolio-total-usd">
                              ${posUsdTotal.toFixed(2)}
                            </td>
                            <td colSpan={2} />
                          </tr>
                        </tfoot>
                      )}
                    </table>
                  </div>
                </div>
              )}
            </div>
          );
        })}
      </div>

      {summary && chainEntries.length === 0 && loading === false && (
        <pre className="portfolio-fallback">{summary}</pre>
      )}

      <DepositModal
        open={depositOpen}
        address={wallet.address || ''}
        chainLabel={wallet.ecosystem === 'solana' ? 'Solana（SOL / SPL）' : wallet.chainLabel || '当前链'}
        network={wallet.ecosystem === 'solana' ? 'Solana' : wallet.chainLabel}
        onClose={() => setDepositOpen(false)}
      />
    </div>
  );
}
