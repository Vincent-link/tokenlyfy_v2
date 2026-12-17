import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  PrivyProvider,
  useLogin,
  usePrivy,
  type PrivyClientConfig,
  type WalletWithMetadata,
} from '@privy-io/react-auth';
import {
  useCreateWallet,
  useExportWallet,
  useSignMessage,
  useSignTransaction,
  useStandardWallets,
  useWallets,
  type ConnectedStandardSolanaWallet,
} from '@privy-io/react-auth/solana';
import { createSolanaRpc, createSolanaRpcSubscriptions } from '@solana/kit';
import { PublicKey } from '@solana/web3.js';
import { pickText } from '../i18n';
import { getDefaultRpcUrl, isDevnet } from '../lib/solanaCluster';
import {
  deserializeSignedSolanaTransaction,
  serializeSolanaTransactionForSigning,
  type SignableSolanaTransaction,
} from '../lib/solanaTxSerialization';
import type { EmbeddedWalletContextValue } from './EmbeddedWalletContext';

function toWsUrl(httpUrl: string): string {
  return httpUrl.replace(/^https:/i, 'wss:').replace(/^http:/i, 'ws:');
}

type PrivySolanaFeature = {
  signMessage: (args: {
    message: Uint8Array;
    address: string;
    options?: { uiOptions?: { showWalletUIs?: boolean } };
  }) => Promise<{ signature: Uint8Array }>;
  signTransaction: (args: {
    transaction: Uint8Array;
    address: string;
    chain: 'solana:mainnet' | 'solana:devnet' | 'solana:testnet';
    options?: {
      uiOptions?: {
        showWalletUIs?: boolean;
        title?: string;
        description?: string;
        buttonText?: string;
      };
    };
  }) => Promise<{ signedTransaction: Uint8Array }>;
};

function isPrivyStandardLike(std: {
  isPrivyWallet?: boolean;
  name?: string;
  features?: Record<string, unknown>;
}): boolean {
  return Boolean(std.isPrivyWallet || std.features?.['privy:'] || std.name === 'Privy');
}

function isPrivyEmbeddedWallet(wallet: ConnectedStandardSolanaWallet): boolean {
  const std = wallet.standardWallet as {
    isPrivyWallet?: boolean;
    name?: string;
    features?: Record<string, unknown>;
  };
  return isPrivyStandardLike(std);
}

function friendlyPrivyWalletError(err: unknown): string {
  const raw = err instanceof Error ? err.message : String(err || '');
  if (!raw) {
    return pickText(
      'Solana 钱包初始化失败，请点击重试或切换账号后再试。',
      'Failed to initialize Solana wallet. Retry or switch account.',
    );
  }
  if (/already has an embedded wallet/i.test(raw)) {
    return pickText(
      '钱包已创建，正在同步状态，请稍后刷新重试。',
      'Wallet created — syncing state. Please refresh in a moment.',
    );
  }
  if (/must be authenticated/i.test(raw)) {
    return pickText(
      'Privy 登录会话已失效，请切换账号重新登录。',
      'Privy login session expired. Sign in again.',
    );
  }
  return pickText(
    `Solana 钱包初始化失败（${raw}），请重试或切换账号。`,
    `Failed to initialize Solana wallet (${raw}). Retry or switch account.`,
  );
}

function PrivyEmbeddedWalletBridge({
  onValueChange,
}: {
  onValueChange: (value: EmbeddedWalletContextValue) => void;
}) {
  const { ready, authenticated, user, logout, isModalOpen } = usePrivy();
  const [loginErrorCount, setLoginErrorCount] = useState(0);
  const loginCallbacks = useMemo(
    () => ({
      onError: () => {
        setLoginErrorCount((count) => count + 1);
      },
    }),
    [],
  );
  const { login } = useLogin(loginCallbacks);
  const { wallets } = useWallets();
  const { wallets: standardWallets } = useStandardWallets();
  const { createWallet } = useCreateWallet();
  const { exportWallet } = useExportWallet();
  const { signMessage } = useSignMessage();
  const { signTransaction } = useSignTransaction();
  const createWalletRef = useRef(createWallet);
  createWalletRef.current = createWallet;
  const exportWalletRef = useRef(exportWallet);
  exportWalletRef.current = exportWallet;
  const signMessageRef = useRef(signMessage);
  signMessageRef.current = signMessage;
  const signTransactionRef = useRef(signTransaction);
  signTransactionRef.current = signTransaction;
  const loginRef = useRef(login);
  loginRef.current = login;
  const logoutRef = useRef(logout);
  logoutRef.current = logout;
  const [creatingWallet, setCreatingWallet] = useState(false);
  const [walletError, setWalletError] = useState<string | null>(null);
  const createAttemptedForUserRef = useRef<string | null>(null);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const embeddedWallet = useMemo(
    () => wallets.find(isPrivyEmbeddedWallet) ?? null,
    [wallets],
  );
  const userId = user?.id ?? null;
  const userEmail = user?.email?.address ?? user?.google?.email ?? null;
  const linkedAccounts = user?.linkedAccounts;
  const linkedSolanaWallet = useMemo(
    () =>
      linkedAccounts?.find(
        (account): account is WalletWithMetadata =>
          account.type === 'wallet' &&
          account.chainType === 'solana' &&
          (account.walletClientType === 'privy' || account.walletClientType === 'privy-v2'),
      ) ?? null,
    [linkedAccounts],
  );

  const embeddedAddress = embeddedWallet?.address ?? linkedSolanaWallet?.address ?? null;

  const privyStandardWallet = useMemo(
    () =>
      standardWallets.find((candidate) =>
        isPrivyStandardLike(
          candidate as { isPrivyWallet?: boolean; name?: string; features?: Record<string, unknown> },
        ),
      ) ?? null,
    [standardWallets],
  );

  const privyFeature = useMemo<PrivySolanaFeature | null>(() => {
    const features = privyStandardWallet?.features as
      | { 'privy:'?: { privy?: PrivySolanaFeature } }
      | undefined;
    return features?.['privy:']?.privy ?? null;
  }, [privyStandardWallet]);

  const embeddedWalletRef = useRef(embeddedWallet);
  embeddedWalletRef.current = embeddedWallet;
  const privyFeatureRef = useRef(privyFeature);
  privyFeatureRef.current = privyFeature;
  const hasEmbeddedWallet = Boolean(embeddedWallet);
  const hasPrivyFeature = Boolean(privyFeature);

  const runCreateWallet = useCallback(async () => {
    if (!authenticated || !userId) return;
    setWalletError(null);
    setCreatingWallet(true);
    try {
      await createWalletRef.current();
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err || '');
      if (!/already has an embedded wallet/i.test(msg) && mountedRef.current) {
        setWalletError(friendlyPrivyWalletError(err));
      }
    } finally {
      if (mountedRef.current) {
        setCreatingWallet(false);
      }
    }
  }, [authenticated, userId]);

  useEffect(() => {
    if (embeddedAddress) {
      setWalletError(null);
    }
  }, [embeddedAddress]);

  // Trigger fallback Solana wallet creation without waiting on `useWallets().ready`,
  // which can stall in Privy v3 when EVM TEE wallets lack a numeric walletIndex.
  useEffect(() => {
    if (!authenticated) {
      createAttemptedForUserRef.current = null;
      setCreatingWallet(false);
      setWalletError(null);
      return;
    }
    if (!ready || !userId || embeddedAddress) {
      return;
    }
    if (createAttemptedForUserRef.current === userId) {
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      if (cancelled || createAttemptedForUserRef.current === userId) return;
      createAttemptedForUserRef.current = userId;
      void runCreateWallet();
    }, 1200);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [authenticated, embeddedAddress, ready, runCreateWallet, userId]);

  const handleLogin = useCallback(() => {
    setWalletError(null);
    loginRef.current({ loginMethods: ['email', 'google'] });
  }, []);

  const handleLogout = useCallback(async () => {
    createAttemptedForUserRef.current = null;
    setWalletError(null);
    await logoutRef.current();
  }, []);

  const exportWalletFn = useMemo<(() => Promise<void>) | null>(() => {
    if (!ready || !authenticated || !embeddedAddress) return null;
    return async () => {
      await exportWalletRef.current({ address: embeddedAddress });
    };
  }, [authenticated, embeddedAddress, ready]);

  const signMessageFn = useMemo<((message: Uint8Array) => Promise<Uint8Array>) | null>(() => {
    if (!ready || !authenticated || !embeddedAddress) return null;
    if (hasEmbeddedWallet) {
      return async (message: Uint8Array) => {
        const wallet = embeddedWalletRef.current;
        if (!wallet) throw new Error('Privy embedded wallet unavailable');
        const result = await signMessageRef.current({
          message,
          wallet,
          options: { uiOptions: { showWalletUIs: false } },
        });
        return result.signature;
      };
    }
    if (hasPrivyFeature) {
      return async (message: Uint8Array) => {
        const feature = privyFeatureRef.current;
        if (!feature) throw new Error('Privy wallet signer unavailable');
        const result = await feature.signMessage({
          message,
          address: embeddedAddress,
          options: { uiOptions: { showWalletUIs: false } },
        });
        return result.signature;
      };
    }
    return null;
  }, [authenticated, embeddedAddress, hasEmbeddedWallet, hasPrivyFeature, ready]);

  const signTransactionFn = useMemo<
    (<T extends SignableSolanaTransaction>(tx: T) => Promise<T>) | null
  >(() => {
    if (!ready || !authenticated || !embeddedAddress) return null;
    const chain = isDevnet() ? 'solana:devnet' : 'solana:mainnet';
    if (hasEmbeddedWallet) {
      return async <T extends SignableSolanaTransaction>(tx: T): Promise<T> => {
        const wallet = embeddedWalletRef.current;
        if (!wallet) throw new Error('Privy embedded wallet unavailable');
        const result = await signTransactionRef.current({
          transaction: serializeSolanaTransactionForSigning(tx),
          wallet,
          chain,
          options: { uiOptions: { showWalletUIs: true } },
        });
        return deserializeSignedSolanaTransaction(tx, result.signedTransaction);
      };
    }
    if (hasPrivyFeature) {
      return async <T extends SignableSolanaTransaction>(tx: T): Promise<T> => {
        const feature = privyFeatureRef.current;
        if (!feature) throw new Error('Privy wallet signer unavailable');
        const result = await feature.signTransaction({
          transaction: serializeSolanaTransactionForSigning(tx),
          address: embeddedAddress,
          chain,
          options: { uiOptions: { showWalletUIs: true } },
        });
        return deserializeSignedSolanaTransaction(tx, result.signedTransaction);
      };
    }
    return null;
  }, [authenticated, embeddedAddress, hasEmbeddedWallet, hasPrivyFeature, ready]);

  const embeddedPublicKey = useMemo(() => {
    if (!embeddedAddress) return null;
    try {
      return new PublicKey(embeddedAddress);
    } catch {
      return null;
    }
  }, [embeddedAddress]);

  const value = useMemo<EmbeddedWalletContextValue>(
    () => ({
      enabled: true,
      ready,
      authenticated,
      creatingWallet,
      walletError,
      retryWalletSetup: runCreateWallet,
      address: embeddedAddress,
      publicKey: embeddedPublicKey,
      email: userEmail,
      walletName: 'Privy',
      modalOpen: Boolean(isModalOpen),
      loginErrorCount,
      login: handleLogin,
      logout: handleLogout,
      exportWallet: exportWalletFn,
      signMessage: signMessageFn,
      signTransaction: signTransactionFn,
    }),
    [
      authenticated,
      creatingWallet,
      embeddedAddress,
      embeddedPublicKey,
      exportWalletFn,
      handleLogin,
      handleLogout,
      isModalOpen,
      loginErrorCount,
      ready,
      runCreateWallet,
      signMessageFn,
      signTransactionFn,
      userEmail,
      walletError,
    ],
  );

  useEffect(() => {
    onValueChange(value);
  }, [onValueChange, value]);

  return null;
}

function PrivyEmbeddedWalletRuntime({
  appId,
  onValueChange,
}: {
  appId: string;
  onValueChange: (value: EmbeddedWalletContextValue) => void;
}) {
  const privyConfig = useMemo<PrivyClientConfig>(() => {
    const rpcUrl =
      (import.meta.env.VITE_SOLANA_RPC_URL as string | undefined)?.trim() || getDefaultRpcUrl();
    const wsUrl = toWsUrl(rpcUrl);
    const activeChain = isDevnet() ? 'solana:devnet' : 'solana:mainnet';
    return {
      loginMethods: ['email', 'google'],
      appearance: {
        theme: '#11131a',
        accentColor: '#3b82f6',
        landingHeader: 'Noa',
        loginMessage: 'Email / Google · Instant Non-Custodial Solana Wallet',
      },
      embeddedWallets: {
        ethereum: {
          createOnLogin: 'off',
        },
        solana: {
          createOnLogin: 'users-without-wallets',
        },
      },
      solana: {
        rpcs: {
          [activeChain]: {
            rpc: createSolanaRpc(rpcUrl),
            rpcSubscriptions: createSolanaRpcSubscriptions(wsUrl),
          },
        },
      },
    };
  }, []);

  return (
    <PrivyProvider appId={appId} config={privyConfig}>
      <PrivyEmbeddedWalletBridge onValueChange={onValueChange} />
    </PrivyProvider>
  );
}

export default memo(PrivyEmbeddedWalletRuntime);
