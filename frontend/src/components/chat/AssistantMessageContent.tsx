import { type ReactNode } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  type ChatQuickAction
} from '../../api/chat';
import {
  resolveAssistantNextSteps,
  type InlineNextStepAction
} from '../../lib/inlineNextSteps';

export function AssistantMessageContent({
  content,
  fallbackActions,
  disabled,
  onAction,
  children,
}: {
  content: string;
  fallbackActions?: ChatQuickAction[];
  disabled: boolean;
  onAction: (action: InlineNextStepAction) => void;
  children?: ReactNode;
}) {
  const resolved = resolveAssistantNextSteps(content, fallbackActions);
  const actions = resolved.actions;
  if (!actions.length) {
    const cleanContent = [resolved.beforeMarkdown, resolved.afterMarkdown]
      .filter(Boolean)
      .join('\n\n');
    return <><ReactMarkdown remarkPlugins={[remarkGfm]}>{cleanContent}</ReactMarkdown>{children}</>;
  }
  return (
    <>
      {resolved.beforeMarkdown && (
        <ReactMarkdown remarkPlugins={[remarkGfm]}>
          {resolved.beforeMarkdown}
        </ReactMarkdown>
      )}
      {children}
      <section className="chat-inline-actions" aria-label={resolved.heading}>
        <div className="chat-inline-actions-title">{resolved.heading}</div>
        <div className={`chat-inline-actions-list${actions.length >= 3 ? ' has-many' : ''}`}>
          {actions.map((action, index) => (
            <button
              key={`${action.id}-${index}`}
              type="button"
              className="chat-inline-action"
              disabled={disabled}
              onClick={() => onAction(action)}
            >
              <span className="chat-inline-action-index">{index + 1}</span>
              <span className="chat-inline-action-copy">
                <strong>{action.label}</strong>
                {action.description && <small>{action.description}</small>}
              </span>
              <span className="chat-inline-action-arrow" aria-hidden>→</span>
            </button>
          ))}
        </div>
      </section>
      {resolved.afterMarkdown && (
        <ReactMarkdown remarkPlugins={[remarkGfm]}>{resolved.afterMarkdown}</ReactMarkdown>
      )}
    </>
  );
}

export function ChatExecutionTrace({ text }: { text: string }) {
  return (
    <details className="chat-execution-trace">
      <summary className="chat-execution-trace-summary">本次查询记录</summary>
      <div className="chat-execution-trace-body">{text}</div>
    </details>
  );
}
