import { type WalletContextState } from '@solana/wallet-adapter-react';
import { useEffect, useReducer, useRef, useState } from 'react';
import { postTradeStatus, type ChatTradeStatusPayload } from '../api/chat';
import { ApiError } from '../api/client';
import { getWalletPortfolio } from '../api/portfolio';
import {
  DEFAULT_SWAP_SLIPPAGE_BPS,
  friendlySwapError,
  getTokenByMint,
  KNOWN_TOKENS_BY_MINT,
  KNOWN_TOKENS_BY_SYMBOL,
  prepareSignedSwap,
  previewSwapByTokens,
  signAndExecutePreparedSwap,
  SWAP_PREPARE_REQUEST_TIMEOUT_MS,
  SWAP_QUOTE_REQUEST_TIMEOUT_MS,
  SWAP_QUOTE_TTL_MS,
  SwapRequestError,
  type PreparedSwapOrder,
  type SwapPreviewResponse,
  type TokenInfo,
} from '../api/swap';
import { useAuthContext } from '../context/TradingContext';
import { useActiveSigningWallet } from '../hooks/useActiveSigningWallet';
import { useSolanaWalletConnect } from '../hooks/useSolanaWalletConnect';
import {
  createAsyncRequestLifecycle,
  type AsyncRequestHandle,
  type AsyncRequestKind,
} from '../lib/asyncRequestLifecycle';
import { maxNativeSwapAmount } from '../lib/swapAmount';
import {
  loadSwapDraftEdits,
  persistSwapDraftEdits,
  swapDraftStorageKey
} from '../lib/swapDraftPersistence';
import {
  canDisplayCurrentSwapQuote,
  canPrepareSwapQuote,
  canSignPreparedSwap,
  claimAutoPreview,
  createAutoPreviewGate,
  createSwapDraftState,
  resetAutoPreview,
  shouldChangeSwapDraftAmount,
  swapDraftReducer,
} from '../lib/swapDraftState';
import { friendlySwapApiError } from '../lib/swapErrorPolicy';
import {
  isUnresolvedSwapStatus,
  loadSwapRecoveryStatus,
  persistSwapRecoveryStatus,
  SwapExecutionPendingError,
  SwapOrderExpiredError,
  swapRecoveryStorageKey,
} from '../lib/swapRecovery';
import { swapSubmissionBlockCode } from '../lib/swapSubmissionPolicy';
import { deadlineState } from '../lib/timedAbortController';
import { classifyTradeStatusFailure } from '../lib/tradeStatusFailure';
import { addressFromTradingUserId, getStoredTradingUserId } from '../lib/walletAuthStorage';

import type { SwapReviewProps } from '../components/swap/types';

function resolveToken(symbol: string, mint?: string): TokenInfo | null {
  return (mint ? KNOWN_TOKENS_BY_MINT[mint] : KNOWN_TOKENS_BY_SYMBOL[symbol.toUpperCase()]) ?? null;
}

/** Owns the existing draft reducer, async revisions and wallet signing lifecycle. */
export function useSwapController({
  amount,
  inputSymbol,
  outputSymbol,
  inputMint,
  outputMint,
  autoPreview = false,
  readOnly = false,
  invalidatedReason,
  tradeStatus,
  slippageBps: initialSlippageBps = DEFAULT_SWAP_SLIPPAGE_BPS,
  onDraftChange,
  onRequestFreshQuote,
  freshQuoteDisabled = false,
  sessionId,
  onRequestDeposit,
  onTradeStatus,
  onSwapSuccess,
}: SwapReviewProps) {
  const { session: activeWallet, signingWallet } = useActiveSigningWallet();
  const { userId } = useAuthContext();
  const walletConnect = useSolanaWalletConnect();
  const _unusedWalletContextCheck: WalletContextState = signingWallet;
  void _unusedWalletContextCheck;
  const draftStorageKey = swapDraftStorageKey({
    sessionId,
    inputMint: inputMint || inputSymbol.toUpperCase(),
    outputMint: outputMint || outputSymbol.toUpperCase(),
    originalAmount: amount,
  });
  const initialDraft = loadSwapDraftEdits(
    typeof window === 'undefined' ? null : window.sessionStorage,
    draftStorageKey,
    { amount, slippageBps: initialSlippageBps },
  );
  const recoveryStorageKey = swapRecoveryStorageKey(userId, draftStorageKey);
  const [localTradeStatus, setLocalTradeStatus] = useState<ChatTradeStatusPayload | null>(() =>
    tradeStatus?.status === 'success' || (tradeStatus?.status === 'failed' && !isUnresolvedSwapStatus(tradeStatus))
      ? tradeStatus
      : loadSwapRecoveryStatus(typeof window === 'undefined' ? null : window.sessionStorage, recoveryStorageKey) || tradeStatus || null,
  );
  const [expanded, setExpanded] = useState(false);
  const [preview, setPreview] = useState<SwapPreviewResponse | null>(null);
  const [quotedAt, setQuotedAt] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [slippageBps, setSlippageBps] = useState(initialDraft.slippageBps);
  const [draft, dispatchDraft] = useReducer(
    swapDraftReducer,
    initialDraft.amount,
    (value) => ({
      ...createSwapDraftState(value),
      phase: isUnresolvedSwapStatus(localTradeStatus) ? 'reconciling' as const
        : localTradeStatus?.status === 'success' ? 'confirmed' as const : 'idle' as const,
    }),
  );
  const [preparedOrder, setPreparedOrder] = useState<PreparedSwapOrder | null>(null);
  const [walletSigned, setWalletSigned] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [errorCode, setErrorCode] = useState<string | null>(null);
  const [errorDetails, setErrorDetails] = useState<Record<string, unknown> | null>(null);
  const [input, setInput] = useState<TokenInfo | null>(() => resolveToken(inputSymbol, inputMint));
  const [output, setOutput] = useState<TokenInfo | null>(() => resolveToken(outputSymbol, outputMint));
  const [tokenLoading, setTokenLoading] = useState(false);
  const [attention, setAttention] = useState(false);
  const [inputBalance, setInputBalance] = useState<string | null>(null);
  const [balanceLoading, setBalanceLoading] = useState(false);
  const [balanceRefreshTick, setBalanceRefreshTick] = useState(0);
  const [autoQuoteAmount, setAutoQuoteAmount] = useState<string | null>(null);
  const [activeRequestView, setActiveRequestView] = useState<{
    id: number;
    kind: AsyncRequestKind;
    startedAtMs: number;
    timeoutMs: number;
  } | null>(null);
  const [requestWaitSeconds, setRequestWaitSeconds] = useState(0);
  const rootRef = useRef<HTMLDivElement>(null);
  const attentionTimerRef = useRef<number | null>(null);
  const autoPreviewGateRef = useRef(createAutoPreviewGate());
  const requestLifecycleRef = useRef(createAsyncRequestLifecycle());
  const draftRef = useRef(draft);
  const confirmedRequestRef = useRef<string | null>(localTradeStatus?.status === 'success' ? localTradeStatus.request_id || null : null);
  if (tradeStatus?.status === 'success') confirmedRequestRef.current = tradeStatus.request_id || null;
  const mountedRef = useRef(true);
  const invalidatedRef = useRef(Boolean(invalidatedReason || readOnly));
  invalidatedRef.current = Boolean(invalidatedReason || readOnly);
  const onDraftChangeRef = useRef(onDraftChange);
  onDraftChangeRef.current = onDraftChange;
  const requestScopeKey = [
    sessionId || '',
    userId || '',
    activeWallet.address || '',
    inputMint || inputSymbol.toUpperCase(),
    outputMint || outputSymbol.toUpperCase(),
    readOnly ? 'read-only' : 'interactive',
    invalidatedReason || '',
  ].join('|');
  const requestScopeRef = useRef(requestScopeKey);
  const renderedScopeRef = useRef(requestScopeKey);
  const statusReportChainRef = useRef<Promise<void>>(Promise.resolve());
  const preparingInFlightRef = useRef(false);
  const signingInFlightRef = useRef(false);
  renderedScopeRef.current = requestScopeKey;
  const loading = draft.phase === 'quoting';
  const preparing = draft.phase === 'preparing';
  const signing = draft.phase === 'signing';
  const done = draft.phase === 'confirmed';
  const pendingConfirmation = draft.phase === 'reconciling' || (isUnresolvedSwapStatus(localTradeStatus) && !signing);
  const interactionBlocked = Boolean(readOnly || invalidatedReason || pendingConfirmation);
  const confirming = preparing || signing;

  useEffect(() => {
    onDraftChangeRef.current?.({ amount: draft.amount, slippageBps });
  }, [draft.amount, slippageBps]);

  useEffect(() => {
    if (!tradeStatus) return;
    setLocalTradeStatus(tradeStatus);
    persistSwapRecoveryStatus(window.sessionStorage, recoveryStorageKey, tradeStatus);
    if (tradeStatus.status === 'success') dispatchDraft({ type: 'confirmed', revision: draftRef.current.revision });
    else if (isUnresolvedSwapStatus(tradeStatus) && draftRef.current.phase !== 'signing') {
      dispatchDraft({ type: 'awaiting_confirmation', revision: draftRef.current.revision });
    } else if (!isUnresolvedSwapStatus(tradeStatus) && draftRef.current.phase === 'reconciling') {
      dispatchDraft({ type: 'failed', revision: draftRef.current.revision });
    }
  }, [tradeStatus, recoveryStorageKey]);

  useEffect(() => {
    // Restore the pending lock into the parent even if its last server write failed.
    if (isUnresolvedSwapStatus(localTradeStatus) && !isUnresolvedSwapStatus(tradeStatus)) {
      onTradeStatus?.(localTradeStatus!);
    }
    // Mount recovery only; normal updates flow through reportStatus.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    draftRef.current = draft;
  }, [draft]);

  const beginVisibleRequest = (
    kind: AsyncRequestKind,
    timeoutMs: number,
    onTimeout: (request: AsyncRequestHandle) => void,
  ): AsyncRequestHandle => {
    const request = requestLifecycleRef.current.begin(kind, timeoutMs, onTimeout);
    setActiveRequestView({
      id: request.id,
      kind,
      startedAtMs: request.startedAtMs,
      timeoutMs: request.timeoutMs,
    });
    setRequestWaitSeconds(0);
    return request;
  };

  const clearVisibleRequest = (requestId: number) => {
    setActiveRequestView((current) => current?.id === requestId ? null : current);
  };

  const invalidateCurrentQuote = () => {
    setPreview(null);
    setQuotedAt(null);
    setPreparedOrder(null);
  };

  useEffect(() => {
    if (requestScopeRef.current === requestScopeKey) return;
    requestScopeRef.current = requestScopeKey;
    resetAutoPreview(autoPreviewGateRef.current);
    const active = requestLifecycleRef.current.active();
    if (active) {
      active.abort('superseded');
      clearVisibleRequest(active.id);
    }
    setPreview(null);
    setPreparedOrder(null);
    setQuotedAt(null);
    setInputBalance(null);
    setError(null);
    setErrorCode(null);
    setErrorDetails(null);
    if (['quoting', 'preparing', 'ready', 'quoted'].includes(draftRef.current.phase)) {
      dispatchDraft({ type: 'failed', revision: draftRef.current.revision });
    }
  }, [requestScopeKey]);

  const inSym = (preview?.input?.symbol || inputSymbol).toUpperCase();
  const outSym = (preview?.output?.symbol || outputSymbol).toUpperCase();
  const walletAddress = activeWallet.address;
  const sessionAddress = addressFromTradingUserId(userId);
  const walletConnectionState = activeWallet.connectionState;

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

  useEffect(() => {
    if (!expanded || readOnly || !userId || !input) return;
    let cancelled = false;
    setBalanceLoading(true);
    // 交易卡里的“最大”会影响真实交易数量，因此这里始终读取链上余额，
    // 不能复用投资组合页的旧快照。最终能否交易仍由后端预检决定。
    void getWalletPortfolio(userId, { refresh: true })
      .then((response) => {
        if (cancelled || !response.ok) return;
        const rows = Object.values(response.by_chain_tokens || {}).flat();
        const match = rows.find((row) =>
          row.mint === input.mint ||
          (!row.mint && row.kind === 'native' && row.symbol.toUpperCase() === input.symbol.toUpperCase()),
        );
        setInputBalance(match?.amount_human ?? '0');
      })
      .catch(() => {
        if (!cancelled) setInputBalance(null);
      })
      .finally(() => {
        if (!cancelled) setBalanceLoading(false);
      });
    return () => { cancelled = true; };
  }, [balanceRefreshTick, expanded, input, readOnly, userId]);

  const quoteAgeMs = quotedAt != null ? now - quotedAt : 0;
  const quoteExpired =
    quotedAt != null && !preparedOrder && !done && !confirming && quoteAgeMs >= SWAP_QUOTE_TTL_MS;
  const preparedOrderExpired = Boolean(
    preparedOrder && now >= preparedOrder.expiresAtMs - 1_500,
  );
  const quoteAgeSec = Math.max(0, Math.floor(quoteAgeMs / 1000));
  const priceImpactValue = Math.abs(Number(preview?.priceImpactPct ?? 0));
  const highPriceImpact = Number.isFinite(priceImpactValue) && priceImpactValue >= 3;
  const lowTokenCheckScore =
    preview?.risk != null && Number.isFinite(preview.risk.score) && preview.risk.score < 60;
  const severeSwapRisk = highPriceImpact || lowTokenCheckScore;

  useEffect(() => {
    if (!quotedAt || done) return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [quotedAt, done]);

  useEffect(() => {
    if (!activeRequestView) return;
    const updateElapsed = () => {
      const active = requestLifecycleRef.current.active();
      if (!active || active.id !== activeRequestView.id) return;
      const deadline = deadlineState(
        activeRequestView.startedAtMs,
        Date.now(),
        activeRequestView.timeoutMs,
      );
      setRequestWaitSeconds(deadline.elapsedSeconds);
    };
    updateElapsed();
    const id = window.setInterval(updateElapsed, 250);
    return () => window.clearInterval(id);
  }, [activeRequestView]);

  useEffect(() => {
    mountedRef.current = true;
    const autoPreviewGate = autoPreviewGateRef.current;
    const requestLifecycle = requestLifecycleRef.current;
    return () => {
      mountedRef.current = false;
      // StrictMode cleanup must permit the replayed auto-preview effect.
      resetAutoPreview(autoPreviewGate);
      requestLifecycle.cancelActive('unmounted');
      if (attentionTimerRef.current != null) window.clearTimeout(attentionTimerRef.current);
    };
  }, []);

  useEffect(() => {
    if (readOnly) return;
    persistSwapDraftEdits(
      typeof window === 'undefined' ? null : window.sessionStorage,
      draftStorageKey,
      done ? null : { amount: draft.amount, slippageBps },
    );
  }, [done, draft.amount, draftStorageKey, readOnly, slippageBps]);

  const reportStatus = async (params: {
    status: ChatTradeStatusPayload['status'];
    signature?: string;
    errorCode?: string;
    stage?: ChatTradeStatusPayload['stage'];
    /** Fixed UI copy only; never sent to the server. */
    error?: string;
    requestId?: string;
  }) => {
    const requestId = params.requestId ?? preparedOrder?.requestId ?? null;
    if (params.status !== 'success' && requestId && confirmedRequestRef.current === requestId) return;
    if (params.status === 'success') confirmedRequestRef.current = requestId;
    const payload: ChatTradeStatusPayload = {
      status: params.status,
      action: 'swap',
      amount: draftRef.current.amount.trim(),
      input_symbol: inputSymbol.toUpperCase(),
      output_symbol: outputSymbol.toUpperCase(),
      signature: params.signature ?? null,
      explorer_url: params.signature ? `https://solscan.io/tx/${params.signature}` : null,
      error_code: params.errorCode ?? null,
      stage: params.stage,
      error: params.error ?? null,
      request_id: requestId,
    };
    setLocalTradeStatus(payload);
    persistSwapRecoveryStatus(window.sessionStorage, recoveryStorageKey, payload);
    onTradeStatus?.(payload);
    if (!sessionId) return;
    const postPayload = {
      sessionId,
      status: params.status,
      amount: draftRef.current.amount.trim(),
      inputSymbol: inputSymbol.toUpperCase(),
      outputSymbol: outputSymbol.toUpperCase(),
      signature: params.signature,
      errorCode: params.errorCode,
      stage: params.stage,
      requestId: params.requestId ?? preparedOrder?.requestId,
      userId: getStoredTradingUserId() || undefined,
    };
    const nextReport = statusReportChainRef.current.then(async () => {
      try {
        await postTradeStatus(postPayload);
      } catch {
        /* 会话状态上报失败不阻断兑换主流程 */
      }
    });
    statusReportChainRef.current = nextReport;
    await nextReport;
  };

  const loadPreview = async (bps = slippageBps) => {
    if (interactionBlocked || confirming || done) return null;
    if (!input || !output) {
      setError(tokenLoading ? '正在加载资产信息，请稍后再试' : '无法读取该资产信息，暂不能报价');
      return null;
    }
    const revision = draftRef.current.revision;
    const requestScope = requestScopeRef.current;
    const requestedAmount = draftRef.current.amount.trim();
    const request = beginVisibleRequest('quote', SWAP_QUOTE_REQUEST_TIMEOUT_MS, (timedOut) => {
      if (draftRef.current.revision !== revision || requestScopeRef.current !== requestScope) return;
      clearVisibleRequest(timedOut.id);
      setPreview(null);
      setQuotedAt(null);
      setError(friendlySwapError(new SwapRequestError('quote', 'TIMEOUT')));
      setErrorCode('QUOTE_TIMEOUT');
      setErrorDetails(null);
      dispatchDraft({ type: 'failed', revision });
    });
    setExpanded(true);
    dispatchDraft({ type: 'quote_started', revision });
    // A new amount/slippage request must never be displayed alongside the
    // previous quote. It is either current and executable, or absent.
    invalidateCurrentQuote();
    setError(null);
    setErrorCode(null);
    setErrorDetails(null);
    try {
      const res = await previewSwapByTokens(
        requestedAmount,
        input,
        output,
        bps,
        { signal: request.signal },
      );
      if (draftRef.current.revision !== revision || requestScopeRef.current !== requestScope) {
        request.abort('superseded');
        return null;
      }
      if (!res.ok) throw new Error(res.error || '获取报价失败');
      if (!request.settle('succeeded')) {
        return null;
      }
      clearVisibleRequest(request.id);
      setPreview(res);
      if (res.inputBalance?.available != null) setInputBalance(res.inputBalance.available);
      setQuotedAt(Date.now());
      setNow(Date.now());
      dispatchDraft({ type: 'quote_succeeded', revision });
      return res;
    } catch (e) {
      if (draftRef.current.revision !== revision || requestScopeRef.current !== requestScope) {
        request.abort('superseded');
        return null;
      }
      if (!request.settle('failed')) return null;
      clearVisibleRequest(request.id);
      if (e instanceof ApiError && e.details?.available != null &&
        (e.code === 'INSUFFICIENT_INPUT_BALANCE' || input?.mint === KNOWN_TOKENS_BY_SYMBOL.SOL?.mint)) {
        setInputBalance(String(e.details.available));
      }
      setError(friendlySwapError(e));
      setErrorCode(e instanceof ApiError ? e.code || null : null);
      setErrorDetails(e instanceof ApiError ? e.details || null : null);
      setPreview(null);
      setQuotedAt(null);
      dispatchDraft({ type: 'failed', revision });
      return null;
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

  const showLatestQuote = () => {
    revealCard();
    if (invalidatedReason || pendingConfirmation) return;
    if (readOnly) {
      if (!freshQuoteDisabled) onRequestFreshQuote?.();
      return;
    }
    if (!loading && !confirming && !done) void loadPreview();
  };

  useEffect(() => {
    if (
      interactionBlocked ||
      !autoPreview ||
      tokenLoading ||
      !input ||
      !output
    ) return;
    if (!claimAutoPreview(autoPreviewGateRef.current)) return;
    void loadPreview();
    // 每张消息卡只自动加载一次；loadPreview 使用该卡当前不可变的交易参数。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoPreview, interactionBlocked, tokenLoading, input, output, requestScopeKey]);

  const onSlippageChange = (bps: number) => {
    if (interactionBlocked || confirming || done || bps === slippageBps) return;
    setSlippageBps(bps);
    setPreparedOrder(null);
    if (expanded && !done) {
      void loadPreview(bps);
    }
  };

  const prepareForSignature = async () => {
    if (!input || !output || done || interactionBlocked || preparingInFlightRef.current) return;
    preparingInFlightRef.current = true;
    const revision = draftRef.current.revision;
    const requestScope = requestScopeRef.current;
    const expiredNow = quotedAt == null || Date.now() - quotedAt >= SWAP_QUOTE_TTL_MS;
    if (
      draftRef.current.phase !== 'quoted' ||
      !preview?.execution ||
      Boolean(error) ||
      expiredNow
    ) {
      preparingInFlightRef.current = false;
      invalidateCurrentQuote();
      setError(expiredNow ? '当前报价已过期，请重新获取报价。' : '当前报价已失效，请重新获取报价。');
      setErrorCode('QUOTE_INVALID');
      setErrorDetails(null);
      dispatchDraft({ type: 'failed', revision });
      return;
    }
    const reviewToPrepare = preview;
    const request = beginVisibleRequest('prepare', SWAP_PREPARE_REQUEST_TIMEOUT_MS, (timedOut) => {
      if (draftRef.current.revision !== revision || requestScopeRef.current !== requestScope) return;
      clearVisibleRequest(timedOut.id);
      invalidateCurrentQuote();
      setError(friendlySwapError(new SwapRequestError('prepare', 'TIMEOUT')));
      setErrorCode('PREPARE_TIMEOUT');
      setErrorDetails(null);
      dispatchDraft({ type: 'failed', revision });
    });
    draftRef.current = swapDraftReducer(draftRef.current, { type: 'prepare_started', revision });
    dispatchDraft({ type: 'prepare_started', revision });
    setPreparedOrder(null);
    setError(null);
    setErrorCode(null);
    setErrorDetails(null);
    try {
      // /swap/prepare 返回同一次 Jupiter Order 的条款和待签名交易。
      // 不在异步请求完成后自动唤起钱包。
      const prepared = await prepareSignedSwap(reviewToPrepare, signingWallet, {
        signal: request.signal,
        // The component lifecycle owns the only visible deadline and outcome.
        timeoutMs: null,
      });
      if (draftRef.current.revision !== revision || requestScopeRef.current !== requestScope) {
        request.abort('superseded');
        return;
      }
      if (!request.settle('succeeded')) return;
      clearVisibleRequest(request.id);
      setPreview(prepared.review);
      setQuotedAt(Date.now());
      setNow(Date.now());
      setPreparedOrder(prepared);
      draftRef.current = swapDraftReducer(draftRef.current, { type: 'prepare_succeeded', revision });
      dispatchDraft({ type: 'prepare_succeeded', revision });
    } catch (e) {
      if (draftRef.current.revision !== revision || requestScopeRef.current !== requestScope) {
        request.abort('superseded');
        return;
      }
      if (!request.settle('failed')) return;
      clearVisibleRequest(request.id);
      invalidateCurrentQuote();
      setError(friendlySwapError(e));
      setErrorCode(
        e instanceof SwapRequestError
          ? `PREPARE_${e.code}`
          : e instanceof ApiError ? e.code || null : null,
      );
      setErrorDetails(e instanceof ApiError ? e.details || null : null);
      draftRef.current = swapDraftReducer(draftRef.current, { type: 'failed', revision });
      dispatchDraft({ type: 'failed', revision });
    } finally {
      preparingInFlightRef.current = false;
    }
  };

  const signPreparedSwap = async () => {
    if (!preparedOrder || signing || signingInFlightRef.current || done || interactionBlocked) return;
    signingInFlightRef.current = true;
    const signingScope = renderedScopeRef.current;
    const preparedOutputAmount = preview?.output?.amount;
    const revision = draftRef.current.revision;
    setWalletSigned(false);
    draftRef.current = swapDraftReducer(draftRef.current, { type: 'sign_started', revision });
    dispatchDraft({ type: 'sign_started', revision });
    setError(null);
    setErrorCode(null);
    setErrorDetails(null);
    const isStillCurrent = () => mountedRef.current && !invalidatedRef.current && renderedScopeRef.current === signingScope;
    // 必须先在当前 click 调用栈内触发 signTransaction，再做任何 await/状态上报。
    const signatureRequest = signAndExecutePreparedSwap(preparedOrder, signingWallet, {
      isCurrent: isStillCurrent,
      onSigned: () => {
        if (!isStillCurrent()) return;
        setWalletSigned(true);
        void reportStatus({ status: 'pending', stage: 'submit' });
      },
    });
    void reportStatus({ status: 'pending', stage: 'sign' });
    try {
      const sig = await signatureRequest;
      if (!isStillCurrent()) return;
      void reportStatus({ status: 'success', signature: sig, stage: 'confirm' });
      dispatchDraft({ type: 'confirmed', revision });
      onSwapSuccess?.({
        requestId: preparedOrder.requestId,
        amount: draftRef.current.amount.trim(),
        inputSymbol: inputSymbol.toUpperCase(),
        outputSymbol: outputSymbol.toUpperCase(),
        inputMint,
        outputMint,
        outputAmount: preparedOutputAmount,
        signature: sig,
      });
    } catch (e) {
      if (!isStillCurrent()) return;
      const msg = friendlySwapError(e);
      invalidateCurrentQuote();
      if (e instanceof SwapExecutionPendingError) {
        setError(null);
        setErrorCode(null);
        setErrorDetails(null);
        void reportStatus({
          status: 'pending', stage: 'reconcile', errorCode: 'EXECUTION_STATUS_UNKNOWN',
          requestId: e.requestId, signature: e.signature || undefined, error: msg,
        });
        dispatchDraft({ type: 'awaiting_confirmation', revision });
        return;
      }
      setError(msg);
      setErrorCode(e instanceof ApiError ? e.code || null : null);
      setErrorDetails(e instanceof ApiError ? e.details || null : null);
      const failure = classifyTradeStatusFailure({
        apiCode: e instanceof ApiError || e instanceof SwapOrderExpiredError ? e.code : null,
        message: e instanceof Error ? e.message : null,
      });
      void reportStatus({
        status: 'failed',
        error: msg,
        errorCode: failure.errorCode,
        stage: failure.stage,
      });
      dispatchDraft({ type: 'failed', revision });
    } finally {
      signingInFlightRef.current = false;
      if (mountedRef.current) setPreparedOrder(null);
    }
  };

  const connectSigningWallet = async () => {
    setError(null);
    setErrorCode(null);
    setErrorDetails(null);
    try {
      const result = await walletConnect.connectWallet();
      if (sessionAddress && result.address !== sessionAddress) {
        setError('当前钱包账户与签名登录账户不一致，请切换到登录账户后再连接。');
      }
    } catch (e) {
      setError(friendlySwapError(e));
    }
  };

  const changeDraftAmount = (nextAmount: string) => {
    if (interactionBlocked || confirming || done) return;
    // “最大”可能恰好等于当前数量。同值更新必须是完整 no-op；否则会
    // abort 当前请求，但 reducer 不增加 revision，留下无法收口的 quoting。
    if (!shouldChangeSwapDraftAmount(draftRef.current.amount, nextAmount)) return;
    const active = requestLifecycleRef.current.active();
    if (active) {
      active.abort('superseded');
      clearVisibleRequest(active.id);
    }
    dispatchDraft({ type: 'amount_changed', amount: nextAmount });
    setPreview(null);
    setPreparedOrder(null);
    setQuotedAt(null);
    setError(null);
    setErrorCode(null);
    setErrorDetails(null);
  };

  const cancelQuote = () => {
    const active = requestLifecycleRef.current.active();
    if (!loading || !active || active.kind !== 'quote' || !active.abort('aborted')) return;
    clearVisibleRequest(active.id);
    setPreview(null);
    setQuotedAt(null);
    setError(friendlySwapError(new SwapRequestError('quote', 'ABORTED')));
    setErrorCode('QUOTE_ABORTED');
    setErrorDetails(null);
    dispatchDraft({ type: 'failed', revision: draftRef.current.revision });
  };

  const cancelPrepare = () => {
    const active = requestLifecycleRef.current.active();
    if (!preparing || !active || active.kind !== 'prepare' || !active.abort('aborted')) return;
    clearVisibleRequest(active.id);
    invalidateCurrentQuote();
    setError(friendlySwapError(new SwapRequestError('prepare', 'ABORTED')));
    setErrorCode('PREPARE_ABORTED');
    setErrorDetails(null);
    dispatchDraft({ type: 'failed', revision: draftRef.current.revision });
  };

  useEffect(() => {
    if (!autoQuoteAmount || draft.amount !== autoQuoteAmount || loading || confirming) return;
    setAutoQuoteAmount(null);
    void loadPreview();
    // loadPreview deliberately runs only after the reducer committed the new amount.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoQuoteAmount, draft.amount]);

  const submissionBlockCode = preview ? swapSubmissionBlockCode(preview.submission) : null;
  const submissionNotice = submissionBlockCode
    ? friendlySwapApiError(submissionBlockCode, '', preview?.submission?.details)
    : null;
  const quoteCanBePrepared = !submissionBlockCode && canPrepareSwapQuote({
    phase: draft.phase,
    hasExecution: Boolean(preview?.execution),
    hasError: Boolean(error),
    quoteExpired,
  });
  const preparedCanBeSigned = !submissionBlockCode && canSignPreparedSwap({
    phase: draft.phase,
    hasPreparedOrder: Boolean(preparedOrder),
    hasError: Boolean(error),
    preparedOrderExpired,
  });
  const currentQuoteCanBeDisplayed = canDisplayCurrentSwapQuote({
    phase: draft.phase,
    hasPreview: Boolean(preview?.input && preview?.output),
    hasError: Boolean(error),
  });
  const confirmDisabled =
    interactionBlocked ||
    confirming ||
    loading ||
    done ||
    walletConnectionState !== 'connected' ||
    (!quoteCanBePrepared && !preparedCanBeSigned);
  const signingWalletName = activeWallet.walletName || '钱包';
  // A slower portfolio refresh must not overwrite the balance checked with
  // this exact quote (especially when calculating the native SOL maximum).
  const displayedBalance = preview?.inputBalance?.available ?? inputBalance;
  const reviewedCosts = preview?.validation ?? preview?.costs;
  const nativeReserveLamports = reviewedCosts?.accountRentLamports != null
    ? reviewedCosts.networkFeeLamports + reviewedCosts.accountRentLamports : undefined;
  const nativeMaxAmount = maxNativeSwapAmount(displayedBalance, nativeReserveLamports);
  const isNativeInput = input?.mint === KNOWN_TOKENS_BY_SYMBOL.SOL?.mint;
  const maxAmount = isNativeInput ? nativeMaxAmount : displayedBalance;
  const suggestedAmount = String(errorDetails?.suggested_amount || inputBalance || '');
  const canAdjustBalanceError =
    errorCode === 'INSUFFICIENT_INPUT_BALANCE' &&
    errorDetails?.can_adjust_amount !== false &&
    input?.mint !== KNOWN_TOKENS_BY_SYMBOL.SOL?.mint &&
    Boolean(suggestedAmount);

  const adjustToAvailableBalance = () => {
    setAutoQuoteAmount(suggestedAmount);
    changeDraftAmount(suggestedAmount);
  };
  const recheckBalance = () => {
    setBalanceRefreshTick((value) => value + 1);
    void loadPreview();
  };

  return {
    adjustToAvailableBalance,
    attention,
    balanceLoading,
    canAdjustBalanceError,
    cancelPrepare,
    cancelQuote,
    changeDraftAmount,
    confirmDisabled,
    confirming,
    connectSigningWallet,
    currentQuoteCanBeDisplayed,
    displayedBalance,
    done,
    draft,
    error,
    errorCode,
    errorDetails,
    expanded,
    freshQuoteDisabled,
    highPriceImpact,
    inSym,
    input,
    inputMint,
    inputSymbol,
    interactionBlocked,
    invalidatedReason,
    isNativeInput,
    loadPreview,
    loading,
    lowTokenCheckScore,
    maxAmount,
    nativeMaxAmount,
    now,
    onRequestDeposit,
    onRequestFreshQuote,
    onSlippageChange,
    outSym,
    output,
    outputMint,
    outputSymbol,
    pendingConfirmation,
    prepareForSignature,
    preparedCanBeSigned,
    preparedOrder,
    preparedOrderExpired,
    preparing,
    preview,
    quoteAgeSec,
    quoteCanBePrepared,
    quoteExpired,
    quotedAt,
    readOnly,
    recheckBalance,
    requestWaitSeconds,
    reviewedCosts,
    rootRef,
    sessionAddress,
    severeSwapRisk,
    showLatestQuote,
    signPreparedSwap,
    signing,
    signingWalletName,
    slippageBps,
    submissionBlockCode,
    submissionNotice,
    suggestedAmount,
    tokenLoading,
    walletAddress,
    walletConnect,
    walletConnectionState,
    walletSigned,
  };
}

export type SwapController = ReturnType<typeof useSwapController>;
