export const WALLET_SIGNATURE_TIMEOUT_MS = 30_000;

/**
 * Start the wallet request synchronously so browser extensions still see the
 * original user gesture, then bound how long the UI waits for a response.
 */
export function requestWalletSignature<T>(
  request: () => Promise<T>,
  timeoutMs = WALLET_SIGNATURE_TIMEOUT_MS,
): Promise<T> {
  let pending: Promise<T>;
  try {
    pending = request();
  } catch (error) {
    return Promise.reject(error);
  }

  return new Promise<T>((resolve, reject) => {
    let settled = false;
    const timeoutId = window.setTimeout(() => {
      if (settled) return;
      settled = true;
      reject(new Error('WALLET_SIGNATURE_TIMEOUT'));
    }, timeoutMs);

    pending.then(
      (value) => {
        if (settled) return;
        settled = true;
        window.clearTimeout(timeoutId);
        resolve(value);
      },
      (error) => {
        if (settled) return;
        settled = true;
        window.clearTimeout(timeoutId);
        reject(error);
      },
    );
  });
}
