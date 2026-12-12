import type { ChatTradeStatusPayload } from '../../api/chat';
import type { SwapDraftEdits } from '../../lib/swapDraftPersistence';

export interface ChatSwapReviewCardHandle {
  showQuote: () => void;
  revealForConfirmation: () => void;
}

export interface SwapReviewProps {
  amount: string;
  inputSymbol: string;
  outputSymbol: string;
  inputMint?: string;
  outputMint?: string;
  autoPreview?: boolean;
  /** 历史卡保留只读；主动重新报价时由父组件创建新的会话请求。 */
  readOnly?: boolean;
  invalidatedReason?: string;
  tradeStatus?: ChatTradeStatusPayload | null;
  slippageBps?: number;
  onDraftChange?: (draft: SwapDraftEdits) => void;
  onRequestFreshQuote?: () => void;
  freshQuoteDisabled?: boolean;
  sessionId?: string;
  onRequestDeposit?: () => void;
  onTradeStatus?: (status: ChatTradeStatusPayload) => void;
  onSwapSuccess?: (detail: {
    requestId: string;
    amount: string;
    inputSymbol: string;
    outputSymbol: string;
    inputMint?: string;
    outputMint?: string;
    outputAmount?: string;
    signature: string;
  }) => void;
}
