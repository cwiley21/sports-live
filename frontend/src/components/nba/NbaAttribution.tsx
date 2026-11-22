import '../../styles/Analytics.css';
import '../../styles/AnalyticsNba.css';

interface NbaAttributionProps {
  /** attribution.nba_stats: a stats.nba.com value is showing. */
  nbaStats: boolean;
  /** attribution.derived_calc_version: a derived value is showing (null when none is). */
  derivedVersion: number | null;
}

/** Names only the sources shown on the page (UI-SPEC Copywriting, attribution footer). */
export function NbaAttribution({ nbaStats, derivedVersion }: NbaAttributionProps) {
  return (
    <footer className="ax-footer">
      {nbaStats ? (
        <>
          Source:{' '}
          <a href="https://www.nba.com/stats" target="_blank" rel="noopener noreferrer">
            stats.nba.com
          </a>
          .{' '}
        </>
      ) : null}
      {derivedVersion !== null ? `Calculated values: our calculation (v${derivedVersion}) from ESPN box scores. ` : ''}
      Figures are aggregated by game, season and recent window.
    </footer>
  );
}
