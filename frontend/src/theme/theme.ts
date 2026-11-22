import { useAppStore, type ThemePref } from '../store/appStore';

const query = () => window.matchMedia('(prefers-color-scheme: light)');

export function resolveTheme(pref: ThemePref): 'light' | 'dark' {
  if (pref === 'light' || pref === 'dark') return pref;
  return query().matches ? 'light' : 'dark';
}

export function applyTheme(pref: ThemePref): void {
  document.documentElement.dataset.theme = resolveTheme(pref);
}

export function initTheme(): void {
  applyTheme(useAppStore.getState().themePref);
  query().addEventListener('change', () => {
    if (useAppStore.getState().themePref === 'system') {
      applyTheme('system');
    }
  });
  useAppStore.subscribe((state, prev) => {
    if (state.themePref !== prev.themePref) applyTheme(state.themePref);
  });
}
