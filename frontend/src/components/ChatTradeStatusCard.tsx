import type { ChatTradeStatusPayload } from '../api/chat';

const STATUS_LABEL: Record<ChatTradeStatusPayload['status'], string> = {
  pending: '进行中',
  success: '已提交',
  failed: '失败',
};

/** 对话流内嵌：兑换交易状态（pending / success / failed） */
export function ChatTradeStatusCard({ status }: { status: ChatTradeStatusPayload }) {
  const pair =
    status.amount && status.input_symbol && status.output_symbol
      ? `${status.amount} ${status.input_symbol} → ${status.output_symbol}`
      : status.input_symbol && status.output_symbol
        ? `${status.input_symbol} → ${status.output_symbol}`
        : null;
  const explorer = status.explorer_url || (status.signature ? `https://solscan.io/tx/${status.signature}` : null);

  return (
    <div className={`chat-trade-status-card status-${status.status}`}>
      <div className="chat-trade-status-title">兑换状态 · {STATUS_LABEL[status.status]}</div>
      {pair && <p className="chat-trade-status-summary">{pair}</p>}
      {status.status === 'pending' && (
        <p className="chat-trade-status-hint subtle small">请在当前 Solana 钱包中确认签名；完成后状态会更新在此。</p>
      )}
      {status.status === 'failed' && status.error && (
        <p className="chat-trade-status-error">{status.error}</p>
      )}
      {status.status === 'success' && explorer && (
        <a className="chat-trade-status-link" href={explorer} target="_blank" rel="noreferrer">
          在 Solscan 查看交易
        </a>
      )}
    </div>
  );
}
