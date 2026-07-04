import { useCallback, useState } from 'react';
import type { WalletName } from '@solana/wallet-adapter-base';
import { useWallet } from '@solana/wallet-adapter-react';
import { getPhantomConnectBlockReason, getPhantomProvider } from '../lib/phantomEnv';

const PHANTOM_WALLET = 'Phantom' as WalletName<'Phantom'>;
const CONNECT_TIMEOUT_MS = 20_000;

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

export function usePhantomConnect() {
  const { select, connect, connecting, disconnect } = useWallet();
  const [connectError, setConnectError] = useState<string | null>(null);

  const connectPhantom = useCallback(async () => {
    setConnectError(null);
    const block = getPhantomConnectBlockReason();
    if (block) {
      setConnectError(block);
      return;
    }

    try {
      select(PHANTOM_WALLET);
      await sleep(200);

      const connectPromise = connect();
      const timeoutPromise = new Promise<never>((_, reject) => {
        window.setTimeout(
          () => reject(new Error('连接超时：请确认 Phantom 已解锁，并在扩展图标中查看是否有待确认请求')),
          CONNECT_TIMEOUT_MS,
        );
      });

      try {
        await Promise.race([connectPromise, timeoutPromise]);
      } catch (adapterErr) {
        const provider = getPhantomProvider();
        if (provider && !provider.publicKey) {
          await provider.connect();
          await sleep(100);
          if (provider.publicKey) return;
        }
        throw adapterErr;
      }
    } catch (e) {
      const msg = e instanceof Error ? e.message : '连接失败';
      const blockAgain = getPhantomConnectBlockReason();
      setConnectError(blockAgain ?? msg);
      try {
        await disconnect();
      } catch {
        /* ignore */
      }
    }
  }, [select, connect, disconnect]);

  const clearConnectError = useCallback(() => setConnectError(null), []);

  return { connectPhantom, connecting, connectError, clearConnectError };
}
