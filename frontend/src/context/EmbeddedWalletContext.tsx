import {
  Component,
  createContext,
  lazy,
  Suspense,
  useCallback,
  useContext,
  useState,
  type ReactNode,
} from 'react';
import type { PublicKey } from '@solana/web3.js';
import type { SignableSolanaTransaction } from '../lib/solanaTxSerialization';

export type { SignableSolanaTransaction } from '../lib/solanaTxSerialization';
export {
  deserializeSignedSolanaTransaction,
  serializeSolanaTransactionForSigning,
} from '../lib/solanaTxSerialization';

export interface EmbeddedWalletContextValue {
  enabled: boolean;
  ready: boolean;
  authenticated: boolean;
  creatingWallet: boolean;
  walletError: string | null;
  retryWalletSetup: () => Promise<void>;
  address: string | null;
  publicKey: PublicKey | null;
  email: string | null;
  walletName: string;
  modalOpen: boolean;
  loginErrorCount: number;
  login: () => void;
  logout: () => Promise<void>;
  exportWallet: (() => Promise<void>) | null;
  signMessage: ((message: Uint8Array) => Promise<Uint8Array>) | null;
  signTransaction:
    | (<T extends SignableSolanaTransaction>(tx: T) => Promise<T>)
    | null;
}

const DISABLED_EMBEDDED_WALLET: EmbeddedWalletContextValue = {
  enabled: false,
  ready: true,
  authenticated: false,
  creatingWallet: false,
  walletError: null,
  retryWalletSetup: async () => {},
  address: null,
  publicKey: null,
  email: null,
  walletName: 'Privy',
  modalOpen: false,
  loginErrorCount: 0,
  login: () => {},
  logout: async () => {},
  exportWallet: null,
  signMessage: null,
  signTransaction: null,
};

const LOADING_EMBEDDED_WALLET: EmbeddedWalletContextValue = {
  ...DISABLED_EMBEDDED_WALLET,
  enabled: true,
  ready: false,
};

export const EmbeddedWalletContext = createContext<EmbeddedWalletContextValue>(
  DISABLED_EMBEDDED_WALLET,
);

export function useEmbeddedWallet(): EmbeddedWalletContextValue {
  return useContext(EmbeddedWalletContext);
}

const PRIVY_APP_ID = (import.meta.env.VITE_PRIVY_APP_ID as string | undefined)?.trim() || '';
const LazyPrivyEmbeddedWalletRuntime = lazy(() => import('./PrivyEmbeddedWalletBridge'));

class PrivyRuntimeErrorBoundary extends Component<
  { onError: () => void; children: ReactNode },
  { failed: boolean }
> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch() {
    this.props.onError();
  }

  render() {
    if (this.state.failed) return null;
    return this.props.children;
  }
}

function isSameEmbeddedWalletValue(
  a: EmbeddedWalletContextValue,
  b: EmbeddedWalletContextValue,
): boolean {
  return (
    Object.is(a.enabled, b.enabled) &&
    Object.is(a.ready, b.ready) &&
    Object.is(a.authenticated, b.authenticated) &&
    Object.is(a.creatingWallet, b.creatingWallet) &&
    Object.is(a.walletError, b.walletError) &&
    Object.is(a.retryWalletSetup, b.retryWalletSetup) &&
    Object.is(a.address, b.address) &&
    (a.publicKey?.toBase58() ?? null) === (b.publicKey?.toBase58() ?? null) &&
    Object.is(a.email, b.email) &&
    Object.is(a.walletName, b.walletName) &&
    Object.is(a.modalOpen, b.modalOpen) &&
    Object.is(a.loginErrorCount, b.loginErrorCount) &&
    Object.is(a.login, b.login) &&
    Object.is(a.logout, b.logout) &&
    Object.is(a.exportWallet, b.exportWallet) &&
    Object.is(a.signMessage, b.signMessage) &&
    Object.is(a.signTransaction, b.signTransaction)
  );
}

/** Provides optional Privy Email/Google login with auto-created Solana embedded wallets. */
export function EmbeddedWalletProvider({ children }: { children: ReactNode }) {
  const [value, setValue] = useState<EmbeddedWalletContextValue>(() =>
    PRIVY_APP_ID ? LOADING_EMBEDDED_WALLET : DISABLED_EMBEDDED_WALLET,
  );
  const handleRuntimeError = useCallback(() => {
    setValue(DISABLED_EMBEDDED_WALLET);
  }, []);
  const handleValueChange = useCallback((next: EmbeddedWalletContextValue) => {
    setValue((prev) => (isSameEmbeddedWalletValue(prev, next) ? prev : next));
  }, []);

  if (!PRIVY_APP_ID) {
    return (
      <EmbeddedWalletContext.Provider value={DISABLED_EMBEDDED_WALLET}>
        {children}
      </EmbeddedWalletContext.Provider>
    );
  }

  return (
    <EmbeddedWalletContext.Provider value={value}>
      <PrivyRuntimeErrorBoundary onError={handleRuntimeError}>
        <Suspense fallback={null}>
          <LazyPrivyEmbeddedWalletRuntime appId={PRIVY_APP_ID} onValueChange={handleValueChange} />
        </Suspense>
      </PrivyRuntimeErrorBoundary>
      {children}
    </EmbeddedWalletContext.Provider>
  );
}
