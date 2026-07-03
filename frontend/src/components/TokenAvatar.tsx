import { useState } from 'react';

export function TokenAvatar({ src, label }: { src?: string | null; label: string }) {
  const [bad, setBad] = useState(false);
  const initial = (label || '?').slice(0, 2).toUpperCase();
  if (!src?.trim() || bad) {
    return (
      <div className="token-avatar token-avatar-fallback" aria-hidden>
        {initial}
      </div>
    );
  }
  return <img className="token-avatar" src={src.trim()} alt="" onError={() => setBad(true)} />;
}
