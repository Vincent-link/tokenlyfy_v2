import { useState } from 'react';
import { DepositQrCode } from './DepositQrCode';

/** 对话流内嵌的充值卡片（与 DepositModal 数据源一致：地址 + 本地二维码） */
export function ChatDepositCard({
  address,
  chainLabel,
  network,
  onCheckAccount,
}: {
  address: string;
  chainLabel: string;
  network: string;
  onCheckAccount?: () => void;
}) {
  const [copied, setCopied] = useState(false);
  if (!address?.trim()) return null;

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(address.trim());
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      /* ignore */
    }
  };

  return (
    <div className="chat-deposit-card">
      <div className="chat-deposit-qr-wrap">
        <DepositQrCode address={address} size={200} className="chat-deposit-qr-img" />
      </div>
      <div className="chat-deposit-addr-row">
        <code className="chat-deposit-addr">{address}</code>
        <button
          type="button"
          className="chat-deposit-copy"
          onClick={copy}
          aria-label={copied ? '已复制地址' : '复制地址'}
          title={copied ? '已复制' : '复制地址'}
        >
          {copied ? '✓' : '⧉'}
        </button>
      </div>
      <div className="chat-deposit-network">{network}</div>
      <p className="chat-deposit-hint subtle small">
        请仅通过 <strong>{chainLabel}</strong> 网络向此地址充值；错链资产可能无法找回。
      </p>
      {onCheckAccount && (
        <button type="button" className="chat-deposit-check-btn" onClick={onCheckAccount}>
          核对账户
        </button>
      )}
    </div>
  );
}
