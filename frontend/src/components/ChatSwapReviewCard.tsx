import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from 'react';
import { useWallet } from '@solana/wallet-adapter-react';
import { postTradeStatus, type ChatTradeStatusPayload } from '../api/chat';
import {
  DEFAULT_SWAP_SLIPPAGE_BPS,
  friendlySwapError,
  getTokenByMint,
  KNOWN_TOKENS_BY_MINT,
  KNOWN_TOKENS_BY_SYMBOL,
  prepareSignedSwap,
  previewSwapByTokens,
  signAndExecutePreparedSwap,
  SWAP_QUOTE_TTL_MS,
  type PreparedSwapOrder,
  type SwapPreviewResponse,
  type TokenInfo,
} from '../api/swap';
import {
  addressFromTradingUserId,
  getStoredTradingUserId,
  getWalletSessionConnectionState,
} from '../lib/walletAuthStorage';
import { useSolanaWalletConnect } from '../hooks/useSolanaWalletConnect';
import { useTradingContext } from '../context/TradingContext';

const SLIPPAGE_OPTIONS_BPS = [50, 100, 150] as const;

function formatPercent(value?: string): string {
  const n = Number(value ?? 0);
  if (!Number.isFinite(n)) return value || '0%';
  return `${Math.abs(n).toFixed(4)}%`;
}

function formatSlippageBps(bps: number): string {
  return `${(bps / 100).toFixed(bps % 100 === 0 ? 0 : 1)}%`;
}

function resolveToken(symbol: string, mint?: string): TokenInfo | null {
  return (mint ? KNOWN_TOKENS_BY_MINT[mint] : null) ?? KNOWN_TOKENS_BY_SYMBOL[symbol.toUpperCase()] ?? null;
}

export interface ChatSwapReviewCardHandle {
  showQuote: () => void;
  revealForConfirmation: () => void;
}

/** 对话流内嵌：精确 mint 意图 → 风险信息与报价预览 → 当前钱包签名上链 */
export const ChatSwapReviewCard = forwardRef<ChatSwapReviewCardHandle, {
  amount: string;
  inputSymbol: string;
  outputSymbol: string;
  inputMint?: string;
  outputMint?: string;
  autoPreview?: boolean;
  sessionId?: string;
  onTradeStatus?: (status: ChatTradeStatusPayload) => void;
  onSwapSuccess?: (detail: {
    amount: string;
    inputSymbol: string;
    outputSymbol: string;
    outputAmount?: string;
    signature: string;
  }) => void;
}>(function ChatSwapReviewCard({
  amount,
  inputSymbol,
  outputSymbol,
  inputMint,
  outputMint,
  autoPreview = false,
  sessionId,
  onTradeStatus,
  onSwapSuccess,
}, ref) {
  const wallet = useWallet();
  const { userId } = useTradingContext();
  const walletConnect = useSolanaWalletConnect();
  const [expanded, setExpanded] = useState(false);
  const [preview, setPreview] = useState<SwapPreviewResponse | null>(null);
  const [quotedAt, setQuotedAt] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [slippageBps, setSlippageBps] = useState(DEFAULT_SWAP_SLIPPAGE_BPS);
  const [loading, setLoading] = useState(false);
  const [preparing, setPreparing] = useState(false);
  const [signing, setSigning] = useState(false);
  const [preparedOrder, setPreparedOrder] = useState<PreparedSwapOrder | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const [input, setInput] = useState<TokenInfo | null>(() => resolveToken(inputSymbol, inputMint));
  const [output, setOutput] = useState<TokenInfo | null>(() => resolveToken(outputSymbol, outputMint));
  const [tokenLoading, setTokenLoading] = useState(false);
  const [attention, setAttention] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const attentionTimerRef = useRef<number | null>(null);
  const autoPreviewStartedRef = useRef(false);
  const confirming = preparing || signing;

  const inSym = (preview?.input?.symbol || inputSymbol).toUpperCase();
  const outSym = (preview?.output?.symbol || outputSymbol).toUpperCase();
  const walletAddress = wallet.publicKey?.toBase58();
  const sessionAddress = addressFromTradingUserId(userId);
  const walletConnectionState = getWalletSessionConnectionState(
    userId,
    walletAddress,
    wallet.connected,
  );

  useEffect(() => {
    let cancelled = false;
    const knownInput = resolveToken(inputSymbol, inputMint);
    const knownOutput = resolveToken(outputSymbol, outputMint);
    setInput(knownInput);
    setOutput(knownOutput);
    const missing = [
      !knownInput && inputMint ? ['input', inputMint] as const : null,
      !knownOutput && outputMint ? ['output', outputMint] as const : null,
    ].filter((row): row is readonly ['input' | 'output', string] => Boolean(row));
    if (!missing.length) {
      setTokenLoading(false);
      return () => { cancelled = true; };
    }
    setTokenLoading(true);
    void Promise.all(missing.map(async ([side, mint]) => {
      const res = await getTokenByMint(mint);
      if (!cancelled && res.ok && res.token) {
        if (side === 'input') setInput(res.token);
        else setOutput(res.token);
      }
    })).finally(() => {
      if (!cancelled) setTokenLoading(false);
    });
    return () => { cancelled = true; };
  }, [inputMint, inputSymbol, outputMint, outputSymbol]);

  const quoteAgeMs = quotedAt != null ? now - quotedAt : 0;
  const quoteExpired =
    quotedAt != null && !done && !confirming && quoteAgeMs > SWAP_QUOTE_TTL_MS;
  const preparedOrderExpired = Boolean(
    preparedOrder && now >= preparedOrder.expiresAtMs - 1_500,
  );
  const quoteAgeSec = Math.max(0, Math.floor(quoteAgeMs / 1000));
  const priceImpactValue = Math.abs(Number(preview?.priceImpactPct ?? 0));
  const highPriceImpact = Number.isFinite(priceImpactValue) && priceImpactValue >= 3;

  useEffect(() => {
    if (!quotedAt || done) return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [quotedAt, done]);

  useEffect(() => () => {
    if (attentionTimerRef.current != null) {
      window.clearTimeout(attentionTimerRef.current);
    }
  }, []);

  const reportStatus = async (params: {
    status: ChatTradeStatusPayload['status'];
    signature?: string;
    error?: string;
  }) => {
    const payload: ChatTradeStatusPayload = {
      status: params.status,
      action: 'swap',
      amount: amount.trim(),
      input_symbol: inputSymbol.toUpperCase(),
      output_symbol: outputSymbol.toUpperCase(),
      signature: params.signature ?? null,
      explorer_url: params.signature ? `https://solscan.io/tx/${params.signature}` : null,
      error: params.error ?? null,
    };
    onTradeStatus?.(payload);
    if (!sessionId) return;
    try {
      await postTradeStatus({
        sessionId,
        status: params.status,
        amount: amount.trim(),
        inputSymbol: inputSymbol.toUpperCase(),
        outputSymbol: outputSymbol.toUpperCase(),
        signature: params.signature,
        error: params.error,
        userId: getStoredTradingUserId() || undefined,
      });
    } catch {
      /* 会话状态上报失败不阻断兑换主流程 */
    }
  };

  const loadPreview = async (bps = slippageBps) => {
    if (!input || !output) {
      setError(tokenLoading ? '正在加载资产信息，请稍后再试' : '无法读取该资产信息，暂不能报价');
      return null;
    }
    setExpanded(true);
    setLoading(true);
    setPreparedOrder(null);
    setError(null);
    try {
      const res = await previewSwapByTokens(amount.trim(), input, output, bps);
      if (!res.ok) throw new Error(res.error || '获取报价失败');
      setPreview(res);
      setQuotedAt(Date.now());
      setNow(Date.now());
      return res;
    } catch (e) {
      setError(friendlySwapError(e));
      setPreview(null);
      setQuotedAt(null);
      return null;
    } finally {
      setLoading(false);
    }
  };

  const revealCard = () => {
    rootRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    setAttention(true);
    if (attentionTimerRef.current != null) {
      window.clearTimeout(attentionTimerRef.current);
    }
    attentionTimerRef.current = window.setTimeout(() => setAttention(false), 1800);
  };

  useImperativeHandle(ref, () => ({
    showQuote: () => {
      revealCard();
      if (!loading && !confirming && !done) void loadPreview();
    },
    revealForConfirmation: () => {
      // 模型生成的行动项只能定位/刷新 Review 卡；真正签名仍需用户点固定按钮。
      revealCard();
      if (!loading && !confirming && !done) void loadPreview();
    },
  }));

  useEffect(() => {
    if (
      !autoPreview ||
      autoPreviewStartedRef.current ||
      tokenLoading ||
      !input ||
      !output
    ) return;
    autoPreviewStartedRef.current = true;
    void loadPreview();
    // 每张消息卡只自动加载一次；loadPreview 使用该卡当前不可变的交易参数。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoPreview, tokenLoading, input, output]);

  const onSlippageChange = (bps: number) => {
    setSlippageBps(bps);
    setPreparedOrder(null);
    if (expanded && !done) {
      void loadPreview(bps);
    }
  };

  const prepareForSignature = async () => {
    if (!input || !output || done) return;
    setPreparing(true);
    setPreparedOrder(null);
    setError(null);
    try {
      // 第一阶段刷新报价并创建短时订单；不在异步请求完成后自动唤起钱包。
      const fresh = await previewSwapByTokens(amount.trim(), input, output, slippageBps);
      if (!fresh.ok || !fresh.execution) {
        throw new Error(fresh.error || '刷新报价失败，请稍后重试');
      }
      setPreview(fresh);
      setQuotedAt(Date.now());
      setNow(Date.now());
      const prepared = await prepareSignedSwap(fresh, wallet);
      setPreparedOrder(prepared);
      setNow(Date.now());
    } catch (e) {
      setError(friendlySwapError(e));
    } finally {
      setPreparing(false);
    }
  };

  const signPreparedSwap = async () => {
    if (!preparedOrder || signing || done) return;
    const preparedOutputAmount = preview?.output?.amount;
    setSigning(true);
    setError(null);
    // 必须先在当前 click 调用栈内触发 signTransaction，再做任何 await/状态上报。
    const signatureRequest = signAndExecutePreparedSwap(preparedOrder, wallet);
    void reportStatus({ status: 'pending' });
    try {
      const sig = await signatureRequest;
      void reportStatus({ status: 'success', signature: sig });
      setDone(true);
      onSwapSuccess?.({
        amount: amount.trim(),
        inputSymbol: inputSymbol.toUpperCase(),
        outputSymbol: outputSymbol.toUpperCase(),
        outputAmount: preparedOutputAmount,
        signature: sig,
      });
    } catch (e) {
      const msg = friendlySwapError(e);
      setError(msg);
      void reportStatus({ status: 'failed', error: msg });
    } finally {
      setPreparedOrder(null);
      setSigning(false);
    }
  };

  const connectSigningWallet = async () => {
    setError(null);
    try {
      const result = await walletConnect.connectWallet();
      if (sessionAddress && result.address !== sessionAddress) {
        setError('当前钱包账户与签名登录账户不一致，请切换到登录账户后再连接。');
      }
    } catch (e) {
      setError(friendlySwapError(e));
    }
  };

  const confirmDisabled =
    !preview?.execution ||
    confirming ||
    loading ||
    done ||
    walletConnectionState !== 'connected';
  const signingWalletName = wallet.wallet?.adapter.name || '钱包';

  return (
    <div
      ref={rootRef}
      className={`chat-swap-review-card${attention ? ' attention' : ''}`}
    >
      <div className="chat-swap-review-title">兑换预览</div>
      <p className="chat-swap-review-summary">
        {amount} {inputSymbol} → {outputSymbol}
      </p>
      <p className="chat-swap-review-hint subtle small">
        在对话内核对报价与滑点后，先准备最新交易，再由你点击唤起当前钱包签名。
        网络费由钱包支付，平台费以预览为准；Agent 无法绕过你的签名。
      </p>

      {!expanded && (
        <button
          type="button"
          className="chat-swap-review-btn"
          disabled={loading || tokenLoading}
          onClick={() => void loadPreview()}
        >
          {loading || tokenLoading ? '准备报价…' : '查看报价'}
        </button>
      )}

      {expanded && (
        <div className="chat-swap-review-body">
          {loading && !confirming && (
            <p className="chat-swap-review-hint subtle small">正在获取 Jupiter 报价…</p>
          )}
          {preparing && (
            <p className="chat-swap-review-hint subtle small">正在刷新报价并准备待签名交易…</p>
          )}
          {signing && (
            <p className="chat-swap-review-hint subtle small">
              已请求 {signingWalletName} 签名，请检查钱包弹窗；30 秒未响应会自动结束等待。
            </p>
          )}

          {error && <p className="chat-swap-review-error">{error}</p>}

          {walletConnectionState === 'disconnected' && (
            <div className="chat-swap-wallet-notice" role="status">
              <span>登录会话有效，但交易签名钱包尚未连接。</span>
              <button
                type="button"
                disabled={walletConnect.connecting}
                onClick={() => void connectSigningWallet()}
              >
                {walletConnect.connecting ? '连接中…' : '连接 Solana 钱包'}
              </button>
            </div>
          )}

          {walletConnectionState === 'mismatch' && (
            <p className="chat-swap-review-error">
              当前钱包 {walletAddress?.slice(0, 4)}…{walletAddress?.slice(-4)} 与登录账户
              {' '}{sessionAddress?.slice(0, 4)}…{sessionAddress?.slice(-4)} 不一致，已禁止签名。
            </p>
          )}

          {quoteExpired && !preparedOrder && (
            <p className="chat-swap-review-warn">
              报价已超过 {Math.floor(SWAP_QUOTE_TTL_MS / 1000)} 秒；点「准备交易」时会自动刷新。
            </p>
          )}

          {preparedOrder && !preparedOrderExpired && !signing && (
            <div className="chat-swap-wallet-notice ready" role="status">
              <span>交易已准备好。请点击下方按钮，由这次点击直接唤起 {signingWalletName}。</span>
            </div>
          )}

          {preparedOrderExpired && !signing && (
            <p className="chat-swap-review-warn">待签名交易已过期，请重新准备最新交易。</p>
          )}

          {preview?.input && preview.output && (
            <>
              <dl className="chat-swap-review-details">
                <div>
                  <dt>支付</dt>
                  <dd>
                    {preview.input.amount} {inSym}
                  </dd>
                </div>
                <div>
                  <dt>预计到账</dt>
                  <dd>
                    {preview.output.amount} {outSym}
                  </dd>
                </div>
                <div>
                  <dt>最少到账</dt>
                  <dd>{preview.minimumReceived || '—'}</dd>
                </div>
                <div>
                  <dt>滑点容忍</dt>
                  <dd>{formatSlippageBps(slippageBps)}</dd>
                </div>
                <div>
                  <dt>价格影响</dt>
                  <dd>{formatPercent(preview.priceImpactPct)}</dd>
                </div>
                {preview.risk && (
                  <div>
                    <dt>链上技术检查</dt>
                    <dd>{preview.risk.score}/100</dd>
                  </div>
                )}
                <div>
                  <dt>网络费（估）</dt>
                  <dd>{preview.networkFeeUsd ? `$${preview.networkFeeUsd}` : '以钱包确认页为准'}</dd>
                </div>
                <div>
                  <dt>路由/平台总费率</dt>
                  <dd>{preview.feeBps ?? 0} bps（{preview.feePercent ?? 0}%）</dd>
                </div>
                {preview.tokenlyfyFeeApplied && (
                  <div>
                    <dt>其中 Noa 服务费</dt>
                    <dd>{preview.tokenlyfyFeeBps ?? 0} bps（{preview.tokenlyfyFeePercent ?? 0}%）</dd>
                  </div>
                )}
                {quotedAt != null && !done && (
                  <div>
                    <dt>报价年龄</dt>
                    <dd className={quoteExpired ? 'chat-swap-review-stale' : undefined}>
                      {quoteExpired ? `已过期（${quoteAgeSec}s）` : `${quoteAgeSec}s`}
                    </dd>
                  </div>
                )}
              </dl>

              {preview.risk && preview.risk.warnings.length > 0 && (
                <p className="chat-swap-review-warn">
                  风险提示：{preview.risk.warnings.slice(0, 2).join('；')}
                </p>
              )}
              {highPriceImpact && (
                <p className="chat-swap-review-warn">
                  价格影响较高（{formatPercent(preview.priceImpactPct)}）。系统不会替你阻止交易，
                  请确认预计到账、最少到账和退出流动性后再签名。
                </p>
              )}

              <div className="chat-swap-review-slippage" role="group" aria-label="滑点容忍">
                <span className="chat-swap-review-slippage-label">滑点</span>
                <div className="chat-swap-review-slippage-opts">
                  {SLIPPAGE_OPTIONS_BPS.map((bps) => (
                    <button
                      key={bps}
                      type="button"
                      className={
                        bps === slippageBps
                          ? 'chat-swap-review-slippage-btn active'
                          : 'chat-swap-review-slippage-btn'
                      }
                      disabled={loading || confirming || done}
                      onClick={() => onSlippageChange(bps)}
                    >
                      {formatSlippageBps(bps)}
                    </button>
                  ))}
                </div>
              </div>

              <div className="chat-swap-review-actions">
                <button
                  type="button"
                  className="chat-swap-review-btn secondary"
                  disabled={loading || confirming || done}
                  onClick={() => void loadPreview()}
                >
                  {loading ? '刷新中…' : '刷新报价'}
                </button>
                <button
                  type="button"
                  className="chat-swap-review-btn"
                  disabled={
                    walletConnectionState === 'disconnected'
                      ? walletConnect.connecting
                      : confirmDisabled
                  }
                  onClick={() => {
                    if (walletConnectionState === 'disconnected') {
                      void connectSigningWallet();
                    } else if (walletConnectionState === 'connected') {
                      if (preparedOrder && !preparedOrderExpired) {
                        void signPreparedSwap();
                      } else {
                        void prepareForSignature();
                      }
                    }
                  }}
                  title={
                    walletConnectionState === 'disconnected'
                      ? '先连接与登录账户一致的 Solana 钱包'
                      : walletConnectionState === 'mismatch'
                        ? '当前钱包与登录账户不一致，不能交易'
                        : preparedOrder && !preparedOrderExpired
                          ? `由当前点击直接唤起 ${signingWalletName} 签名`
                          : '刷新报价并准备新的 Jupiter 待签名交易'
                  }
                >
                  {walletConnectionState === 'disconnected'
                    ? walletConnect.connecting ? '连接中…' : '连接钱包'
                    : walletConnectionState === 'mismatch'
                      ? '钱包账户不一致'
                      : done
                        ? '已提交'
                        : preparing
                          ? '准备中…'
                          : signing
                            ? '等待钱包…'
                            : preparedOrder && !preparedOrderExpired
                              ? `唤起 ${signingWalletName} 签名`
                              : preparedOrderExpired
                                ? '重新准备交易'
                                : '准备交易'}
                </button>
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
});
