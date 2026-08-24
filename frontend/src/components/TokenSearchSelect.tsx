import { useEffect, useRef, useState } from 'react';
import { searchTokens, type TokenInfo } from '../api/swap';

/** Arena token selector backed by Jupiter Tokens V2 + deterministic risk metadata. */
export function TokenSearchSelect({
  value,
  onChange,
  disabled,
  label,
}: {
  value: TokenInfo;
  onChange: (token: TokenInfo) => void;
  disabled?: boolean;
  label: string;
}) {
  const [query, setQuery] = useState('');
  const [open, setOpen] = useState(false);
  const [options, setOptions] = useState<TokenInfo[]>([]);
  const [loading, setLoading] = useState(false);
  const wrapRef = useRef<HTMLDivElement>(null);
  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    const onDoc = (e: MouseEvent) => {
      if (!wrapRef.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', onDoc);
    return () => document.removeEventListener('mousedown', onDoc);
  }, []);

  useEffect(() => {
    if (!open) return;
    if (timerRef.current) window.clearTimeout(timerRef.current);
    timerRef.current = window.setTimeout(() => {
      setLoading(true);
      searchTokens(query.trim(), 20)
        .then((r) => setOptions(r.ok ? r.tokens || [] : []))
        .catch(() => setOptions([]))
        .finally(() => setLoading(false));
    }, 220);
    return () => {
      if (timerRef.current) window.clearTimeout(timerRef.current);
    };
  }, [query, open]);

  return (
    <div className="token-search-select" ref={wrapRef}>
      <span className="token-search-label">{label}</span>
      <button
        type="button"
        className="token-search-trigger"
        disabled={disabled}
        onClick={() => {
          setOpen((v) => !v);
          setQuery('');
        }}
      >
        <span className="token-search-symbol">{value.symbol}</span>
        <span className="token-search-name">{value.name}</span>
      </button>
      {open && (
        <div className="token-search-dropdown">
          <input
            autoFocus
            className="token-search-input"
            placeholder="搜索 symbol / 名称 / mint"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <ul className="token-search-list">
            {loading && <li className="token-search-empty">搜索中…</li>}
            {!loading && options.length === 0 && <li className="token-search-empty">无匹配</li>}
            {!loading &&
              options.map((t) => (
                <li key={t.mint}>
                  <button
                    type="button"
                    className="token-search-option"
                    onClick={() => {
                      onChange(t);
                      setOpen(false);
                    }}
                  >
                    <span className="token-search-symbol">{t.symbol}</span>
                    <span className="token-search-name">{t.name}</span>
                  </button>
                </li>
              ))}
          </ul>
        </div>
      )}
    </div>
  );
}
