import { useEffect } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useTradingContext } from '../context/TradingContext';
import { useWeb3Login } from '../hooks/useWeb3Login';
import { SOLANA_CHAIN_VISUAL } from '../lib/chainVisual';

/** heyelsa 风格登录页：左品牌 + 右 Phantom Web3 签名登录 */
export function LoginPage() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const from = params.get('from') || '/chat';
  const { isLoggedIn, authReady, onWeb3Login } = useTradingContext();
  const { loginWithSignature, signingIn, connectingWallet, loginError } = useWeb3Login();

  useEffect(() => {
    if (authReady && isLoggedIn) {
      navigate(from.startsWith('/') ? from : '/chat', { replace: true });
    }
  }, [authReady, isLoggedIn, from, navigate]);

  const handlePhantomLogin = async () => {
    const res = await loginWithSignature();
    if (res) {
      onWeb3Login?.(res.userId);
      navigate(from.startsWith('/') ? from : '/chat', { replace: true });
    }
  };

  const busy = signingIn || connectingWallet;

  return (
    <div className="login-page">
      <div className="login-page-left">
        <div className="login-brand-mark" aria-hidden>
          <span className="login-brand-rings" />
          <span className="login-brand-icon">◉</span>
        </div>
        <div className="login-brand-copy">
          <span className="login-brand-tag">Tokenlyfy · Solana AI 交易助手</span>
          <h1 className="login-brand-title">在数字金融中找准你的路径</h1>
          <p className="login-brand-desc">
            用 AI 助手探索 Solana 链上资产：查余额、配置组合、兑换说明与充值引导。连接 Phantom 并签名，证明钱包归属。
          </p>
        </div>
      </div>

      <div className="login-page-right">
        <h2 className="login-form-title">Welcome</h2>
        <p className="login-form-sub">使用 Phantom 钱包签名登录（Web3）</p>

        <button
          type="button"
          className="login-wallet-btn login-wallet-btn-phantom"
          disabled={busy}
          onClick={() => void handlePhantomLogin()}
        >
          <img src={SOLANA_CHAIN_VISUAL.logoUrl} alt="" width={22} height={22} className="login-wallet-icon" />
          {signingIn ? '等待 Phantom 签名…' : connectingWallet ? '连接中…' : 'Connect Phantom Wallet'}
        </button>

        {loginError && (
          <p className="wallet-connect-error small login-form-error" role="alert" style={{ whiteSpace: 'pre-wrap' }}>
            {loginError}
          </p>
        )}

        <p className="login-form-divider">OR CONTINUE WITH</p>
        <p className="login-form-note subtle small">
          当前仅支持 Solana · Phantom。签名后签发会话 token，未签名无法访问投资组合与历史对话。
        </p>

        <p className="login-form-legal subtle small">
          继续即表示你同意我们的{' '}
          <Link to="/settings" className="login-link">
            服务条款
          </Link>{' '}
          与{' '}
          <Link to="/settings" className="login-link">
            隐私政策
          </Link>
          。
        </p>

        <Link to="/chat" className="login-skip subtle small">
          暂不登录，先浏览首页 →
        </Link>
      </div>
    </div>
  );
}
