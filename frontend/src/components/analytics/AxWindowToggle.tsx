import { useId } from 'react';
import type { SeasonType, WindowId, WindowOption } from '../../api/nflAnalytics';
import '../../styles/Analytics.css';

interface AxWindowToggleProps {
  /** Backend-supplied options (text and accessible name); labels are never computed here. */
  windows: WindowOption[];
  window: WindowId;
  onWindow: (w: WindowId) => void;
  seasons?: number[];
  season?: number | null;
  onSeason?: (s: number) => void;
  seasonType?: SeasonType;
  onSeasonType?: (t: SeasonType) => void;
}

const SEASON_TYPES: { id: SeasonType; text: string }[] = [
  { id: 'REG', text: 'Regular season' },
  { id: 'POST', text: 'Postseason' },
  { id: 'BOTH', text: 'Both' },
];

export function AxWindowToggle({
  windows,
  window: active,
  onWindow,
  seasons,
  season,
  onSeason,
  seasonType = 'REG',
  onSeasonType,
}: AxWindowToggleProps) {
  const seasonId = useId();
  const typeId = useId();
  const current = windows.find((w) => w.id === active) ?? windows.find((w) => w.selected);
  const announce = current ? `Showing ${current.accessible}${season ? `, ${season}` : ''}` : '';

  return (
    <>
      {windows.length > 0 ? (
        <div className="ax-toggle" role="group" aria-label="Time window">
          {windows.map((w) => (
            <button
              key={w.id}
              type="button"
              className="ax-toggle__btn"
              aria-pressed={w.id === active}
              aria-label={w.accessible}
              onClick={() => onWindow(w.id)}
            >
              {w.text}
            </button>
          ))}
        </div>
      ) : null}
      {seasons && seasons.length > 0 && onSeason ? (
        <>
          <label htmlFor={seasonId} className="ax-sr-only">
            Season
          </label>
          <select
            id={seasonId}
            className="ax-select"
            value={season ?? ''}
            onChange={(e) => onSeason(Number(e.target.value))}
          >
            {seasons.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </>
      ) : null}
      {onSeasonType ? (
        <>
          <label htmlFor={typeId} className="ax-sr-only">
            Season type
          </label>
          <select
            id={typeId}
            className="ax-select"
            value={seasonType}
            onChange={(e) => onSeasonType(e.target.value as SeasonType)}
          >
            {SEASON_TYPES.map((t) => (
              <option key={t.id} value={t.id}>
                {t.text}
              </option>
            ))}
          </select>
        </>
      ) : null}
      <span className="ax-sr-only" aria-live="polite">
        {announce}
      </span>
    </>
  );
}
