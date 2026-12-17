import { useAuthContext } from '../context/TradingContext';
import { useChatController } from '../hooks/useChatController';
import { useI18n } from '../i18n/I18nContext';
import { isNearScrollBottom } from '../lib/chatViewport';
import { ChatComposer } from './chat/ChatComposer';
import { ChatMessageList } from './chat/ChatMessageList';
import { ChatProgress } from './chat/ChatProgress';
import { ChatWelcome } from './chat/ChatWelcome';
import { DepositModal } from './DepositModal';

export function Chat() {
  const { pick } = useI18n();
  const { authError, retryAuth } = useAuthContext();
  const controller = useChatController();
  const {
    depositAddress,
    depositOpen,
    empty,
    followLatest,
    historyLoadError,
    historyLoadTarget,
    historyLoading,
    loadSessionHistory,
    loading,
    messagesRef,
    scrollMessagesToBottom,
    setDepositOpen,
    setFollowLatest,
  } = controller;
  return (
    <div className={`chat chat-dark${empty ? ' chat-empty' : ' chat-active'}`}>
      {authError && (
        <div
          className="chat-session-state chat-session-state-error chat-auth-error-banner"
          role="alert"
        >
          <span>{authError}</span>
          <button type="button" onClick={() => void retryAuth()}>
            {pick('重试登录', 'Retry sign-in')}
          </button>
        </div>
      )}
      {/* 豆包式首屏：仅空会话显示问候 + 记忆推荐；一旦发问即消失 */}
      <ChatWelcome controller={controller} />

      <div className="chat-messages-stage">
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
              <strong>{pick('正在加载历史会话…', 'Loading chat history…')}</strong>
              <span>
                {pick(
                  '正在恢复消息、交易卡片和分析记录',
                  'Restoring messages, trade cards, and analysis records',
                )}
              </span>
            </div>
          )}
          {!historyLoading && historyLoadError && (
            <div className="chat-session-state chat-session-state-error" role="alert">
              <strong>{pick('历史会话未能恢复', 'Failed to restore chat session')}</strong>
              <span>{historyLoadError}</span>
              {historyLoadTarget && (
                <button type="button" onClick={() => void loadSessionHistory(historyLoadTarget)}>
                  {pick('重新加载', 'Reload')}
                </button>
              )}
            </div>
          )}
          <ChatMessageList controller={controller} />
          <ChatProgress controller={controller} />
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
            {pick('回到底部', 'Jump to latest')} <span aria-hidden>↓</span>
          </button>
        )}
      </div>

      <ChatComposer controller={controller} />

      <DepositModal
        open={depositOpen}
        address={depositAddress}
        chainLabel={pick('Solana（SOL / SPL）', 'Solana (SOL / SPL)')}
        onClose={() => setDepositOpen(false)}
      />
    </div>
  );
}
