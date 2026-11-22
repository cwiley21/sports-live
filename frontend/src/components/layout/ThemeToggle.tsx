import { useAppStore, type ThemePref } from '../../store/appStore';

const NEXT: Record<ThemePref, ThemePref> = { system: 'light', light: 'dark', dark: 'system' };
const LABEL: Record<ThemePref, string> = { system: 'Auto', light: 'Light', dark: 'Dark' };
const ICON: Record<ThemePref, string> = { system: '\u25D0', light: '\u2600', dark: '\u263E' };

export function ThemeToggle() {
  const pref = useAppStore((s) => s.themePref);
  const setPref = useAppStore((s) => s.setThemePref);

  return (
    <button
      type="button"
      className="theme-toggle"
      onClick={() => setPref(NEXT[pref])}
      aria-label={`Theme: ${LABEL[pref]}. Click to change.`}
      title={`Theme: ${LABEL[pref]}`}
    >
      <span aria-hidden="true">{ICON[pref]}</span> {LABEL[pref]}
    </button>
  );
}
