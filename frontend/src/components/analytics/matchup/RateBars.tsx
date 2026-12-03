import '../../../styles/Analytics.css';
export const RATE_AXIS_MIN = 0;
export const RATE_AXIS_MAX = 100;
/** Common symmetric span (percentage points) for every difference bar on both sides. */
export const DIFF_AXIS_SPAN = 50;

interface Props {
  label: string;
  /** Completion rate as a fraction (0..1), or null. */
  rate: number | null;
  rateText: string | null;
  leagueRate: number | null;
  /** Pre-formatted signed text, for example "-23.5 pts", or null. */
  vsLeaguePts: string | null;
}

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
const pct = (v: number) => `${Number((v * 100).toFixed(2))}%`;

function Dash() {
  return (
    <>
      <span aria-hidden="true">—</span>
      <span className="ax-sr-only">not available</span>
    </>
  );
}

/**
 * Completion bar on a fixed 0 to 100% axis plus a league tick, and a neutral difference bar
 * around 0 with the same symmetric axis for every bucket and side. Props only: no data access.
 */
export function RateBars({ label, rate, rateText, leagueRate, vsLeaguePts }: Props) {
  const diffPts = rate != null && leagueRate != null ? (rate - leagueRate) * 100 : null;
  const half = DIFF_AXIS_SPAN;
  const diffClamped = diffPts == null ? 0 : clamp(diffPts, -half, half);
  const diffLeft = diffClamped >= 0 ? 50 : 50 + (diffClamped / (2 * half)) * 100;
  const diffWidth = (Math.abs(diffClamped) / (2 * half)) * 100;
  return (
    <div className="ax-rb">
      <div className="ax-rb-row">
        <span className="ax-rb-label">{label}</span>
        <div
          className="ax-rb-track"
          data-axis-min={RATE_AXIS_MIN}
          data-axis-max={RATE_AXIS_MAX}
          role="img"
          aria-label={`${label}: ${rateText ?? 'not available'}`}
        >
          {rate != null ? <div className="ax-rb-fill" style={{ width: pct(clamp(rate, 0, 1)) }} /> : null}
          {leagueRate != null ? (
            <div className="ax-rb-tick" style={{ left: pct(clamp(leagueRate, 0, 1)) }} title="League" />
          ) : null}
        </div>
        <span className="ax-rb-value num">{rate != null && rateText ? rateText : <Dash />}</span>
      </div>
      <div className="ax-rb-row">
        <span className="ax-rb-label">vs league</span>
        <div
          className="ax-rb-track ax-rb-track--diff"
          data-axis-min={-half}
          data-axis-max={half}
          role="img"
          aria-label={`${label} vs league: ${vsLeaguePts ?? 'not available'}`}
        >
          {diffPts != null ? (
            <div
              className="ax-rb-diff"
              style={{ left: `${Number(diffLeft.toFixed(2))}%`, width: `${Number(diffWidth.toFixed(2))}%` }}
            />
          ) : null}
          <div className="ax-rb-zero" />
        </div>
        <span className="ax-rb-value num">{vsLeaguePts ?? <Dash />}</span>
      </div>
    </div>
  );
}
