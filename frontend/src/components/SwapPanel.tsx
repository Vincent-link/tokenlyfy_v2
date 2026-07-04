import { useState } from 'react';

interface SwapPanelProps {
  defaultFrom?: string;
  defaultTo?: string;
}

export function SwapPanel({ defaultFrom = 'SOL', defaultTo = 'USDC' }: SwapPanelProps) {
  const [from, setFrom] = useState(defaultFrom);
  const [to, setTo] = useState(defaultTo);

  const openJupiter = () => {
    window.open(`https://jup.ag/swap/${from}-${to}`, '_blank', 'noopener,noreferrer');
  };

  return (
    <div className="swap-card">
      <div className="swap-card-title">兑换</div>
      <p className="swap-hint">跳转 Jupiter 兑换，请在 Phantom 内自行确认滑点与路由。</p>
      <label className="swap-field">
        <span>从</span>
        <input value={from} onChange={(e) => setFrom(e.target.value.toUpperCase())} placeholder="SOL" />
      </label>
      <div className="swap-arrow" aria-hidden>
        ↓
      </div>
      <label className="swap-field">
        <span>到</span>
        <input value={to} onChange={(e) => setTo(e.target.value.toUpperCase())} placeholder="USDC" />
      </label>
      <button type="button" className="swap-submit" onClick={openJupiter}>
        在 Jupiter 打开兑换
      </button>
    </div>
  );
}
