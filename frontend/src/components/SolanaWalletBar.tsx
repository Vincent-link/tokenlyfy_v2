import { WalletMultiButton } from '@solana/wallet-adapter-react-ui';

/** Phantom / Solflare 等；与 wagmi 独立，同步由 useWalletLinkSync 统一 POST /wallet/link */
export function SolanaWalletBar() {
  return (
    <div className="solana-wallet-bar">
      <span className="text-muted">Solana</span>
      <WalletMultiButton />
    </div>
  );
}
