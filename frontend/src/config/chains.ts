/**
 * EVM chain_id 与 CAIP-2 格式，与后端 wallet 一致
 */
export const CHAIN_ID_EIP155_1 = 'eip155:1';   // Ethereum
export const CHAIN_ID_EIP155_56 = 'eip155:56'; // BSC
export const CHAIN_ID_EIP155_137 = 'eip155:137'; // Polygon

export const CHAIN_IDS_EVM = [CHAIN_ID_EIP155_1, CHAIN_ID_EIP155_56, CHAIN_ID_EIP155_137] as const;

export function chainIdToCaip2(chainId: number): string {
  return `eip155:${chainId}`;
}
