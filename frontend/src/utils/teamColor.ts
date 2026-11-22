// Picks a team accent color (primary or alternate) with enough contrast against the theme
// background. Intended for borders / washes only, never for text.
const DARK_BG = '#0b1020';
const LIGHT_BG = '#ffffff';

const toHex = (c?: string | null): string | null => {
  if (!c) return null;
  const h = c.trim().replace(/^#/, '');
  if (/^[0-9a-fA-F]{6}$/.test(h)) return `#${h}`;
  if (/^[0-9a-fA-F]{3}$/.test(h)) return `#${h[0]}${h[0]}${h[1]}${h[1]}${h[2]}${h[2]}`;
  return null;
};

const luminance = (hex: string): number => {
  const ch = [1, 3, 5].map((i) => {
    const v = parseInt(hex.slice(i, i + 2), 16) / 255;
    return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2];
};

const contrast = (a: string, b: string): number => {
  const la = luminance(a);
  const lb = luminance(b);
  return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
};

export function pickAccent(
  color: string | null | undefined,
  alternateColor: string | null | undefined,
  theme: 'light' | 'dark',
): string {
  const bg = theme === 'dark' ? DARK_BG : LIGHT_BG;
  const candidates = [toHex(color), toHex(alternateColor)].filter((c): c is string => !!c);
  let best: string | null = null;
  let bestRatio = 0;
  for (const c of candidates) {
    const r = contrast(c, bg);
    if (r > bestRatio) {
      best = c;
      bestRatio = r;
    }
  }
  return best && bestRatio >= 2 ? best : 'var(--accent-blue)';
}
