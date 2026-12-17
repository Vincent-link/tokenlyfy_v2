import { useEffect, useState } from 'react';

export interface CompareCandidateItem {
  symbol: string;
  name: string;
  mint: string;
  logo_uri?: string;
}

export const TOKEN_2022_PROGRAM = 'TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb';

export function changeTone(value: number | null): 'is-up' | 'is-down' | 'is-flat' {
  if (value === null || Math.abs(value) < 0.005) return 'is-flat';
  return value > 0 ? 'is-up' : 'is-down';
}

export function DiscoveryTokenIcon({
  src,
  symbol,
  size,
  fallbackClassName,
}: {
  src?: string;
  symbol?: string;
  size: number;
  fallbackClassName: string;
}) {
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setFailed(false);
  }, [src]);

  if (!src || failed) {
    return (
      <span className={fallbackClassName} aria-hidden="true">
        {(symbol || '?').slice(0, 1).toUpperCase()}
      </span>
    );
  }

  return (
    <img
      src={src}
      alt=""
      width={size}
      height={size}
      onError={() => setFailed(true)}
    />
  );
}
