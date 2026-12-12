import type { ChatQuickAction } from '../api/chat';
import { normalizeChatAssets, type ChatSelectedAsset } from './chatAssets.ts';

interface InlineNextStepBase {
  id: string;
  label: string;
  description: string;
  selected_assets?: ChatSelectedAsset[];
}

export type InlineNextStepAction = InlineNextStepBase & (
  | { kind: 'message'; message: string }
  | { kind: 'navigate'; target: 'portfolio' | 'discover'; message?: string }
  | { kind: 'deposit'; message?: string }
  | { kind: 'trade_control'; control: 'quote' | 'confirm'; message?: string }
);

interface AssistantNextSteps {
  beforeMarkdown: string;
  afterMarkdown: string;
  heading: string;
  actions: InlineNextStepAction[];
}

/** Validate the transport shape only; the backend owns action semantics. */
export function quickActionsToInlineNextSteps(
  actions?: readonly unknown[] | null,
): InlineNextStepAction[] {
  if (!Array.isArray(actions)) return [];
  const result: InlineNextStepAction[] = [];
  for (const value of actions) {
    if (!value || typeof value !== 'object' || Array.isArray(value)) continue;
    const action = value as Record<string, unknown>;
    if (
      typeof action.id !== 'string' ||
      typeof action.label !== 'string' ||
      (action.description !== undefined && typeof action.description !== 'string') ||
      (action.message !== undefined && typeof action.message !== 'string')
    ) continue;
    const id = action.id.trim();
    const label = action.label.trim();
    const message = typeof action.message === 'string' ? action.message : undefined;
    if (
      !id || id.length > 160 ||
      !label || label.length > 140 ||
      (message !== undefined && message.length > 180)
    ) continue;
    const base = {
      id,
      label,
      description: typeof action.description === 'string' ? action.description : '',
      ...(action.selected_assets !== undefined && { selected_assets: normalizeChatAssets(action.selected_assets) }),
    };
    switch (action.kind) {
      case 'message':
        if (message?.trim()) result.push({ ...base, kind: 'message', message });
        break;
      case 'navigate':
        if (action.target === 'portfolio' || action.target === 'discover') {
          result.push({ ...base, kind: 'navigate', target: action.target, message });
        }
        break;
      case 'deposit':
        result.push({ ...base, kind: 'deposit', message });
        break;
      case 'trade_control':
        if (action.control === 'quote' || action.control === 'confirm') {
          result.push({ ...base, kind: 'trade_control', control: action.control, message });
        }
        break;
    }
    if (result.length === 6) break;
  }
  return result;
}

interface InlineNextStepHandlers {
  sendMessage: (message: string, selectedAssets?: ChatSelectedAsset[]) => void;
  navigate: (target: 'portfolio' | 'discover') => void;
  openDeposit: () => void;
  showTradeControl: (control: 'quote' | 'confirm') => void;
}

/** Labels and messages never select a UI operation. */
export function dispatchInlineNextStep(
  action: InlineNextStepAction,
  handlers: InlineNextStepHandlers,
): void {
  switch (action.kind) {
    case 'message':
      handlers.sendMessage(action.message, action.selected_assets);
      break;
    case 'navigate':
      handlers.navigate(action.target);
      break;
    case 'deposit':
      handlers.openDeposit();
      break;
    case 'trade_control':
      handlers.showTradeControl(action.control);
      break;
  }
}

/** Historical prose remains prose, including when structured actions are absent. */
export function resolveAssistantNextSteps(
  markdown: string,
  structuredActions?: ChatQuickAction[] | null,
): AssistantNextSteps {
  return {
    beforeMarkdown: markdown,
    afterMarkdown: '',
    heading: '下一步你可以',
    actions: quickActionsToInlineNextSteps(structuredActions),
  };
}
