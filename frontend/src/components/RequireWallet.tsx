import { useTradingContext } from '../context/TradingContext';
import { useActiveWalletConnection } from '../hooks/useActiveWallet';
import { usePhantomConnect } from '../hooks/usePhantomConnect';
import { useWeb3Login } from '../hooks/useWeb3Login';

export function RequireWallet({ children }: { children: React.ReactNode }) {
  const { userId, onWeb3Login } = useTradingContext();
  const wallet = useActiveWalletConnection();
  const { connectPhantom, connecting, connectError } = usePhantomConnect();
  const { loginWithSignature, signingIn, loginError } = useWeb3Login();

  const handleSignLogin = async () => {
    const res = await loginWithSignature();
    if (res) onWeb3Login?.(res.userId);
  };

  if (!wallet.address) {
    return (
      <div className="auth-loading">
        <p>请先连接 Phantom 钱包</p>
        <button
          type="button"
          className="btn-primary-sm"
          disabled={connecting}
          onClick={() => void connectPhantom()}
        >
          {connecting ? '连接中…' : '连接 Phantom'}
        </button>
        {connectError && (
          <p className="wallet-connect-error small" role="alert" style={{ whiteSpace: 'pre-wrap' }}>
            {connectError}
          </p>
        )}
      </div>
    );
  }

  if (!userId) {
    return (
      <div className="auth-loading">
        <p>请使用 Phantom <strong>签名</strong> 完成 Web3 登录（证明你拥有该钱包私钥）</p>
        <p className="subtle small">仅连接钱包不会自动登录；未解锁 Phantom 将无法签名。</p>
        <button
          type="button"
          className="btn-primary-sm"
          disabled={signingIn || connecting}
          onClick={() => void handleSignLogin()}
        >
          {signingIn ? '等待签名…' : '签名登录'}
        </button>
        {loginError && (
          <p className="wallet-connect-error small" role="alert" style={{ whiteSpace: 'pre-wrap' }}>
            {loginError}
          </p>
        )}
      </div>
    );
  }

  return <>{children}</>;
}
