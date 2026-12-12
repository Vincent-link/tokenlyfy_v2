import {
  ApiRequestAbortedError
} from '../../api/client';
import type { ChatController } from '../../hooks/useChatController';
import { AssetIdentity } from '../AssetIdentity';

export function ChatComposer({ controller }: { controller: ChatController }) {
  const {
    abortControllerRef,
    authReady,
    draftAssets,
    historyLoading,
    input,
    loading,
    setDraftAssets,
    setInput,
    submitMessage,
  } = controller;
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
      <input
        type="text"
        className="chat-input-main"
        value={input}
        onChange={(e) => setInput(e.target.value)}
        onKeyDown={(e) => e.key === 'Enter' && void submitMessage()}
        placeholder="加密货币让您困惑？让我们聊聊！"
        disabled={!authReady || loading || historyLoading}
      />
      <button
        type="button"
        className={`chat-send-fab${loading ? ' is-stop' : ''}`}
        disabled={!authReady || historyLoading}
        onClick={() => loading
          ? abortControllerRef.current?.abort(new ApiRequestAbortedError('manual'))
          : void submitMessage()}
      >
        {loading ? '停止' : '发送'}
      </button>
    </div></>);
}
