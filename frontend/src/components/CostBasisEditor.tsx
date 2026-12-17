import { useEffect, useRef, useState } from 'react';
import { type CostBasisItem } from '../api/portfolio';
import { useCostBasisQuery, useSaveCostBasisMutation } from '../hooks/queries/usePortfolioQueries';
import { formatNumberLocale } from '../i18n';
import { useI18n } from '../i18n/I18nContext';
import styles from './CostBasisEditor.module.css';

const EMPTY_ITEMS: CostBasisItem[] = [];
const keyFor = (item: CostBasisItem) => `${item.signature}:${item.mint}`;

export function CostBasisEditor({ onSaved }: { onSaved: () => void }) {
  const { locale, pick } = useI18n();
  const numLocale = formatNumberLocale(locale);
  const [open, setOpen] = useState(false);
  const [selected, setSelected] = useState('');
  const [cost, setCost] = useState('');
  const [note, setNote] = useState('');
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const wasOpenRef = useRef(false);

  const costBasisQuery = useCostBasisQuery(open);
  const saveMutation = useSaveCostBasisMutation();
  const items = costBasisQuery.data ?? EMPTY_ITEMS;
  const loading = costBasisQuery.isLoading || (costBasisQuery.isFetching && items.length === 0);
  const saving = saveMutation.isPending;

  useEffect(() => {
    if (open) {
      wasOpenRef.current = true;
      const onKeyDown = (event: KeyboardEvent) => {
        if (event.key === 'Escape' && !saving) setOpen(false);
      };
      window.addEventListener('keydown', onKeyDown);
      return () => window.removeEventListener('keydown', onKeyDown);
    }
    if (wasOpenRef.current) {
      wasOpenRef.current = false;
      triggerRef.current?.focus();
    }
    return undefined;
  }, [open, saving]);

  useEffect(() => {
    if (!open) return;
    setError('');
    setMessage('');
  }, [open]);

  useEffect(() => {
    if (!open) return;
    setSelected((prev) => {
      if (prev && items.some((row) => keyFor(row) === prev)) {
        return prev;
      }
      return items[0] ? keyFor(items[0]) : '';
    });
  }, [open, items]);

  const item = items.find((row) => keyFor(row) === selected);

  useEffect(() => {
    setCost(item?.cost_usd ?? '');
    setNote(item?.note ?? '');
  }, [item]);

  const displayError =
    error ||
    (costBasisQuery.isError
      ? pick('转入记录加载失败，请关闭后重试。', 'Failed to load inbound transfers. Close and retry.')
      : '');

  const save = async (clear = false) => {
    if (!item || saving) return;
    if (!clear && (!cost.trim() || !Number.isFinite(Number(cost)) || Number(cost) < 0)) {
      setError(pick('请输入这笔转入资产的原始总成本（美元）。', 'Enter the total original cost basis in USD.'));
      return;
    }
    setError('');
    try {
      await saveMutation.mutateAsync({
        signature: item.signature,
        mint: item.mint,
        cost_usd: clear ? null : cost,
        note,
      });
      setMessage(
        clear
          ? pick('已清除补录，恢复为成本未知。', 'Cleared manual cost basis — restored to unknown.')
          : pick('已保存，正在重新计算盈亏。', 'Saved — recalculating PnL.'),
      );
      onSaved();
    } catch {
      setError(pick('保存失败，请检查金额和当前登录状态后重试。', 'Failed to save. Check the amount and sign-in session.'));
    }
  };

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        className={styles.triggerButton}
        onClick={() => setOpen(true)}
      >
        {pick('补录转入成本', 'Edit Transfer Cost Basis')}
      </button>
      {open && (
        <div className="modal-backdrop dark" onClick={() => !saving && setOpen(false)}>
          <div
            className={`modal-card dark ${styles.modal}`}
            role="dialog"
            aria-modal="true"
            aria-labelledby="cost-basis-title"
            onClick={(event) => event.stopPropagation()}
          >
            <h2 id="cost-basis-title">{pick('补录转入资产的原始成本', 'Enter Original Cost Basis for Transfers')}</h2>
            <p>
              {pick(
                '填写在原钱包或交易所买入这批资产的总成本。转入当天的市价不代表买入成本；不知道时请保留空缺。',
                'Enter the total original purchase cost from your source wallet or exchange. Market price at transfer time is not your cost basis; leave blank if unknown.',
              )}
            </p>
            {loading ? (
              <p role="status">{pick('正在加载转入记录…', 'Loading inbound transfers…')}</p>
            ) : items.length === 0 ? (
              <p>
                {pick(
                  '当前没有可补录的转入记录，请先同步交易明细。',
                  'No inbound transfers available to edit. Sync activity history first.',
                )}
              </p>
            ) : (
              <>
                <label>
                  {pick('转入记录', 'Inbound Transfer')}
                  <select value={selected} disabled={saving} onChange={(event) => { setSelected(event.target.value); setMessage(''); }}>
                    {items.map((row) => (
                      <option key={keyFor(row)} value={keyFor(row)}>
                        {row.time ? new Date(row.time).toLocaleDateString(numLocale) : pick('时间未知', 'Unknown date')} · {row.quantity} {row.symbol} · {row.signature.slice(0, 8)}
                        {row.cost_usd != null ? pick('（已补录）', ' (Recorded)') : ''}
                      </option>
                    ))}
                  </select>
                </label>
                {item && (
                  <a href={`https://solscan.io/tx/${encodeURIComponent(item.signature)}`} target="_blank" rel="noreferrer">
                    {pick('核对链上转入记录 ↗', 'Verify transfer on Solscan ↗')}
                  </a>
                )}
                <label>
                  {pick('这批资产的原始总成本（USD）', 'Total Original Cost (USD)')}
                  <input
                    type="number"
                    min="0"
                    max="1000000000000000"
                    step="any"
                    value={cost}
                    disabled={saving}
                    onChange={(event) => setCost(event.target.value)}
                    placeholder={pick('例如 100，不是每枚价格', 'e.g. 100 (total cost, not unit price)')}
                  />
                </label>
                <label>
                  {pick('成本依据（可选）', 'Cost Note (Optional)')}
                  <input
                    value={note}
                    maxLength={500}
                    disabled={saving}
                    onChange={(event) => setNote(event.target.value)}
                    placeholder={pick('例如交易所成交账单、原钱包买入记录', 'e.g. exchange fill receipt or original wallet buy')}
                  />
                </label>
                <p>
                  {pick(
                    '补录内容单独保存，可随时修改或清除；不会改变链上交易。零成本仅在你确认依据后填写。',
                    'Entries are stored separately and can be edited or cleared anytime without altering on-chain history.',
                  )}
                </p>
              </>
            )}
            {displayError && <p role="alert">{displayError}</p>}
            {message && <p role="status">{message}</p>}
            <div className="modal-actions">
              {item && (
                <button type="button" disabled={loading || saving || !cost.trim()} onClick={() => void save()}>
                  {pick('保存并重算', 'Save & Recalculate')}
                </button>
              )}
              {item?.cost_usd != null && (
                <button type="button" disabled={saving} onClick={() => void save(true)}>
                  {pick('清除补录', 'Clear Entry')}
                </button>
              )}
              <button type="button" disabled={saving} onClick={() => setOpen(false)}>
                {pick('关闭', 'Close')}
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
