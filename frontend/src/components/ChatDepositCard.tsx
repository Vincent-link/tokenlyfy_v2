import { useState } from 'react';
import { useI18n } from '../i18n/I18nContext';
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
  const { pick } = useI18n();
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
          aria-label={copied ? pick('已复制地址', 'Address copied') : pick('复制地址', 'Copy address')}
          title={copied ? pick('已复制', 'Copied') : pick('复制地址', 'Copy address')}
        >
          {copied ? '✓' : '⧉'}
        </button>
      </div>
      <div className="chat-deposit-network">{network}</div>
      <p className="chat-deposit-hint subtle small">
        {pick(
          <>请仅通过 <strong>{chainLabel}</strong> 网络向此地址充值；错链资产可能无法找回。</>,
          <>Only deposit to this address via the <strong>{chainLabel}</strong> network. Assets sent on the wrong chain may be permanently lost.</>,
        )}
      </p>
      {onCheckAccount && (
        <button type="button" className="chat-deposit-check-btn" onClick={onCheckAccount}>
          {pick('核对账户', 'View Portfolio')}
        </button>
      )}
    </div>
  );
}
