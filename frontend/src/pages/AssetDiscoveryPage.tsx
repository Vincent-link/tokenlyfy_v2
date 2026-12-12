import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  discoverTokens,
  type DiscoveryCandidate,
} from '../api/swap';
import { getDiscoveryQuoteAction } from '../lib/discoveryQuote';
import {
  DISCOVERY_BROWSER_TIMEOUT_MS,
  friendlyDiscoveryError,
} from '../lib/discoveryRequestPolicy';
import { createTimedAbortController } from '../lib/timedAbortController';

type Category = 'toporganicscore' | 'toptraded' | 'toptrending';

const CATEGORIES: { id: Category; label: string }[] = [
  { id: 'toporganicscore', label: '自然活跃' },
  { id: 'toptraded', label: '交易活跃' },
  { id: 'toptrending', label: '趋势上升' },
];

function money(value?: number | null): string {
  if (value == null || !Number.isFinite(value)) return '—';
  if (value >= 1_000_000_000) return `$${(value / 1_000_000_000).toFixed(2)}B`;
  if (value >= 1_000_000) return `$${(value / 1_000_000).toFixed(2)}M`;
  if (value >= 1_000) return `$${(value / 1_000).toFixed(1)}K`;
  return `$${value.toFixed(value >= 1 ? 2 : 6)}`;
}

export function AssetDiscoveryPage() {
  const [category, setCategory] = useState<Category>('toporganicscore');
  const [items, setItems] = useState<DiscoveryCandidate[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<DiscoveryCandidate | null>(null);
  const [loadedAt, setLoadedAt] = useState<Date | null>(null);
  const [reloadRevision, setReloadRevision] = useState(0);
  const selectedQuote = selected
    ? getDiscoveryQuoteAction(selected.token.symbol, selected.token.mint)
    : null;

  useEffect(() => {
    let cancelled = false;
    const request = createTimedAbortController(DISCOVERY_BROWSER_TIMEOUT_MS);
    setLoading(true);
    setError(null);
    setItems([]);
    setSelected(null);
    discoverTokens(category, '1h', 12, { signal: request.controller.signal })
      .then((result) => {
        if (cancelled) return;
        if (!result.ok) throw new Error(result.error || '候选资产加载失败');
        setItems(result.candidates || []);
        setLoadedAt(new Date());
      })
      .catch((reason) => {
        if (cancelled) return;
        const manuallyAborted =
          reason instanceof DOMException
          && reason.name === 'AbortError'
          && !request.didTimeout();
        if (!manuallyAborted) {
          setError(friendlyDiscoveryError(reason, request.didTimeout()));
        }
      })
      .finally(() => {
        request.clear();
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
      request.clear();
      request.controller.abort();
    };
  }, [category, reloadRevision]);

  useEffect(() => {
    if (!selected) return;
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setSelected(null);
    };
    window.addEventListener('keydown', closeOnEscape);
    return () => window.removeEventListener('keydown', closeOnEscape);
  }, [selected]);

  return (
    <section className="asset-discovery-page">
      <div className="asset-discovery-head">
        <div>
          <span className="login-brand-tag">SOLANA · ASSET INTELLIGENCE</span>
          <h1>候选资产发现</h1>
          <p>使用 Jupiter Tokens V2 数据和确定性技术检查筛选；Agent 只负责解释，不能修改检查结果或自动买入。</p>
        </div>
        <Link className="btn-primary-sm" to="/chat">
          问交易助手
        </Link>
      </div>

      <div className="asset-discovery-tabs" role="tablist" aria-label="候选资产类型">
        {CATEGORIES.map((item) => (
          <button
            key={item.id}
            type="button"
            className={category === item.id ? 'active' : ''}
            onClick={() => setCategory(item.id)}
          >
            {item.label}
          </button>
        ))}
      </div>

      <p className="asset-discovery-disclaimer">
        技术检查分只反映当前可检测的权限、流动性与链上数据完整度，不代表投资质量或上涨概率。
        {loadedAt ? ` 数据更新于 ${loadedAt.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}。` : ''}
      </p>

      {loading && (
        <div className="asset-discovery-status" role="status" aria-live="polite">
          <span className="asset-discovery-spinner" aria-hidden="true" />
          <strong>正在获取 Jupiter 候选数据</strong>
          <small>最长等待 {DISCOVERY_BROWSER_TIMEOUT_MS / 1000} 秒，可随时切换筛选条件</small>
        </div>
      )}
      {!loading && error && (
        <div className="asset-discovery-status is-error" role="alert">
          <strong>暂时无法加载候选资产</strong>
          <p>{error}</p>
          <button type="button" onClick={() => setReloadRevision((value) => value + 1)}>
            重新加载
          </button>
        </div>
      )}
      {!loading && !error && items.length === 0 && (
        <div className="asset-discovery-status">
          <strong>当前没有符合条件的候选资产</strong>
          <small>可以切换其他筛选条件后重新查看。</small>
        </div>
      )}

      <div className="asset-discovery-grid">
        {items.map(({ token, risk, rationale }) => {
          const quoteAction = getDiscoveryQuoteAction(token.symbol, token.mint);
          return (
          <article className="asset-candidate-card" key={token.mint}>
            <div className="asset-candidate-title">
              {token.logo_uri ? <img src={token.logo_uri} alt="" width={36} height={36} /> : <span>◉</span>}
              <div>
                <strong>{token.symbol}</strong>
                <small>{token.name}</small>
              </div>
              <span
                className={`asset-risk-badge risk-${risk.level}`}
                title="仅表示可检测的链上技术风险，不代表投资质量或上涨概率"
              >
                技术检查 {risk.score}/100
              </span>
            </div>
            <dl className="asset-candidate-metrics">
              <div><dt>价格</dt><dd>{money(token.price_usd)}</dd></div>
              <div><dt>流动性</dt><dd>{money(token.liquidity_usd)}</dd></div>
              <div><dt>持有人</dt><dd>{token.holder_count?.toLocaleString() ?? '—'}</dd></div>
              <div><dt>自然分</dt><dd>{token.organic_score?.toFixed(1) ?? '—'}</dd></div>
            </dl>
            <p className="asset-trading-status is-allowed">
              <strong>可获取交易报价</strong>
              <span>使用精确 mint 请求 Jupiter 实时路由；风险信息不限制用户交易</span>
            </p>
            <ul className="asset-candidate-reasons">
              {rationale.slice(0, 3).map((reason) => <li key={reason}>{reason}</li>)}
            </ul>
            <div className="asset-candidate-actions">
              <button
                type="button"
                onClick={() => setSelected({ token, risk, rationale })}
              >
                查看详情
              </button>
              {quoteAction && (
                <Link to="/chat" state={quoteAction}>
                  {quoteAction.label}
                </Link>
              )}
              <span title={token.mint}>{token.mint.slice(0, 4)}…{token.mint.slice(-4)}</span>
            </div>
          </article>
          );
        })}
      </div>

      {selected && (
        <div className="asset-detail-backdrop" role="presentation" onMouseDown={() => setSelected(null)}>
          <aside
            className="asset-detail-drawer"
            role="dialog"
            aria-modal="true"
            aria-labelledby="asset-detail-title"
            onMouseDown={(event) => event.stopPropagation()}
          >
            <div className="asset-detail-head">
              <div className="asset-candidate-title">
                {selected.token.logo_uri ? (
                  <img src={selected.token.logo_uri} alt="" width={40} height={40} />
                ) : <span>◉</span>}
                <div>
                  <strong id="asset-detail-title">{selected.token.symbol}</strong>
                  <small>{selected.token.name}</small>
                </div>
              </div>
              <button type="button" className="asset-detail-close" aria-label="关闭资产详情" onClick={() => setSelected(null)}>×</button>
            </div>

            <div className="asset-detail-score">
              <span>链上技术检查</span>
              <strong>{selected.risk.score}/100</strong>
              <small>不代表市场价格风险或投资回报</small>
            </div>

            <dl className="asset-detail-metrics">
              <div><dt>价格</dt><dd>{money(selected.token.price_usd)}</dd></div>
              <div><dt>流动性</dt><dd>{money(selected.token.liquidity_usd)}</dd></div>
              <div><dt>市值</dt><dd>{money(selected.token.market_cap_usd)}</dd></div>
              <div><dt>持有人</dt><dd>{selected.token.holder_count?.toLocaleString() ?? '—'}</dd></div>
              <div><dt>自然交易分</dt><dd>{selected.token.organic_score?.toFixed(1) ?? '—'}</dd></div>
              <div><dt>头部持仓</dt><dd>{selected.token.top_holders_percentage == null ? '—' : `${selected.token.top_holders_percentage.toFixed(1)}%`}</dd></div>
              <div><dt>增发权限</dt><dd>{selected.token.mint_authority_disabled === true ? '已关闭' : selected.token.mint_authority_disabled === false ? '仍开启' : '未知'}</dd></div>
              <div><dt>冻结权限</dt><dd>{selected.token.freeze_authority_disabled === true ? '已关闭' : selected.token.freeze_authority_disabled === false ? '仍开启' : '未知'}</dd></div>
            </dl>

            {selected.risk.warnings.length > 0 && (
              <section className="asset-detail-section asset-detail-warnings">
                <h3>需要注意</h3>
                <ul>{selected.risk.warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul>
              </section>
            )}
            <section className="asset-detail-section">
              <h3>检查依据</h3>
              <ul>{selected.rationale.map((reason) => <li key={reason}>{reason}</li>)}</ul>
            </section>

            <div className="asset-detail-mint">
              <span>Mint</span>
              <code>{selected.token.mint}</code>
              <button type="button" onClick={() => void navigator.clipboard.writeText(selected.token.mint)}>复制</button>
            </div>

            <div className="asset-detail-actions">
              <Link
                className="btn-primary-sm"
                to="/chat"
                state={{
                  draftMessage: `请根据链上数据分析 ${selected.token.symbol} 的技术、流动性和市场风险`,
                  selected_assets: [{ chain: "solana", symbol: selected.token.symbol, mint: selected.token.mint }],
                }}
              >
                让 Agent 深入分析
              </Link>
              {selectedQuote && (
                <Link
                  className="asset-detail-quote"
                  to="/chat"
                  state={selectedQuote}
                >
                  {selectedQuote.label}
                </Link>
              )}
            </div>
            <p className="asset-detail-source">数据来源：Jupiter Tokens V2 · 当前查询结果</p>
          </aside>
        </div>
      )}
    </section>
  );
}
