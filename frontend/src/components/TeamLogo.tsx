import { useEffect, useState } from 'react';

type ResolvedTheme = 'light' | 'dark';

const readTheme = (): ResolvedTheme =>
  document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';

/** Observes the data-theme attribute on <html> (set by the theme module). */
export function useDataTheme(): ResolvedTheme {
  const [theme, setTheme] = useState<ResolvedTheme>(readTheme);
  useEffect(() => {
    const observer = new MutationObserver(() => setTheme(readTheme()));
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    setTheme(readTheme());
    return () => observer.disconnect();
  }, []);
  return theme;
}

interface TeamLogoProps {
  logo?: string | null;
  logoDark?: string | null;
  abbreviation?: string | null;
  size?: number;
  className?: string;
}

export function TeamLogo({ logo, logoDark, abbreviation, size = 36, className = '' }: TeamLogoProps) {
  const theme = useDataTheme();
  const [failed, setFailed] = useState(false);
  const src = theme === 'dark' && logoDark ? logoDark : logo;

  useEffect(() => setFailed(false), [src]);

  const style = { width: size, height: size };
  if (!src || failed) {
    return (
      <span className={`team-logo team-logo-fallback ${className}`} style={style} aria-hidden="true">
        {(abbreviation || '?').slice(0, 3)}
      </span>
    );
  }
  return (
    <img
      className={`team-logo ${className}`}
      style={style}
      src={src}
      alt={abbreviation || ''}
      width={size}
      height={size}
      loading="lazy"
      onError={() => setFailed(true)}
    />
  );
}
