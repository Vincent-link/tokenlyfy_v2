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
import { useI18n } from '../i18n/I18nContext';

export function ChatPriceAlertCard({ draft }: { draft: PriceAlertDraft }) {
  const { pick } = useI18n();
  const queryClient = useQueryClient();
  const [alert, setAlert] = useState<PriceAlert | null>(null);
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState('');
  const directionLabel = draft.direction === 'below' ? pick('跌破', 'drops below') : pick('涨破', 'rises above');

  const enable = async () => {
    setLoading(true);
    setMessage('');
    try {
      const result = await createPriceAlert(draft);
      setAlert(result.alert);
      setMessage(
        result.existing
          ? pick('相同提醒已经在监控中。', 'An identical alert is already active.')
          : pick(
              '提醒已启用；连续两次命中后，会出现在右上角通知中心。',
              'Alert enabled — it will appear in the top-right notification center after 2 consecutive hits.',
            ),
      );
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
      setMessage(pick('提醒已取消。', 'Alert cancelled.'));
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
      setMessage(pick('浏览器后台通知已开启。', 'Browser push notifications enabled.'));
    } catch (error) {
      setMessage(String(error));
    } finally {
      setLoading(false);
    }
  };

  return (
    <section className="chat-alert-card" aria-label={pick('价格提醒确认', 'Confirm price alert')}>
      <div className="chat-alert-card-kicker">{pick('价格提醒 · 一次性', 'Price Alert · One-time')}</div>
      <div className="chat-alert-card-title">
        {draft.symbol} {directionLabel} ${draft.threshold_usd.toLocaleString()}
      </div>
      <dl className="chat-alert-card-details">
        <div><dt>{pick('网络', 'Network')}</dt><dd>Solana</dd></div>
        <div><dt>{pick('代币 mint', 'Token Mint')}</dt><dd title={draft.mint}>{draft.mint.slice(0, 6)}…{draft.mint.slice(-6)}</dd></div>
        <div><dt>{pick('触发规则', 'Trigger Rule')}</dt><dd>{pick('连续 2 次价格采样满足条件', '2 consecutive matching samples')}</dd></div>
        <div><dt>{pick('有效期', 'Expiry')}</dt><dd>{pick('30 天或首次触发', '30 days or first trigger')}</dd></div>
      </dl>
      <p className="chat-alert-card-note">
        {pick(
          '只发送提醒，不会自动买卖，也不会请求钱包签名。',
          'Notifications only — never trades automatically and requires no wallet signature.',
        )}
      </p>
      <div className="chat-alert-card-actions">
        {!alert ? (
          <button type="button" className="btn-primary" disabled={loading} onClick={() => void enable()}>
            {loading ? pick('正在启用…', 'Enabling…') : pick('启用提醒', 'Enable Alert')}
          </button>
        ) : alert.status === 'active' ? (
          <>
            <button type="button" className="btn-primary" disabled={loading} onClick={() => void enablePush()}>
              {pick('开启浏览器通知', 'Enable Browser Push')}
            </button>
            <button type="button" className="btn-secondary" disabled={loading} onClick={() => void cancel()}>
              {pick('取消提醒', 'Cancel Alert')}
            </button>
          </>
        ) : (
          <span className="chat-alert-status">{pick(`状态：${alert.status}`, `Status: ${alert.status}`)}</span>
        )}
      </div>
      {message && <div className="chat-alert-card-message" role="status">{message}</div>}
    </section>
  );
}
