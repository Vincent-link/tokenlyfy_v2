import { Transaction, VersionedTransaction } from '@solana/web3.js';

export type SignableSolanaTransaction = Transaction | VersionedTransaction;

function isVersionedTransaction(tx: SignableSolanaTransaction): tx is VersionedTransaction {
  return tx instanceof VersionedTransaction || 'version' in tx;
}

export function serializeSolanaTransactionForSigning(tx: SignableSolanaTransaction): Uint8Array {
  return isVersionedTransaction(tx)
    ? tx.serialize()
    : tx.serialize({ requireAllSignatures: false, verifySignatures: false });
}

export function deserializeSignedSolanaTransaction<T extends SignableSolanaTransaction>(
  original: T,
  signedBytes: Uint8Array,
): T {
  return (
    isVersionedTransaction(original)
      ? VersionedTransaction.deserialize(signedBytes)
      : Transaction.from(signedBytes)
  ) as T;
}
