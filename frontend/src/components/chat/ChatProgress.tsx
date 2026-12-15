import { useEffect, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type { ChatController } from '../../hooks/useChatController';
import { engineProgressSteps } from '../../lib/engineEvents';
import {
  formatThinkingDuration,
  parseThinkingSteps,
  summarizeThinkingSteps,
  type ThinkingStep,
} from '../../lib/executionTrace';
import { ThinkingStepTimeline } from './AssistantMessageContent';

const INITIAL_THINKING_STEP: ThinkingStep = {
  title: '理解问题',
  detail: '正在解析意图并准备链上上下文',
  state: 'active',
};

export function ChatProgress({ controller }: { controller: ChatController }) {
  const {
    engineEvents,
    loading,
    progressSteps,
    streamingReply,
    thinkingDurationMs,
    thinkingStartedAt,
  } = controller;

  const isAnswering = streamingReply.trim().length > 0;
  const [expanded, setExpanded] = useState(true);
  const [manualToggle, setManualToggle] = useState(false);
  const [liveElapsedMs, setLiveElapsedMs] = useState(0);

  useEffect(() => {
    if (!loading) {
      setExpanded(true);
      setManualToggle(false);
      setLiveElapsedMs(0);
      return;
    }
    setExpanded(true);
    setManualToggle(false);
  }, [loading, thinkingStartedAt]);

  useEffect(() => {
    if (!loading || !isAnswering || manualToggle) return;
    setExpanded(false);
  }, [loading, isAnswering, manualToggle]);

  useEffect(() => {
    if (!loading || isAnswering || thinkingStartedAt == null) return;
    const updateElapsed = () => setLiveElapsedMs(Math.max(0, Date.now() - thinkingStartedAt));
    updateElapsed();
    const timer = window.setInterval(updateElapsed, 100);
    return () => window.clearInterval(timer);
  }, [loading, isAnswering, thinkingStartedAt]);

  if (!loading) return null;

  const mergedSteps = engineProgressSteps(progressSteps, engineEvents);
  const parsedSteps = parseThinkingSteps(mergedSteps, { isStreaming: !isAnswering });
  const steps: ThinkingStep[] = parsedSteps.length > 0
    ? parsedSteps
    : [{ ...INITIAL_THINKING_STEP, state: isAnswering ? 'done' : 'active' }];
  const activeStep = [...steps].reverse().find((step) => step.state === 'active') ?? steps[steps.length - 1];
  const displayDurationMs = isAnswering
    ? (thinkingDurationMs ?? liveElapsedMs)
    : liveElapsedMs;
  const durationLabel = formatThinkingDuration(displayDurationMs);
  const summaryPreview = isAnswering
    ? summarizeThinkingSteps(steps, 3)
    : activeStep.title;

  return (
    <div className="message-row assistant">
      <div className={`message-avatar${isAnswering ? '' : ' is-thinking'}`} aria-hidden>
        ◉
      </div>
      <div className="message-bubble assistant">
        <div className="chat-progress" aria-live="polite">
          <div className={`chat-execution-trace chat-thinking-card${isAnswering ? ' is-done' : ' is-live'}${expanded ? ' is-open' : ''}`}>
            <button
              type="button"
              className="chat-execution-trace-summary chat-thinking-toggle"
              aria-expanded={expanded}
              onClick={() => {
                setManualToggle(true);
                setExpanded((previous) => !previous);
              }}
            >
              <span className="chat-execution-trace-lead">
                <span
                  className={isAnswering ? 'chat-execution-trace-dot' : 'chat-progress-dot'}
                  aria-hidden="true"
                />
                <span className="chat-execution-trace-label">
                  {isAnswering
                    ? (durationLabel ? `已思考 ${durationLabel}` : '已完成思考')
                    : (durationLabel ? `正在思考 · ${durationLabel}` : '正在思考')}
                </span>
                {parsedSteps.length > 0 && (
                  <span className="chat-execution-trace-count">{parsedSteps.length} 步</span>
                )}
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
            </button>
            {expanded && (
              <div className="chat-execution-trace-body">
                <ThinkingStepTimeline steps={steps} />
              </div>
            )}
          </div>
          {streamingReply && (
            <div className="message-content chat-streaming-answer">
              <ReactMarkdown remarkPlugins={[remarkGfm]}>{streamingReply}</ReactMarkdown>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
