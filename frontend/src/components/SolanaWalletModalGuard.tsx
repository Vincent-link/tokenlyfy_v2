import { useEffect, useLayoutEffect } from 'react';
import { useWalletModal } from '@solana/wallet-adapter-react-ui';

/**
 * 刷新或首次进入时，部分环境下 WalletModal 会误保持为打开，遮罩挡住顶栏与整页点击。
 * 在绘制前后强制关闭一次；用户仍可通过「连接钱包 → Solana」正常 setVisible(true)。
 */
export function SolanaWalletModalGuard() {
  const { setVisible } = useWalletModal();

  useLayoutEffect(() => {
    setVisible(false);
  }, []);

  useEffect(() => {
    setVisible(false);
    const t = window.setTimeout(() => setVisible(false), 0);
    return () => window.clearTimeout(t);
  }, []);

  return null;
}
