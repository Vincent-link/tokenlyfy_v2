import { useEffect, useState } from 'react';
import { getChatSessions, getChatSessionDetail, type ChatMessageRow, type ChatSessionRow } from '../api/sessions';
import { useTradingContext } from '../context/TradingContext';

export function SessionHistory() {
  const { userId, continueChatSession } = useTradingContext();
  const [sessions, setSessions] = useState<ChatSessionRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [detailMsg, setDetailMsg] = useState<ChatMessageRow[] | null>(null);

  useEffect(() => {
    if (!userId) {
      setSessions([]);
      return;
    }
    setLoading(true);
    setErr(null);
    getChatSessions(userId)
      .then((r) => {
        if (r.ok) setSessions(r.sessions);
        else setErr('加载失败');
      })
      .catch((e) => setErr(String(e)))
      .finally(() => setLoading(false));
  }, [userId]);

  const loadDetail = (sid: string) => {
    if (!userId) return;
    if (expanded === sid) {
      setExpanded(null);
      setDetailMsg(null);
      return;
    }
    setExpanded(sid);
    setDetailMsg(null);
    getChatSessionDetail(userId, sid)
      .then((r) => {
        if (r.ok) setDetailMsg(r.messages);
      })
      .catch(() => setDetailMsg([]));
  };

  if (!userId) {
    return (
      <div className="panel muted dark-panel">
        请先连接钱包并完成同步，以查看历史会话。
      </div>
    );
  }

  return (
    <div className="panel session-history dark-panel">
      <h2 className="panel-title">历史会话</h2>
      {loading && <p className="muted">加载中…</p>}
      {err && <p className="error-text">{err}</p>}
      {!loading && !err && sessions.length === 0 && <p className="muted">暂无会话记录</p>}
      <ul className="session-list">
        {sessions.map((s) => (
          <li key={s.session_id} className="session-item">
            <div className="session-row">
              <button type="button" className="session-title" onClick={() => loadDetail(s.session_id)}>
                {s.title || s.session_id.slice(0, 8)}
              </button>
              <span className="session-meta">{new Date(s.updated_at).toLocaleString()}</span>
              <button type="button" className="link-btn" onClick={() => continueChatSession(s.session_id)}>
                继续对话
              </button>
            </div>
            {expanded === s.session_id && detailMsg && (
              <div className="session-detail">
                {detailMsg.map((m, i) => (
                  <div key={i} className={`mini-msg ${m.role}`}>
                    <strong>{m.role === 'user' ? '你' : '助手'}：</strong>
                    <span>{m.content.slice(0, 500)}{m.content.length > 500 ? '…' : ''}</span>
                  </div>
                ))}
              </div>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
