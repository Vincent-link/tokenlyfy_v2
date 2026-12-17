import { useCallback, useEffect, useMemo, useSyncExternalStore, type ReactNode } from 'react';
import {
  LOCALE_STORAGE_KEY,
  getLocale,
  normalizeLocale,
  setLocale,
  subscribeLocale,
  syncDocumentLocale,
  toggleLocale,
  type Locale,
} from './index';

export type { Locale };

export function I18nProvider({ children }: { children: ReactNode }) {
  const locale = useSyncExternalStore<Locale>(subscribeLocale, getLocale, () => 'zh');

  useEffect(() => {
    syncDocumentLocale(locale);
  }, [locale]);

  useEffect(() => {
    if (typeof window === 'undefined') return;
    const onStorage = (event: StorageEvent) => {
      if (event.key === LOCALE_STORAGE_KEY && event.newValue) {
        setLocale(normalizeLocale(event.newValue));
      }
    };
    window.addEventListener('storage', onStorage);
    return () => window.removeEventListener('storage', onStorage);
  }, []);

  return <>{children}</>;
}

export function useI18n() {
  const locale = useSyncExternalStore<Locale>(subscribeLocale, getLocale, () => 'zh');
  const isEn = locale === 'en';
  const pick = useCallback(<T,>(zh: T, en: T): T => (locale === 'en' ? en : zh), [locale]);
  return useMemo(
    () => ({
      locale,
      isEn,
      setLocale,
      toggleLocale,
      pick,
    }),
    [locale, isEn, pick],
  );
}
