import { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import {
  announceAlertsChanged,
  createPriceAlert,
  deletePriceAlert,
  enablePriceAlertPush,
  type PriceAlert,
  type PriceAlertDraft,
} from '../api/alerts';
import { ALERTS_QUERY_KEY } from '../hooks/queries/usePriceAlertsQuery';

export function ChatPriceAlertCard({ draft }: { draft: PriceAlertDraft }) {
  const queryClient = useQueryClient();
  const [alert, setAlert] = useState<PriceAlert | null>(null);
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState('');
  const directionLabel = draft.direction === 'below' ? '跌破' : '涨破';

  const enable = async () => {
    setLoading(true);
    setMessage('');
    try {
      const result = await createPriceAlert(draft);
      setAlert(result.alert);
      setMessage(result.existing
        ? '相同提醒已经在监控中。'
        : '提醒已启用；连续两次命中后，会出现在右上角通知中心。');
      void queryClient.invalidateQueries({ queryKey: ALERTS_QUERY_KEY });
      announceAlertsChanged();
    } catch (error) {
      setMessage(String(error));
    } finally {
      setLoading(false);
    }
  };

  const cancel = async () => {
    if (!alert) return;
    setLoading(true);
    try {
      const result = await deletePriceAlert(alert.id);
      setAlert(result.alert);
      setMessage('提醒已取消。');
      void queryClient.invalidateQueries({ queryKey: ALERTS_QUERY_KEY });
      announceAlertsChanged();
    } catch (error) {
      setMessage(String(error));
    } finally {
      setLoading(false);
    }
  };

  const enablePush = async () => {
    setLoading(true);
    try {
      await enablePriceAlertPush();
      setMessage('浏览器后台通知已开启。');
    } catch (error) {
      setMessage(String(error));
    } finally {
      setLoading(false);
    }
  };

  return (
    <section className="chat-alert-card" aria-label="价格提醒确认">
      <div className="chat-alert-card-kicker">价格提醒 · 一次性</div>
      <div className="chat-alert-card-title">
        {draft.symbol} {directionLabel} ${draft.threshold_usd.toLocaleString()}
      </div>
      <dl className="chat-alert-card-details">
        <div><dt>网络</dt><dd>Solana</dd></div>
        <div><dt>代币 mint</dt><dd title={draft.mint}>{draft.mint.slice(0, 6)}…{draft.mint.slice(-6)}</dd></div>
        <div><dt>触发规则</dt><dd>连续 2 次价格采样满足条件</dd></div>
        <div><dt>有效期</dt><dd>30 天或首次触发</dd></div>
      </dl>
      <p className="chat-alert-card-note">只发送提醒，不会自动买卖，也不会请求钱包签名。</p>
      <div className="chat-alert-card-actions">
        {!alert ? (
          <button type="button" className="btn-primary" disabled={loading} onClick={() => void enable()}>
            {loading ? '正在启用…' : '启用提醒'}
          </button>
        ) : alert.status === 'active' ? (
          <>
            <button type="button" className="btn-primary" disabled={loading} onClick={() => void enablePush()}>
              开启浏览器通知
            </button>
            <button type="button" className="btn-secondary" disabled={loading} onClick={() => void cancel()}>
              取消提醒
            </button>
          </>
        ) : (
          <span className="chat-alert-status">状态：{alert.status}</span>
        )}
      </div>
      {message && <div className="chat-alert-card-message" role="status">{message}</div>}
    </section>
  );
}
