import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { WalletReadyState, type Adapter, type WalletName } from '@solana/wallet-adapter-base';
import { useWallet } from '@solana/wallet-adapter-react';
import {
  beginWalletConnection,
  waitForWalletAddress,
  waitForWalletRegistration,
  walletLoginErrorMessage,
} from '../lib/walletLoginFlow';

const CONNECT_TIMEOUT_MS = 20_000;

function connectBlockReason(): string | null {
  if (typeof window === 'undefined') return null;
  const { hostname, protocol } = window.location;
  const isLocal = hostname === 'localhost' || hostname === '127.0.0.1';
  if (protocol !== 'https:' && !isLocal) {
    return 'Solana 钱包仅允许在 HTTPS 或 localhost 页面连接。';
  }
  return null;
}

export interface ConnectedWalletResult {
  address: string;
  walletName: string;
  adapter: Adapter;
}

/** Single source of truth for Phantom, Backpack and other Wallet Standard wallets. */
export function useSolanaWalletConnect() {
  const context = useWallet();
  const [connectError, setConnectError] = useState<string | null>(null);
  const [connectingName, setConnectingName] = useState<string | null>(null);
  const walletsRef = useRef(context.wallets);
  const selectedWalletRef = useRef(context.wallet);
  const publicKeyRef = useRef(context.publicKey);

  useEffect(() => {
    walletsRef.current = context.wallets;
    selectedWalletRef.current = context.wallet;
    publicKeyRef.current = context.publicKey;
  }, [context.publicKey, context.wallet, context.wallets]);

  const availableWallets = useMemo(
    () =>
      context.wallets
        .filter(
          ({ readyState }) =>
            readyState === WalletReadyState.Installed || readyState === WalletReadyState.Loadable,
        )
        .filter(
          (item, index, all) =>
            all.findIndex((candidate) => candidate.adapter.name === item.adapter.name) === index,
        ),
    [context.wallets],
  );

  const connectWallet = useCallback(
    async (requestedName?: string): Promise<ConnectedWalletResult> => {
      setConnectError(null);
      const blocked = connectBlockReason();
      if (blocked) {
        setConnectError(blocked);
        throw new Error(blocked);
      }

      const displayName = requestedName ?? context.wallet?.adapter.name ?? 'Solana 钱包';
      setConnectingName(displayName);
      const findTarget = () =>
        requestedName
          ? walletsRef.current.find(({ adapter }) => adapter.name === requestedName)
          : selectedWalletRef.current ?? walletsRef.current.find(({ readyState }) =>
              readyState === WalletReadyState.Installed || readyState === WalletReadyState.Loadable,
            );
      const target = findTarget() ?? await waitForWalletRegistration(findTarget);
      if (!target) {
        const message = `未检测到 ${displayName}。请先安装并启用钱包插件，解锁后刷新页面再试。`;
        setConnectError(message);
        setConnectingName(null);
        throw new Error(message);
      }

      const name = target.adapter.name as WalletName;
      setConnectingName(String(name));
      try {
        await beginWalletConnection(
          target.adapter,
          selectedWalletRef.current?.adapter.name === name ? undefined : () => context.select(name),
          CONNECT_TIMEOUT_MS,
          `连接 ${String(name)} 超时`,
        );
        const address = await waitForWalletAddress(() => {
          const adapterAddress = target.adapter.publicKey?.toBase58();
          if (adapterAddress) return adapterAddress;
          return selectedWalletRef.current?.adapter.name === name
            ? publicKeyRef.current?.toBase58()
            : null;
        });
        if (!address) throw new Error(`${String(name)} 未返回钱包地址`);
        return { address, walletName: String(name), adapter: target.adapter };
      } catch (error) {
        const message = walletLoginErrorMessage(error, 'connect', String(name));
        setConnectError(message);
        throw new Error(message, { cause: error });
      } finally {
        setConnectingName(null);
      }
    }, [context],
  );

  return {
    availableWallets,
    connectWallet,
    connecting: context.connecting || Boolean(connectingName),
    connectingName,
    connectError,
    clearConnectError: () => setConnectError(null),
  };
}
