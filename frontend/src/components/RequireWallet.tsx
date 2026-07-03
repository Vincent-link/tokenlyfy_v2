import { useTradingContext } from '../context/TradingContext';
import { useActiveWalletConnection } from '../hooks/useActiveWallet';
import { usePhantomConnect } from '../hooks/usePhantomConnect';

export function RequireWallet({ children }: { children: React.ReactNode }) {
  const { userId } = useTradingContext();
  const wallet = useActiveWalletConnection();
  const { connectPhantom, connecting, connectError } = usePhantomConnect();

  if (!wallet.address) {
    return (
      <div className="auth-loading">
        <p>请先连接 Phantom 钱包以使用交易助手</p>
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
        <p>正在同步 Phantom 地址与链上资产…</p>
      </div>
    );
  }

  return <>{children}</>;
}
