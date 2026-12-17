import { useI18n } from '../../i18n/I18nContext';

export function EmbeddedWalletSection({
  ready,
  authenticated,
  creatingWallet,
  walletError,
  address,
  email,
  walletName,
  signMessage,
  busy,
  signingIn,
  connectingWallet,
  onLoginClick,
  onRetryWalletSetup,
  onCompleteLogin,
  onSwitchAccount,
}: {
  ready: boolean;
  authenticated: boolean;
  creatingWallet: boolean;
  walletError: string | null;
  address: string | null;
  email: string | null;
  walletName: string;
  signMessage: ((message: Uint8Array) => Promise<Uint8Array>) | null;
  busy: boolean;
  signingIn: boolean;
  connectingWallet: boolean;
  onLoginClick: () => void;
  onRetryWalletSetup: () => void;
  onCompleteLogin: (address: string, signMessage: (message: Uint8Array) => Promise<Uint8Array>) => void;
  onSwitchAccount: () => void;
}) {
  const { pick } = useI18n();

  return (
    <div className="login-embedded-section">
      {!authenticated ? (
        <>
          <button
            type="button"
            className="login-wallet-btn login-embedded-btn"
            disabled={!ready || busy}
            onClick={onLoginClick}
          >
            <span className="login-embedded-icon" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="18" height="18" fill="none">
                <rect
                  x="3"
                  y="5"
                  width="18"
                  height="14"
                  rx="3"
                  stroke="currentColor"
                  strokeWidth="1.8"
                />
                <path
                  d="m4.5 7 7.5 5.5L19.5 7"
                  stroke="currentColor"
                  strokeWidth="1.8"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            </span>
            {!ready
              ? pick('正在初始化邮箱 / Google 登录…', 'Initializing Email / Google sign-in…')
              : pick('邮箱 / Google 一键登录', 'Continue with Email or Google')}
          </button>
          <p className="login-embedded-hint">
            {pick(
              '免装插件 · 自动创建非托管 Solana 钱包（不发交易、不消耗 Gas）',
              'No extension needed · Auto-creates a non-custodial Solana wallet (no gas)',
            )}
          </p>
        </>
      ) : !address || !signMessage || creatingWallet ? (
        <>
          {walletError && !creatingWallet ? (
            <>
              <button
                type="button"
                className="login-wallet-btn login-embedded-btn"
                disabled={busy}
                onClick={onRetryWalletSetup}
              >
                {pick('重新创建 Solana 钱包', 'Retry Solana wallet setup')}
              </button>
              <p className="wallet-connect-error small login-form-error" role="alert">
                {walletError}
              </p>
            </>
          ) : (
            <>
              <button
                type="button"
                className="login-wallet-btn login-embedded-btn"
                disabled
              >
                {pick('正在准备 Solana 钱包…', 'Preparing Solana wallet…')}
              </button>
              <p className="login-embedded-hint">
                {pick(
                  '正在通过 Privy 安全环境准备你的非托管 Solana 地址…',
                  'Preparing your non-custodial Solana wallet via Privy…',
                )}
              </p>
            </>
          )}
          <div className="login-embedded-meta">
            {email && <span className="login-embedded-account">{email}</span>}
            <button
              type="button"
              className="login-embedded-switch"
              disabled={signingIn || connectingWallet}
              onClick={onSwitchAccount}
            >
              {pick('切换账号 / 退出', 'Switch account / Sign out')}
            </button>
          </div>
        </>
      ) : (
        <>
          <button
            type="button"
            className="login-wallet-btn login-embedded-btn"
            disabled={busy}
            onClick={() => onCompleteLogin(address, signMessage)}
          >
            {signingIn
              ? pick(`正在完成 ${walletName} 签名登录…`, `Signing in with ${walletName}…`)
              : pick(
                  `使用 Privy 钱包登录 (${address.slice(0, 4)}…${address.slice(-4)})`,
                  `Sign in with Privy Wallet (${address.slice(0, 4)}…${address.slice(-4)})`,
                )}
          </button>
          <div className="login-embedded-meta">
            {email && <span className="login-embedded-account">{email}</span>}
            <button
              type="button"
              className="login-embedded-switch"
              disabled={busy}
              onClick={onSwitchAccount}
            >
              {pick('切换账号 / 退出', 'Switch account / Sign out')}
            </button>
          </div>
        </>
      )}

      <p className="login-form-divider">
        {pick('或使用已有浏览器钱包', 'OR CONNECT EXISTING WALLET')}
      </p>
    </div>
  );
}
