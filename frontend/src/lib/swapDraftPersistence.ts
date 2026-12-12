export interface DraftStorage {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

export interface SwapDraftEdits {
  amount: string;
  slippageBps: number;
}

export function loadSwapDraftEdits(
  storage: DraftStorage | null,
  key: string,
  fallback: SwapDraftEdits,
): SwapDraftEdits {
  const amount = loadSwapDraftAmount(storage, key, fallback.amount);
  try {
    const slippage = Number(storage?.getItem(`${key}:slippage`) || fallback.slippageBps);
    return { amount, slippageBps: [50, 100, 150].includes(slippage) ? slippage : fallback.slippageBps };
  } catch { return { ...fallback, amount }; }
}

export function persistSwapDraftEdits(storage: DraftStorage | null, key: string, draft: SwapDraftEdits | null): void {
  persistSwapDraftAmount(storage, key, draft?.amount ?? null);
  try {
    if (draft) storage?.setItem(`${key}:slippage`, String(draft.slippageBps));
    else storage?.removeItem(`${key}:slippage`);
  } catch { /* Storage can be disabled. */ }
}

const DECIMAL_AMOUNT_RE = /^\d+(?:\.\d+)?$/;

export function swapDraftStorageKey(params: {
  sessionId?: string;
  inputMint: string;
  outputMint: string;
  originalAmount: string;
}): string {
  return [
    'noa.swap-draft.v1',
    params.sessionId || 'unsaved',
    params.inputMint,
    params.outputMint,
    params.originalAmount,
  ].join(':');
}

export function loadSwapDraftAmount(
  storage: DraftStorage | null,
  key: string,
  fallback: string,
): string {
  if (!storage) return fallback.trim();
  try {
    const value = (storage.getItem(key) || '').trim();
    if (!DECIMAL_AMOUNT_RE.test(value) || Number(value) <= 0) return fallback.trim();
    return value;
  } catch {
    return fallback.trim();
  }
}

export function persistSwapDraftAmount(
  storage: DraftStorage | null,
  key: string,
  amount: string | null,
): void {
  if (!storage) return;
  try {
    if (amount == null) storage.removeItem(key);
    else storage.setItem(key, amount);
  } catch {
    // Storage may be unavailable in private/restricted browser contexts.
  }
}
