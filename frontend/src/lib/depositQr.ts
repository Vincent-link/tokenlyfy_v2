import { clusterLabel, isDevnet } from './solanaCluster';

/** 充值二维码内容：仅钱包地址（不含 solana: 前缀） */
export function solanaQrPayload(address: string): string {
  return address.trim();
}

/** @deprecated 使用 DepositQrCode 组件本地渲染，避免外网 API 延迟或失败 */
export function depositQrImageUrl(address: string, size = 200): string {
  const data = solanaQrPayload(address);
  return `https://api.qrserver.com/v1/create-qr-code/?size=${size}x${size}&data=${encodeURIComponent(data)}`;
}

export function depositNetworkHint(chainLabel: string): string {
  const cluster = clusterLabel();
  if (isDevnet()) {
    return `当前为 ${cluster}。请仅通过 ${chainLabel} 向此地址充值测试资产；主网资产请勿发往测试网地址。`;
  }
  return `请仅通过 ${chainLabel} 网络向此地址充值；错链资产可能无法找回。`;
}
