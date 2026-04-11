/** 对话流内嵌的充值卡片（与 DepositModal 数据源一致：地址 + 二维码） */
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
  if (!address?.trim()) return null;

  const qrSrc = `https://api.qrserver.com/v1/create-qr-code/?size=200x200&data=${encodeURIComponent(address.trim())}`;

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(address.trim());
    } catch {
      /* ignore */
    }
  };

  return (
    <div className="chat-deposit-card">
      <div className="chat-deposit-qr-wrap">
        <img src={qrSrc} alt="" width={200} height={200} className="chat-deposit-qr-img" />
      </div>
      <div className="chat-deposit-addr-row">
        <code className="chat-deposit-addr">{address}</code>
        <button type="button" className="chat-deposit-copy" onClick={copy} aria-label="复制地址">
          ⧉
        </button>
      </div>
      <div className="chat-deposit-network">{network}</div>
      <p className="chat-deposit-hint subtle small">
        请仅向 <strong>{chainLabel}</strong> 网络向此地址充值；错链资产可能无法找回。
      </p>
      {onCheckAccount && (
        <button type="button" className="chat-deposit-check-btn" onClick={onCheckAccount}>
          核对账户
        </button>
      )}
    </div>
  );
}
