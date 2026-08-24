import { useCallback } from 'react';
import { useSolanaWalletConnect } from './useSolanaWalletConnect';

export function usePhantomConnect() {
  const walletConnect = useSolanaWalletConnect();

  const connectPhantom = useCallback(async () => {
    await walletConnect.connectWallet('Phantom');
  }, [walletConnect]);

  return {
    connectPhantom,
    connecting: walletConnect.connecting,
    connectError: walletConnect.connectError,
    clearConnectError: walletConnect.clearConnectError,
  };
}
