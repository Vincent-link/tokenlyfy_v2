import { useCallback, useEffect, useState } from 'react';
import { useConnection, useWallet } from '@solana/wallet-adapter-react';
import {
  executeJupiterSwap,
  fetchSwapQuote,
  formatOutAmount,
  getExplorerTxUrl,
  getOutputDecimals,
  type SwapTxCardPayload,
} from '../lib/jupiterSwap';
import { clusterLabel, isDevnet } from '../lib/solanaCluster';

type Status = 'idle' | 'quoting' | 'ready' | 'signing' | 'success' | 'error';

export function ChatTxCard({ card }: { card: SwapTxCardPayload }) {
  const { connection } = useConnection();
  const wallet = useWallet();
  const [status, setStatus] = useState<Status>('quoting');
  const [estimate, setEstimate] = useState<string | null>(null);
  const [quoteError, setQuoteError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [txSig, setTxSig] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setStatus('quoting');
    setQuoteError(null);
    fetchSwapQuote(card)
      .then((q) => {
        if (cancelled) return;
        setEstimate(formatOutAmount(q.outAmount, getOutputDecimals(card)));
        setStatus('ready');
      })
      .catch((e) => {
        if (!cancelled) {
          setEstimate(null);
          setQuoteError(e instanceof Error ? e.message : '获取报价失败');
          setStatus('ready');
        }
      });
    return () => {
      cancelled = true;
    };
  }, [card]);

  const onConfirm = useCallback(async () => {
    if (!wallet.connected) {
      setError('请先连接 Phantom');
      return;
    }
    setError(null);
    setTxSig(null);
    setStatus('signing');
    try {
      const sig = await executeJupiterSwap(connection, wallet, card);
      setTxSig(sig);
      setStatus('success');
    } catch (e) {
      const msg = e instanceof Error ? e.message : '交易失败';
      const partialSig =
        e && typeof e === 'object' && 'txSig' in e && typeof e.txSig === 'string'
          ? e.txSig
          : null;
      if (partialSig) setTxSig(partialSig);
      setError(msg);
      setStatus('error');
    }
  }, [card, connection, wallet]);

  const busy = status === 'signing' || status === 'quoting';

  return (
    <div className="chat-tx-card">
      <div className="chat-tx-card-header">
        <span className="chat-tx-card-badge">{isDevnet() ? '测试' : '兑换'}</span>
        <span className="chat-tx-card-title">确认交易</span>
        {isDevnet() && (
          <span className="chat-tx-card-network subtle small">{clusterLabel()}</span>
        )}
      </div>
      <div className="chat-tx-card-body">
        <div className="chat-tx-row">
          <span className="chat-tx-label">卖出</span>
          <span className="chat-tx-value">
            {card.input_amount} {card.input_symbol}
          </span>
        </div>
        <div className="chat-tx-arrow" aria-hidden>
          ↓
        </div>
        <div className="chat-tx-row">
          <span className="chat-tx-label">预计获得</span>
          <span className="chat-tx-value chat-tx-value-accent">
            {estimate
              ? `≈ ${estimate} ${card.output_symbol}`
              : status === 'quoting'
                ? '获取报价中…'
                : quoteError || '报价暂不可用'}
          </span>
        </div>
        {card.summary && <p className="chat-tx-summary subtle small">{card.summary}</p>}
      </div>
      {status === 'success' && txSig && (
        <p className="chat-tx-success small">
          交易已提交：
          <a
            href={getExplorerTxUrl(txSig)}
            target="_blank"
            rel="noreferrer noopener"
          >
            在 Solscan 查看
          </a>
        </p>
      )}
      {error && (
        <p className="chat-tx-error small">
          {error}
          {txSig && (
            <>
              {' '}
              <a
                href={getExplorerTxUrl(txSig)}
                target="_blank"
                rel="noreferrer noopener"
              >
                在 Solscan 查看
              </a>
            </>
          )}
        </p>
      )}
      <button
        type="button"
        className="chat-tx-confirm-btn"
        disabled={busy || status === 'success' || !!quoteError}
        onClick={() => void onConfirm()}
      >
        {status === 'signing' ? '请在 Phantom 中确认…' : status === 'success' ? '已完成' : '确认兑换'}
      </button>
      <p className="chat-tx-disclaimer subtle small">
        {isDevnet()
          ? 'Devnet 测试模式：确认后将发起 0.001 SOL 自转以验证签名流程（非真实代币兑换）。请先在 Phantom 切换到 Devnet 并领取测试 SOL。'
          : '通过 Jupiter 路由执行；滑点默认 1%。请在 Phantom 中核对金额后再签名。'}
      </p>
    </div>
  );
}
