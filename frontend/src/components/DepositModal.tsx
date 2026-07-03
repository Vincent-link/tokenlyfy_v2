import { useState } from 'react';
import { depositNetworkHint } from '../lib/depositQr';
import { DepositQrCode } from './DepositQrCode';

interface DepositModalProps {
  open: boolean;
  address: string;
  chainLabel: string;
  network?: string;
  onClose: () => void;
}

export function DepositModal({ open, address, chainLabel, network, onClose }: DepositModalProps) {
  const [copied, setCopied] = useState(false);

  if (!open || !address?.trim()) return null;

  const displayAddr = address.trim();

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
    <div className="modal-backdrop dark" role="presentation" onClick={onClose}>
      <div
        className="modal-card dark"
        role="dialog"
        aria-modal="true"
        onClick={(e) => e.stopPropagation()}
      >
        <h2 className="modal-title">充值 / 收款地址</h2>
        <p className="modal-body subtle">{depositNetworkHint(chainLabel)}</p>
        <div className="deposit-qr">
          <DepositQrCode address={displayAddr} size={220} className="deposit-qr-img" />
        </div>
        {network && <div className="chat-deposit-network">{network}</div>}
        <code className="deposit-addr">{displayAddr}</code>
        <div className="modal-actions">
          <button type="button" className="btn-light" onClick={() => void copy()}>
            {copied ? '已复制' : '复制地址'}
          </button>
          <button type="button" className="ghost" onClick={onClose}>
            关闭
          </button>
        </div>
      </div>
    </div>
  );
}
