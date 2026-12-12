import { useState } from 'react';

/** The compact identity stays visible; the exact contract is one click away. */
export function AssetIdentity({ symbol, mint, label }: { symbol: string; mint: string; label?: string }) {
  const [copyState, setCopyState] = useState('复制地址');
  return (
    <details className="chat-asset-identity">
      <summary>
        {label && <span>{label} · </span>}{symbol} · Solana · {mint.slice(0, 4)}…{mint.slice(-4)}
      </summary>
      <div className="chat-asset-identity-details">
        <code>{mint}</code>
        <button type="button" onClick={() => {
          void navigator.clipboard.writeText(mint)
            .then(() => setCopyState('已复制'))
            .catch(() => setCopyState('复制失败，请手动复制'));
        }}>{copyState}</button>
        <a href={`https://solscan.io/token/${encodeURIComponent(mint)}`} target="_blank" rel="noopener noreferrer">查看链上信息 ↗</a>
      </div>
    </details>
  );
}
