import type { ChatController } from '../../hooks/useChatController';
import { GUEST_EXAMPLE_PROMPTS } from '../../lib/guestPrompts';

export function ChatWelcome({ controller }: { controller: ChatController }) {
  const {
    authReady,
    empty,
    loading,
    navigate,
    recommendationPresentation,
    recommendationState,
    refreshRecommendedPrompts,
    submitMessage,
    userId,
  } = controller;
  return (<>{empty && (
    <div className="chat-home">
      <div className="chat-home-greeting">
        <h2 className="chat-home-title">Noa，你的 Solana 交易助手</h2>
        <p className="chat-home-sub">
          {userId
            ? recommendationPresentation.subtitle
            : '用日常语言查看持仓、检查风险、获取兑换报价。点击示例或提问将引导先完成 Solana 钱包签名登录。'}
        </p>
      </div>

      {!userId && (
        <div className="prompt-block prompt-block-home">
          <div className="prompt-block-title">试试这些：</div>
          <ul className="prompt-list prompt-list-pills" aria-label="示例问题">
            {GUEST_EXAMPLE_PROMPTS.map((text) => (
              <li key={text}>
                <button
                  type="button"
                  className="prompt-list-item"
                  disabled={loading}
                  onClick={() =>
                    navigate(`/login?from=${encodeURIComponent('/chat')}`, {
                      state: { draftMessage: text },
                    })
                  }
                >
                  {text}
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}

      {userId && (
        <div className="prompt-block prompt-block-home">
          <div className="prompt-block-heading">
            <div className="prompt-block-title">{recommendationPresentation.title}</div>
            <button
              type="button"
              className="prompt-retry-button"
              disabled={loading || recommendationState.status === 'loading' || !authReady}
              onClick={() => void refreshRecommendedPrompts()}
            >
              {recommendationState.status === 'loading'
                ? '正在更新…'
                : recommendationPresentation.showRetry ? '重新加载' : '换一批'}
            </button>
          </div>
          <ul className="prompt-list prompt-list-pills" aria-label="推荐问题" aria-busy={recommendationState.status === 'loading'}>
            {recommendationPresentation.prompts.map((p) => (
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
  )}</>);
}
