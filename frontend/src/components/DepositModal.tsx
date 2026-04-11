interface DepositModalProps {
  open: boolean;
  address: string;
  chainLabel: string;
  onClose: () => void;
}

/** 公开展示收款地址二维码（第三方 QR 图床，可换为本地 react-qr-code） */
export function DepositModal({ open, address, chainLabel, onClose }: DepositModalProps) {
  if (!open || !address) return null;

  const qrSrc = `https://api.qrserver.com/v1/create-qr-code/?size=220x220&data=${encodeURIComponent(address)}`;

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(address);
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
        <p className="modal-body subtle">
          请仅向<strong> {chainLabel} </strong>网络从此地址充值；错链资产可能永久丢失。
        </p>
        <div className="deposit-qr">
          <img src={qrSrc} alt="" width={220} height={220} className="deposit-qr-img" />
        </div>
        <code className="deposit-addr">{address}</code>
        <div className="modal-actions">
          <button type="button" className="btn-light" onClick={copy}>
            复制地址
          </button>
          <button type="button" className="ghost" onClick={onClose}>
            关闭
          </button>
        </div>
      </div>
    </div>
  );
}
