import assert from 'node:assert/strict';
import test from 'node:test';
import { Keypair, StakeProgram, SystemProgram, Transaction, TransactionMessage, VersionedTransaction } from '@solana/web3.js';
import { evaluateWalletLinkSync } from '../src/lib/walletLinkSyncPolicy.ts';
import {
  deserializeSignedSolanaTransaction,
  serializeSolanaTransactionForSigning,
} from '../src/lib/solanaTxSerialization.ts';

test('Privy embedded session ignores extension autoConnect, disconnect, and mismatch events', () => {
  const privyAddr = '9UWX32w2C5EB5JcPQTuj5QcBWSosTpgQft1zpPV7s6Jj';
  const phantomAddr = 'Ezvpc33YNxnoqT4d3oXAg9JexrxpN1uHZGww3zmN9aZ5';

  assert.equal(
    evaluateWalletLinkSync({
      sessionAddress: privyAddr,
      browserConnected: true,
      wasBrowserConnected: false,
      browserAddress: phantomAddr,
      embeddedEnabled: true,
      embeddedReady: true,
      embeddedAuthenticated: true,
      embeddedAddress: privyAddr,
    }),
    'none',
  );

  assert.equal(
    evaluateWalletLinkSync({
      sessionAddress: privyAddr,
      browserConnected: false,
      wasBrowserConnected: true,
      browserAddress: undefined,
      embeddedEnabled: true,
      embeddedReady: true,
      embeddedAuthenticated: true,
      embeddedAddress: privyAddr,
    }),
    'none',
  );
});

test('pending Privy SDK hydration suppresses premature extension disconnect or mismatch invalidation', () => {
  assert.equal(
    evaluateWalletLinkSync({
      sessionAddress: 'PrivyAddr1',
      browserConnected: true,
      wasBrowserConnected: false,
      browserAddress: 'PhantomAddr1',
      embeddedEnabled: true,
      embeddedReady: false,
      embeddedAuthenticated: false,
      embeddedAddress: null,
    }),
    'none',
  );
});

test('browser-wallet session clears on extension disconnect and invalidates on extension account switch', () => {
  const phantomAddrA = 'Ezvpc33YNxnoqT4d3oXAg9JexrxpN1uHZGww3zmN9aZ5';
  const phantomAddrB = '5JX6ABCDEFGH1234567890ABCDEFGH1234567890wKr';

  assert.equal(
    evaluateWalletLinkSync({
      sessionAddress: phantomAddrA,
      browserConnected: false,
      wasBrowserConnected: true,
      browserAddress: undefined,
      embeddedEnabled: true,
      embeddedReady: true,
      embeddedAuthenticated: false,
      embeddedAddress: null,
    }),
    'clear_disconnected',
  );

  assert.equal(
    evaluateWalletLinkSync({
      sessionAddress: phantomAddrA,
      browserConnected: true,
      wasBrowserConnected: true,
      browserAddress: phantomAddrB,
      embeddedEnabled: true,
      embeddedReady: true,
      embeddedAuthenticated: true,
      embeddedAddress: 'UnrelatedPrivyAddr',
    }),
    'invalidate_mismatch',
  );
});

test('embedded transaction serialization round-trips both legacy Transaction and VersionedTransaction', () => {
  const payer = Keypair.generate();
  const recipient = Keypair.generate();
  const blockhash = '11111111111111111111111111111111';

  const legacy = StakeProgram.deactivate({
    stakePubkey: recipient.publicKey,
    authorizedPubkey: payer.publicKey,
  });
  legacy.feePayer = payer.publicKey;
  legacy.recentBlockhash = blockhash;

  const unsignedLegacyBytes = serializeSolanaTransactionForSigning(legacy);
  assert.ok(unsignedLegacyBytes instanceof Uint8Array && unsignedLegacyBytes.length > 0);
  legacy.sign(payer);
  const roundTrippedLegacy = deserializeSignedSolanaTransaction(legacy, legacy.serialize());
  assert.ok(roundTrippedLegacy instanceof Transaction);
  assert.equal(roundTrippedLegacy.signatures[0]?.publicKey.toBase58(), payer.publicKey.toBase58());

  const messageV0 = new TransactionMessage({
    payerKey: payer.publicKey,
    recentBlockhash: blockhash,
    instructions: [
      SystemProgram.transfer({
        fromPubkey: payer.publicKey,
        toPubkey: recipient.publicKey,
        lamports: 1_000,
      }),
    ],
  }).compileToV0Message();
  const versioned = new VersionedTransaction(messageV0);
  const unsignedV0Bytes = serializeSolanaTransactionForSigning(versioned);
  assert.ok(unsignedV0Bytes instanceof Uint8Array && unsignedV0Bytes.length > 0);
  versioned.sign([payer]);
  const roundTrippedV0 = deserializeSignedSolanaTransaction(versioned, versioned.serialize());
  assert.ok(roundTrippedV0 instanceof VersionedTransaction);
});
