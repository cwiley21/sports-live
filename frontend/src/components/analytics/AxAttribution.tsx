import '../../styles/Analytics.css';

interface AxAttributionProps {
  /** attribution.ftn: a blitz number is showing. */
  ftn: boolean;
  /** attribution.ngs: a Next Gen Stats metric is showing. */
  ngs: boolean;
  /** Replaces the default FTN sentence when provided. */
  ftnLabel?: string;
}

export function AxAttribution({ ftn, ngs, ftnLabel }: AxAttributionProps) {
  return (
    <footer className="ax-footer">
      Data:{' '}
      <a href="https://nflverse.com" target="_blank" rel="noopener noreferrer">
        nflverse
      </a>{' '}
      (
      <a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noopener noreferrer">
        CC BY 4.0
      </a>
      ).
      {ngs ? ' Next Gen Stats metrics: NFL Next Gen Stats via nflverse.' : ''} NFL-Live aggregates published
      values by game, season and recent window.
      {ftn ? (ftnLabel ? ` ${ftnLabel}` : ' Charting data: FTN Data via nflverse (CC BY-SA 4.0).') : ''}
    </footer>
  );
}
