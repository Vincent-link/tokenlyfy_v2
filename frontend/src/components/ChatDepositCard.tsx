import { useState } from 'react';
import { depositNetworkHint } from '../lib/depositQr';
import { DepositQrCode } from './DepositQrCode';

/** 对话流内嵌的充值卡片（地址 + 二维码；优先展示当前连接钱包地址） */
export function ChatDepositCard({
  address,
  chainLabel,
  network,
  connectedAddress,
  onCheckAccount,
}: {
  address: string;
  chainLabel: string;
  network: string;
  /** 当前 Phantom 地址；若与服务端缓存不一致则优先用此地址 */
  connectedAddress?: string | null;
  onCheckAccount?: () => void;
}) {
  const serverAddr = address?.trim();
  const liveAddr = connectedAddress?.trim();
  const displayAddr = liveAddr || serverAddr;
  const [copied, setCopied] = useState(false);

  if (!displayAddr) return null;

  const mismatch = Boolean(liveAddr && serverAddr && liveAddr !== serverAddr);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(displayAddr);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      /* ignore */
    }
  };

  return (
    <div className="chat-deposit-card">
      {mismatch && (
        <p className="chat-deposit-warn small">
          检测到钱包已切换，以下二维码已更新为当前连接地址。
        </p>
      )}
      <div className="chat-deposit-qr-wrap">
        <DepositQrCode address={displayAddr} size={200} className="chat-deposit-qr-img" />
      </div>
      <div className="chat-deposit-addr-row">
        <code className="chat-deposit-addr">{displayAddr}</code>
        <button
          type="button"
          className="chat-deposit-copy"
          onClick={() => void copy()}
          aria-label="复制地址"
          title={copied ? '已复制' : '复制地址'}
        >
          {copied ? '✓' : '⧉'}
        </button>
      </div>
      <div className="chat-deposit-network">{network}</div>
      <p className="chat-deposit-hint subtle small">{depositNetworkHint(chainLabel)}</p>
      {onCheckAccount && (
        <button type="button" className="chat-deposit-check-btn" onClick={onCheckAccount}>
          核对账户
        </button>
      )}
    </div>
  );
}
