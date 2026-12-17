import { useState } from 'react';
import {
  confirmMemoryCandidates,
  dismissMemoryProposal,
  forgetMemories,
  type MemoryUpdatePayload,
  type UserMemoryItem,
} from '../api/memory';
import type { Locale } from '../i18n';
import { useI18n } from '../i18n/I18nContext';

function scopeLabel(item: UserMemoryItem, locale: Locale): string {
  if (locale === 'en') {
    if (item.memory_type === 'constraint') return 'Trade Rule';
    if (item.memory_type === 'preference') return 'Preference';
    if (item.memory_type === 'thesis') return 'Thesis';
    if (item.memory_type === 'watchlist') return 'Watchlist';
    return 'Memory';
  }
  if (item.memory_type === 'constraint') return '交易约束';
  if (item.memory_type === 'preference') return '用户偏好';
  if (item.memory_type === 'thesis') return '投资观点';
  if (item.memory_type === 'watchlist') return '观察资产';
  return '长期记忆';
}

export function ChatMemoryCard({
  value,
  sessionId,
  sourceMessageId,
  disabled = false,
  onChange,
}: {
  value: MemoryUpdatePayload;
  sessionId?: string;
  sourceMessageId?: number;
  disabled?: boolean;
  onChange?: (value: MemoryUpdatePayload) => void;
}) {
  const { locale, pick } = useI18n();
  const [current, setCurrent] = useState(value);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const update = (next: MemoryUpdatePayload) => {
    setCurrent(next);
    onChange?.(next);
  };

  const confirmAll = async () => {
    setWorking(true);
    setError(null);
    try {
      const response = await confirmMemoryCandidates(current.items, sessionId, sourceMessageId);
      const stored = response.memories || (response.memory ? [response.memory] : []);
      update(
        response.memory_update || {
          action: 'stored',
          title: pick('已记住', 'Saved to memory'),
          items: stored,
          can_undo: true,
        },
      );
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : pick('保存记忆失败', 'Failed to save memory'));
    } finally {
      setWorking(false);
    }
  };

  const undoAll = async () => {
    const ids = current.items.map((item) => item.id).filter((id): id is string => Boolean(id));
    if (!ids.length) return;
    setWorking(true);
    setError(null);
    try {
      const response = await forgetMemories(ids, sessionId, sourceMessageId);
      update(
        response.memory_update || {
          action: 'forgotten',
          title: pick('已撤销这次记忆', 'Memory undone'),
          items: [],
          count: response.forgotten ?? ids.length,
        },
      );
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : pick('撤销失败', 'Undo failed'));
    } finally {
      setWorking(false);
    }
  };

  const dismissProposal = async () => {
    setError(null);
    if (!sessionId || sourceMessageId == null) {
      update({
        action: 'rejected',
        title: pick('仅本次使用，未保存长期记忆', 'Used for this chat only — not saved'),
        items: [],
      });
      return;
    }
    setWorking(true);
    try {
      const response = await dismissMemoryProposal(sessionId, sourceMessageId);
      update(
        response.memory_update || {
          action: 'rejected',
          title: pick('仅本次使用，未保存长期记忆', 'Used for this chat only — not saved'),
          items: [],
        },
      );
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : pick('操作失败', 'Action failed'));
    } finally {
      setWorking(false);
    }
  };

  const isProposal = current.action === 'proposed';
  const canUndo = current.action === 'stored' && current.can_undo && current.items.some((item) => item.id);
  const visibleItems = current.items.slice(0, 8);

  return (
    <section className={`chat-memory-card action-${current.action}`} aria-label={current.title}>
      <div className="chat-memory-card-heading">
        <span className="chat-memory-card-icon" aria-hidden>✦</span>
        <strong>{current.title}</strong>
      </div>
      {visibleItems.length > 0 && (
        <ul className="chat-memory-card-list">
          {visibleItems.map((item, index) => (
            <li key={item.id || `${item.memory_key}-${index}`}>
              <span>{scopeLabel(item, locale)}</span>
              <strong>{item.content}</strong>
            </li>
          ))}
        </ul>
      )}
      {current.items.length > visibleItems.length && (
        <p className="chat-memory-card-more">
          {pick(
            `另有 ${current.items.length - visibleItems.length} 条`,
            `+${current.items.length - visibleItems.length} more`,
          )}
        </p>
      )}
      {error && <p className="chat-memory-card-error" role="alert">{error}</p>}
      {(isProposal || canUndo) && (
        <div className="chat-memory-card-actions">
          {isProposal && (
            <>
              <button type="button" disabled={disabled || working} onClick={() => void confirmAll()}>
                {working ? pick('保存中…', 'Saving…') : pick('保存偏好', 'Save preference')}
              </button>
              <button
                type="button"
                className="secondary"
                disabled={disabled || working}
                onClick={() => void dismissProposal()}
              >
                {pick('仅本次使用', 'This chat only')}
              </button>
              <span>
                {pick('只有确认后才会跨新对话使用', 'Only applied across future chats after confirmation')}
              </span>
            </>
          )}
          {canUndo && (
            <button
              type="button"
              className="secondary"
              disabled={disabled || working}
              onClick={() => void undoAll()}
            >
              {working ? pick('撤销中…', 'Undoing…') : pick('撤销记忆', 'Undo')}
            </button>
          )}
        </div>
      )}
    </section>
  );
}
