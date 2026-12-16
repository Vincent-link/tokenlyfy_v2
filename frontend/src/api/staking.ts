import {
  LAMPORTS_PER_SOL,
  PublicKey,
  StakeProgram,
  StakeInstruction,
  Transaction,
  VersionedTransaction,
  type Connection,
} from '@solana/web3.js';
import type { WalletContextState } from '@solana/wallet-adapter-react';
import { requestWalletSignature } from './walletSigningFlow.ts';
import {
  decideNativeStakeAction,
  inferNativeStakeStateFromEpochs,
  normalizeNativeStakeState,
  type NativeStakeAction,
  type NativeStakeActionDecision,
  type NativeStakeState,
} from '../lib/stakeActionState.ts';

export const STAKE_TRANSACTION_TTL_MS = 45_000;
const U64_MAX_EPOCH = '18446744073709551615';

interface ParsedStakeDelegation {
  activationEpoch?: number | string;
  deactivationEpoch?: number | string;
  stake?: number | string;
}

interface ParsedStakeAccountData {
  type?: string;
  info?: {
    meta?: {
      authorized?: {
        staker?: string;
        withdrawer?: string;
      };
      lockup?: {
        custodian?: string;
        epoch?: number | string;
        unixTimestamp?: number | string;
      };
    };
    stake?: {
      delegation?: ParsedStakeDelegation;
    };
  };
}

interface ParsedStakeLockup {
  epoch?: number | string;
  unixTimestamp?: number | string;
}

export interface NativeStakeInspection {
  stakeAddress: string;
  walletAddress: string;
  state: NativeStakeState;
  totalLamports: number;
  delegatedLamports: number;
  displayLamports: number;
  stakerAuthority: string;
  withdrawerAuthority: string;
  canDeactivate: boolean;
  canWithdraw: boolean;
  lockupInForce: boolean;
  decision: NativeStakeActionDecision;
}

export interface PreparedNativeStakeAction {
  action: NativeStakeAction | null;
  inspection: NativeStakeInspection;
  transaction: Transaction | null;
  blockhash?: string;
  lastValidBlockHeight?: number;
  preparedAtMs: number;
  estimatedFeeLamports?: number;
}

export interface SubmittedStakeAction {
  signature: string;
  confirmed: boolean;
}

function parseLamports(value: unknown): number {
  const parsed = Number(value ?? 0);
  if (!Number.isSafeInteger(parsed) || parsed < 0) throw new Error('质押账户金额无法安全解析');
  return parsed;
}

function lockupValue(value: unknown): number {
  const parsed = Number(value ?? 0);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : 0;
}

function parsedStakeData(value: unknown): ParsedStakeAccountData {
  if (!value || typeof value !== 'object' || !('parsed' in value)) {
    throw new Error('质押账户数据无法解析');
  }
  const parsed = (value as { parsed?: unknown }).parsed;
  if (!parsed || typeof parsed !== 'object') throw new Error('质押账户数据无法解析');
  return parsed as ParsedStakeAccountData;
}

async function hasActiveLockup(
  connection: Connection,
  lockup?: ParsedStakeLockup,
): Promise<boolean> {
  if (!lockup) return false;
  const unixTimestamp = lockupValue(lockup.unixTimestamp);
  if (unixTimestamp > Math.floor(Date.now() / 1000)) return true;
  const lockupEpoch = lockupValue(lockup.epoch);
  if (String(lockup.epoch) === U64_MAX_EPOCH) return true;
  if (lockupEpoch <= 0) return false;
  const epochInfo = await connection.getEpochInfo('confirmed');
  return lockupEpoch > epochInfo.epoch;
}

export function formatStakeSol(lamports: number): string {
  if (!Number.isFinite(lamports) || lamports <= 0) return '0';
  return (lamports / LAMPORTS_PER_SOL).toLocaleString(undefined, {
    minimumFractionDigits: 0,
    maximumFractionDigits: 9,
  });
}

export async function inspectNativeStakeAccount(
  connection: Connection,
  stakeAddress: string,
  walletAddress: string,
): Promise<NativeStakeInspection> {
  const stakePubkey = new PublicKey(stakeAddress);
  const walletPubkey = new PublicKey(walletAddress);
  const response = await connection.getParsedAccountInfo(stakePubkey, 'confirmed');
  const account = response.value;
  if (!account) throw new Error('链上已找不到该质押账户，请刷新仓位');
  if (!account.owner.equals(StakeProgram.programId)) {
    throw new Error('目标账户不是 Solana 原生质押账户');
  }

  const parsed = parsedStakeData(account.data);
  const parsedType = String(parsed.type || '').toLowerCase();
  if (parsedType !== 'delegated' && parsedType !== 'initialized') {
    throw new Error('该质押账户当前不支持解除或提取');
  }

  const authorized = parsed.info?.meta?.authorized || {};
  const stakerAuthority = String(authorized.staker || '');
  const withdrawerAuthority = String(authorized.withdrawer || '');
  const canDeactivate = stakerAuthority === walletPubkey.toBase58();
  const canWithdraw = withdrawerAuthority === walletPubkey.toBase58();
  const delegatedLamports = parseLamports(parsed.info?.stake?.delegation?.stake);
  const totalLamports = parseLamports(account.lamports);

  let state: NativeStakeState = parsedType === 'initialized' ? 'inactive' : 'unknown';
  if (parsedType === 'delegated') {
    try {
      const activation = await connection.getStakeActivation(stakePubkey, 'confirmed');
      state = normalizeNativeStakeState(activation.state);
    } catch {
      try {
        const epochInfo = await connection.getEpochInfo('confirmed');
        const delegation = parsed.info?.stake?.delegation;
        state = inferNativeStakeStateFromEpochs({
          currentEpoch: epochInfo.epoch,
          activationEpoch: delegation?.activationEpoch,
          deactivationEpoch: delegation?.deactivationEpoch,
        });
      } catch {
        state = 'unknown';
      }
    }
  }

  const lockupInForce = await hasActiveLockup(connection, parsed.info?.meta?.lockup);
  const decision = decideNativeStakeAction({
    state,
    canDeactivate,
    canWithdraw,
    lockupInForce,
  });
  return {
    stakeAddress: stakePubkey.toBase58(),
    walletAddress: walletPubkey.toBase58(),
    state,
    totalLamports,
    delegatedLamports,
    displayLamports: state === 'inactive'
      ? totalLamports
      : (delegatedLamports || totalLamports),
    stakerAuthority,
    withdrawerAuthority,
    canDeactivate,
    canWithdraw,
    lockupInForce,
    decision,
  };
}

export async function prepareNativeStakeAction(
  connection: Connection,
  stakeAddress: string,
  walletAddress: string,
): Promise<PreparedNativeStakeAction> {
  const inspection = await inspectNativeStakeAccount(connection, stakeAddress, walletAddress);
  if (!inspection.decision.action) {
    return {
      action: null,
      inspection,
      transaction: null,
      preparedAtMs: Date.now(),
    };
  }

  const stakePubkey = new PublicKey(inspection.stakeAddress);
  const authorizedPubkey = new PublicKey(inspection.walletAddress);
  const { blockhash, lastValidBlockHeight } = await connection.getLatestBlockhash('confirmed');
  const transaction = inspection.decision.action === 'deactivate'
    ? StakeProgram.deactivate({ stakePubkey, authorizedPubkey })
    : StakeProgram.withdraw({
        stakePubkey,
        authorizedPubkey,
        toPubkey: authorizedPubkey,
        lamports: inspection.totalLamports,
      });
  transaction.feePayer = authorizedPubkey;
  transaction.recentBlockhash = blockhash;

  // Epoch comparisons cannot establish that cooldown is complete. Simulate
  // the exact unsigned action before offering it for a wallet signature.
  const simulation = await connection.simulateTransaction(
    new VersionedTransaction(transaction.compileMessage()),
    { sigVerify: false, commitment: 'confirmed' },
  );
  if (simulation.value.err) throw new Error('Stake transaction simulation failed');
  const fee = await connection.getFeeForMessage(transaction.compileMessage(), 'confirmed');

  return {
    action: inspection.decision.action,
    inspection,
    transaction,
    blockhash,
    lastValidBlockHeight,
    preparedAtMs: Date.now(),
    estimatedFeeLamports: fee.value ?? undefined,
  };
}

function signingWalletAddress(wallet: WalletContextState): string {
  if (!wallet.connected || !wallet.publicKey) throw new Error('请先连接 Solana 钱包');
  if (!wallet.signTransaction) throw new Error('当前钱包不支持交易签名');
  return wallet.publicKey.toBase58();
}

export async function signAndSubmitNativeStakeAction(
  prepared: PreparedNativeStakeAction,
  wallet: WalletContextState,
  connection: Connection,
): Promise<SubmittedStakeAction> {
  const walletAddress = signingWalletAddress(wallet);
  if (walletAddress !== prepared.inspection.walletAddress) {
    throw new Error('当前钱包与准备交易时不一致，请重新检测');
  }
  if (!prepared.transaction || !prepared.action || !prepared.blockhash || prepared.lastValidBlockHeight == null) {
    throw new Error('当前质押状态没有可签名操作');
  }
  if (Date.now() - prepared.preparedAtMs >= STAKE_TRANSACTION_TTL_MS) {
    throw new Error('质押交易已过期，请重新检测后签名');
  }
  if (
    prepared.transaction.instructions.length !== 1
    || !prepared.transaction.instructions[0].programId.equals(StakeProgram.programId)
  ) {
    throw new Error('质押交易校验失败');
  }
  const instruction = prepared.transaction.instructions[0];
  const expectedType = prepared.action === 'withdraw' ? 'Withdraw' : 'Deactivate';
  if (StakeInstruction.decodeInstructionType(instruction) !== expectedType
    || prepared.transaction.feePayer?.toBase58() !== walletAddress
    || prepared.transaction.recentBlockhash !== prepared.blockhash) {
    throw new Error('质押交易校验失败');
  }
  const params = prepared.action === 'withdraw'
    ? StakeInstruction.decodeWithdraw(instruction)
    : StakeInstruction.decodeDeactivate(instruction);
  if (params.stakePubkey.toBase58() !== prepared.inspection.stakeAddress
    || params.authorizedPubkey.toBase58() !== walletAddress) {
    throw new Error('质押交易校验失败');
  }
  if (prepared.action === 'withdraw') {
    const withdrawal = StakeInstruction.decodeWithdraw(instruction);
    if (withdrawal.toPubkey.toBase58() !== walletAddress
      || withdrawal.lamports !== prepared.inspection.totalLamports) {
      throw new Error('质押交易校验失败');
    }
  }

  const signed = await requestWalletSignature(
    () => wallet.signTransaction!(prepared.transaction!),
  );
  if (!signed || typeof signed !== 'object' || typeof (signed as { serialize?: unknown }).serialize !== 'function') {
    throw new Error('钱包返回的签名交易无效');
  }
  const raw = (signed as { serialize: () => Uint8Array }).serialize();
  let signature: string;
  try {
    signature = await connection.sendRawTransaction(raw, {
      skipPreflight: false,
      preflightCommitment: 'confirmed',
      maxRetries: 3,
    });
  } catch (error) {
    const detail = error instanceof Error ? error.message : String(error || '');
    if (/simulation|preflight|custom program|insufficient|signature verification/i.test(detail)) {
      throw error;
    }
    throw new Error('交易提交结果暂时未知，请勿重复提交；请先刷新仓位确认链上状态。', { cause: error });
  }

  try {
    const confirmation = await connection.confirmTransaction(
      {
        signature,
        blockhash: prepared.blockhash,
        lastValidBlockHeight: prepared.lastValidBlockHeight,
      },
      'confirmed',
    );
    if (confirmation.value.err) {
      throw new Error(`链上交易失败：${JSON.stringify(confirmation.value.err)}`);
    }
    return { signature, confirmed: true };
  } catch (error) {
    if (error instanceof Error && error.message.startsWith('链上交易失败：')) throw error;
    // A signature already exists: do not invite a duplicate submission merely
    // because this RPC failed to observe confirmation in time.
    return { signature, confirmed: false };
  }
}

export function friendlyStakeActionError(error: unknown): string {
  const raw = error instanceof Error ? error.message : String(error || '');
  const lower = raw.toLowerCase();
  if (raw === 'WALLET_SIGNATURE_TIMEOUT') return '钱包长时间未响应，请重新检测后再试。';
  if (/user rejected|rejected the request|denied|取消|拒绝|4001/.test(lower)) {
    return '你已在钱包中取消签名，链上不会执行任何操作。';
  }
  if (/blockhash|expired|过期/.test(lower)) return '交易准备已过期，请重新检测后签名。';
  if (/simulation|preflight|custom program/.test(lower)) {
    return '链上交易模拟失败，请刷新质押状态后重试。';
  }
  if (/insufficient|lamports|fee payer/.test(lower)) {
    return '钱包中的可用 SOL 不足以支付网络费，请充值少量 SOL 后重试。';
  }
  if (/lockup|custodian|锁定/.test(lower)) return '质押账户仍在锁定期，当前无法提取。';
  if (/提交结果暂时未知|请勿重复提交/.test(raw)) {
    return '交易提交结果暂时未知，请勿重复提交；请先刷新仓位确认链上状态。';
  }
  if (/unauthorized|authority|signature verification|权限/.test(lower)) {
    return '当前钱包不是该质押账户所需的签名权限账户。';
  }
  return '质押操作暂时无法完成，请刷新链上状态后重试。';
}
