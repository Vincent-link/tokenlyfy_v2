import { useEffect, useRef, useState } from 'react';
import { useI18n } from '../i18n/I18nContext';
import { DepositQrCode } from './DepositQrCode';

interface DepositModalProps {
  open: boolean;
  address: string;
  chainLabel: string;
  onClose: () => void;
}

/** 本地 SVG 渲染收款地址二维码，避免将钱包地址发送到第三方图床 */
export function DepositModal({ open, address, chainLabel, onClose }: DepositModalProps) {
  const { pick } = useI18n();
  const [copied, setCopied] = useState(false);
  const titleId = 'deposit-modal-title';
  const copyTimerRef = useRef<number | null>(null);
  const active = Boolean(open && address);

  useEffect(() => {
    if (!active) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        onClose();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [active, onClose]);

  useEffect(() => () => {
    if (copyTimerRef.current !== null) {
      window.clearTimeout(copyTimerRef.current);
    }
  }, []);

  if (!active) return null;

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(address);
      setCopied(true);
      if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
      copyTimerRef.current = window.setTimeout(() => {
        setCopied(false);
        copyTimerRef.current = null;
      }, 1800);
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
        aria-labelledby={titleId}
        onClick={(e) => e.stopPropagation()}
      >
        <h2 id={titleId} className="modal-title">{pick('充值 / 收款地址', 'Deposit / Receive Address')}</h2>
        <p className="modal-body subtle">
          {pick(
            <>请仅通过<strong> {chainLabel} </strong>网络向此地址充值；错链资产可能永久丢失。</>,
            <>Only deposit via the <strong>{chainLabel}</strong> network. Assets sent on the wrong chain may be permanently lost.</>,
          )}
        </p>
        <div className="deposit-qr">
          <DepositQrCode address={address} size={220} className="deposit-qr-img" />
        </div>
        <code className="deposit-addr">{address}</code>
        <div className="modal-actions">
          <button type="button" className="btn-light" onClick={copy}>
            {copied ? pick('已复制地址', 'Address Copied') : pick('复制地址', 'Copy Address')}
          </button>
          <button type="button" className="ghost" onClick={onClose}>
            {pick('关闭', 'Close')}
          </button>
        </div>
      </div>
    </div>
  );
}
