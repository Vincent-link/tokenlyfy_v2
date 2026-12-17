import { useI18n } from '../i18n/I18nContext';

interface LanguageToggleProps {
  className?: string;
}

export function LanguageToggle({ className = '' }: LanguageToggleProps) {
  const { locale, setLocale } = useI18n();

  return (
    <div
      className={`lang-toggle${className ? ` ${className}` : ''}`}
      role="group"
      aria-label={locale === 'en' ? 'Switch language' : '切换界面语言'}
      data-testid="language-toggle"
    >
      <button
        type="button"
        className={`lang-toggle-btn${locale === 'zh' ? ' is-active' : ''}`}
        aria-pressed={locale === 'zh'}
        onClick={() => setLocale('zh')}
      >
        中文
      </button>
      <button
        type="button"
        className={`lang-toggle-btn${locale === 'en' ? ' is-active' : ''}`}
        aria-pressed={locale === 'en'}
        onClick={() => setLocale('en')}
      >
        EN
      </button>
    </div>
  );
}
