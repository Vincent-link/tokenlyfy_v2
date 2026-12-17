import { memo, useMemo, type ReactNode } from 'react';
import { SafeMarkdown } from './SafeMarkdown';
import { type ChatQuickAction } from '../../api/chat';
import { useI18n } from '../../i18n/I18nContext';
import {
  resolveAssistantNextSteps,
  type InlineNextStepAction,
} from '../../lib/inlineNextSteps';
import {
  formatThinkingDuration,
  parseThinkingSteps,
  summarizeThinkingSteps,
  type ThinkingStep,
} from '../../lib/executionTrace';

export const AssistantMessageContent = memo(function AssistantMessageContent({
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
  const resolved = useMemo(
    () => resolveAssistantNextSteps(content, fallbackActions),
    [content, fallbackActions],
  );
  const actions = resolved.actions;
  if (!actions.length) {
    const cleanContent = [resolved.beforeMarkdown, resolved.afterMarkdown]
      .filter(Boolean)
      .join('\n\n');
    return <><SafeMarkdown>{cleanContent}</SafeMarkdown>{children}</>;
  }
  return (
    <>
      {resolved.beforeMarkdown && (
        <SafeMarkdown>
          {resolved.beforeMarkdown}
        </SafeMarkdown>
      )}
      {children}
      <section className="chat-inline-actions" aria-label={resolved.heading}>
        <div className="chat-inline-actions-title">{resolved.heading}</div>
        <div className={`chat-inline-actions-list${actions.length >= 2 ? ' has-many' : ''}`}>
          {actions.map((action, index) => (
            <button
              key={`${action.id}-${index}`}
              type="button"
              className="chat-inline-action"
              disabled={disabled}
              onClick={() => onAction(action)}
            >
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
        <SafeMarkdown>{resolved.afterMarkdown}</SafeMarkdown>
      )}
    </>
  );
});

export const ThinkingStepTimeline = memo(function ThinkingStepTimeline({
  steps,
}: {
  steps: readonly ThinkingStep[];
}) {
  return (
    <ol className="chat-execution-trace-list">
      {steps.map((step, index) => (
        <li
          key={`${step.title}-${index}`}
          className={`chat-execution-trace-step is-${step.state}`}
        >
          <span className="chat-execution-trace-node" aria-hidden="true">
            {step.state === 'done' && (
              <svg viewBox="0 0 12 12" width="9" height="9" fill="none">
                <path
                  d="M2.5 6.3 4.9 8.7 9.5 3.6"
                  stroke="currentColor"
                  strokeWidth="1.65"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            )}
            {step.state === 'warning' && <span className="chat-execution-trace-node-warn">!</span>}
          </span>
          <div className="chat-execution-trace-step-body">
            <div className="chat-execution-trace-step-head">
              <span className="chat-execution-trace-step-title">{step.title}</span>
              {step.duration && (
                <span className="chat-execution-trace-step-duration">{step.duration}</span>
              )}
            </div>
            {step.detail && (
              <span className="chat-execution-trace-step-detail">{step.detail}</span>
            )}
          </div>
        </li>
      ))}
    </ol>
  );
});

export const ChatExecutionTrace = memo(function ChatExecutionTrace({
  text,
  durationMs,
}: {
  text?: string | null;
  durationMs?: number;
}) {
  const { pick } = useI18n();
  const steps = useMemo(() => parseThinkingSteps(text, { isStreaming: false }), [text]);
  if (!steps.length) return null;
  const durationLabel = formatThinkingDuration(durationMs);
  const summaryPreview = summarizeThinkingSteps(steps, 3);
  return (
    <details className="chat-execution-trace">
      <summary className="chat-execution-trace-summary">
        <span className="chat-execution-trace-lead">
          <span className="chat-execution-trace-dot" aria-hidden="true" />
          <span className="chat-execution-trace-label">
            {durationLabel
              ? pick(`已思考 ${durationLabel}`, `Thought for ${durationLabel}`)
              : pick('思考过程', 'Thinking process')}
          </span>
          <span className="chat-execution-trace-count">
            {pick(`${steps.length} 步`, `${steps.length} steps`)}
          </span>
        </span>
        {summaryPreview && (
          <span className="chat-execution-trace-preview" title={summaryPreview}>
            {summaryPreview}
          </span>
        )}
        <span className="chat-execution-trace-chevron" aria-hidden="true">
          <svg viewBox="0 0 12 12" width="11" height="11" fill="none">
            <path
              d="M4.25 2.75 7.75 6l-3.5 3.25"
              stroke="currentColor"
              strokeWidth="1.5"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        </span>
      </summary>
      <div className="chat-execution-trace-body">
        <ThinkingStepTimeline steps={steps} />
      </div>
    </details>
  );
});
