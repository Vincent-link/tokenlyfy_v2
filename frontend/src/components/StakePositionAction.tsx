import { useCallback, useEffect, useRef, useState } from 'react';
import { useConnection } from '@solana/wallet-adapter-react';
import { useActiveSigningWallet } from '../hooks/useActiveSigningWallet';
import {
  formatStakeSol,
  friendlyStakeActionError,
  prepareNativeStakeAction,
  signAndSubmitNativeStakeAction,
  type PreparedNativeStakeAction,
  type SubmittedStakeAction,
} from '../api/staking';
import type { Locale } from '../i18n';
import { useI18n } from '../i18n/I18nContext';
import { getSolanaCluster } from '../lib/solanaCluster';
import {
  normalizeNativeStakeState,
  type NativeStakeAction,
  type NativeStakeState,
} from '../lib/stakeActionState';
import type { PositionDisplayRow } from '../lib/portfolioPositions';

interface StakePositionActionProps {
  position: PositionDisplayRow;
  expectedWalletAddress?: string;
  onSubmitted: (action: NativeStakeAction, signature: string) => void;
}

function stateLabel(state: NativeStakeState, locale: Locale): string {
  if (locale === 'en') {
    switch (state) {
      case 'active':
        return 'Active';
      case 'activating':
        return 'Activating';
      case 'deactivating':
        return 'Deactivating';
      case 'inactive':
        return 'Inactive / Deactivated';
      default:
        return 'Pending';
    }
  }
  switch (state) {
    case 'active':
      return '生效中';
    case 'activating':
      return '激活中';
    case 'deactivating':
      return '解除中';
    case 'inactive':
      return '未委托 / 已解除';
    default:
      return '待检测';
  }
}

function initialButtonLabel(position: PositionDisplayRow, locale: Locale): string {
  const isEn = locale === 'en';
  if (position.statusIsEstimated) return isEn ? 'Manage / Verify' : '管理 / 核实状态';
  const state = normalizeNativeStakeState(position.status);
  if (state === 'inactive') return isEn ? 'Withdraw SOL' : '提取 SOL';
  if (state === 'active' || state === 'activating') return isEn ? 'Unstake' : '解除质押';
  if (state === 'deactivating') return isEn ? 'View Progress' : '查看进度';
  return isEn ? 'Manage' : '管理';
}

function explorerUrl(signature: string): string {
  const cluster = getSolanaCluster();
  return `https://explorer.solana.com/tx/${encodeURIComponent(signature)}${
    cluster === 'devnet' ? '?cluster=devnet' : ''
  }`;
}

export function StakePositionAction({
  position,
  expectedWalletAddress,
  onSubmitted,
}: StakePositionActionProps) {
  const { locale, pick } = useI18n();
  const { connection } = useConnection();
  const { signingWallet: wallet } = useActiveSigningWallet();
  const [open, setOpen] = useState(false);
  const [preparing, setPreparing] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [prepared, setPrepared] = useState<PreparedNativeStakeAction | null>(null);
  const [submitted, setSubmitted] = useState<SubmittedStakeAction | null>(null);
  const [error, setError] = useState<string | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const wasOpenRef = useRef(false);

  const prepare = useCallback(async () => {
    setPreparing(true);
    setPrepared(null);
    setSubmitted(null);
    setError(null);
    try {
      if (!position.accountAddress) throw new Error(pick('缺少质押账户地址', 'Missing stake account address'));
      if (!wallet.connected || !wallet.publicKey) throw new Error(pick('请先连接当前 Solana 钱包', 'Connect your Solana wallet first'));
      const walletAddress = wallet.publicKey.toBase58();
      if (expectedWalletAddress && expectedWalletAddress !== walletAddress) {
        throw new Error(
          pick(
            '当前钱包账户与登录账户不一致，请重新登录',
            'Connected wallet does not match the signed-in account — please sign in again',
          ),
        );
      }
      const next = await prepareNativeStakeAction(
        connection,
        position.accountAddress,
        walletAddress,
      );
      setPrepared(next);
    } catch (reason) {
      setError(friendlyStakeActionError(reason));
    } finally {
      setPreparing(false);
    }
  }, [connection, expectedWalletAddress, pick, position.accountAddress, wallet.connected, wallet.publicKey]);

  const openManager = () => {
    setOpen(true);
    void prepare();
  };

  const close = useCallback(() => {
    if (submitting) return;
    setOpen(false);
    setPrepared(null);
    setSubmitted(null);
    setError(null);
  }, [submitting]);

  useEffect(() => {
    if (open) {
      wasOpenRef.current = true;
      const onKeyDown = (event: KeyboardEvent) => {
        if (event.key === 'Escape') close();
      };
      window.addEventListener('keydown', onKeyDown);
      return () => window.removeEventListener('keydown', onKeyDown);
    }
    if (wasOpenRef.current) {
      wasOpenRef.current = false;
      triggerRef.current?.focus();
    }
    return undefined;
  }, [close, open]);

  const submit = () => {
    if (!prepared?.action || !prepared.transaction || submitting) return;
    const action = prepared.action;
    setSubmitting(true);
    setError(null);
    // Keep the wallet call inside this click stack so Phantom can open its
    // signature prompt without being blocked as an unsolicited popup.
    void signAndSubmitNativeStakeAction(prepared, wallet, connection)
      .then((result) => {
        setSubmitted(result);
        onSubmitted(action, result.signature);
      })
      .catch((reason) => setError(friendlyStakeActionError(reason)))
      .finally(() => setSubmitting(false));
  };

  const action = prepared?.action || null;
  const inspection = prepared?.inspection;
  const decision = inspection?.decision;
  const amount = inspection ? formatStakeSol(inspection.displayLamports) : position.amountHuman;

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        className="portfolio-stake-manage"
        onClick={openManager}
      >
        {initialButtonLabel(position, locale)}
      </button>

      {open && (
        <div className="modal-backdrop dark" role="presentation" onClick={close}>
          <div
            className="modal-card dark stake-action-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="stake-action-title"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="stake-action-heading">
              <div>
                <span className="stake-action-eyebrow">{pick('SOL 原生质押', 'SOL Native Staking')}</span>
                <h2 id="stake-action-title" className="modal-title">
                  {preparing
                    ? pick('正在核对链上状态', 'Checking on-chain status')
                    : decision?.title || pick('管理质押账户', 'Manage Stake Account')}
                </h2>
              </div>
              <button
                type="button"
                className="stake-action-close"
                aria-label={pick('关闭', 'Close')}
                disabled={submitting}
                onClick={close}
              >
                ×
              </button>
            </div>

            <div className="stake-action-account">
              <span>{pick('质押账户', 'Stake Account')}</span>
              <code>{position.accountAddress}</code>
            </div>

            {preparing && (
              <div className="stake-action-loading" role="status">
                <span className="stake-action-spinner" aria-hidden />
                {pick('正在读取权限、锁定条件和最新质押状态…', 'Loading authorities, lockups, and latest stake state…')}
              </div>
            )}

            {!preparing && inspection && (
              <>
                <div className="stake-action-summary">
                  <div>
                    <span>{pick('当前状态', 'Status')}</span>
                    <strong>{stateLabel(inspection.state, locale)}</strong>
                  </div>
                  <div>
                    <span>{action === 'withdraw' ? pick('预计提取', 'Est. Withdrawal') : pick('当前质押', 'Staked Balance')}</span>
                    <strong>{amount || '—'} SOL</strong>
                  </div>
                </div>
                <p className="stake-action-explanation">{decision?.description}</p>
                {prepared?.estimatedFeeLamports != null && (
                  <p className="stake-action-explanation">
                    {pick(
                      `预计网络费 ${formatStakeSol(prepared.estimatedFeeLamports)} SOL，由当前钱包支付。链上模拟已通过。`,
                      `Est. network fee ${formatStakeSol(prepared.estimatedFeeLamports)} SOL paid by your wallet. On-chain simulation passed.`,
                    )}
                  </p>
                )}
                {action === 'deactivate' && (
                  <div className="stake-action-notice">
                    {pick(
                      '解除不会立即到账。冷却结束后，请回到这里执行“提取 SOL”。',
                      'Deactivation is not instant. Once the cooldown epoch finishes, return here to withdraw SOL.',
                    )}
                  </div>
                )}
                {action === 'withdraw' && (
                  <div className="stake-action-notice">
                    {pick(
                      '提取目标是当前连接的钱包；金额包含该质押账户内可回收的账户余额。',
                      'Withdraws to your connected wallet, including recoverable stake account rent.',
                    )}
                  </div>
                )}
              </>
            )}

            {error && <p className="stake-action-error" role="alert">{error}</p>}

            {submitted && (
              <div className={`stake-action-result ${submitted.confirmed ? 'is-confirmed' : 'is-pending'}`}>
                <strong>
                  {submitted.confirmed
                    ? action === 'withdraw'
                      ? pick('SOL 已提取', 'SOL Withdrawn')
                      : pick('解除质押请求已确认', 'Deactivation Confirmed')
                    : pick('交易已提交，状态仍待确认', 'Transaction submitted — confirmation pending')}
                </strong>
                <span>
                  {submitted.confirmed
                    ? pick('仓位将自动刷新。', 'Your positions will refresh automatically.')
                    : pick('请勿重复提交，可稍后刷新仓位。', 'Do not resubmit — refresh positions shortly.')}
                </span>
                <a href={explorerUrl(submitted.signature)} target="_blank" rel="noreferrer">
                  {pick('在 Solana Explorer 查看 ↗', 'View on Solana Explorer ↗')}
                </a>
              </div>
            )}

            <div className="modal-actions stake-action-actions">
              {!submitted && prepared?.transaction && action && (
                <button
                  type="button"
                  className={action === 'withdraw' ? 'stake-action-primary' : 'stake-action-danger'}
                  disabled={submitting}
                  onClick={submit}
                >
                  {submitting
                    ? pick('等待钱包确认…', 'Waiting for wallet…')
                    : decision?.buttonLabel}
                </button>
              )}
              {!submitting && !submitted && (
                <button type="button" className="btn-light" disabled={preparing} onClick={() => void prepare()}>
                  {pick('重新检测', 'Re-check')}
                </button>
              )}
              <button type="button" className="ghost" disabled={submitting} onClick={close}>
                {submitted ? pick('完成', 'Done') : pick('取消', 'Cancel')}
              </button>
            </div>
            <p className="stake-action-security">
              {pick(
                'Noa 不持有私钥；交易只有在你核对钱包明细并签名后才会提交。',
                'Noa never holds private keys; transactions are only submitted after you review and sign in your wallet.',
              )}
            </p>
          </div>
        </div>
      )}
    </>
  );
}
