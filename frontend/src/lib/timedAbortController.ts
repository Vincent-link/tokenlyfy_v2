export interface TimedAbortController {
  controller: AbortController;
  didTimeout: () => boolean;
  clear: () => void;
}

export interface DeadlineState {
  elapsedSeconds: number;
  expired: boolean;
}

/** Pure deadline calculation shared by the visible clock and its UI watchdog. */
export function deadlineState(
  startedAtMs: number,
  nowMs: number,
  timeoutMs: number,
): DeadlineState {
  const safeTimeoutMs = Math.max(1, timeoutMs);
  const elapsedMs = Math.max(0, nowMs - startedAtMs);
  return {
    elapsedSeconds: Math.min(
      Math.floor(elapsedMs / 1000),
      Math.floor(safeTimeoutMs / 1000),
    ),
    expired: elapsedMs >= safeTimeoutMs,
  };
}

/** Abort a browser request after a hard deadline while preserving manual-abort semantics. */
export function createTimedAbortController(
  timeoutMs: number,
  onTimeout?: () => void,
): TimedAbortController {
  const controller = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => {
    // A manual cancel/unmount has already settled the owner. Do not report it
    // later as a timeout or invoke a React state callback after unmount.
    if (controller.signal.aborted) return;
    timedOut = true;
    controller.abort();
    onTimeout?.();
  }, Math.max(1, timeoutMs));
  return {
    controller,
    didTimeout: () => timedOut,
    clear: () => clearTimeout(timer),
  };
}
