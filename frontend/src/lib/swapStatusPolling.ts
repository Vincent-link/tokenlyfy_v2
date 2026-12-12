/** Serial read-only checks with backoff. Errors never imply a failed trade. */
export function startSwapStatusPolling(
  check: () => Promise<boolean>,
  initialDelayMs = 0,
): () => void {
  let stopped = false;
  let attempts = 0;
  let timer: ReturnType<typeof setTimeout>;
  const run = async () => {
    if (stopped) return;
    let pending = true;
    try { pending = await check(); } catch { /* Keep checking after network recovery. */ }
    if (stopped || !pending) return;
    attempts += 1;
    timer = setTimeout(run, attempts < 10 ? 3_000 : attempts < 20 ? 10_000 : 30_000);
  };
  timer = setTimeout(run, initialDelayMs);
  return () => { stopped = true; clearTimeout(timer); };
}
