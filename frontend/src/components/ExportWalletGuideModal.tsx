import { useEffect } from 'react';
import { useI18n } from '../i18n/I18nContext';

interface ExportWalletGuideModalProps {
  open: boolean;
  address: string;
  exporting: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}

/** 导出私钥前提示窗：明确区分公开收款地址与 Privy 底部 Copy key 真私钥按钮，避免误复制 */
export function ExportWalletGuideModal({
  open,
  address,
  exporting,
  onCancel,
  onConfirm,
}: ExportWalletGuideModalProps) {
  const { pick } = useI18n();
  const titleId = 'export-guide-modal-title';
  const active = Boolean(open && address);

  useEffect(() => {
    if (!active) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !exporting) {
        event.preventDefault();
        onCancel();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [active, exporting, onCancel]);

  if (!active) return null;

  return (
    <div
      className="modal-backdrop dark"
      role="presentation"
      onClick={() => {
        if (!exporting) onCancel();
      }}
    >
      <div
        className="modal-card dark export-guide-card"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onClick={(e) => e.stopPropagation()}
      >
        <h2 id={titleId} className="modal-title">
          {pick('导出 Solana 私钥', 'Export Solana Private Key')}
        </h2>

        <div className="export-guide-addr-box">
          <span className="export-guide-addr-label">
            {pick('当前公开地址（仅用于收款，不是私钥）', 'Public Address (for receiving only — NOT your private key)')}
          </span>
          <code className="deposit-addr export-guide-addr">{address}</code>
        </div>

        <ol className="export-guide-list">
          <li className="export-guide-item">
            <span className="export-guide-num">1</span>
            <span>
              {pick(
                <>
                  <strong>认准底部 <code>Copy key</code> 按钮</strong>：下一步 Privy 窗口中，上方 <code>Your wallet</code> 旁的 <code>Copy</code> 复制的仍是<strong>公开地址</strong>；请等待 2–3 秒，点击最下方灰转亮后的 <code>Copy key</code> 复制 <strong>87–88 位真私钥</strong>。
                </>,
                <>
                  <strong>Click bottom <code>Copy key</code></strong>: In Privy&apos;s popup, the top <code>Copy</code> button next to <code>Your wallet</code> only copies your public address. Wait 2–3 seconds for the bottom button to finish loading, then click <code>Copy key</code> to copy your 87–88 char private key.
                </>,
              )}
            </span>
          </li>
          <li className="export-guide-item">
            <span className="export-guide-num">2</span>
            <span>
              {pick(
                <>
                  <strong>导入 Phantom / Backpack</strong>：在 Phantom 中选择「添加 / 连接钱包 → 导入私钥 → Solana」粘贴即可，导入后地址仍为同一地址。
                </>,
                <>
                  <strong>Import to Phantom / Backpack</strong>: Choose &ldquo;Add / Connect Wallet → Import Private Key → Solana&rdquo; and paste it; the resulting address will match the public address above.
                </>,
              )}
            </span>
          </li>
          <li className="export-guide-item is-warn">
            <span className="export-guide-num">!</span>
            <span>
              {pick(
                <>
                  <strong>切勿泄露私钥</strong>：拥有私钥即可直接转走钱包全部资产，请勿发送给任何人或粘贴到聊天框与陌生网站。
                </>,
                <>
                  <strong>Never share your private key</strong>: Anyone with this key has full control of your funds. Never paste it into chats or untrusted sites.
                </>,
              )}
            </span>
          </li>
        </ol>

        <div className="modal-actions">
          <button type="button" className="btn-light" disabled={exporting} onClick={onConfirm}>
            {exporting
              ? pick('正在打开 Privy 安全导出…', 'Opening Privy export…')
              : pick('我已了解，打开 Privy 安全导出', 'I Understand — Open Secure Export')}
          </button>
          <button type="button" className="ghost" disabled={exporting} onClick={onCancel}>
            {pick('取消', 'Cancel')}
          </button>
        </div>
      </div>
    </div>
  );
}
