import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  postSwapSuggestions,
  postTradingChatStream,
  type ChatQuickAction,
  type ChatSwapIntentPayload,
  type ChatTradeStatusPayload,
  type TradingChatResponse,
  type TradingChatStreamEvent
} from '../api/chat';
import {
  ApiError,
  ApiRequestAbortedError,
  apiRequestAbortReason,
} from '../api/client';
import { getRecommendedPrompts } from '../api/prompts';
import { useI18n } from '../i18n/I18nContext';
import { getChatSessionDetail } from '../api/sessions';
import { HISTORY_LOAD_TIMEOUT_ERROR, HISTORY_LOAD_TIMEOUT_MS, Message, RECOMMENDED_PROMPTS_TIMEOUT_MS, friendlyChatError, messageRenderKey, sessionMessagesToView, shouldRetryChatWithoutSession, solanaAddressFromUserId } from '../components/chat/messages';
import {
  type ChatSwapReviewCardHandle
} from '../components/ChatSwapReviewCard';
import {
  useAuthContext,
  useRefreshSignals,
  useSessionNav,
} from '../context/TradingContext';
import { normalizeChatAssets, type ChatSelectedAsset } from '../lib/chatAssets';
import {
  getHistorySwapQuoteRequest,
  getReplyRetryAssets,
  getReplyRetryMessage,
  isSupportedSwapIntent
} from '../lib/chatHistoryPolicy';
import { resolveChatSessionAfterAuth } from '../lib/chatSessionState';
import { latestTradeStatuses, mergeTradeStatus, tradeCardInvalidationReason, tradeStatusCardIndexes, withContinuedSwapDraft, type ContinuedSwapDraft } from '../lib/chatTradeLifecycle';
import { appendEngineEvent, engineProgressSteps, type EngineEvent } from '../lib/engineEvents';
import {
  dispatchInlineNextStep,
  type InlineNextStepAction
} from '../lib/inlineNextSteps';
import {
  normalizeRecommendedPrompts,
  recommendedPromptPresentation,
  type RecommendedPromptState,
} from '../lib/recommendedPromptState';
import { isUnresolvedSwapStatus } from '../lib/swapRecovery';
import { createTimedAbortController } from '../lib/timedAbortController';
import {
  clearStoredTradingSessionId,
  getStoredTradingSessionId,
  setStoredTradingSessionId,
} from '../lib/tradingUserId';

/** Owns wallet/session requests and derives the chat view. */
export function useChatController() {
  const navigate = useNavigate();
  const location = useLocation();
  const { userId, authReady } = useAuthContext();
  const { locale } = useI18n();
  const { bumpHistoryRefresh, newChatTick, bumpPortfolioRefresh } = useRefreshSignals();
  const { resumeSessionId, onResumeConsumed, setActiveSessionId } = useSessionNav();
  const [messages, setMessages] = useState<Message[]>([]);
  const [composerDraft, setComposerDraft] = useState<{ text: string; version: number }>({
    text: '',
    version: 0,
  });
  const composerInputRef = useRef('');
  const setComposerText = useCallback((text: string) => {
    composerInputRef.current = text;
    setComposerDraft((prev) => ({ text, version: prev.version + 1 }));
  }, []);
  const [draftAssets, setDraftAssets] = useState<ChatSelectedAsset[]>([]);
  const [loading, setLoading] = useState(false);
  const [sessionId, setSessionId] = useState<string | undefined>(() => getStoredTradingSessionId());
  const [recommendationState, setRecommendationState] = useState<RecommendedPromptState>({
    status: 'idle',
    prompts: [],
  });
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyLoadError, setHistoryLoadError] = useState<string | null>(null);
  const [historyLoadTarget, setHistoryLoadTarget] = useState<string | undefined>();
  const [depositOpen, setDepositOpen] = useState(false);
  const [progressSteps, setProgressSteps] = useState<string[]>([]);
  const [engineEvents, setEngineEvents] = useState<EngineEvent[]>([]);
  const [streamingReply, setStreamingReply] = useState('');
  const [thinkingStartedAt, setThinkingStartedAt] = useState<number | null>(null);
  const [thinkingDurationMs, setThinkingDurationMs] = useState<number | undefined>(undefined);
  const [followLatest, setFollowLatest] = useState(true);
  const messagesRef = useRef<HTMLDivElement>(null);
  const streamDeltaBufferRef = useRef('');
  const streamFlushTimerRef = useRef<number | null>(null);
  const thinkingStartedAtRef = useRef<number | null>(null);
  const thinkingDurationMsRef = useRef<number | undefined>(undefined);
  const liveProgressStepsRef = useRef<string[]>([]);
  const liveEngineEventsRef = useRef<EngineEvent[]>([]);
  const abortControllerRef = useRef<AbortController | null>(null);
  const chatRequestGenerationRef = useRef(0);
  const recommendationAbortRef = useRef<AbortController | null>(null);
  const recommendationRequestRef = useRef(0);
  const historyRequestRef = useRef(0);
  const historyAbortRef = useRef<AbortController | null>(null);
  const historyTargetRef = useRef<string | undefined>();
  const lastUserIdRef = useRef<string | undefined>(undefined);
  const lastNewChatTickRef = useRef(newChatTick);
  // Updated during render as well as effect cleanup: a late promise must not
  // commit between a wallet/navigation change and the corresponding effect.
  const requestScope = `${userId || ''}:${newChatTick}:${resumeSessionId || ''}`;
  const requestScopeRef = useRef(requestScope);
  requestScopeRef.current = requestScope;
  const swapCardRefs = useRef<Map<string, ChatSwapReviewCardHandle>>(new Map());
  const editedSwapDrafts = useRef<Map<string, ContinuedSwapDraft>>(new Map());
  const tradeViewScope = `${userId || ''}:${sessionId || ''}`;
  const tradeViewScopeRef = useRef(tradeViewScope);
  tradeViewScopeRef.current = tradeViewScope;
  const tradeStatuses = useMemo(() => latestTradeStatuses(messages), [messages]);
  const statusCardIndexes = useMemo(() => tradeStatusCardIndexes(messages), [messages]);
  const effectiveTradeStatus = useCallback(
    (message: Message) => (
      message.trade_status?.request_id
        ? tradeStatuses.get(message.trade_status.request_id) ?? message.trade_status
        : message.trade_status
    ),
    [tradeStatuses],
  );
  const unresolvedTrade = useMemo(
    () => messages.map(effectiveTradeStatus).find(isUnresolvedSwapStatus),
    [messages, effectiveTradeStatus],
  );
  const updateTradeStatus = (sourceIndex: number, status: ChatTradeStatusPayload) => {
    if (tradeViewScopeRef.current !== tradeViewScope) return;
    const sourceKey = messages[sourceIndex] ? messageRenderKey(messages[sourceIndex], sourceIndex) : undefined;
    setMessages(previous => {
      if (tradeViewScopeRef.current !== tradeViewScope) return previous;
      const canonical = mergeTradeStatus(status.request_id ? latestTradeStatuses(previous).get(status.request_id) : undefined, status);
      return previous.map((message, index) => (index === sourceIndex && messageRenderKey(message, index) === sourceKey)
        || (canonical.request_id && message.trade_status?.request_id === canonical.request_id)
        ? { ...message, trade_status: canonical } : message);
    });
  };

  const scrollMessagesToBottom = useCallback((behavior: ScrollBehavior = 'auto') => {
    const element = messagesRef.current;
    if (!element) return;
    element.scrollTo({ top: element.scrollHeight, behavior });
  }, []);

  const discardBufferedStream = useCallback(() => {
    if (streamFlushTimerRef.current !== null) {
      window.clearTimeout(streamFlushTimerRef.current);
      streamFlushTimerRef.current = null;
    }
    streamDeltaBufferRef.current = '';
  }, []);

  const cancelChatRequest = useCallback(() => {
    chatRequestGenerationRef.current += 1;
    abortControllerRef.current?.abort(new ApiRequestAbortedError('manual'));
    abortControllerRef.current = null;
    discardBufferedStream();
    thinkingStartedAtRef.current = null;
    thinkingDurationMsRef.current = undefined;
    liveProgressStepsRef.current = [];
    liveEngineEventsRef.current = [];
    setLoading(false);
    setProgressSteps([]);
    setEngineEvents([]);
    setStreamingReply('');
    setThinkingStartedAt(null);
    setThinkingDurationMs(undefined);
  }, [discardBufferedStream]);

  const flushBufferedStream = useCallback(() => {
    streamFlushTimerRef.current = null;
    const chunk = streamDeltaBufferRef.current;
    streamDeltaBufferRef.current = '';
    if (chunk) setStreamingReply((previous) => previous + chunk);
  }, []);

  const queueStreamingDelta = useCallback((delta: string) => {
    streamDeltaBufferRef.current += delta;
    if (streamFlushTimerRef.current !== null) return;
    streamFlushTimerRef.current = window.setTimeout(flushBufferedStream, 64);
  }, [flushBufferedStream]);

  const refreshRecommendedPrompts = useCallback(async () => {
    if (!authReady) return;
    const requestId = recommendationRequestRef.current + 1;
    recommendationRequestRef.current = requestId;
    recommendationAbortRef.current?.abort(new ApiRequestAbortedError('manual'));
    recommendationAbortRef.current = null;
    if (!userId) {
      setRecommendationState({ status: 'idle', prompts: [], locale });
      return;
    }
    const timedRequest = createTimedAbortController(RECOMMENDED_PROMPTS_TIMEOUT_MS);
    recommendationAbortRef.current = timedRequest.controller;
    setRecommendationState((previous) => ({
      ownerId: userId,
      locale,
      status: 'loading',
      prompts: previous.ownerId === userId && previous.locale === locale ? previous.prompts : [],
      fallbackBatch: previous.ownerId === userId ? (previous.fallbackBatch ?? 0) + 1 : 0,
    }));
    try {
      const response = await getRecommendedPrompts(userId, {
        signal: timedRequest.controller.signal,
        locale,
      });
      if (recommendationRequestRef.current !== requestId) return;
      const prompts = response.ok ? normalizeRecommendedPrompts(response.prompts) : [];
      setRecommendationState((previous) => ({
        ...previous,
        ownerId: userId,
        locale,
        status: prompts.length > 0 ? 'ready' : 'error',
        prompts:
          prompts.length > 0
            ? prompts
            : previous.ownerId === userId && previous.locale === locale
              ? previous.prompts
              : [],
      }));
    } catch {
      if (
        recommendationRequestRef.current === requestId &&
        (!timedRequest.controller.signal.aborted || timedRequest.didTimeout())
      ) {
        setRecommendationState((previous) => ({
          ...previous,
          ownerId: userId,
          locale,
          status: 'error',
          prompts:
            previous.ownerId === userId && previous.locale === locale ? previous.prompts : [],
        }));
      }
    } finally {
      timedRequest.clear();
      if (recommendationRequestRef.current === requestId) {
        recommendationAbortRef.current = null;
      }
    }
  }, [authReady, locale, userId]);

  useEffect(() => {
    setActiveSessionId(resumeSessionId || sessionId);
  }, [resumeSessionId, sessionId, setActiveSessionId]);

  useEffect(() => {
    if (!followLatest) return;
    const frame = window.requestAnimationFrame(() => scrollMessagesToBottom('auto'));
    return () => window.cancelAnimationFrame(frame);
  }, [followLatest, loading, messages.length, progressSteps, engineEvents, scrollMessagesToBottom, streamingReply]);

  useEffect(() => () => discardBufferedStream(), [discardBufferedStream]);

  useEffect(() => () => {
    chatRequestGenerationRef.current += 1;
    abortControllerRef.current?.abort(new ApiRequestAbortedError('manual'));
    abortControllerRef.current = null;
  }, []);

  /** Portfolio「兑换」等入口可带 draftMessage 预填输入框 */
  useEffect(() => {
    const state = location.state as { draftMessage?: string; selected_assets?: unknown } | null;
    const draft = state?.draftMessage?.trim();
    if (!draft) return;
    setComposerText(draft);
    setDraftAssets(normalizeChatAssets(state?.selected_assets));
    navigate(location.pathname, { replace: true, state: {} });
  }, [location.state, location.pathname, navigate, setComposerText]);

  const resetHistoryLoad = useCallback(() => {
    historyRequestRef.current += 1;
    historyAbortRef.current?.abort(new ApiRequestAbortedError('manual'));
    historyAbortRef.current = null;
    historyTargetRef.current = undefined;
    setHistoryLoading(false);
    setHistoryLoadError(null);
    setHistoryLoadTarget(undefined);
  }, []);

  const loadSessionHistory = useCallback(async (targetSessionId: string) => {
    if (!authReady || !userId) return;
    cancelChatRequest();
    historyAbortRef.current?.abort(new ApiRequestAbortedError('manual'));
    const controller = new AbortController();
    historyAbortRef.current = controller;
    const requestId = historyRequestRef.current + 1;
    historyRequestRef.current = requestId;
    const scope = requestScopeRef.current;
    const isCurrentHistory = () => historyRequestRef.current === requestId
      && requestScopeRef.current === scope;
    historyTargetRef.current = targetSessionId;
    setSessionId(targetSessionId);
    editedSwapDrafts.current.clear();
    setMessages([]);
    setProgressSteps([]);
    setEngineEvents([]);
    setStreamingReply('');
    setFollowLatest(true);
    setHistoryLoadTarget(targetSessionId);
    setHistoryLoadError(null);
    setHistoryLoading(true);
    discardBufferedStream();
    let timeoutId: number | undefined;
    try {
      const detailPromise = getChatSessionDetail(userId, targetSessionId, controller.signal);
      void detailPromise.catch(() => undefined);
      const response = await Promise.race([
        detailPromise,
        new Promise<never>((_resolve, reject) => {
          timeoutId = window.setTimeout(
            () => {
              reject(new Error(HISTORY_LOAD_TIMEOUT_ERROR));
              controller.abort(new ApiRequestAbortedError('request_timeout'));
            },
            HISTORY_LOAD_TIMEOUT_MS,
          );
        }),
      ]);
      if (!isCurrentHistory() || controller.signal.aborted) return;
      const restored = sessionMessagesToView(Array.isArray(response.messages) ? response.messages : []);
      if (!response.ok || restored.length === 0) {
        setHistoryLoadError('该历史会话没有可恢复的消息，已从历史列表中隐藏。请选择其他会话。');
        bumpHistoryRefresh();
        return;
      }
      setStoredTradingSessionId(targetSessionId);
      setMessages(restored);
    } catch (error) {
      if (!isCurrentHistory()) return;
      if (error instanceof Error && error.message === HISTORY_LOAD_TIMEOUT_ERROR) {
        setHistoryLoadError('历史会话加载超时，请点击重新加载。');
        return;
      }
      setHistoryLoadError(`历史会话加载失败：${friendlyChatError(error)}`);
    } finally {
      if (timeoutId !== undefined) window.clearTimeout(timeoutId);
      if (isCurrentHistory()) {
        historyAbortRef.current = null;
        setHistoryLoading(false);
      }
    }
  }, [authReady, bumpHistoryRefresh, cancelChatRequest, discardBufferedStream, userId]);

  /** 若本地有 session 且消息为空，自动拉取历史（含 trade_status）。 */
  useEffect(() => {
    if (!userId || !sessionId || resumeSessionId || messages.length > 0) return;
    if (historyTargetRef.current === sessionId) return;
    void loadSessionHistory(sessionId);
  }, [loadSessionHistory, messages.length, resumeSessionId, sessionId, userId]);

  useEffect(() => {
    if (newChatTick === lastNewChatTickRef.current) return;
    lastNewChatTickRef.current = newChatTick;
    if (newChatTick <= 0) return;
    cancelChatRequest();
    clearStoredTradingSessionId();
    setSessionId(undefined);
    setMessages([]);
    setComposerText('');
    setDraftAssets([]);
    setProgressSteps([]);
    setEngineEvents([]);
    setStreamingReply('');
    setFollowLatest(true);
    resetHistoryLoad();
    discardBufferedStream();
    setActiveSessionId(undefined);
    swapCardRefs.current.clear();
    editedSwapDrafts.current.clear();
  }, [cancelChatRequest, discardBufferedStream, newChatTick, resetHistoryLoad, setActiveSessionId, setComposerText]);

  useEffect(() => {
    const resolution = resolveChatSessionAfterAuth({
      authReady,
      userId,
      previousUserId: lastUserIdRef.current,
      currentSessionId: sessionId,
      storedSessionId: getStoredTradingSessionId(),
    });
    if (resolution.action === 'wait') return;
    if (resolution.action === 'clear') {
      cancelChatRequest();
      if (lastUserIdRef.current && userId && lastUserIdRef.current !== userId) {
        clearStoredTradingSessionId();
      }
      setSessionId(undefined);
      setMessages([]);
      editedSwapDrafts.current.clear();
      if (lastUserIdRef.current) setDraftAssets([]);
      resetHistoryLoad();
      lastUserIdRef.current = userId;
      return;
    }
    if (resolution.action === 'restore' && resolution.sessionId) {
      setSessionId(resolution.sessionId);
    }
    lastUserIdRef.current = userId;
  }, [authReady, cancelChatRequest, resetHistoryLoad, userId, sessionId]);

  useEffect(() => {
    if (!authReady || !resumeSessionId || !userId) return;
    let active = true;
    void loadSessionHistory(resumeSessionId).finally(() => {
      if (active) onResumeConsumed?.();
    });
    return () => { active = false; };
  }, [authReady, loadSessionHistory, resumeSessionId, userId, onResumeConsumed]);

  useEffect(() => () => {
    // React StrictMode 会在开发环境模拟一次卸载再重新运行 effects。
    // 清除目标锁，确保第二次运行能重新发起历史请求，而不是永久 loading。
    historyTargetRef.current = undefined;
    historyRequestRef.current += 1;
    historyAbortRef.current?.abort(new ApiRequestAbortedError('manual'));
  }, []);

  useEffect(() => {
    void refreshRecommendedPrompts();
    return () => {
      recommendationRequestRef.current += 1;
      recommendationAbortRef.current?.abort(new ApiRequestAbortedError('manual'));
      recommendationAbortRef.current = null;
    };
  }, [newChatTick, refreshRecommendedPrompts]);

  const applyAssistantPayload = (res: TradingChatResponse) => {
    if (res.reply === undefined) return;
    const fallbackSteps = engineProgressSteps(
      liveProgressStepsRef.current,
      liveEngineEventsRef.current,
    );
    const executionSteps = res.analysis_steps?.join('\n')
      || (fallbackSteps.length > 0 ? fallbackSteps.join('\n') : undefined);
    const measuredDurationMs = thinkingDurationMsRef.current
      ?? (thinkingStartedAtRef.current !== null
        ? Math.max(100, Date.now() - thinkingStartedAtRef.current)
        : undefined);
    setMessages((prev) => [
      ...prev,
      {
        id: res.assistant_message_id ?? undefined,
        role: 'assistant',
        content: res.reply!,
        reply_state: res.reply_state,
        error_code: res.error_code,
        retryable: res.retryable,
        quick_actions: res.quick_actions ?? undefined,
        executionSteps,
        thinkingDurationMs: executionSteps ? measuredDurationMs : undefined,
        deposit_card: res.deposit_card ?? undefined,
        portfolio_card: res.portfolio_card ?? undefined,
        swap_intent: res.swap_intent ?? undefined,
        trade_draft: res.trade_draft ?? undefined,
        price_alert_draft: res.price_alert_draft ?? undefined,
        memory_update: res.memory_update ?? undefined,
      },
    ]);
    bumpHistoryRefresh();
  };

  /** overrideText：来自推荐问题时直接发送该文案，不经过输入框 */
  const submitMessage = async (overrideText?: string, selectedAssets?: ChatSelectedAsset[], continued?: { intent: ChatSwapIntentPayload; draft: ContinuedSwapDraft }) => {
    const text = (overrideText !== undefined ? overrideText : composerInputRef.current).trim();
    if (!authReady || !text || loading || historyLoading || abortControllerRef.current !== null) return;
    const assets = normalizeChatAssets(overrideText !== undefined ? selectedAssets : draftAssets);
    if (!userId) {
      navigate(`/login?from=${encodeURIComponent('/chat')}`, {
        state: { draftMessage: text, selected_assets: assets },
      });
      return;
    }
    setHistoryLoadError(null);
    setHistoryLoadTarget(undefined);
    setComposerText('');
    setDraftAssets([]);
    setFollowLatest(true);
    setMessages((prev) => [...prev, { role: 'user', content: text, selected_assets: assets }]);
    const startedAt = Date.now();
    thinkingStartedAtRef.current = startedAt;
    thinkingDurationMsRef.current = undefined;
    liveProgressStepsRef.current = [];
    liveEngineEventsRef.current = [];
    setProgressSteps([]);
    setEngineEvents([]);
    setStreamingReply('');
    setThinkingStartedAt(startedAt);
    setThinkingDurationMs(undefined);
    discardBufferedStream();
    setLoading(true);
    const requestGeneration = chatRequestGenerationRef.current + 1;
    chatRequestGenerationRef.current = requestGeneration;
    const controller = new AbortController();
    abortControllerRef.current = controller;
    const isCurrentRequest = () => chatRequestGenerationRef.current === requestGeneration
      && requestScopeRef.current === requestScope;
    let committedViaAnswerComplete = false;
    let committedMessageId: number | null = null;
    const patchCommittedActions = (
      messageId: number | null | undefined,
      quickActions: ChatQuickAction[] | undefined,
    ) => {
      if (!quickActions) return;
      const targetId = messageId ?? committedMessageId;
      setMessages((previous) => {
        let targetIndex = -1;
        if (targetId !== null && targetId !== undefined) {
          targetIndex = previous.findIndex(
            (msg) => msg.role === 'assistant' && msg.id === targetId,
          );
        }
        if (targetIndex < 0) {
          for (let i = previous.length - 1; i >= 0; i -= 1) {
            if (previous[i]?.role === 'assistant') {
              targetIndex = i;
              break;
            }
          }
        }
        if (targetIndex < 0) return previous;
        return previous.map((msg, idx) =>
          idx === targetIndex ? { ...msg, quick_actions: quickActions } : msg,
        );
      });
    };
    const onStreamEvent = (event: TradingChatStreamEvent) => {
      if (
        !isCurrentRequest()
        || controller.signal.aborted
      ) return;
      if (event.type === 'status') {
        const message = typeof event.message === 'string' ? event.message.trim() : '';
        if (!message) return;
        if (!liveProgressStepsRef.current.includes(message)) {
          liveProgressStepsRef.current = [...liveProgressStepsRef.current, message];
        }
        setProgressSteps((previous) => previous.includes(message) ? previous : [...previous, message]);
      } else if (event.type === 'engine_event') {
        liveEngineEventsRef.current = appendEngineEvent(liveEngineEventsRef.current, event.event);
        setEngineEvents((previous) => appendEngineEvent(previous, event.event));
      } else if (event.type === 'intent') {
        const name = String(event.intent.intent || '').trim();
        if (name) {
          const label = `已识别意图 · ${name}`;
          if (!liveProgressStepsRef.current.includes(label)) {
            liveProgressStepsRef.current = [...liveProgressStepsRef.current, label];
          }
          setProgressSteps((previous) => previous.includes(label) ? previous : [...previous, label]);
        }
      } else if (event.type === 'answer_delta') {
        if (thinkingDurationMsRef.current === undefined && thinkingStartedAtRef.current !== null) {
          const elapsed = Math.max(100, Date.now() - thinkingStartedAtRef.current);
          thinkingDurationMsRef.current = elapsed;
          setThinkingDurationMs(elapsed);
        }
        queueStreamingDelta(event.delta);
      } else if (event.type === 'answer_replace') {
        discardBufferedStream();
        if (thinkingDurationMsRef.current === undefined && thinkingStartedAtRef.current !== null) {
          const elapsed = Math.max(100, Date.now() - thinkingStartedAtRef.current);
          thinkingDurationMsRef.current = elapsed;
          setThinkingDurationMs(elapsed);
        }
        setStreamingReply(typeof event.content === 'string' ? event.content : '');
      } else if (event.type === 'answer_complete') {
        const initialRes = event.response;
        if (initialRes.ok && initialRes.session_id) {
          setSessionId(initialRes.session_id);
          setStoredTradingSessionId(initialRes.session_id);
        }
        if (initialRes.ok && initialRes.reply !== undefined && !committedViaAnswerComplete) {
          const hydrated = continued
            ? { ...initialRes, swap_intent: withContinuedSwapDraft(initialRes.swap_intent, continued.intent, continued.draft) }
            : initialRes;
          discardBufferedStream();
          setStreamingReply('');
          applyAssistantPayload(hydrated);
          committedViaAnswerComplete = true;
          committedMessageId = hydrated.assistant_message_id ?? null;
        }
      } else if (event.type === 'actions_ready') {
        patchCommittedActions(event.message_id ?? null, event.quick_actions);
      }
    };
    const runChat = async (sid: string | undefined) => {
      const response = await postTradingChatStream(
        text,
        userId,
        sid,
        onStreamEvent,
        controller.signal,
        assets,
      );
      if (continued) response.swap_intent = withContinuedSwapDraft(response.swap_intent, continued.intent, continued.draft);
      return response;
    };
    const appendRequestFailure = (error: unknown) => {
      if (!isCurrentRequest() || committedViaAnswerComplete) return;
      const abortReason = apiRequestAbortReason(error);
      const timeoutMessage = abortReason === 'first_event_timeout'
        ? '服务在 15 秒内未开始响应，本次请求已结束。原问题已保留，可以直接重新发送。'
        : abortReason === 'idle_timeout'
          ? '上游服务超过 30 秒没有新进度，本次请求已结束。原问题已保留，请稍后重试。'
          : abortReason === 'total_timeout'
            ? '本次处理超过 120 秒，为避免继续卡住已自动结束。原问题已保留，请重试。'
            : undefined;
      if (abortReason === 'manual') {
        setMessages((prev) => [...prev, {
          role: 'assistant',
          content: '已停止本次生成。你的问题已保留在对话中，需要时可重新发送。',
        }]);
        return;
      }
      if (timeoutMessage) {
        setMessages((prev) => [...prev, { role: 'assistant', content: timeoutMessage }]);
        return;
      }
      const msg = friendlyChatError(error);
      if (error instanceof ApiError && error.status === 401) {
        navigate(`/login?from=${encodeURIComponent('/chat')}`);
        setMessages((prev) => [
          ...prev,
          {
            role: 'assistant',
            content: '需要 Solana 钱包签名登录后才能继续对话。请点击右上角「登录」完成签名。',
          },
        ]);
      } else {
        setMessages((prev) => [...prev, { role: 'assistant', content: `请求失败: ${msg}` }]);
      }
    };
    try {
      const res = await runChat(sessionId);
      if (!isCurrentRequest() || controller.signal.aborted) return;
      if (res.ok && res.session_id) {
        setSessionId(res.session_id);
        setStoredTradingSessionId(res.session_id);
      }
      if (res.ok && res.reply !== undefined) {
        discardBufferedStream();
        if (committedViaAnswerComplete) {
          patchCommittedActions(res.assistant_message_id ?? null, res.quick_actions ?? undefined);
        } else {
          applyAssistantPayload(res);
        }
      } else if (!committedViaAnswerComplete) {
        setMessages((prev) => [...prev, { role: 'assistant', content: `错误: ${res.error ?? '未知'}` }]);
      }
    } catch (e) {
      if (!isCurrentRequest()) return;
      if (!committedViaAnswerComplete && !controller.signal.aborted && shouldRetryChatWithoutSession(e)) {
        committedViaAnswerComplete = false;
        committedMessageId = null;
        clearStoredTradingSessionId();
        setSessionId(undefined);
        discardBufferedStream();
        const retryStartedAt = Date.now();
        thinkingStartedAtRef.current = retryStartedAt;
        thinkingDurationMsRef.current = undefined;
        liveProgressStepsRef.current = [];
        liveEngineEventsRef.current = [];
        setStreamingReply('');
        setProgressSteps([]);
        setEngineEvents([]);
        setThinkingStartedAt(retryStartedAt);
        setThinkingDurationMs(undefined);
        try {
          const res = await runChat(undefined);
          if (!isCurrentRequest() || controller.signal.aborted) return;
          if (res.ok && res.session_id) {
            setSessionId(res.session_id);
            setStoredTradingSessionId(res.session_id);
          }
          if (res.ok && res.reply !== undefined) {
            discardBufferedStream();
            if (committedViaAnswerComplete) {
              patchCommittedActions(res.assistant_message_id ?? null, res.quick_actions ?? undefined);
            } else {
              applyAssistantPayload(res);
            }
          } else if (!committedViaAnswerComplete) {
            setMessages((prev) => [...prev, { role: 'assistant', content: `错误: ${res.error ?? '未知'}` }]);
          }
        } catch (e2) {
          appendRequestFailure(e2);
        }
        return;
      }
      appendRequestFailure(e);
    } finally {
      if (isCurrentRequest()) {
        abortControllerRef.current = null;
        discardBufferedStream();
        thinkingStartedAtRef.current = null;
        thinkingDurationMsRef.current = undefined;
        liveProgressStepsRef.current = [];
        liveEngineEventsRef.current = [];
        setLoading(false);
        setProgressSteps([]);
        setEngineEvents([]);
        setStreamingReply('');
        setThinkingStartedAt(null);
        setThinkingDurationMs(undefined);
      }
    }
  };

  const retryAssistantReply = (sourceIndex: number) => {
    const originalMessage = getReplyRetryMessage(
      messages,
      sourceIndex,
      loading || historyLoading || abortControllerRef.current !== null,
    );
    if (originalMessage !== undefined) void submitMessage(originalMessage, getReplyRetryAssets(messages, sourceIndex));
  };

  const requestHistorySwapQuote = (sourceIndex: number) => {
    const source = messages[sourceIndex];
    if (source?.role !== 'assistant' || !source.isHistory || !source.swap_intent || unresolvedTrade) return;
    if (tradeCardInvalidationReason(messages, sourceIndex)) return;
    const draft = editedSwapDrafts.current.get(messageRenderKey(source, sourceIndex));
    const intent = draft ? { ...source.swap_intent, amount: draft.amount } : source.swap_intent;
    const request = getHistorySwapQuoteRequest(
      intent,
      loading || historyLoading || abortControllerRef.current !== null,
    );
    if (request) void submitMessage(request.message, request.selected_assets, draft ? { intent, draft } : undefined);
  };

  const handleInlineAction = (action: InlineNextStepAction, sourceIndex: number) => {
    if (loading || historyLoading || abortControllerRef.current !== null) return;
    dispatchInlineNextStep(action, {
      sendMessage: (message, assets) => { void submitMessage(message, assets); },
      navigate: (target) => {
        if (target === 'portfolio') void submitMessage('查看我的持仓');
        else navigate('/discover');
      },
      openDeposit: () => setDepositOpen(true),
      showTradeControl: (control) => {
        for (let index = sourceIndex; index >= 0; index -= 1) {
          const candidate = messages[index];
          if (
            candidate?.role !== 'assistant' ||
            !isSupportedSwapIntent(candidate.swap_intent) ||
            tradeCardInvalidationReason(messages, index) || unresolvedTrade ||
            (candidate.trade_status?.status === 'success' && !candidate.isHistory)
          ) continue;
          const card = swapCardRefs.current.get(messageRenderKey(candidate, index));
          if (!card) continue;
          if (control === 'quote') card.showQuote();
          else card.revealForConfirmation();
          return;
        }
        setMessages((previous) => [...previous, {
          role: 'assistant',
          content: '当前没有可用的兑换预览，请先描述要兑换的币种和数量。',
        }]);
      },
    });
  };

  const loadPostSwapFollowUp = async (params: { requestId: string }) => {
    if (!sessionId || !userId || tradeViewScopeRef.current !== tradeViewScope) return;
    try {
      const res = await postSwapSuggestions({ sessionId, requestId: params.requestId, userId });
      if (tradeViewScopeRef.current !== tradeViewScope || !res.ok || !res.reply) return;
      setMessages(prev => {
        if (res.assistant_message_id && prev.some(message => message.id === res.assistant_message_id)) return prev;
        return [...prev, {
          id: res.assistant_message_id,
          role: 'assistant', content: res.reply!, quick_actions: res.suggestions ?? undefined,
        }];
      });
      setFollowLatest(true);
      bumpHistoryRefresh();
    } catch {
      /* 推荐失败不阻断已核验的成功态；历史记录可在重试后恢复。 */
    }
  };

  const empty = messages.length === 0 && !historyLoading && !historyLoadError;
  const depositAddress = solanaAddressFromUserId(userId);
  const recommendationPresentation = recommendedPromptPresentation(
    recommendationState,
    userId,
  );


  return {
    abortControllerRef,
    authReady,
    bumpHistoryRefresh,
    bumpPortfolioRefresh,
    composerDraft,
    composerInputRef,
    depositAddress,
    depositOpen,
    draftAssets,
    editedSwapDrafts,
    effectiveTradeStatus,
    empty,
    engineEvents,
    followLatest,
    handleInlineAction,
    historyLoadError,
    historyLoadTarget,
    historyLoading,
    loadPostSwapFollowUp,
    loadSessionHistory,
    loading,
    messages,
    messagesRef,
    navigate,
    progressSteps,
    recommendationPresentation,
    recommendationState,
    refreshRecommendedPrompts,
    requestHistorySwapQuote,
    retryAssistantReply,
    scrollMessagesToBottom,
    sessionId,
    setDepositOpen,
    setDraftAssets,
    setFollowLatest,
    setComposerText,
    setMessages,
    statusCardIndexes,
    streamingReply,
    submitMessage,
    swapCardRefs,
    thinkingDurationMs,
    thinkingStartedAt,
    unresolvedTrade,
    updateTradeStatus,
    userId
  };
}

export type ChatController = ReturnType<typeof useChatController>;
