import assert from 'node:assert/strict';
import test from 'node:test';
import { Keypair, PublicKey, StakeProgram, StakeInstruction } from '@solana/web3.js';
import { prepareNativeStakeAction, signAndSubmitNativeStakeAction } from '../src/api/staking.ts';

const owner = Keypair.generate().publicKey;
const stake = Keypair.generate().publicKey;

function rpc({ simulationError = null, withdrawer = owner.toBase58(), lockupEpoch = 0 } = {}) {
  const simulated = [];
  return {
    simulated,
    async getParsedAccountInfo() {
      return { value: { owner: StakeProgram.programId, lamports: 2284277, data: { parsed: {
        type: 'delegated', info: { meta: {
          authorized: { staker: owner.toBase58(), withdrawer }, lockup: { epoch: lockupEpoch },
        }, stake: { delegation: { activationEpoch: '1', deactivationEpoch: '2', stake: '27' } } },
      } } } };
    },
    async getStakeActivation() { throw new Error('Method not found'); },
    async getEpochInfo() { return { epoch: 5 }; },
    async getLatestBlockhash() { return { blockhash: PublicKey.default.toBase58(), lastValidBlockHeight: 99 }; },
    async simulateTransaction(transaction, config) {
      simulated.push({ transaction, config });
      return { value: { err: simulationError } };
    },
    async getFeeForMessage() { return { value: 5000 }; },
  };
}

test('deprecated activation endpoint needs a successful unsigned simulation before withdrawing entire account', async () => {
  const connection = rpc();
  const prepared = await prepareNativeStakeAction(connection, stake.toBase58(), owner.toBase58());
  assert.equal(prepared.action, 'withdraw');
  assert.equal(prepared.inspection.displayLamports, 2284277);
  assert.equal(prepared.estimatedFeeLamports, 5000);
  assert.equal(connection.simulated.length, 1);
  assert.equal(connection.simulated[0].config.sigVerify, false);
  const withdrawal = StakeInstruction.decodeWithdraw(prepared.transaction.instructions[0]);
  assert.equal(withdrawal.lamports, 2284277);
  assert.ok(withdrawal.toPubkey.equals(owner));
});

test('cooldown or insufficient funds rejected by simulation never yields a signable action', async () => {
  await assert.rejects(prepareNativeStakeAction(
    rpc({ simulationError: { InstructionError: [0, 'InsufficientFunds'] } }), stake.toBase58(), owner.toBase58(),
  ), /simulation failed/);
});

test('unauthorized withdrawal and indefinite lockup remain blocked', async () => {
  for (const connection of [rpc({ withdrawer: Keypair.generate().publicKey.toBase58() }), rpc({ lockupEpoch: '18446744073709551615' })]) {
    const result = await prepareNativeStakeAction(connection, stake.toBase58(), owner.toBase58());
    assert.equal(result.transaction, null);
    assert.equal(connection.simulated.length, 0);
  }
});

test('changed recipient is rejected before opening the wallet', async () => {
  const connection = rpc();
  const prepared = await prepareNativeStakeAction(connection, stake.toBase58(), owner.toBase58());
  prepared.transaction.instructions = StakeProgram.withdraw({ stakePubkey: stake,
    authorizedPubkey: owner, toPubkey: Keypair.generate().publicKey, lamports: 2284277 }).instructions;
  let signed = false;
  await assert.rejects(signAndSubmitNativeStakeAction(prepared, {
    publicKey: owner, connected: true, signTransaction: async () => { signed = true; },
  }, connection), /校验失败/);
  assert.equal(signed, false);
});
