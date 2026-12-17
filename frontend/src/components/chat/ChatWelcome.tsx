import type { ChatController } from '../../hooks/useChatController';
import { useI18n } from '../../i18n/I18nContext';
import { getGuestExamplePrompts } from '../../lib/guestPrompts';
import { recommendedPromptPresentation } from '../../lib/recommendedPromptState';

export function ChatWelcome({ controller }: { controller: ChatController }) {
  const { locale, pick } = useI18n();
  const {
    authReady,
    empty,
    loading,
    navigate,
    recommendationState,
    refreshRecommendedPrompts,
    submitMessage,
    userId,
  } = controller;

  const recommendationPresentation = recommendedPromptPresentation(
    recommendationState,
    userId,
    locale,
  );
  const guestPrompts = getGuestExamplePrompts(locale);

  return (
    <>
      {empty && (
        <div className="chat-home">
          <div className="chat-home-greeting">
            <h2 className="chat-home-title">
              {pick('Noa，你的 Solana 交易助手', 'Noa, Your Solana Trading Assistant')}
            </h2>
            <p className="chat-home-sub">
              {userId
                ? recommendationPresentation.subtitle
                : pick(
                    '用日常语言查看持仓、检查风险、获取兑换报价。点击示例或提问将引导先完成 Solana 钱包签名登录。',
                    'Inspect holdings, audit risk, and verify swap quotes in plain language. Clicking a prompt or sending a message will guide you to sign in with your Solana wallet.',
                  )}
            </p>
          </div>

          {!userId && (
            <div className="prompt-block prompt-block-home">
              <div className="prompt-block-title">{pick('试试这些：', 'Try asking:')}</div>
              <ul className="prompt-list prompt-list-pills" aria-label={pick('示例问题', 'Example prompts')}>
                {guestPrompts.map((text) => (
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
                    ? pick('正在更新…', 'Refreshing…')
                    : recommendationPresentation.showRetry
                      ? pick('重新加载', 'Reload')
                      : pick('换一批', 'Shuffle')}
                </button>
              </div>
              <ul
                className="prompt-list prompt-list-pills"
                aria-label={pick('推荐问题', 'Recommended prompts')}
                aria-busy={recommendationState.status === 'loading'}
              >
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
            <span>
              {pick(
                '仅支持 Solana 链。请勿向未支持的链或错误合约地址充值。',
                'Solana only. Do not deposit assets over unsupported networks or wrong token addresses.',
              )}
            </span>
          </div>
        </div>
      )}
    </>
  );
}
