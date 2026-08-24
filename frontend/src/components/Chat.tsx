import { useCallback, useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  postSwapSuggestions,
  postTradingChatStream,
  type ChatDepositCardPayload,
  type ChatSwapIntentPayload,
  type ChatTradeStatusPayload,
  type TradingChatResponse,
  type TradingChatStreamEvent,
} from '../api/chat';
import { getStoredTradingUserId } from '../lib/walletAuthStorage';
import { getRecommendedPrompts, type RecommendedPrompt } from '../api/prompts';
import { getChatSessionDetail, type ChatMessageRow } from '../api/sessions';
import { useTradingContext } from '../context/TradingContext';
import { useActiveWalletConnection } from '../hooks/useActiveWallet';
import { GUEST_EXAMPLE_PROMPTS } from '../lib/guestPrompts';
import {
  classifyInlinePortfolioControl,
  classifyInlineTradeControl,
  parseInlineNextSteps,
} from '../lib/inlineNextSteps';
import { resolveChatSessionAfterAuth } from '../lib/chatSessionState';
import { isNearScrollBottom } from '../lib/chatViewport';
import {
  clearStoredTradingSessionId,
  getStoredTradingSessionId,
  setStoredTradingSessionId,
} from '../lib/tradingUserId';
import { ChatDepositCard } from './ChatDepositCard';
import {
  ChatSwapReviewCard,
  type ChatSwapReviewCardHandle,
} from './ChatSwapReviewCard';
import { ChatTradeStatusCard } from './ChatTradeStatusCard';
import { DepositModal } from './DepositModal';
import { ChatMemoryCard } from './ChatMemoryCard';
import type { MemoryUpdatePayload } from '../api/memory';
import { ChatPriceAlertCard } from './ChatPriceAlertCard';
import type { PriceAlertDraft } from '../api/alerts';

interface Message {
  id?: number;
  role: 'user' | 'assistant';
  content: string;
  thinking?: string | null;
  deposit_card?: ChatDepositCardPayload | null;
  swap_intent?: ChatSwapIntentPayload | null;
  price_alert_draft?: PriceAlertDraft | null;
  trade_status?: ChatTradeStatusPayload | null;
  memory_update?: MemoryUpdatePayload | null;
}

function AssistantMessageContent({
  content,
  disabled,
  onAction,
}: {
  content: string;
  disabled: boolean;
  onAction: (message: string) => void;
}) {
  const parsed = parseInlineNextSteps(content);
  if (!parsed) {
    return <ReactMarkdown remarkPlugins={[remarkGfm]}>{content}</ReactMarkdown>;
  }
  return (
    <>
      {parsed.beforeMarkdown && (
        <ReactMarkdown remarkPlugins={[remarkGfm]}>{parsed.beforeMarkdown}</ReactMarkdown>
      )}
      <section className="chat-inline-actions" aria-label={parsed.heading}>
        <div className="chat-inline-actions-title">{parsed.heading}</div>
        <div className="chat-inline-actions-list">
          {parsed.actions.map((action, index) => (
            <button
              key={`${action.message}-${index}`}
              type="button"
              className="chat-inline-action"
              disabled={disabled}
              onClick={() => onAction(action.message)}
            >
              <span className="chat-inline-action-index">{index + 1}</span>
              <span className="chat-inline-action-copy">
                <strong>{action.label}</strong>
                {action.description && <small>{action.description}</small>}
              </span>
              <span className="chat-inline-action-arrow" aria-hidden>→</span>
            </button>
          ))}
        </div>
      </section>
      {parsed.afterMarkdown && (
        <ReactMarkdown remarkPlugins={[remarkGfm]}>{parsed.afterMarkdown}</ReactMarkdown>
      )}
    </>
  );
}

function ChatThinkingBlock({ text }: { text: string }) {
  return (
    <details className="chat-thinking">
      <summary className="chat-thinking-summary">分析过程</summary>
      <div className="chat-thinking-body">{text}</div>
    </details>
  );
}

const SOLANA_MINT_RE = /^[1-9A-HJ-NP-Za-km-z]{32,44}$/;
const HISTORY_LOAD_TIMEOUT_MS = 15_000;
const HISTORY_LOAD_TIMEOUT_ERROR = 'history_load_timeout';

function isSupportedSwapIntent(intent?: ChatSwapIntentPayload | null): intent is ChatSwapIntentPayload {
  if (!intent || intent.action !== 'swap') return false;
  const mode = (intent.mode || 'exact_in').toLowerCase();
  const amount = (intent.amount || '').trim();
  const inputMint = (intent.input_mint || '').trim();
  const outputMint = (intent.output_mint || '').trim();
  const pairOk =
    inputMint !== outputMint &&
    SOLANA_MINT_RE.test(inputMint) &&
    SOLANA_MINT_RE.test(outputMint);
  return pairOk && mode === 'exact_in' && !!amount && Number(amount) > 0;
}

function messageRenderKey(message: Message, index: number): string {
  return message.id != null ? `message-${message.id}` : `local-${index}`;
}

function sessionMessageToView(message: ChatMessageRow): Message | null {
  if (message.role !== 'user' && message.role !== 'assistant') return null;
  const meta = message.meta;
  const analysisSteps = Array.isArray(meta?.analysis_steps)
    ? meta.analysis_steps.filter((step): step is string => typeof step === 'string')
    : [];
  const thinking = analysisSteps.length > 0
    ? analysisSteps.join('\n')
    : typeof meta?.thinking === 'string'
      ? meta.thinking
      : undefined;
  return {
    id: message.id,
    role: message.role,
    content: message.content,
    thinking,
    deposit_card: meta?.deposit_card ?? undefined,
    swap_intent: meta?.swap_intent ?? undefined,
    price_alert_draft: meta?.price_alert_draft ?? undefined,
    trade_status: meta?.trade_status ?? undefined,
    memory_update: meta?.memory_update ?? undefined,
  };
}

function sessionMessagesToView(messages: ChatMessageRow[]): Message[] {
  return messages
    .map(sessionMessageToView)
    .filter((message): message is Message => message !== null);
}

function shouldRetryChatWithoutSession(err: unknown): boolean {
  const msg = String(err);
  return (
    msg.includes('无权访问该会话') ||
    msg.includes('会话不存在') ||
    msg.includes('Unauthorized access')
  );
}

function friendlyChatError(err: unknown): string {
  const msg = String(err);
  if (
    /LLM API Key|Authentication Fails|api key.*invalid|incorrect api key|LLM_API_KEY/i.test(msg)
  ) {
    return (
      'LLM API Key 无效或已过期。请在项目根目录 .env 更新 LLM_API_KEY（DeepSeek）后重启后端，再重试对话。'
    );
  }
  if (/Failed to fetch|NetworkError|net::ERR|fetch.*error/i.test(msg)) {
    return (
      '无法连接后端，请确认 API 已启动（:8000）。' +
      '若开了系统代理（如 v2rayN），请将 127.0.0.1 加入代理绕过列表后刷新重试。'
    );
  }
  return msg;
}

function solanaAddressFromUserId(userId?: string): string {
  if (!userId?.startsWith('addr_sol_')) return '';
  return userId.slice('addr_sol_'.length);
}

export function Chat() {
  const navigate = useNavigate();
  const location = useLocation();
  const {
    userId,
    authReady,
    resumeSessionId,
    onResumeConsumed,
    setActiveSessionId,
    bumpHistoryRefresh,
    newChatTick,
    bumpPortfolioRefresh,
  } = useTradingContext();
  const wallet = useActiveWalletConnection();
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [sessionId, setSessionId] = useState<string | undefined>(() => getStoredTradingSessionId());
  const [recommended, setRecommended] = useState<RecommendedPrompt[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyLoadError, setHistoryLoadError] = useState<string | null>(null);
  const [historyLoadTarget, setHistoryLoadTarget] = useState<string | undefined>();
  const [depositOpen, setDepositOpen] = useState(false);
  const [progressSteps, setProgressSteps] = useState<string[]>([]);
  const [streamingReply, setStreamingReply] = useState('');
  const [followLatest, setFollowLatest] = useState(true);
  const messagesRef = useRef<HTMLDivElement>(null);
  const streamDeltaBufferRef = useRef('');
  const streamFlushTimerRef = useRef<number | null>(null);
  const abortControllerRef = useRef<AbortController | null>(null);
  const recommendationRequestRef = useRef(0);
  const historyRequestRef = useRef(0);
  const historyTargetRef = useRef<string | undefined>();
  const lastUserIdRef = useRef<string | undefined>(undefined);
  const lastNewChatTickRef = useRef(newChatTick);
  const swapCardRefs = useRef<Map<string, ChatSwapReviewCardHandle>>(new Map());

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
    const requestId = recommendationRequestRef.current + 1;
    recommendationRequestRef.current = requestId;
    try {
      const response = await getRecommendedPrompts(userId);
      if (
        recommendationRequestRef.current === requestId &&
        response.ok &&
        Array.isArray(response.prompts)
      ) {
        setRecommended(response.prompts);
      }
    } catch {
      // 推荐失败不阻断聊天；保留上一组可用内容。
    }
  }, [userId]);

  useEffect(() => {
    setActiveSessionId(resumeSessionId || sessionId);
  }, [resumeSessionId, sessionId, setActiveSessionId]);

  useEffect(() => {
    if (!followLatest) return;
    const frame = window.requestAnimationFrame(() => scrollMessagesToBottom('auto'));
    return () => window.cancelAnimationFrame(frame);
  }, [followLatest, loading, messages.length, progressSteps, scrollMessagesToBottom, streamingReply]);

  useEffect(() => () => discardBufferedStream(), [discardBufferedStream]);

  /** Portfolio「兑换」等入口可带 draftMessage 预填输入框 */
  useEffect(() => {
    const draft = (location.state as { draftMessage?: string } | null)?.draftMessage?.trim();
    if (!draft) return;
    setInput(draft);
    navigate(location.pathname, { replace: true, state: {} });
  }, [location.state, location.pathname, navigate]);

  const resetHistoryLoad = useCallback(() => {
    historyRequestRef.current += 1;
    historyTargetRef.current = undefined;
    setHistoryLoading(false);
    setHistoryLoadError(null);
    setHistoryLoadTarget(undefined);
  }, []);

  const loadSessionHistory = useCallback(async (targetSessionId: string) => {
    if (!userId) return;
    const requestId = historyRequestRef.current + 1;
    historyRequestRef.current = requestId;
    historyTargetRef.current = targetSessionId;
    setSessionId(targetSessionId);
    setMessages([]);
    setProgressSteps([]);
    setStreamingReply('');
    setFollowLatest(true);
    setHistoryLoadTarget(targetSessionId);
    setHistoryLoadError(null);
    setHistoryLoading(true);
    discardBufferedStream();
    let timeoutId: number | undefined;
    try {
      const response = await Promise.race([
        getChatSessionDetail(userId, targetSessionId),
        new Promise<never>((_resolve, reject) => {
          timeoutId = window.setTimeout(
            () => reject(new Error(HISTORY_LOAD_TIMEOUT_ERROR)),
            HISTORY_LOAD_TIMEOUT_MS,
          );
        }),
      ]);
      if (historyRequestRef.current !== requestId) return;
      const restored = sessionMessagesToView(Array.isArray(response.messages) ? response.messages : []);
      if (!response.ok || restored.length === 0) {
        setHistoryLoadError('该历史会话没有可恢复的消息，已从历史列表中隐藏。请选择其他会话。');
        bumpHistoryRefresh();
        return;
      }
      setStoredTradingSessionId(targetSessionId);
      setMessages(restored);
    } catch (error) {
      if (historyRequestRef.current !== requestId) return;
      if (error instanceof Error && error.message === HISTORY_LOAD_TIMEOUT_ERROR) {
        setHistoryLoadError('历史会话加载超时，请点击重新加载。');
        return;
      }
      setHistoryLoadError(`历史会话加载失败：${friendlyChatError(error)}`);
    } finally {
      if (timeoutId !== undefined) window.clearTimeout(timeoutId);
      if (historyRequestRef.current === requestId) {
        setHistoryLoading(false);
      }
    }
  }, [bumpHistoryRefresh, discardBufferedStream, userId]);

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
    clearStoredTradingSessionId();
    setSessionId(undefined);
    setMessages([]);
    setInput('');
    setProgressSteps([]);
    setStreamingReply('');
    setFollowLatest(true);
    resetHistoryLoad();
    discardBufferedStream();
    setActiveSessionId(undefined);
    swapCardRefs.current.clear();
  }, [discardBufferedStream, newChatTick, resetHistoryLoad, setActiveSessionId]);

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
      if (lastUserIdRef.current && userId && lastUserIdRef.current !== userId) {
        clearStoredTradingSessionId();
      }
      setSessionId(undefined);
      setMessages([]);
      resetHistoryLoad();
      lastUserIdRef.current = userId;
      return;
    }
    if (resolution.action === 'restore' && resolution.sessionId) {
      setSessionId(resolution.sessionId);
    }
    lastUserIdRef.current = userId;
  }, [authReady, resetHistoryLoad, userId, sessionId]);

  useEffect(() => {
    if (!resumeSessionId || !userId) return;
    void loadSessionHistory(resumeSessionId).finally(() => onResumeConsumed?.());
  }, [loadSessionHistory, resumeSessionId, userId, onResumeConsumed]);

  useEffect(() => () => {
    // React StrictMode 会在开发环境模拟一次卸载再重新运行 effects。
    // 清除目标锁，确保第二次运行能重新发起历史请求，而不是永久 loading。
    historyTargetRef.current = undefined;
    historyRequestRef.current += 1;
  }, []);

  useEffect(() => {
    void refreshRecommendedPrompts();
    return () => {
      recommendationRequestRef.current += 1;
    };
  }, [newChatTick, refreshRecommendedPrompts]);

  const applyAssistantPayload = (res: TradingChatResponse) => {
    if (res.reply === undefined) return;
    setMessages((prev) => [
      ...prev,
      {
        id: res.assistant_message_id ?? undefined,
        role: 'assistant',
        content: res.reply!,
        thinking: res.analysis_steps?.join('\n') || undefined,
        deposit_card: res.deposit_card ?? undefined,
        swap_intent: res.swap_intent ?? undefined,
        price_alert_draft: res.price_alert_draft ?? undefined,
        memory_update: res.memory_update ?? undefined,
      },
    ]);
    bumpHistoryRefresh();
  };

  /** overrideText：来自推荐问题时直接发送该文案，不经过输入框 */
  const submitMessage = async (overrideText?: string) => {
    const text = (overrideText !== undefined ? overrideText : input).trim();
    if (!text || loading) return;
    if (!userId) {
      navigate('/login?from=/chat');
      return;
    }
    setHistoryLoadError(null);
    setHistoryLoadTarget(undefined);
    setInput('');
    setFollowLatest(true);
    setMessages((prev) => [...prev, { role: 'user', content: text }]);
    setProgressSteps([]);
    setStreamingReply('');
    discardBufferedStream();
    setLoading(true);
    const controller = new AbortController();
    abortControllerRef.current = controller;
    const onStreamEvent = (event: TradingChatStreamEvent) => {
      if (event.type === 'status') {
        setProgressSteps((previous) => previous.includes(event.message) ? previous : [...previous, event.message]);
      } else if (event.type === 'intent') {
        const name = String(event.intent.intent || '').trim();
        if (name) {
          const label = `已识别意图：${name}`;
          setProgressSteps((previous) => previous.includes(label) ? previous : [...previous, label]);
        }
      } else if (event.type === 'answer_delta') {
        queueStreamingDelta(event.delta);
      }
    };
    const runChat = async (sid: string | undefined) => postTradingChatStream(
      text,
      userId,
      sid,
      onStreamEvent,
      controller.signal,
    );
    try {
      let res = await runChat(sessionId);
      if (res.ok && res.session_id) {
        setSessionId(res.session_id);
        setStoredTradingSessionId(res.session_id);
      }
      if (res.ok && res.reply !== undefined) {
        discardBufferedStream();
        applyAssistantPayload(res);
      } else {
        setMessages((prev) => [...prev, { role: 'assistant', content: `错误: ${res.error ?? '未知'}` }]);
      }
    } catch (e) {
      if (shouldRetryChatWithoutSession(e)) {
        clearStoredTradingSessionId();
        setSessionId(undefined);
        discardBufferedStream();
        setStreamingReply('');
        try {
          const res = await runChat(undefined);
          if (res.ok && res.session_id) {
            setSessionId(res.session_id);
            setStoredTradingSessionId(res.session_id);
          }
          if (res.ok && res.reply !== undefined) {
            discardBufferedStream();
            applyAssistantPayload(res);
          } else {
            setMessages((prev) => [...prev, { role: 'assistant', content: `错误: ${res.error ?? '未知'}` }]);
          }
        } catch (e2) {
          const msg = friendlyChatError(e2);
          setMessages((prev) => [...prev, { role: 'assistant', content: `请求失败: ${msg}` }]);
        }
        return;
      }
      const msg = friendlyChatError(e);
      if (e instanceof DOMException && e.name === 'AbortError') {
        setMessages((prev) => [...prev, { role: 'assistant', content: '已停止本次生成。' }]);
        return;
      }
      if (
        (msg.includes('401') || msg.includes('请先') || msg.includes('签名') || msg.includes('登录')) &&
        !/LLM API Key/i.test(msg)
      ) {
        navigate('/login?from=/chat');
        setMessages((prev) => [
          ...prev,
          {
            role: 'assistant',
            content: '需要 Solana 钱包签名登录后才能继续对话。请点击右上角 Login 完成登录。',
          },
        ]);
      } else {
        setMessages((prev) => [...prev, { role: 'assistant', content: `请求失败: ${msg}` }]);
      }
    } finally {
      abortControllerRef.current = null;
      discardBufferedStream();
      setLoading(false);
      setProgressSteps([]);
      setStreamingReply('');
    }
  };

  const handleInlineAction = (message: string, sourceIndex: number) => {
    const command = message.trim();
    if (!command || loading) return;
    const tradeControl = classifyInlineTradeControl(command);
    if (tradeControl) {
      for (let index = sourceIndex; index >= 0; index -= 1) {
        const candidate = messages[index];
        if (
          candidate?.role !== 'assistant' ||
          !isSupportedSwapIntent(candidate.swap_intent) ||
          candidate.trade_status?.status === 'success'
        ) continue;
        const card = swapCardRefs.current.get(messageRenderKey(candidate, index));
        if (!card) continue;
        if (tradeControl === 'quote') card.showQuote();
        else card.revealForConfirmation();
        return;
      }
      // 兼容修复前的历史消息：交给后端确定性恢复草稿，但不会再进入 LLM 伪执行。
      void submitMessage(command);
      return;
    }
    const portfolioControl = classifyInlinePortfolioControl(command);
    if (portfolioControl === 'open_page') {
      navigate('/portfolio');
      return;
    }
    if (portfolioControl === 'show_in_chat') {
      void submitMessage('查看投资组合');
      return;
    }
    if (/^(?:打开|查看|进入).*(?:发现资产|候选资产页面)$/u.test(command)) {
      navigate('/discover');
      return;
    }
    if (/展示.*充值.*二维码|充值二维码/u.test(command)) {
      setDepositOpen(true);
      return;
    }
    void submitMessage(command);
  };

  const loadPostSwapFollowUp = async (params: {
    amount: string;
    inputSymbol: string;
    outputSymbol: string;
    outputAmount?: string;
    signature?: string;
  }) => {
    try {
      const res = await postSwapSuggestions({
        sessionId,
        amount: params.amount,
        inputSymbol: params.inputSymbol,
        outputSymbol: params.outputSymbol,
        outputAmount: params.outputAmount,
        signature: params.signature,
        userId: userId || getStoredTradingUserId() || undefined,
      });
      if (!res.ok || !res.reply) return;
      setMessages((prev) => [
        ...prev,
        {
          role: 'assistant',
          content: res.reply!,
        },
      ]);
      setFollowLatest(true);
      bumpHistoryRefresh();
    } catch {
      /* 推荐失败不阻断成功态 */
    }
  };

  const empty = messages.length === 0 && !historyLoading && !historyLoadError;
  const depositAddress = wallet.address || solanaAddressFromUserId(userId);

  return (
    <div className={`chat chat-dark${empty ? ' chat-empty' : ' chat-active'}`}>
      {/* 豆包式首屏：仅空会话显示问候 + 记忆推荐；一旦发问即消失 */}
      {empty && (
        <div className="chat-home">
          <div className="chat-home-greeting">
            <h2 className="chat-home-title">有什么我能帮你的吗？</h2>
            <p className="chat-home-sub">
              {userId
                ? '根据你的钱包与历史对话，为你准备了这些问题'
                : '登录后可查询余额、分析持仓、获取兑换与充值指引'}
            </p>
          </div>

          {!userId && (
            <div className="prompt-block prompt-block-home">
              <div className="prompt-block-title">试试这些问题</div>
              <ul className="prompt-list prompt-list-pills" aria-label="示例问题">
                {GUEST_EXAMPLE_PROMPTS.map((text) => (
                  <li key={text}>
                    <button
                      type="button"
                      className="prompt-list-item"
                      disabled={loading}
                      onClick={() => navigate('/login?from=/chat')}
                    >
                      {text}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {userId && recommended.length > 0 && (
            <div className="prompt-block prompt-block-home">
              <div className="prompt-block-title">为你推荐</div>
              <ul className="prompt-list prompt-list-pills" aria-label="推荐问题">
                {recommended.map((p) => (
                  <li key={p.id}>
                    <button
                      type="button"
                      className="prompt-list-item"
                      disabled={loading}
                      title={p.reason || undefined}
                      onClick={() => void submitMessage(p.text)}
                    >
                      {p.text}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}

          <div className="chat-warn-banner chat-warn-banner-home" role="alert">
            <span className="chat-warn-icon">⚠</span>
            <span>仅支持 Solana 链。请勿向未支持的链或错误合约地址充值。</span>
          </div>
        </div>
      )}

      <div
        ref={messagesRef}
        className="messages messages-dark"
        aria-live="polite"
        aria-busy={loading || historyLoading}
        onScroll={(event) => {
          const element = event.currentTarget;
          setFollowLatest(isNearScrollBottom(element));
        }}
      >
        {historyLoading && (
          <div className="chat-session-state" role="status">
            <div className="chat-session-state-spinner" aria-hidden />
            <strong>正在加载历史会话…</strong>
            <span>正在恢复消息、交易卡片和分析记录</span>
          </div>
        )}
        {!historyLoading && historyLoadError && (
          <div className="chat-session-state chat-session-state-error" role="alert">
            <strong>历史会话未能恢复</strong>
            <span>{historyLoadError}</span>
            {historyLoadTarget && (
              <button type="button" onClick={() => void loadSessionHistory(historyLoadTarget)}>
                重新加载
              </button>
            )}
          </div>
        )}
        {!empty &&
          messages.map((m, i) => (
            <div key={messageRenderKey(m, i)} className={`message-row ${m.role}`}>
              {m.role === 'assistant' && (
                <div className="message-avatar" aria-hidden>
                  ◉
                </div>
              )}
              <div className={`message-bubble ${m.role}`}>
                {m.role === 'assistant' && m.thinking?.trim() ? (
                  <ChatThinkingBlock text={m.thinking.trim()} />
                ) : null}
                <div className="message-content">
                  {m.role === 'assistant' ? (
                    <AssistantMessageContent
                      content={m.content}
                      disabled={loading}
                      onAction={(message) => handleInlineAction(message, i)}
                    />
                  ) : (
                    m.content
                  )}
                </div>
                {m.role === 'assistant' && m.memory_update && (
                  <ChatMemoryCard
                    value={m.memory_update}
                    sessionId={sessionId}
                    sourceMessageId={m.id}
                    disabled={loading}
                    onChange={(memoryUpdate) => {
                      setMessages((previous) => {
                        const next = [...previous];
                        const current = next[i];
                        if (!current) return previous;
                        next[i] = { ...current, memory_update: memoryUpdate };
                        return next;
                      });
                    }}
                  />
                )}
                {m.role === 'assistant' && m.deposit_card && (
                  <ChatDepositCard
                    address={m.deposit_card.address}
                    chainLabel={m.deposit_card.chain_label}
                    network={m.deposit_card.network}
                    onCheckAccount={() => navigate('/portfolio')}
                  />
                )}
                {m.role === 'assistant' && isSupportedSwapIntent(m.swap_intent) && (
                  <ChatSwapReviewCard
                    ref={(node) => {
                      const key = messageRenderKey(m, i);
                      if (node) swapCardRefs.current.set(key, node);
                      else swapCardRefs.current.delete(key);
                    }}
                    amount={m.swap_intent.amount}
                    inputSymbol={m.swap_intent.input_symbol}
                    outputSymbol={m.swap_intent.output_symbol}
                    inputMint={m.swap_intent.input_mint}
                    outputMint={m.swap_intent.output_mint}
                    autoPreview={m.swap_intent.auto_preview}
                    sessionId={sessionId}
                    onTradeStatus={(status) => {
                      setMessages((prev) => {
                        const next = [...prev];
                        const cur = next[i];
                        if (!cur) return prev;
                        next[i] = { ...cur, trade_status: status };
                        return next;
                      });
                    }}
                    onSwapSuccess={(detail) => {
                      bumpPortfolioRefresh();
                      bumpHistoryRefresh();
                      void loadPostSwapFollowUp({
                        amount: detail.amount,
                        inputSymbol: detail.inputSymbol,
                        outputSymbol: detail.outputSymbol,
                        outputAmount: detail.outputAmount,
                        signature: detail.signature,
                      });
                    }}
                  />
                )}
                {m.role === 'assistant' && m.price_alert_draft && (
                  <ChatPriceAlertCard draft={m.price_alert_draft} />
                )}
                {m.role === 'assistant' && m.trade_status && (
                  <ChatTradeStatusCard status={m.trade_status} />
                )}
              </div>
            </div>
          ))}
        {loading && (
          <div className="message-row assistant">
            <div className="message-avatar" aria-hidden>
              ◉
            </div>
            <div className="message-bubble assistant">
              <div className="chat-progress" aria-live="polite">
                <div className="chat-progress-title">正在分析并执行</div>
                {progressSteps.length > 0 && (
                  <ol>
                    {progressSteps.map((step, index) => (
                      <li key={`${step}-${index}`}>{step}</li>
                    ))}
                  </ol>
                )}
                {streamingReply && (
                  <div className="message-content chat-streaming-answer">
                    <ReactMarkdown remarkPlugins={[remarkGfm]}>{streamingReply}</ReactMarkdown>
                  </div>
                )}
              </div>
            </div>
          </div>
        )}
        <div className="chat-scroll-anchor" aria-hidden />
      </div>

      {!empty && !followLatest && (
        <button
          type="button"
          className="chat-scroll-to-bottom"
          onClick={() => {
            setFollowLatest(true);
            scrollMessagesToBottom('smooth');
          }}
        >
          回到底部 <span aria-hidden>↓</span>
        </button>
      )}

      <div className="chat-input-bar">
        <input
          type="text"
          className="chat-input-main"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && void submitMessage()}
          placeholder="加密货币让您困惑？让我们聊聊！"
          disabled={loading || historyLoading}
        />
        <button
          type="button"
          className={`chat-send-fab${loading ? ' is-stop' : ''}`}
          disabled={historyLoading}
          onClick={() => loading ? abortControllerRef.current?.abort() : void submitMessage()}
        >
          {loading ? '停止' : '发送'}
        </button>
      </div>

      <DepositModal
        open={depositOpen}
        address={depositAddress}
        chainLabel="Solana（SOL / SPL）"
        onClose={() => setDepositOpen(false)}
      />
    </div>
  );
}
