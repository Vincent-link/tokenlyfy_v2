/** 顶栏与 UI 用的链展示（图标 + 短标签），与 wagmi chains / Solana 对齐 */

const CG = 'https://assets.coingecko.com/coins/images';

export const SOLANA_CHAIN_VISUAL = {
  label: 'Solana',
  logoUrl: `${CG}/4128/small/solana.png`,
} as const;

export function evmChainVisual(chainId: number): { label: string; logoUrl: string } {
  switch (chainId) {
    case 1:
      return { label: 'Ethereum', logoUrl: `${CG}/279/small/ethereum.png` };
    case 56:
      return { label: 'BSC', logoUrl: `${CG}/825/small/bnb-icon2_2x.png` };
    case 137:
      return { label: 'Polygon', logoUrl: `${CG}/4713/small/polygon.png` };
    default:
      return { label: 'EVM', logoUrl: `${CG}/279/small/ethereum.png` };
  }
}
