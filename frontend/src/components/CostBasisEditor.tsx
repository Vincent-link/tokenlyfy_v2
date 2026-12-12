import { useEffect, useState } from 'react';
import { getCostBasisItems, saveCostBasis, type CostBasisItem } from '../api/portfolio';

export function CostBasisEditor({ onSaved }: { onSaved: () => void }) {
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<CostBasisItem[]>([]);
  const [selected, setSelected] = useState('');
  const [cost, setCost] = useState('');
  const [note, setNote] = useState('');
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const keyFor = (item: CostBasisItem) => `${item.signature}:${item.mint}`;
  const item = items.find((row) => keyFor(row) === selected);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setLoading(true);
    setError('');
    void getCostBasisItems().then((result) => {
      if (cancelled) return;
      setItems(result.items);
      setSelected(result.items[0] ? keyFor(result.items[0]) : '');
    }).catch(() => { if (!cancelled) setError('转入记录加载失败，请关闭后重试。'); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [open]);

  useEffect(() => {
    setCost(item?.cost_usd ?? '');
    setNote(item?.note ?? '');
  }, [item]);

  const save = async (clear = false) => {
    if (!item || saving) return;
    if (!clear && (!cost.trim() || !Number.isFinite(Number(cost)) || Number(cost) < 0)) {
      setError('请输入这笔转入资产的原始总成本（美元）。');
      return;
    }
    setSaving(true);
    setError('');
    try {
      await saveCostBasis({ signature: item.signature, mint: item.mint, cost_usd: clear ? null : cost, note });
      setItems((rows) => rows.map((row) => keyFor(row) === selected
        ? { ...row, cost_usd: clear ? null : cost, note: clear ? '' : note } : row));
      setMessage(clear ? '已清除补录，恢复为成本未知。' : '已保存，正在重新计算盈亏。');
      onSaved();
    } catch {
      setError('保存失败，请检查金额和当前登录状态后重试。');
    } finally { setSaving(false); }
  };

  return <>
    <button type="button" className="portfolio-cost-button" onClick={() => setOpen(true)}>补录转入成本</button>
    {open && <div className="modal-backdrop dark" onClick={() => !saving && setOpen(false)}>
      <div className="modal-card dark portfolio-cost-modal" role="dialog" aria-modal="true" aria-labelledby="cost-basis-title" onClick={(event) => event.stopPropagation()}>
        <h2 id="cost-basis-title">补录转入资产的原始成本</h2>
        <p>填写在原钱包或交易所买入这批资产的总成本。转入当天的市价不代表买入成本；不知道时请保留空缺。</p>
        {loading ? <p role="status">正在加载转入记录…</p> : items.length === 0 ? <p>当前没有可补录的转入记录，请先同步交易明细。</p> : <>
          <label>转入记录
            <select value={selected} disabled={saving} onChange={(event) => { setSelected(event.target.value); setMessage(''); }}>
              {items.map((row) => <option key={keyFor(row)} value={keyFor(row)}>
                {row.time ? new Date(row.time).toLocaleDateString() : '时间未知'} · {row.quantity} {row.symbol} · {row.signature.slice(0, 8)}{row.cost_usd != null ? '（已补录）' : ''}
              </option>)}
            </select>
          </label>
          {item && <a href={`https://solscan.io/tx/${encodeURIComponent(item.signature)}`} target="_blank" rel="noreferrer">核对链上转入记录 ↗</a>}
          <label>这批资产的原始总成本（USD）
            <input type="number" min="0" max="1000000000000000" step="any" value={cost} disabled={saving} onChange={(event) => setCost(event.target.value)} placeholder="例如 100，不是每枚价格" />
          </label>
          <label>成本依据（可选）
            <input value={note} maxLength={500} disabled={saving} onChange={(event) => setNote(event.target.value)} placeholder="例如交易所成交账单、原钱包买入记录" />
          </label>
          <p>补录内容单独保存，可随时修改或清除；不会改变链上交易。零成本仅在你确认依据后填写。</p>
        </>}
        {error && <p role="alert">{error}</p>}
        {message && <p role="status">{message}</p>}
        <div className="modal-actions">
          {item && <button type="button" disabled={loading || saving || !cost.trim()} onClick={() => void save()}>保存并重算</button>}
          {item?.cost_usd != null && <button type="button" disabled={saving} onClick={() => void save(true)}>清除补录</button>}
          <button type="button" disabled={saving} onClick={() => setOpen(false)}>关闭</button>
        </div>
      </div>
    </div>}
  </>;
}
