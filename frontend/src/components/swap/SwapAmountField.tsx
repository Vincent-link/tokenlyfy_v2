
import type { SwapController } from '../../hooks/useSwapController';

export function SwapAmountField({ controller }: { controller: SwapController }) {
  const {
    balanceLoading,
    changeDraftAmount,
    confirming,
    displayedBalance,
    done,
    draft,
    input,
    inputSymbol,
    interactionBlocked,
    isNativeInput,
    maxAmount,
    nativeMaxAmount,
    readOnly,
  } = controller;
  return (<>{!readOnly && (
    <label className="chat-swap-amount-field">
      <span>支付数量</span>
      <span className="chat-swap-amount-control">
        <input
          type="text"
          inputMode="decimal"
          autoComplete="off"
          value={draft.amount}
          disabled={interactionBlocked || confirming || done}
          aria-label={`支付 ${inputSymbol} 数量`}
          onChange={(event) => changeDraftAmount(event.target.value)}
        />
        <strong>{inputSymbol.toUpperCase()}</strong>
        {input && (!isNativeInput || nativeMaxAmount != null) && (
          <button
            type="button"
            className="chat-swap-amount-max"
            disabled={interactionBlocked || maxAmount == null || confirming || done}
            onClick={() => maxAmount != null && changeDraftAmount(maxAmount)}
          >
            {isNativeInput ? '预留费用后最大' : '最大'}
          </button>
        )}
      </span>
      <small>
        {balanceLoading
          ? '正在读取可用余额…'
          : displayedBalance != null
            ? `可用余额：${displayedBalance} ${inputSymbol.toUpperCase()}${isNativeInput ? '（需预留网络费和账户租金；路线变化后会重新核算）' : ''}`
            : '修改数量后，旧报价和待签名交易会立即失效。'}
      </small>
    </label>
  )}</>);
}
