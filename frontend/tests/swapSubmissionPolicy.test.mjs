import assert from 'node:assert/strict';
import test from 'node:test';
import { registerHooks } from 'node:module';
import { createHash } from 'node:crypto';
import { Keypair, TransactionMessage, VersionedTransaction } from '@solana/web3.js';
import { swapSubmissionBlockCode } from '../src/lib/swapSubmissionPolicy.ts';

// Resolve the app's Vite-style extensionless TS imports in Node's test runtime.
registerHooks({
  resolve(specifier, context, nextResolve) {
    try { return nextResolve(specifier, context); }
    catch (error) {
      if (error.code === 'ERR_MODULE_NOT_FOUND' && specifier.startsWith('.') && !specifier.endsWith('.ts')) {
        return nextResolve(`${specifier}.ts`, context);
      }
      throw error;
    }
  },
});
const { prepareSignedSwap, signAndExecutePreparedSwap } = await import('../src/api/swap.ts');

test('submission requires an explicit true capability and never exposes unknown codes', () => {
  assert.equal(swapSubmissionBlockCode({ enabled: true }), null);
  assert.equal(swapSubmissionBlockCode({ enabled: false, code: 'SUBMIT_DISABLED' }), 'SUBMIT_DISABLED');
  assert.equal(swapSubmissionBlockCode({ enabled: false, code: 'SEMANTIC_VALIDATION_UNAVAILABLE' }), 'SEMANTIC_VALIDATION_UNAVAILABLE');
  for (const status of [undefined, null, {}, { enabled: 'true' }, { enabled: false, code: 'PRIVATE' }]) {
    assert.equal(swapSubmissionBlockCode(status), 'SUBMISSION_UNAVAILABLE');
  }
});

test('a disabled or missing submission capability stops before network requests or a wallet prompt', async () => {
  const originalFetch = globalThis.fetch;
  let networkCalls = 0;
  let walletCalls = 0;
  globalThis.fetch = async () => { networkCalls++; throw new Error('must not request'); };
  const wallet = { connected: true, publicKey: { toBase58: () => 'test-wallet' },
    signTransaction: async () => { walletCalls++; throw new Error('must not sign'); } };
  try {
    for (const submission of [undefined, { enabled: false, code: 'SUBMIT_DISABLED' },
      { enabled: false, code: 'SEMANTIC_VALIDATION_UNAVAILABLE' },
      ...['TRANSACTION_ROUTE_UNSUPPORTED', 'TRANSACTION_POLICY_REJECTED', 'TRANSACTION_SIMULATION_FAILED',
        'NETWORK_FEE_LIMIT_EXCEEDED', 'TRANSACTION_NOT_READY', 'SUBMISSION_WALLET_REQUIRED'].map((code) => ({ enabled: false, code,
          details: { route_reason: 'account_setup' } }))]) {
      const review = { ok: true, submission, execution: { amount: '31444585' } };
      const expected = swapSubmissionBlockCode(submission);
      await assert.rejects(prepareSignedSwap(review, wallet), (error) => {
        assert.equal(error.code, expected);
        assert.deepEqual(error.details, submission?.details);
        return true;
      });
      await assert.rejects(signAndExecutePreparedSwap({ review }, wallet), (error) => error.code === expected);
    }
    assert.equal(networkCalls, 0);
    assert.equal(walletCalls, 0);
  } finally { globalThis.fetch = originalFetch; }
});

test('preparation rechecks submission availability returned by the server', async () => {
  const originalFetch = globalThis.fetch;
  const calls = [];
  let enabled = false;
  const address = Keypair.generate().publicKey;
  const transaction = new VersionedTransaction(new TransactionMessage({
    payerKey: address, recentBlockhash: Keypair.generate().publicKey.toBase58(), instructions: [],
  }).compileToV0Message());
  const validation = {
    version: 'metis-spl-v1', summaryHash: 'a'.repeat(64),
    messageHash: createHash('sha256').update(transaction.message.serialize()).digest('hex'),
    wallet: address.toBase58(), inputMint: 'input-mint', outputMint: 'output-mint',
    inputAmount: '31444585', minimumOutputAmount: '1000', networkFeeLamports: 5200,
    simulationSlot: 100, expiresAt: Math.floor(Date.now() / 1000) + 45,
  };
  let returnedValidation = validation;
  let walletCalls = 0;
  globalThis.fetch = async (path) => {
    calls.push(path);
    return new Response(JSON.stringify(path === '/wallet/auth/session'
      ? { ok: true, address: address.toBase58() }
      : { ok: true, requestId: 'test-request', transaction: Buffer.from(transaction.serialize()).toString('base64'),
          execution: review.execution, validation: returnedValidation,
          submission: { enabled, code: enabled ? undefined : 'SUBMIT_DISABLED' } }),
    { status: 200, headers: { 'Content-Type': 'application/json' } });
  };
  const wallet = { connected: true, publicKey: address,
    signTransaction: async () => { walletCalls++; throw new Error('User rejected'); } };
  const review = { ok: true, submission: { enabled: true }, execution: {
    inputMint: 'input-mint', outputMint: 'output-mint', amount: '31444585', slippageBps: 50,
  } };
  try {
    await assert.rejects(prepareSignedSwap(review, wallet), (error) => error.code === 'SUBMIT_DISABLED');
    assert.deepEqual(calls, ['/wallet/auth/session', '/trading/solana/swap/prepare']);
    enabled = true;
    const prepared = await prepareSignedSwap(review, wallet);
    assert.equal(prepared.requestId, 'test-request');
    assert.equal(prepared.review.submission.enabled, true);
    assert.equal(walletCalls, 0);
    assert.equal(prepared.verifiedMessage, Buffer.from(transaction.message.serialize()).toString('base64'));
    for (const proof of [undefined, { ...validation, wallet: 'other' },
      { ...validation, inputAmount: '1' }, { ...validation, messageHash: '0'.repeat(64) },
      { ...validation, expiresAt: 1 }]) {
      returnedValidation = proof;
      await assert.rejects(prepareSignedSwap(review, wallet), (error) => error.code === 'TRANSACTION_POLICY_REJECTED');
    }
    await assert.rejects(signAndExecutePreparedSwap({ ...prepared, verifiedMessage: 'tampered' }, wallet),
      (error) => error.code === 'TRANSACTION_POLICY_REJECTED');
    assert.equal(walletCalls, 0);
  } finally { globalThis.fetch = originalFetch; }
});
