import { Link } from 'react-router-dom';
import { useI18n } from '../../i18n/I18nContext';
import { getDiscoveryCompareAction } from '../../lib/discoveryQuote';
import styles from './AssetCompareTray.module.css';
import { DiscoveryTokenIcon, type CompareCandidateItem } from './DiscoveryTokenIcon';

export function AssetCompareTray({
  compareList,
  compareAction,
  onRemove,
  onClear,
}: {
  compareList: CompareCandidateItem[];
  compareAction: ReturnType<typeof getDiscoveryCompareAction>;
  onRemove: (mint: string) => void;
  onClear: () => void;
}) {
  const { pick } = useI18n();

  return (
    <div
      className={styles.tray}
      role="region"
      aria-label={pick('代币对比栏', 'Token comparison tray')}
    >
      <div className={styles.chips}>
        {compareList.map((item) => (
          <span key={item.mint} className={styles.chip}>
            <DiscoveryTokenIcon
              src={item.logo_uri}
              symbol={item.symbol}
              size={18}
              fallbackClassName={styles.chipDot}
            />
            <strong>{item.symbol}</strong>
            <button
              type="button"
              aria-label={pick(`移除 ${item.symbol}`, `Remove ${item.symbol}`)}
              onClick={() => onRemove(item.mint)}
            >
              ×
            </button>
          </span>
        ))}
        {compareList.length === 1 && (
          <span className={styles.hint}>
            {pick('再选 1 个代币即可让 Agent 深度对比', 'Pick 1 more token to compare')}
          </span>
        )}
      </div>
      <div className={styles.actions}>
        {compareAction && compareList.length >= 2 && (
          <Link className="btn-primary-sm" to="/chat" state={compareAction}>
            {pick(
              `让 Agent 对比 ${compareList[0].symbol} vs ${compareList[1].symbol} →`,
              `Compare ${compareList[0].symbol} vs ${compareList[1].symbol} →`,
            )}
          </Link>
        )}
        <button
          type="button"
          className={styles.clear}
          onClick={onClear}
        >
          {pick('清空', 'Clear')}
        </button>
      </div>
    </div>
  );
}
