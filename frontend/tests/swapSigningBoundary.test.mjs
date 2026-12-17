import assert from 'node:assert/strict';
import test from 'node:test';
import vm from 'node:vm';
import { readFile } from 'node:fs/promises';
import ts from 'typescript';
import * as amount from '../src/lib/swapAmount.ts';
import * as errors from '../src/lib/swapErrorPolicy.ts';
import * as submission from '../src/lib/swapSubmissionPolicy.ts';
import * as recovery from '../src/lib/swapRecovery.ts';

class Transaction {
  message = { serialize: () => new Uint8Array([1, 2, 3]) };
  serialize() { return new Uint8Array([1, 2, 3]); }
  static deserialize() { return new Transaction(); }
}
class ApiError extends Error {
  constructor(status, payload = {}) {
    super(payload.error || `HTTP ${status}`);
    this.status = status;
    this.code = payload.code;
  }
}
async function isolatedSwap(client = {}) {
  const source = await readFile(new URL('../src/api/swap.ts', import.meta.url), 'utf8');
  const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } }).outputText;
  const exports = {}, calls = [];
  const imports = {
    '@solana/web3.js': { VersionedTransaction: Transaction },
    './client': {
      ApiError,
      apiPost: async (path) => { calls.push(path); return { ok: true, intent: { requestId: 'order-1', state: 'confirmed', signature: 'sig' } }; },
      apiGet: async () => ({ ok: true, intent: { requestId: 'order-1', state: 'unknown' } }),
      ...client,
    },
    './wallet': { getWalletAuthSession: async () => { throw new Error('No authentication API allowed in signing test'); } },
    './walletSigningFlow': { requestWalletSignature: (request) => request() },
    '../lib/swapAmount': amount, '../lib/swapErrorPolicy': errors,
    '../lib/swapSubmissionPolicy': submission, '../lib/swapRecovery': recovery,
  };
  vm.runInNewContext(compiled, {
    exports, require: (name) => { if (!(name in imports)) throw new Error(`Unexpected import ${name}`); return imports[name]; },
    Error, Date, Number, String, Boolean, Object, Array, Promise, Math, Uint8Array, AbortController, atob, btoa,
    globalThis: { setTimeout: (fn, ms) => ms === 1500 ? (queueMicrotask(fn), 0) : setTimeout(fn, ms), clearTimeout },
  });
  return { sign: exports.signAndExecutePreparedSwap, calls };
}
function prepared() {
  return {
    requestId: 'order-1', walletAddress: 'wallet-A', transaction: 'AQID', verifiedMessage: 'AQID', expiresAtMs: Date.now() + 45000,
    review: {
      submission: { enabled: true }, execution: { inputMint: 'usdc', outputMint: 'jup', amount: '100' },
      validation: { version: 'metis-spl-v1', wallet: 'wallet-A', inputMint: 'usdc', outputMint: 'jup', inputAmount: '100', messageHash: 'a'.repeat(64), summaryHash: 'b'.repeat(64), networkFeeLamports: 5000, simulationSlot: 1, expiresAt: (Date.now() + 45000) / 1000 },
    },
  };
}
function wallet(signTransaction) { return { connected: true, publicKey: { toBase58: () => 'wallet-A' }, signTransaction }; }

test('cancelling while the wallet popup is open ignores its eventual signature and never executes', async () => {
  const api = await isolatedSwap();
  let resolveWallet, signedCalls = 0, current = true;
  const promise = api.sign(prepared(), wallet(() => { signedCalls += 1; return new Promise((resolve) => { resolveWallet = resolve; }); }), { isCurrent: () => current });
  assert.equal(signedCalls, 1, 'wallet request must start in the original click stack');
  current = false;
  resolveWallet(new Transaction());
  await assert.rejects(promise, /已取消或被替代/);
  assert.deepEqual(api.calls, []);
});

test('route and expiry validation remain ahead of wallet signing', async () => {
  const api = await isolatedSwap();
  let signedCalls = 0;
  const signer = wallet(async () => { signedCalls += 1; return new Transaction(); });
  const blocked = prepared(); blocked.review.submission = { enabled: false, code: 'TRANSACTION_ROUTE_UNSUPPORTED' };
  await assert.rejects(api.sign(blocked, signer));
  const expired = prepared(); expired.expiresAtMs = Date.now() - 1;
  await assert.rejects(api.sign(expired, signer), /expired/);
  assert.equal(signedCalls, 0);
  assert.deepEqual(api.calls, []);
});

test('v2 costs allow the reviewed transaction and reject missing or malformed amounts before signing', async () => {
  const api = await isolatedSwap();
  let signed = 0;
  const signer = wallet(async () => { signed += 1; return new Transaction(); });
  const order = prepared();
  Object.assign(order.review.validation, { version: 'metis-accounts-v2', accountRentLamports: 1488440, refundableRentLamports: 1488440, existingWrappedSolLamports: 0, requiredSolLamports: 1493440 });
  for (const bad of [undefined, -1, 0.1, NaN, Number.MAX_SAFE_INTEGER + 1]) {
    const invalid = structuredClone(order);
    invalid.review.validation.accountRentLamports = bad;
    await assert.rejects(api.sign(invalid, signer));
  }
  const unknown = structuredClone(order); unknown.review.validation.version = 'unrecognized';
  await assert.rejects(api.sign(unknown, signer));
  assert.equal(signed, 0);
  assert.deepEqual(api.calls, []);
  await api.sign(order, signer);
  assert.equal(signed, 1);
  assert.equal(api.calls.length, 1);
});

test('a lost execute response throws structured pending after reconciling the original intent', async () => {
  let executeCalls = 0, queries = 0;
  const api = await isolatedSwap({
    apiPost: async () => { executeCalls += 1; throw new Error('lost response'); },
    apiGet: async (path) => { queries += 1; assert.match(path, /order-1$/); return { ok: true, intent: { requestId: 'order-1', state: 'unknown' } }; },
  });
  await assert.rejects(api.sign(prepared(), wallet(async () => new Transaction())), (error) => {
    assert.ok(error instanceof recovery.SwapExecutionPendingError);
    assert.equal(error.requestId, 'order-1');
    return true;
  });
  assert.equal(executeCalls, 1);
  assert.equal(queries, 6);
});

test('server-proven expiry ends recovery without being reported as a chain failure', async () => {
  const api = await isolatedSwap({
    apiPost: async () => { throw new Error('expired execute request'); },
    apiGet: async () => ({ ok: true, intent: { requestId: 'order-1', state: 'expired' } }),
  });
  await assert.rejects(api.sign(prepared(), wallet(async () => new Transaction())), (error) => error instanceof recovery.SwapOrderExpiredError);
});

test('deterministic pre-submit ApiError rethrows immediately without entering reconciliation', async () => {
  let getCalls = 0;
  const api = await isolatedSwap({
    apiPost: async () => { throw new ApiError(400, { code: 'TRANSACTION_POLICY_REJECTED', error: 'policy rejected' }); },
    apiGet: async () => { getCalls += 1; return { ok: true, intent: { requestId: 'order-1', state: 'unknown' } }; },
  });
  await assert.rejects(api.sign(prepared(), wallet(async () => new Transaction())), (error) => {
    assert.ok(error instanceof ApiError);
    assert.equal(error.code, 'TRANSACTION_POLICY_REJECTED');
    return true;
  });
  assert.equal(getCalls, 0);

  const apiHalted = await isolatedSwap({
    apiPost: async () => { throw new ApiError(503, { code: 'SUBMIT_DISABLED', error: 'submit disabled' }); },
    apiGet: async () => { getCalls += 1; return { ok: true, intent: { requestId: 'order-1', state: 'unknown' } }; },
  });
  await assert.rejects(apiHalted.sign(prepared(), wallet(async () => new Transaction())), (error) => {
    assert.ok(error instanceof ApiError);
    assert.equal(error.code, 'SUBMIT_DISABLED');
    return true;
  });
  assert.equal(getCalls, 0);
});
