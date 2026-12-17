import { useState } from 'react';
import { useI18n } from '../i18n/I18nContext';

/** The compact identity stays visible; the exact contract is one click away. */
export function AssetIdentity({ symbol, mint, label }: { symbol: string; mint: string; label?: string }) {
  const { pick } = useI18n();
  const [copyState, setCopyState] = useState<'idle' | 'copied' | 'failed'>('idle');
  return (
    <details className="chat-asset-identity">
      <summary>
        {label && <span>{label} · </span>}{symbol} · Solana · {mint.slice(0, 4)}…{mint.slice(-4)}
      </summary>
      <div className="chat-asset-identity-details">
        <code>{mint}</code>
        <button
          type="button"
          onClick={() => {
            void navigator.clipboard.writeText(mint)
              .then(() => setCopyState('copied'))
              .catch(() => setCopyState('failed'));
          }}
        >
          {copyState === 'copied'
            ? pick('已复制', 'Copied')
            : copyState === 'failed'
              ? pick('复制失败，请手动复制', 'Copy failed — copy manually')
              : pick('复制地址', 'Copy address')}
        </button>
        <a href={`https://solscan.io/token/${encodeURIComponent(mint)}`} target="_blank" rel="noopener noreferrer">
          {pick('查看链上信息 ↗', 'View on Solscan ↗')}
        </a>
      </div>
    </details>
  );
}
