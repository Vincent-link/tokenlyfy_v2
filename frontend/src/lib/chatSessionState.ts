export interface ChatSessionAuthState {
  authReady: boolean;
  userId?: string;
  previousUserId?: string;
  currentSessionId?: string;
  storedSessionId?: string;
}

export interface ChatSessionAuthResolution {
  action: 'wait' | 'preserve' | 'restore' | 'clear';
  sessionId?: string;
}

/**
 * Resolve chat-session state only after server auth has finished loading.
 * This prevents the initial anonymous render from erasing a valid persisted session.
 */
export function resolveChatSessionAfterAuth(
  state: ChatSessionAuthState,
): ChatSessionAuthResolution {
  if (!state.authReady) {
    return { action: 'wait', sessionId: state.currentSessionId };
  }
  if (!state.userId) {
    return { action: 'clear' };
  }
  if (state.previousUserId && state.previousUserId !== state.userId) {
    return { action: 'clear' };
  }
  if (!state.currentSessionId && state.storedSessionId) {
    return { action: 'restore', sessionId: state.storedSessionId };
  }
  return { action: 'preserve', sessionId: state.currentSessionId };
}
