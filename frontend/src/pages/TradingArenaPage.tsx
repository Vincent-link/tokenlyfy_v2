import { useCallback, useEffect, useRef, useState } from 'react';
import { useWallet } from '@solana/wallet-adapter-react';
import { Link, useSearchParams } from 'react-router-dom';
import { postTradeStatus } from '../api/chat';
import {
  executeSignedSwap,
  friendlySwapError,
  getTokenByMint,
  KNOWN_TOKENS_BY_MINT,
  KNOWN_TOKENS_BY_SYMBOL,
  previewSwapByTokens,
  SOL_TOKEN,
  USDC_TOKEN,
  type SwapPreviewResponse,
  type TokenInfo,
} from '../api/swap';
import { useTradingContext } from '../context/TradingContext';
import { getStoredTradingUserId } from '../lib/walletAuthStorage';
import { TokenSearchSelect } from '../components/TokenSearchSelect';

function formatPercent(value?: string): string {
  const n = Number(value ?? 0);
  if (!Number.isFinite(n)) return value || '0%';
  return `${Math.abs(n).toFixed(4)}%`;
}

function tokenFromSymbols(from?: string | null, to?: string | null): { input: TokenInfo; output: TokenInfo } {
  const a = (from || 'SOL').toUpperCase();
  const b = (to || 'USDC').toUpperCase();
  return {
    input: KNOWN_TOKENS_BY_SYMBOL[a] || SOL_TOKEN,
    output: KNOWN_TOKENS_BY_SYMBOL[b] || USDC_TOKEN,
  };
}

export function TradingArenaPage() {
  const wallet = useWallet();
  const [searchParams, setSearchParams] = useSearchParams();
  const { bumpPortfolioRefresh, syncWalletNow } = useTradingContext();
  const sessionId = searchParams.get('session')?.trim() || undefined;

  const initialPair = tokenFromSymbols(searchParams.get('from'), searchParams.get('to'));
  const [inputToken, setInputToken] = useState<TokenInfo>(initialPair.input);
  const [outputToken, setOutputToken] = useState<TokenInfo>(initialPair.output);
  const [amount, setAmount] = useState(() => {
    const fromUrl = searchParams.get('amount')?.trim();
    if (fromUrl) return fromUrl;
    const sym = initialPair.input.symbol.toUpperCase();
    return sym === 'USDC' || sym === 'USDT' ? '10' : '0.1';
  });
  const [preview, setPreview] = useState<SwapPreviewResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [signature, setSignature] = useState<string | null>(null);
  const autoPreviewRan = useRef(false);
  const hasMintParams = Boolean(
    searchParams.get('fromMint')?.trim() || searchParams.get('toMint')?.trim(),
  );
  const [pairReady, setPairReady] = useState(!hasMintParams);

  // URL fromMint/toMint 引导任意 SPL（完成后才允许 auto-preview，避免竞态）
  useEffect(() => {
    const fromMint = searchParams.get('fromMint')?.trim();
    const toMint = searchParams.get('toMint')?.trim();
    if (!fromMint && !toMint) {
      setPairReady(true);
      return;
    }
    let cancelled = false;
    void (async () => {
      try {
        if (fromMint) {
          const known = KNOWN_TOKENS_BY_MINT[fromMint];
          if (known) {
            if (!cancelled) setInputToken(known);
          } else {
            const r = await getTokenByMint(fromMint);
            if (!cancelled && r.ok && r.token) setInputToken(r.token);
          }
        }
        if (toMint) {
          const known = KNOWN_TOKENS_BY_MINT[toMint];
          if (known) {
            if (!cancelled) setOutputToken(known);
          } else {
            const r = await getTokenByMint(toMint);
            if (!cancelled && r.ok && r.token) setOutputToken(r.token);
          }
        }
      } catch {
        /* ignore */
      } finally {
        if (!cancelled) setPairReady(true);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [searchParams]);

  const syncPairToUrl = useCallback(
    (input: TokenInfo, output: TokenInfo) => {
      const nextParams = new URLSearchParams(searchParams);
      nextParams.set('from', input.symbol);
      nextParams.set('to', output.symbol);
      nextParams.set('fromMint', input.mint);
      nextParams.set('toMint', output.mint);
      nextParams.delete('direction');
      setSearchParams(nextParams, { replace: true });
    },
    [searchParams, setSearchParams],
  );

  const flipTokens = () => {
    const nextIn = outputToken;
    const nextOut = inputToken;
    setInputToken(nextIn);
    setOutputToken(nextOut);
    setPreview(null);
    setSignature(null);
    setError(null);
    syncPairToUrl(nextIn, nextOut);
  };

  const reportTradeStatus = useCallback(
    async (params: {
      status: 'pending' | 'success' | 'failed';
      signature?: string;
      error?: string;
    }) => {
      if (!sessionId) return;
      try {
        await postTradeStatus({
          sessionId,
          status: params.status,
          amount: amount.trim(),
          inputSymbol: inputToken.symbol,
          outputSymbol: outputToken.symbol,
          signature: params.signature,
          error: params.error,
          userId: getStoredTradingUserId() || undefined,
        });
      } catch {
        /* 会话状态上报失败不阻断兑换主流程 */
      }
    },
    [sessionId, amount, inputToken.symbol, outputToken.symbol],
  );

  const loadPreview = useCallback(
    async (amountOverride?: string, inputOverride?: TokenInfo, outputOverride?: TokenInfo) => {
      const amt = (amountOverride ?? amount).trim();
      const input = inputOverride ?? inputToken;
      const output = outputOverride ?? outputToken;
      if (!amt) {
        setError('请输入兑换数量');
        return;
      }
      if (input.mint === output.mint) {
        setError('输入与输出代币不能相同');
        return;
      }
      setLoading(true);
      setError(null);
      setSignature(null);
      try {
        const res = await previewSwapByTokens(amt, input, output);
        if (!res.ok) throw new Error(res.error || '获取交易预览失败');
        setPreview(res);
      } catch (e) {
        setError(friendlySwapError(e));
      } finally {
        setLoading(false);
      }
    },
    [amount, inputToken, outputToken],
  );

  useEffect(() => {
    if (searchParams.get('preview') !== '1') return;
    if (!pairReady) return;
    if (autoPreviewRan.current) return;
    autoPreviewRan.current = true;
    const fromUrl = searchParams.get('amount')?.trim() || amount;
    void loadPreview(fromUrl, inputToken, outputToken);
  }, [searchParams, amount, loadPreview, pairReady, inputToken, outputToken]);

  const confirmSwap = async () => {
    if (!preview) return;
    setConfirming(true);
    setError(null);
    setSignature(null);
    await reportTradeStatus({ status: 'pending' });
    try {
      const sig = await executeSignedSwap(preview, wallet);
      setSignature(sig);
      await reportTradeStatus({ status: 'success', signature: sig });
      bumpPortfolioRefresh();
      void syncWalletNow().catch(() => undefined);
    } catch (e) {
      const msg = friendlySwapError(e);
      setError(msg);
      await reportTradeStatus({ status: 'failed', error: msg });
    } finally {
      setConfirming(false);
    }
  };

  const confirmDisabled = !preview?.execution || confirming || loading;

  const inSym = preview?.input?.symbol || inputToken.symbol;
  const outSym = preview?.output?.symbol || outputToken.symbol;
  return (
    <div className="trading-arena-page">
      <div className="trading-arena-head">
        <h1>交易竞技场</h1>
        <p>
          可从<Link to="/discover">发现页</Link>选择候选资产，或在<Link to="/chat">对话</Link>
          中说明目标；系统会先进行确定性风控和报价，最终仍需当前钱包确认签名。
        </p>
      </div>

      <div className="trade-intent-card trade-intent-card-spl">
        <div className="trade-token-pickers">
          <TokenSearchSelect
            label="支付"
            value={inputToken}
            disabled={loading || confirming}
            onChange={(t) => {
              setInputToken(t);
              setPreview(null);
              syncPairToUrl(t, outputToken);
            }}
          />
          <TokenSearchSelect
            label="获得"
            value={outputToken}
            disabled={loading || confirming}
            onChange={(t) => {
              setOutputToken(t);
              setPreview(null);
              syncPairToUrl(inputToken, t);
            }}
          />
        </div>
        <label className="trade-input-field">
          <span>数量（{inputToken.symbol}）</span>
          <input value={amount} onChange={(e) => setAmount(e.target.value)} inputMode="decimal" />
        </label>
        <button type="button" className="trade-flip-btn" onClick={flipTokens} disabled={loading || confirming}>
          ⇄ 切换
        </button>
        <button type="button" onClick={() => void loadPreview()} disabled={loading || confirming}>
          {loading ? '生成中...' : 'Review transaction'}
        </button>
      </div>

      {error && <p className="error-text">{error}</p>}

      {signature && (
        <p className="review-success">
          交易已提交：{' '}
          <a href={`https://solscan.io/tx/${signature}`} target="_blank" rel="noreferrer">
            {signature.slice(0, 8)}…
          </a>
          {sessionId && (
            <>
              {' · '}
              <Link to="/chat">返回对话查看状态</Link>
            </>
          )}
          {' · '}
          <Link to="/portfolio">查看资产</Link>
        </p>
      )}

      {preview?.input && preview.output && (
        <section className="review-transaction-card">
          <h2>Review transaction</h2>
          <p className="review-subtitle">
            {inputToken.symbol} → {outputToken.symbol} · Jupiter
          </p>

          <div className="review-swap-row">
            <div className="review-token-side">
              <div className={`review-token-icon ${inSym.toUpperCase() === 'SOL' ? 'sol' : 'usdc'}`}>
                {inSym.toUpperCase() === 'SOL' ? '≋' : '$'}
              </div>
              <div>
                <div className="review-token-symbol">{preview.input.symbol}</div>
                <div className="review-token-amount">{preview.input.amount}</div>
              </div>
            </div>
            <div className="review-arrow">→</div>
            <div className="review-token-side right">
              <div>
                <div className="review-token-symbol">{preview.output.symbol}</div>
                <div className="review-token-amount">{preview.output.amount}</div>
              </div>
              <div className={`review-token-icon ${outSym.toUpperCase() === 'SOL' ? 'sol' : 'usdc'}`}>
                {outSym.toUpperCase() === 'SOL' ? '≋' : '$'}
              </div>
            </div>
          </div>

          <dl className="review-details">
            <div>
              <dt>Minimum received</dt>
              <dd>{preview.minimumReceived || '—'}</dd>
            </div>
            <div>
              <dt>Price impact</dt>
              <dd>{formatPercent(preview.priceImpactPct)}</dd>
            </div>
            <div>
              <dt>Execution</dt>
              <dd>Jupiter managed landing</dd>
            </div>
            <div>
              <dt>Network fee</dt>
              <dd>{preview.networkFeeUsd ? `$${preview.networkFeeUsd}` : 'See wallet confirmation'}</dd>
            </div>
            <div>
              <dt>Jupiter total fee</dt>
              <dd>{preview.feeBps ?? 0} bps ({preview.feePercent ?? 0}%)</dd>
            </div>
          </dl>

          <button
            type="button"
            className="review-confirm-btn"
            disabled={confirmDisabled}
            onClick={() => void confirmSwap()}
            title="使用当前 Solana 钱包签名并执行"
          >
            {confirming ? '签名中...' : 'Confirm'}
          </button>
        </section>
      )}
    </div>
  );
}
