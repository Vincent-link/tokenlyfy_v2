import type { SwapController } from '../../hooks/useSwapController';
import { useI18n } from '../../i18n/I18nContext';

export function SwapAmountField({ controller }: { controller: SwapController }) {
  const { pick } = useI18n();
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
  return (
    <>
      {!readOnly && (
        <label className="chat-swap-amount-field">
          <span>{pick('支付数量', 'Amount to Pay')}</span>
          <span className="chat-swap-amount-control">
            <input
              type="text"
              inputMode="decimal"
              autoComplete="off"
              value={draft.amount}
              disabled={interactionBlocked || confirming || done}
              aria-label={pick(`支付 ${inputSymbol} 数量`, `Amount of ${inputSymbol} to pay`)}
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
                {isNativeInput ? pick('预留费用后最大', 'Max (ex. fee)') : pick('最大', 'Max')}
              </button>
            )}
          </span>
          <small>
            {balanceLoading
              ? pick('正在读取可用余额…', 'Checking available balance…')
              : displayedBalance != null
                ? pick(
                    `可用余额：${displayedBalance} ${inputSymbol.toUpperCase()}${isNativeInput ? '（需预留网络费和账户租金；路线变化后会重新核算）' : ''}`,
                    `Available: ${displayedBalance} ${inputSymbol.toUpperCase()}${isNativeInput ? ' (reserves SOL for network fee & rent)' : ''}`,
                  )
                : pick(
                    '修改数量后，旧报价和待签名交易会立即失效。',
                    'Changing the amount invalidates previous quotes and unsigned transactions.',
                  )}
          </small>
        </label>
      )}
    </>
  );
}
