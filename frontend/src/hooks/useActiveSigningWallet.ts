import { useMemo } from 'react';
import { useWallet, type WalletContextState } from '@solana/wallet-adapter-react';
import { useEmbeddedWallet } from '../context/EmbeddedWalletContext';
import { useAuthContext } from '../context/TradingContext';
import {
  resolveActiveWalletSession,
  type ActiveWalletSession,
} from '../lib/walletAuthStorage';

export interface ActiveSigningWalletResult {
  session: ActiveWalletSession;
  signingWallet: WalletContextState;
  browserWallet: WalletContextState;
  publicKey: WalletContextState['publicKey'];
  connected: boolean;
  signTransaction: WalletContextState['signTransaction'];
  walletName: string | undefined;
  source: ActiveWalletSession['source'];
}

/** Resolve the active signing wallet across Wallet Standard extensions and Privy embedded wallets. */
export function useActiveSigningWallet(): ActiveSigningWalletResult {
  const browserWallet = useWallet();
  const embeddedWallet = useEmbeddedWallet();
  const { userId } = useAuthContext();

  const browserAddress = browserWallet.publicKey?.toBase58();
  const browserWalletName = browserWallet.wallet?.adapter.name;
  const embeddedAddress = embeddedWallet.address;
  const embeddedAuthenticated = embeddedWallet.authenticated;
  const embeddedPublicKey = embeddedWallet.publicKey;
  const embeddedSignTransaction = embeddedWallet.signTransaction;
  const embeddedWalletName = embeddedWallet.walletName;

  const session = useMemo(
    () =>
      resolveActiveWalletSession({
        userId,
        browserAddress,
        browserConnected: browserWallet.connected,
        browserWalletName,
        embeddedAddress,
        embeddedAuthenticated,
        embeddedWalletName,
      }),
    [
      browserAddress,
      browserWallet.connected,
      browserWalletName,
      embeddedAddress,
      embeddedAuthenticated,
      embeddedWalletName,
      userId,
    ],
  );

  const sessionSource = session.source;
  const signingWallet = useMemo<WalletContextState>(() => {
    if (sessionSource !== 'embedded' || !embeddedPublicKey) {
      return browserWallet;
    }
    const signTransaction = embeddedSignTransaction
      ? ((tx: unknown) =>
          embeddedSignTransaction(tx as never)) as WalletContextState['signTransaction']
      : undefined;
    return {
      ...browserWallet,
      publicKey: embeddedPublicKey,
      connected: true,
      signTransaction,
      wallet: { adapter: { name: embeddedWalletName } } as WalletContextState['wallet'],
    };
  }, [browserWallet, embeddedPublicKey, embeddedSignTransaction, embeddedWalletName, sessionSource]);

  return {
    session,
    signingWallet,
    browserWallet,
    publicKey: signingWallet.publicKey,
    connected: signingWallet.connected,
    signTransaction: signingWallet.signTransaction,
    walletName: session.walletName,
    source: sessionSource,
  };
}
