import { useEffect, useRef, useState } from 'react';
import { postTradeStatus, type ChatTradeStatusPayload } from '../api/chat';
import { getJupiterIntent, reconcileJupiterIntent } from '../api/swap';
import { isUnresolvedSwapStatus, recoverSwapTradeStatus } from '../lib/swapRecovery';
import { mergeTradeStatus, sameTradeStatus } from '../lib/chatTradeLifecycle';
import { startSwapStatusPolling } from '../lib/swapStatusPolling';

const STATUS_LABEL: Record<ChatTradeStatusPayload['status'], string> = {
  pending: '进行中', success: '链上已确认', failed: '失败',
};

export function ChatTradeStatusCard({ status, sessionId, autoRecover = false, onStatusChange, onRecoveredSuccess }: {
  status: ChatTradeStatusPayload;
  sessionId?: string;
  autoRecover?: boolean;
  onStatusChange?: (status: ChatTradeStatusPayload) => void;
  onRecoveredSuccess?: (status: ChatTradeStatusPayload) => void;
}) {
  const [checking, setChecking] = useState(false);
  const [recoveryError, setRecoveryError] = useState<string | null>(null);
  const [currentStatus, setCurrentStatus] = useState(status);
  const [lastChecked, setLastChecked] = useState<number | null>(null);
  const [waitingSince] = useState(() => Date.now());
  const activeRef = useRef<AbortController | null>(null);
  const callbacksRef = useRef({ onStatusChange, onRecoveredSuccess });
  callbacksRef.current = { onStatusChange, onRecoveredSuccess };
  const currentRef = useRef(currentStatus);
  currentRef.current = mergeTradeStatus(currentStatus, status);

  useEffect(() => {
    setCurrentStatus((previous) => mergeTradeStatus(previous, status));
    if (!isUnresolvedSwapStatus(status)) {
      activeRef.current?.abort();
      activeRef.current = null;
      setChecking(false);
    }
  }, [status]);
  useEffect(() => () => {
    activeRef.current?.abort();
    activeRef.current = null;
  }, [status.request_id, sessionId]);

  const queryOriginalTransaction = async () => {
    const previous = currentRef.current;
    if (!previous.request_id || !isUnresolvedSwapStatus(previous)) return false;
    if (activeRef.current) return true;
    const controller = new AbortController();
    activeRef.current = controller;
    const timer = window.setTimeout(() => controller.abort(), 12_000);
    setChecking(true);
    setRecoveryError(null);
    try {
      const recovered = await recoverSwapTradeStatus(previous, {
        getIntent: (id) => getJupiterIntent(id, { signal: controller.signal }),
        reconcileIntent: (id) => reconcileJupiterIntent(id, { signal: controller.signal }),
      });
      if (controller.signal.aborted) return isUnresolvedSwapStatus(currentRef.current);
      const next = mergeTradeStatus(currentRef.current, recovered);
      const changed = !sameTradeStatus(currentRef.current, next);
      currentRef.current = next;
      setCurrentStatus(next);
      setLastChecked(Date.now());
      if (changed) callbacksRef.current.onStatusChange?.(next);
      if (changed && next.status === 'success') callbacksRef.current.onRecoveredSuccess?.(next);
      if (changed && sessionId) {
        void postTradeStatus({
          sessionId, status: next.status, requestId: next.request_id || undefined,
          amount: next.amount, inputSymbol: next.input_symbol, outputSymbol: next.output_symbol,
          signature: next.signature || undefined, errorCode: next.error_code || undefined, stage: next.stage,
        }).catch(() => undefined);
      }
    } catch {
      if (activeRef.current === controller) {
        setRecoveryError('暂时无法连接状态查询服务，正在自动重试；当前无法判断成交结果，请勿重复提交。');
      }
    } finally {
      window.clearTimeout(timer);
      if (activeRef.current === controller) {
        activeRef.current = null;
        setChecking(false);
      }
    }
    return isUnresolvedSwapStatus(currentRef.current);
  };

  const queryRef = useRef(queryOriginalTransaction);
  queryRef.current = queryOriginalTransaction;
  const unresolved = isUnresolvedSwapStatus(currentStatus);
  const shouldPoll = unresolved && Boolean(currentStatus.request_id) && (
    autoRecover || ['submit', 'confirm', 'reconcile'].includes(currentStatus.stage || '')
    || currentStatus.error_code === 'EXECUTION_STATUS_UNKNOWN'
  );
  useEffect(() => {
    if (!shouldPoll) return;
    return startSwapStatusPolling(() => queryRef.current(), autoRecover ? 0 : 3_000);
  }, [shouldPoll, autoRecover, status.request_id, sessionId]);

  const reconciling = unresolved && (currentStatus.stage === 'reconcile' || currentStatus.error_code === 'EXECUTION_STATUS_UNKNOWN');
  const startedAt = Date.parse(currentStatus.started_at || '');
  const nowRef = lastChecked ?? waitingSince;
  const delayed = nowRef - (Number.isFinite(startedAt) ? startedAt : waitingSince) >= 90_000;
  const pair = currentStatus.amount && currentStatus.input_symbol && currentStatus.output_symbol
    ? `${currentStatus.amount} ${currentStatus.input_symbol} → ${currentStatus.output_symbol}`
    : currentStatus.input_symbol && currentStatus.output_symbol
      ? `${currentStatus.input_symbol} → ${currentStatus.output_symbol}` : null;
  const explorer = currentStatus.signature ? `https://solscan.io/tx/${currentStatus.signature}` : null;

  return (
    <div className={`chat-trade-status-card status-${unresolved ? 'pending' : currentStatus.status}`} role="status" aria-live="polite">
      <div className="chat-trade-status-title">兑换状态 · {reconciling ? '正在核对链上结果' : currentStatus.error_code === 'TRANSACTION_EXPIRED' ? '未成交 · 交易已过期' : currentStatus.error_code === 'ORDER_EXPIRED' ? '已过期' : STATUS_LABEL[currentStatus.status]}</div>
      {pair && <p className="chat-trade-status-summary">{pair}</p>}
      {unresolved && (
        <p className="chat-trade-status-hint subtle small">
          {reconciling ? delayed
            ? '等待时间较长，正在自动检查原交易是否成交或已过期；有结果后会在这里更新。请勿重复提交。'
            : '正在自动查询这笔交易。确认成交或过期后会立即更新结果，无需重复点击。'
            : currentStatus.stage === 'prepare' ? currentStatus.error || '正在准备交易，尚未请求钱包签名。'
              : '请检查当前 Solana 钱包；如已签名或刚恢复页面，可查询原交易状态。'}
        </p>
      )}
      {shouldPoll && <p className="chat-trade-status-hint subtle small">
        {checking ? '正在核对链上记录…' : lastChecked ? `最近核对：${new Date(lastChecked).toLocaleTimeString()} · 将自动继续查询` : '已开启自动查询'}
      </p>}
      {currentStatus.status === 'pending' && !unresolved && (
        <p className="chat-trade-status-hint subtle small">准备已中断，尚未请求签名，可以重新报价。</p>
      )}
      {!unresolved && currentStatus.status === 'failed' && currentStatus.error && (
        <p className="chat-trade-status-error">{currentStatus.error}</p>
      )}
      {unresolved && currentStatus.request_id && (
        <button type="button" className="chat-swap-review-btn secondary" disabled={checking} onClick={() => void queryOriginalTransaction()}>
          {checking ? '正在查询原交易…' : '查询链上状态'}
        </button>
      )}
      {unresolved && !currentStatus.request_id && (
        <p className="chat-trade-status-hint subtle small">此历史记录缺少交易编号，请先在钱包中核对交易结果，勿重复提交。</p>
      )}
      {recoveryError && <p className="chat-trade-status-error" role="status">{recoveryError}</p>}
      {explorer && (
        <a className="chat-trade-status-link" href={explorer} target="_blank" rel="noreferrer">在 Solscan 查看交易</a>
      )}
    </div>
  );
}
