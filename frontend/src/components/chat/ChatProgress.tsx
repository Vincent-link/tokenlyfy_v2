import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type { ChatController } from '../../hooks/useChatController';
import { engineProgressSteps } from '../../lib/engineEvents';

export function ChatProgress({ controller }: { controller: ChatController }) {
  const { engineEvents, loading, progressSteps, streamingReply } = controller;
  return (<>{loading && (
    <div className="message-row assistant">
      <div className="message-avatar" aria-hidden>
        ◉
      </div>
      <div className="message-bubble assistant">
        <div className="chat-progress" aria-live="polite">
          <div className="chat-progress-title">正在处理请求</div>
          {(progressSteps.length > 0 || engineEvents.length > 0) && (
            <ol>
              {engineProgressSteps(progressSteps, engineEvents).map((step, index) => (
                <li key={`${step}-${index}`}>{step}</li>
              ))}
            </ol>
          )}
          {streamingReply && (
            <div className="message-content chat-streaming-answer">
              <ReactMarkdown remarkPlugins={[remarkGfm]}>{streamingReply}</ReactMarkdown>
            </div>
          )}
        </div>
      </div>
    </div>
  )}</>);
}
