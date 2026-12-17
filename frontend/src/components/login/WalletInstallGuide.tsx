import { useI18n } from '../../i18n/I18nContext';
import {
  RECOMMENDED_SOLANA_WALLETS,
  WALLET_INSTALL_STEPS,
  detectClientEnvironment,
  getWalletInstallCopy,
  type RecommendedWalletId,
} from '../../lib/walletInstallGuide';

function WalletBrandBadge({ id }: { id: RecommendedWalletId }) {
  if (id === 'phantom') {
    return (
      <span className="login-install-avatar is-phantom" aria-hidden="true">
        <svg viewBox="0 0 24 24" width="20" height="20" fill="none">
          <path
            d="M12 3.5c-4.55 0-8 3.52-8 8.33 0 3.74 2.13 7.05 5.42 7.05 1.9 0 3.04-.97 3.84-1.93.45.95 1.32 1.65 2.52 1.65 2.4 0 4.22-2.6 4.22-6.77 0-4.81-3.45-8.33-8-8.33Z"
            fill="currentColor"
          />
          <circle cx="9.6" cy="11.2" r="1.25" fill="#17181d" />
          <circle cx="14.2" cy="11.2" r="1.25" fill="#17181d" />
        </svg>
      </span>
    );
  }
  if (id === 'backpack') {
    return (
      <span className="login-install-avatar is-backpack" aria-hidden="true">
        <svg viewBox="0 0 24 24" width="19" height="19" fill="none">
          <path
            d="M9 6.5a3 3 0 0 1 6 0V8h1.2A2.8 2.8 0 0 1 19 10.8v7.4A2.3 2.3 0 0 1 16.7 20.5H7.3A2.3 2.3 0 0 1 5 18.2v-7.4A2.8 2.8 0 0 1 7.8 8H9V6.5Zm2 1.5h2V6.5a1 1 0 1 0-2 0V8Zm-2.5 5.25c0-.69.56-1.25 1.25-1.25h4.5c.69 0 1.25.56 1.25 1.25v2.25c0 .69-.56 1.25-1.25 1.25h-4.5c-.69 0-1.25-.56-1.25-1.25v-2.25Z"
            fill="currentColor"
          />
        </svg>
      </span>
    );
  }
  return (
    <span className="login-install-avatar is-solflare" aria-hidden="true">
      <svg viewBox="0 0 24 24" width="19" height="19" fill="none">
        <path
          d="M12.6 3.5c3.2 2.4 5.4 5.1 5.4 8.4a6 6 0 0 1-12 0c0-2.1 1-4.1 2.7-5.8-.1 1.7.6 2.9 1.7 3.6-.3-2.5.6-4.7 2.2-6.2Z"
          fill="currentColor"
        />
      </svg>
    </span>
  );
}

export function WalletInstallGuide({
  clientEnv,
  phantomBrowseUrl,
  installTarget,
  returnedAfterInstall,
  busy,
  connectingWalletName,
  onInstallClick,
  onRefreshPage,
  onRedetect,
}: {
  clientEnv: ReturnType<typeof detectClientEnvironment>;
  phantomBrowseUrl: string | null;
  installTarget: string | null;
  returnedAfterInstall: boolean;
  busy: boolean;
  connectingWalletName: string | null;
  onInstallClick: (walletName: string) => void;
  onRefreshPage: () => void;
  onRedetect: () => void;
}) {
  const { locale, pick } = useI18n();

  return (
    <section
      className="login-install-guide"
      aria-label={pick('安装 Solana 钱包引导', 'Solana wallet installation guide')}
    >
      <div className="login-install-head">
        <span className="login-install-status-dot" aria-hidden="true" />
        <div>
          <p className="login-install-title">
            {pick('尚未检测到 Solana 钱包插件', 'No Solana Wallet Extension Detected')}
          </p>
          <p className="login-install-sub">
            {clientEnv.isMobile
              ? pick(
                  '请在 Phantom / Backpack App 内置浏览器中打开本页，或先安装下方官方钱包。',
                  'Open this page inside the Phantom or Backpack in-app browser, or install an official wallet below.',
                )
              : clientEnv.isDesktopSafari
                ? pick(
                    'Safari 桌面端暂不支持主流 Solana 钱包扩展，建议改用 Chrome、Brave 或 Firefox。',
                    'Desktop Safari does not support most Solana extensions. Use Chrome, Brave, or Firefox instead.',
                  )
                : pick(
                    '选择官方钱包安装（约 1 分钟），刷新本页即可签名登录。',
                    'Install an official wallet (~1 min), then refresh this page to sign in.',
                  )}
          </p>
        </div>
      </div>

      {phantomBrowseUrl && (
        <a
          href={phantomBrowseUrl}
          target="_blank"
          rel="noopener noreferrer"
          className="login-wallet-btn login-install-deeplink"
        >
          {pick('在 Phantom App 中打开当前页面 ↗', 'Open Current Page in Phantom App ↗')}
        </a>
      )}

      <div className="login-install-list">
        {RECOMMENDED_SOLANA_WALLETS.map((wallet) => {
          const copy = getWalletInstallCopy(wallet, locale);
          return (
            <a
              key={wallet.id}
              href={wallet.installUrl}
              target="_blank"
              rel="noopener noreferrer"
              className={`login-install-card${wallet.id === 'phantom' ? ' is-recommended' : ''}`}
              onClick={() => onInstallClick(wallet.name)}
            >
              <WalletBrandBadge id={wallet.id} />
              <span className="login-install-card-body">
                <span className="login-install-card-top">
                  <span className="login-install-card-name">{wallet.name}</span>
                  {copy.badge && <span className="login-install-badge">{copy.badge}</span>}
                  <span className="login-install-card-domain">{wallet.domainLabel}</span>
                </span>
                <span className="login-install-card-desc">{copy.description}</span>
              </span>
              <span className="login-install-cta" aria-hidden="true">
                {pick('去安装 ↗', 'Install ↗')}
              </span>
            </a>
          );
        })}
      </div>

      <ol className="login-install-steps">
        {WALLET_INSTALL_STEPS.map((item) => (
          <li key={item.step} className="login-install-step">
            <span className="login-install-step-num">{item.step}</span>
            <span>{locale === 'en' ? item.labelEn : item.label}</span>
          </li>
        ))}
      </ol>

      {installTarget && (
        <div className="login-install-return-banner" role="status">
          <span>
            {returnedAfterInstall
              ? pick(
                  `欢迎回来！已完成 ${installTarget} 安装并解锁？新安装的扩展需要刷新页面才会生效。`,
                  `Welcome back! Finished installing and unlocking ${installTarget}? Refresh this page so the new extension registers.`,
                )
              : pick(
                  `已在新标签页打开 ${installTarget} 官方下载页。安装并解锁钱包后，回到本页点击刷新即可。`,
                  `Opened ${installTarget}'s official download page in a new tab. Once installed and unlocked, return here and refresh.`,
                )}
          </span>
        </div>
      )}

      <div className="login-install-actions">
        <button
          type="button"
          className={`login-wallet-btn${installTarget ? ' login-wallet-btn-primary' : ''}`}
          disabled={busy}
          onClick={onRefreshPage}
        >
          {installTarget
            ? pick(
                `我已安装 ${installTarget}，刷新并检测钱包`,
                `I've installed ${installTarget} — Refresh & Detect`,
              )
            : pick('我已安装钱包，刷新页面检测', "I've installed a wallet — Refresh Page")}
        </button>
        <button
          type="button"
          className="login-install-redetect"
          disabled={busy}
          onClick={onRedetect}
        >
          {connectingWalletName
            ? pick(`正在检测 ${connectingWalletName}…`, `Detecting ${connectingWalletName}…`)
            : pick('已启用？立即重新检测', 'Already enabled? Re-detect now')}
        </button>
      </div>

      <details className="login-install-help">
        <summary>{pick('已安装钱包但仍未检测到？', 'Already installed but still not detected?')}</summary>
        <ul>
          <li>
            {pick(
              '浏览器新装扩展不会自动注入已打开的标签页，请先点击上方按钮刷新页面。',
              'Newly installed extensions do not auto-inject into already open tabs — refresh this page first.',
            )}
          </li>
          <li>
            {pick(
              '请在浏览器扩展栏确认钱包插件处于「已启用」且「已解锁」状态。',
              'Make sure the wallet extension is enabled and unlocked in your browser toolbar.',
            )}
          </li>
          <li>
            {pick(
              '无痕/隐身模式下需在扩展详情页开启「在无痕模式下启用」；远程访问需使用 HTTPS。',
              'In incognito/private mode, allow the extension in private windows; remote access requires HTTPS.',
            )}
          </li>
        </ul>
      </details>
    </section>
  );
}
