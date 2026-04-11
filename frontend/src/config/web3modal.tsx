import { createWeb3Modal } from '@web3modal/wagmi/react';
import { defaultWagmiConfig } from '@web3modal/wagmi';
import { mainnet, bsc, polygon } from 'wagmi/chains';
import { WagmiProvider } from 'wagmi';

const projectId = import.meta.env.VITE_WALLETCONNECT_PROJECT_ID || '';

const chains = [mainnet, bsc, polygon] as const;

const wagmiConfig = defaultWagmiConfig({
  chains,
  projectId,
  metadata: {
    name: 'Tokenlyfy 交易助手',
    description: '多链钱包与交易助手',
    url: typeof window !== 'undefined' ? window.location.origin : '',
    icons: ['https://avatars.githubusercontent.com/u/37784886'],
  },
});

if (projectId) {
  createWeb3Modal({
    wagmiConfig,
    projectId,
  });
}

export { WagmiProvider, wagmiConfig, chains };
