export type SwapDraftPhase =
  | 'idle'
  | 'quoting'
  | 'quoted'
  | 'preparing'
  | 'ready'
  | 'signing'
  | 'reconciling'
  | 'confirmed'
  | 'error';

export interface SwapDraftState {
  amount: string;
  revision: number;
  phase: SwapDraftPhase;
}

export interface AutoPreviewGate {
  started: boolean;
}

export function createAutoPreviewGate(): AutoPreviewGate {
  return { started: false };
}

export function claimAutoPreview(gate: AutoPreviewGate): boolean {
  if (gate.started) return false;
  gate.started = true;
  return true;
}

export function resetAutoPreview(gate: AutoPreviewGate): void {
  gate.started = false;
}

export type SwapDraftAction =
  | { type: 'amount_changed'; amount: string }
  | { type: 'quote_started'; revision: number }
  | { type: 'quote_succeeded'; revision: number }
  | { type: 'prepare_started'; revision: number }
  | { type: 'prepare_succeeded'; revision: number }
  | { type: 'sign_started'; revision: number }
  | { type: 'awaiting_confirmation'; revision: number }
  | { type: 'confirmed'; revision: number }
  | { type: 'failed'; revision: number };

export function createSwapDraftState(amount: string): SwapDraftState {
  return { amount: amount.trim(), revision: 0, phase: 'idle' };
}

/** Guard side effects (abort/invalidate) before dispatching an amount change. */
export function shouldChangeSwapDraftAmount(current: string, next: string): boolean {
  return current !== next;
}

export function canPrepareSwapQuote(params: {
  phase: SwapDraftPhase;
  hasExecution: boolean;
  hasError: boolean;
  quoteExpired: boolean;
}): boolean {
  return (
    params.phase === 'quoted' &&
    params.hasExecution &&
    !params.hasError &&
    !params.quoteExpired
  );
}

export function canSignPreparedSwap(params: {
  phase: SwapDraftPhase;
  hasPreparedOrder: boolean;
  hasError: boolean;
  preparedOrderExpired: boolean;
}): boolean {
  return (
    params.phase === 'ready' &&
    params.hasPreparedOrder &&
    !params.hasError &&
    !params.preparedOrderExpired
  );
}

export function canDisplayCurrentSwapQuote(params: {
  phase: SwapDraftPhase;
  hasPreview: boolean;
  hasError: boolean;
}): boolean {
  return (
    params.hasPreview &&
    !params.hasError &&
    params.phase !== 'idle' &&
    params.phase !== 'quoting' &&
    params.phase !== 'error'
  );
}

export function swapDraftReducer(
  state: SwapDraftState,
  action: SwapDraftAction,
): SwapDraftState {
  if (state.phase === 'confirmed') return state;
  if (action.type === 'amount_changed') {
    if (state.phase === 'signing' || state.phase === 'reconciling') return state;
    if (action.amount === state.amount) return state;
    return {
      amount: action.amount,
      revision: state.revision + 1,
      phase: 'idle',
    };
  }
  if (action.revision !== state.revision) return state;
  if (state.phase === 'reconciling' && action.type !== 'confirmed' && action.type !== 'failed') return state;
  const phaseByAction: Record<Exclude<SwapDraftAction['type'], 'amount_changed'>, SwapDraftPhase> = {
    quote_started: 'quoting',
    quote_succeeded: 'quoted',
    prepare_started: 'preparing',
    prepare_succeeded: 'ready',
    sign_started: 'signing',
    awaiting_confirmation: 'reconciling',
    confirmed: 'confirmed',
    failed: 'error',
  };
  return { ...state, phase: phaseByAction[action.type] };
}
