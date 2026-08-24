import { useTradingContext } from '../context/TradingContext';
import { useActiveWalletConnection } from '../hooks/useActiveWallet';
import { useSolanaWalletConnect } from '../hooks/useSolanaWalletConnect';
import { useWeb3Login } from '../hooks/useWeb3Login';

export function RequireWallet({ children }: { children: React.ReactNode }) {
  const { userId, onWeb3Login } = useTradingContext();
  const wallet = useActiveWalletConnection();
  const { connectWallet, connecting, connectError, availableWallets } = useSolanaWalletConnect();
  const { loginWithSignature, signingIn, loginError } = useWeb3Login();

  const handleSignLogin = async () => {
    const res = await loginWithSignature();
    if (res) onWeb3Login?.(res.userId);
  };

  if (!wallet.address) {
    return (
      <div className="auth-loading">
        <p>请先连接 Solana 钱包</p>
        <button
          type="button"
          className="btn-primary-sm"
          disabled={connecting}
          onClick={() => void connectWallet().catch(() => { /* error surfaced via connectError state */ })}
        >
          {connecting ? '连接中…' : `连接 ${availableWallets[0]?.adapter.name ?? 'Solana 钱包'}`}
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
        <p>请使用当前钱包<strong>签名</strong>完成登录（仅证明钱包归属）</p>
        <p className="subtle small">该签名不是链上交易，不会消耗 Gas 或授权代币。</p>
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
