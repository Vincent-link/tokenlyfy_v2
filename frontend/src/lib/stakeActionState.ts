export type NativeStakeState =
  | 'active'
  | 'activating'
  | 'deactivating'
  | 'inactive'
  | 'unknown';

export type NativeStakeAction = 'deactivate' | 'withdraw';

export interface NativeStakeActionDecision {
  action: NativeStakeAction | null;
  title: string;
  description: string;
  buttonLabel?: string;
}

const U64_MAX = '18446744073709551615';

function epochNumber(value: unknown): number | null {
  const parsed = Number(value);
  return Number.isSafeInteger(parsed) && parsed >= 0 ? parsed : null;
}

export function inferNativeStakeStateFromEpochs(params: {
  currentEpoch: number;
  activationEpoch?: number | string;
  deactivationEpoch?: number | string;
}): NativeStakeState {
  const activationEpoch = epochNumber(params.activationEpoch);
  const deactivationEpoch = epochNumber(params.deactivationEpoch);
  if (
    deactivationEpoch != null
    && String(params.deactivationEpoch) !== U64_MAX
  ) {
    return params.currentEpoch <= deactivationEpoch ? 'deactivating' : 'inactive';
  }
  if (activationEpoch != null && params.currentEpoch <= activationEpoch) return 'activating';
  return 'active';
}

export function normalizeNativeStakeState(value?: string | null): NativeStakeState {
  const normalized = String(value || '').trim().toLowerCase();
  if (
    normalized === 'active'
    || normalized === 'activating'
    || normalized === 'deactivating'
    || normalized === 'inactive'
  ) {
    return normalized;
  }
  return 'unknown';
}

export function decideNativeStakeAction(params: {
  state: NativeStakeState;
  canDeactivate: boolean;
  canWithdraw: boolean;
  lockupInForce?: boolean;
}): NativeStakeActionDecision {
  if (params.lockupInForce) {
    return {
      action: null,
      title: '质押账户仍在锁定期',
      description: '当前锁定条件尚未结束，暂时不能提取；请稍后重新检测。',
    };
  }

  if (params.state === 'active' || params.state === 'activating') {
    if (!params.canDeactivate) {
      return {
        action: null,
        title: '当前钱包无解除权限',
        description: '该账户的 Staker Authority 不是当前钱包，请切换到有权限的钱包。',
      };
    }
    return {
      action: 'deactivate',
      title: '解除 SOL 质押',
      description: '签名后仓位进入解除中；冷却完成后，仍需再提取一次才能回到钱包。',
      buttonLabel: '在钱包中确认解除',
    };
  }

  if (params.state === 'deactivating') {
    return {
      action: null,
      title: '正在解除质押',
      description: '当前仍在冷却期。解除完成后，即可把 SOL 提取回主钱包。',
    };
  }

  if (params.state === 'inactive') {
    if (!params.canWithdraw) {
      return {
        action: null,
        title: '当前钱包无提取权限',
        description: '该账户的 Withdraw Authority 不是当前钱包，请切换到有权限的钱包。',
      };
    }
    return {
      action: 'withdraw',
      title: '提取已解除的 SOL',
      description: '本次将提取该质押账户的全部可用 SOL 到当前钱包，并关闭空的质押账户。',
      buttonLabel: '在钱包中确认提取',
    };
  }

  return {
    action: null,
    title: '暂时无法确认质押状态',
    description: 'RPC 没有返回可靠状态。为避免错误交易，当前不会开放解除或提取操作。',
  };
}
