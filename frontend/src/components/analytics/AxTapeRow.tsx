import type { CSSProperties } from 'react';
import type { OutlookTapeRow } from '../../api/nflAnalytics';
import { formatValue } from './axFormat';
import type { AxBarProps } from './AxPercentBar';
import '../../styles/Analytics.css';

const Z_CLAMP = 2.5;

interface AxTapeRowProps extends AxBarProps {
  row: OutlookTapeRow;
  awayAbbr: string;
  homeAbbr: string;
  /** Plain-text verdict shown beneath the track (from the API group verdict). */
  verdict?: string | null;
}

/** z arrives oriented (higher is better) and clamped; map to 0..100% along the shared track. */
const pos = (z: number | null | undefined): number => {
  const v = typeof z === 'number' && Number.isFinite(z) ? Math.max(-Z_CLAMP, Math.min(Z_CLAMP, z)) : 0;
  return ((v + Z_CLAMP) / (2 * Z_CLAMP)) * 100;
};

export function AxTapeRow({ row, awayAbbr, homeAbbr, verdict, metricKey, highlighted, onHover, onSelect }: AxTapeRowProps) {
  const away = formatValue(row.away_value, row.format);
  const home = formatValue(row.home_value, row.format);
  if (!away || !home) return null;
  const awayStyle = { left: `${pos(row.away_z)}%` } as CSSProperties;
  const homeStyle = { left: `${pos(row.home_z)}%` } as CSSProperties;

  return (
    <div
      className={`ax-tape${highlighted ? ' is-highlighted' : ''}`}
      onMouseEnter={() => onHover?.(metricKey)}
      onMouseLeave={() => onHover?.(null)}
      onFocus={() => onHover?.(metricKey)}
      onBlur={() => onHover?.(null)}
      onClick={() => onSelect?.(metricKey)}
    >
      <span className="ax-tape__label">{row.label}</span>
      <span className="ax-tape__val">
        {awayAbbr} {away}
      </span>
      <div className="ax-tape__track" aria-hidden="true">
        <div className="ax-tape__center" />
        <div className="ax-tape__marker ax-tape__marker--away" style={awayStyle} />
        <div className="ax-tape__marker ax-tape__marker--home" style={homeStyle} />
      </div>
      <span className="ax-tape__val">
        {homeAbbr} {home}
      </span>
      {verdict ? <span className="ax-tape__verdict">{verdict}</span> : null}
    </div>
  );
}
