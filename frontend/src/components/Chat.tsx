import { useState, useRef, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { postTradingChat, type ChatDepositCardPayload, type TradingChatResponse } from '../api/chat';
import { getRecommendedPrompts, type RecommendedPrompt } from '../api/prompts';
import { getChatSessionDetail } from '../api/sessions';
import { useTradingContext } from '../context/TradingContext';
import { useActiveWalletConnection } from '../hooks/useActiveWallet';
import { GUEST_EXAMPLE_PROMPTS } from '../lib/guestPrompts';
import {
  clearStoredTradingSessionId,
  getStoredTradingSessionId,
  setStoredTradingSessionId,
} from '../lib/tradingUserId';
import { ALLOCATION_QUICK_ACTION_MESSAGES } from '../lib/allocationQuickActions';
import { ChatHoldingsPreview } from './ChatHoldingsPreview';
import { ChatDepositCard } from './ChatDepositCard';
import { DepositModal } from './DepositModal';

interface QuickAction {
  id: string;
  label: string;
}

interface Message {
  role: 'user' | 'assistant';
  content: string;
  quick_actions?: QuickAction[];
  deposit_card?: ChatDepositCardPayload | null;
}

function shouldRetryChatWithoutSession(err: unknown): boolean {
  const msg = String(err);
  return (
    msg.includes('无权访问该会话') ||
    msg.includes('会话不存在') ||
    msg.includes('Unauthorized access')
  );
}

export function Chat() {
  const navigate = useNavigate();
  const { userId, resumeSessionId, onResumeConsumed, setActiveSessionId, bumpHistoryRefresh, newChatTick } =
    useTradingContext();
  const wallet = useActiveWalletConnection();
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [sessionId, setSessionId] = useState<string | undefined>(() => getStoredTradingSessionId());
  const [recommended, setRecommended] = useState<RecommendedPrompt[]>([]);
  const [portfolioRefreshTick, setPortfolioRefreshTick] = useState(0);
  const [depositOpen, setDepositOpen] = useState(false);
  const bottomRef = useRef<HTMLDivElement>(null);
  const lastUserIdRef = useRef<string | undefined>(undefined);
  const lastNewChatTickRef = useRef(newChatTick);

  useEffect(() => {
    setActiveSessionId(sessionId);
  }, [sessionId, setActiveSessionId]);

  useEffect(() => {
    if (newChatTick === lastNewChatTickRef.current) return;
    lastNewChatTickRef.current = newChatTick;
    if (newChatTick <= 0) return;
    clearStoredTradingSessionId();
    setSessionId(undefined);
    setMessages([]);
    setInput('');
    setActiveSessionId(undefined);
  }, [newChatTick, setActiveSessionId]);

  useEffect(() => {
    if (!userId) {
      setSessionId(undefined);
      lastUserIdRef.current = undefined;
      return;
    }
    if (lastUserIdRef.current !== undefined && lastUserIdRef.current !== userId) {
      clearStoredTradingSessionId();
      setSessionId(undefined);
      setMessages([]);
    }
    lastUserIdRef.current = userId;
  }, [userId]);

  useEffect(() => {
    if (!resumeSessionId || !userId) return;
    let cancelled = false;
    getChatSessionDetail(userId, resumeSessionId)
      .then((r) => {
        if (cancelled || !r.ok || !r.messages) {
          onResumeConsumed?.();
          return;
        }
        setSessionId(resumeSessionId);
        setStoredTradingSessionId(resumeSessionId);
        setMessages(
          r.messages
            .filter((m) => m.role === 'user' || m.role === 'assistant')
            .map((m) => {
              const meta = m.meta;
              return {
                role: m.role as 'user' | 'assistant',
                content: m.content,
                quick_actions: meta?.quick_actions,
                deposit_card: meta?.deposit_card ?? undefined,
              };
            }),
        );
        onResumeConsumed?.();
      })
      .catch(() => {
        onResumeConsumed?.();
      });
    return () => {
      cancelled = true;
    };
  }, [resumeSessionId, userId, onResumeConsumed]);

  useEffect(() => {
    let cancelled = false;
    getRecommendedPrompts(userId)
      .then((r) => {
        if (!cancelled && r.ok && r.prompts) setRecommended(r.prompts);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [userId]);

  const applyAssistantPayload = (res: TradingChatResponse) => {
    if (res.reply === undefined) return;
    setMessages((prev) => [
      ...prev,
      {
        role: 'assistant',
        content: res.reply!,
        quick_actions: res.quick_actions,
        deposit_card: res.deposit_card ?? undefined,
      },
    ]);
    setPortfolioRefreshTick((n) => n + 1);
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
    setInput('');
    setMessages((prev) => [...prev, { role: 'user', content: text }]);
    setLoading(true);
    const runChat = async (sid: string | undefined) => postTradingChat(text, userId, sid);
    try {
      let res = await runChat(sessionId);
      if (res.ok && res.session_id) {
        setSessionId(res.session_id);
        setStoredTradingSessionId(res.session_id);
      }
      if (res.ok && res.reply !== undefined) {
        applyAssistantPayload(res);
      } else {
        setMessages((prev) => [...prev, { role: 'assistant', content: `错误: ${res.error ?? '未知'}` }]);
      }
    } catch (e) {
      if (shouldRetryChatWithoutSession(e)) {
        clearStoredTradingSessionId();
        setSessionId(undefined);
        try {
          const res = await runChat(undefined);
          if (res.ok && res.session_id) {
            setSessionId(res.session_id);
            setStoredTradingSessionId(res.session_id);
          }
          if (res.ok && res.reply !== undefined) {
            applyAssistantPayload(res);
          } else {
            setMessages((prev) => [...prev, { role: 'assistant', content: `错误: ${res.error ?? '未知'}` }]);
          }
        } catch (e2) {
          const msg = String(e2);
          setMessages((prev) => [...prev, { role: 'assistant', content: `请求失败: ${msg}` }]);
        }
        return;
      }
      const msg = String(e);
      if (msg.includes('401') || msg.includes('请先') || msg.includes('签名') || msg.includes('登录')) {
        navigate('/login?from=/chat');
        setMessages((prev) => [
          ...prev,
          {
            role: 'assistant',
            content: '需要 Phantom 签名登录后才能继续对话。请点击右上角 Login 完成登录。',
          },
        ]);
      } else {
        setMessages((prev) => [...prev, { role: 'assistant', content: `请求失败: ${msg}` }]);
      }
    } finally {
      setLoading(false);
      bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
    }
  };

  const handleQuickAction = (id: string) => {
    if (id === 'portfolio') {
      navigate('/portfolio');
      return;
    }
    if (id === 'deposit_qr') {
      void submitMessage('展示充值二维码');
      return;
    }
    const allocMsg = ALLOCATION_QUICK_ACTION_MESSAGES[id];
    if (allocMsg) {
      void submitMessage(allocMsg);
      return;
    }
    if (id === 'adjust_amount') {
      void submitMessage('我想调整投资金额');
    }
  };

  const empty = messages.length === 0;

  return (
    <div className="chat chat-dark">
      {empty && (
        <div className="chat-hero">
          <h2 className="chat-hero-title">Welcome to Tokenlyfy</h2>
          <p className="chat-hero-sub">
            你的 Solana 链上 AI 助手。登录后可查询余额、分析持仓、获取兑换与充值指引。
          </p>
          <div className="chat-hero-sections">
            <div className="chat-hero-section">
              <h3 className="chat-hero-section-title">新手入门</h3>
              <p className="chat-hero-section-desc">了解 Solana、Phantom 钱包与基础链上操作。</p>
            </div>
            <div className="chat-hero-section">
              <h3 className="chat-hero-section-title">进阶用户</h3>
              <p className="chat-hero-section-desc">组合分析、资产配置建议与 DeFi 探索。</p>
            </div>
          </div>
          <div className="chat-warn-banner" role="alert">
            <span className="chat-warn-icon">⚠</span>
            <span>仅支持 Solana 链。请勿向未支持的链或错误合约地址充值；错链资产可能无法找回。</span>
          </div>
        </div>
      )}

      {empty && !userId && (
        <div className="prompt-block">
          <div className="prompt-block-title">Try an example</div>
          <ul className="prompt-list" aria-label="示例问题">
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
        <div className="prompt-block">
          <div className="prompt-block-title">试试这些</div>
          <ul className="prompt-list" aria-label="推荐问题">
            {recommended.map((p) => (
              <li key={p.id}>
                <button
                  type="button"
                  className="prompt-list-item"
                  disabled={loading}
                  onClick={() => void submitMessage(p.text)}
                >
                  {p.text}
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}

      {userId && <ChatHoldingsPreview userId={userId} refreshSignal={portfolioRefreshTick} />}

      <div className="messages messages-dark">
        {!empty &&
          messages.map((m, i) => (
            <div key={i} className={`message-row ${m.role}`}>
              {m.role === 'assistant' && (
                <div className="message-avatar" aria-hidden>
                  ◉
                </div>
              )}
              <div className={`message-bubble ${m.role}`}>
                <div className="message-content">
                  {m.role === 'assistant' ? (
                    <ReactMarkdown remarkPlugins={[remarkGfm]}>{m.content}</ReactMarkdown>
                  ) : (
                    m.content
                  )}
                </div>
                {m.role === 'assistant' && m.quick_actions && m.quick_actions.length > 0 && (
                  <div className="chat-quick-actions">
                    {m.quick_actions.map((a) => (
                      <button
                        key={a.id}
                        type="button"
                        className="chat-quick-chip"
                        disabled={loading}
                        onClick={() => handleQuickAction(a.id)}
                      >
                        {a.label}
                      </button>
                    ))}
                  </div>
                )}
                {m.role === 'assistant' && m.deposit_card && (
                  <ChatDepositCard
                    address={m.deposit_card.address}
                    chainLabel={m.deposit_card.chain_label}
                    network={m.deposit_card.network}
                    onCheckAccount={() => navigate('/portfolio')}
                  />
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
              <div className="message-content">…</div>
            </div>
          </div>
        )}
        <div ref={bottomRef} />
      </div>

      <div className="chat-input-bar">
        <button
          type="button"
          className="chat-new-btn"
          title="新会话"
          onClick={() => {
            setSessionId(undefined);
            setActiveSessionId(undefined);
            setMessages([]);
            clearStoredTradingSessionId();
          }}
        >
          +
        </button>
        {userId && wallet.address && wallet.ecosystem && (
          <button
            type="button"
            className="chat-deposit-btn"
            title="展示当前钱包充值地址与二维码"
            onClick={() => setDepositOpen(true)}
          >
            充值
          </button>
        )}
        <input
          type="text"
          className="chat-input-main"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && void submitMessage()}
          placeholder="加密货币让您困惑？让我们聊聊！"
          disabled={loading}
        />
        <button type="button" className="chat-mic-btn" disabled title="语音即将支持" aria-label="语音输入（即将支持）">
          🎤
        </button>
        <button type="button" className="chat-send-fab" onClick={() => void submitMessage()} disabled={loading}>
          发送
        </button>
      </div>

      <DepositModal
        open={depositOpen}
        address={wallet.address ?? ''}
        chainLabel={wallet.ecosystem === 'solana' ? 'Solana（SOL / SPL）' : wallet.chainLabel || '当前链'}
        onClose={() => setDepositOpen(false)}
      />
    </div>
  );
}
