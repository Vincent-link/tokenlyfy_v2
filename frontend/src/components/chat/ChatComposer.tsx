import { memo, useEffect, useState } from 'react';
import {
  ApiRequestAbortedError
} from '../../api/client';
import type { ChatController } from '../../hooks/useChatController';
import { AssetIdentity } from '../AssetIdentity';

export const ChatComposer = memo(function ChatComposer({ controller }: { controller: ChatController }) {
  const {
    abortControllerRef,
    authReady,
    composerDraft,
    composerInputRef,
    draftAssets,
    historyLoading,
    loading,
    setDraftAssets,
    submitMessage,
  } = controller;
  const [input, setInput] = useState(composerDraft.text);

  useEffect(() => {
    setInput(composerDraft.text);
    composerInputRef.current = composerDraft.text;
  }, [composerDraft.version, composerDraft.text, composerInputRef]);

  const handleChange = (nextValue: string) => {
    composerInputRef.current = nextValue;
    setInput(nextValue);
  };

  const handleSubmit = () => {
    if (!input.trim()) return;
    void submitMessage(input, draftAssets);
  };

  return (<>{draftAssets.length > 0 && (
    <div className="chat-selected-assets" aria-label="本次选择的资产">
      {draftAssets.map(asset => (
        <div className="chat-selected-asset" key={`${asset.symbol}:${asset.mint}`}>
          <AssetIdentity symbol={asset.symbol} mint={asset.mint} />
          <button type="button" aria-label={`取消选择 ${asset.symbol}`} onClick={() => {
            setDraftAssets(previous => previous.filter(item => item !== asset));
          }}>×</button>
        </div>
      ))}
    </div>
  )}
    <div className="chat-input-bar">
      <div className="chat-input-shell">
        <input
          type="text"
          className="chat-input-main"
          value={input}
          onChange={(e) => handleChange(e.target.value)}
          onKeyDown={(e) => {
            if (e.key !== 'Enter') return;
            if (e.nativeEvent?.isComposing || e.keyCode === 229) return;
            handleSubmit();
          }}
          placeholder="加密货币让你困惑？让我们聊聊！"
          disabled={!authReady || loading || historyLoading}
        />
        <button
          type="button"
          className={`chat-send-fab${loading ? ' is-stop' : ''}`}
          disabled={!authReady || historyLoading || (!loading && !input.trim())}
          onClick={() => loading
            ? abortControllerRef.current?.abort(new ApiRequestAbortedError('manual'))
            : handleSubmit()}
        >
          {loading ? '停止' : '发送'}
        </button>
      </div>
    </div></>);
}, (prev, next) => (
  prev.controller.authReady === next.controller.authReady
  && prev.controller.loading === next.controller.loading
  && prev.controller.historyLoading === next.controller.historyLoading
  && prev.controller.composerDraft === next.controller.composerDraft
  && prev.controller.draftAssets === next.controller.draftAssets
));
