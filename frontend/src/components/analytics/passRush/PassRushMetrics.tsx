import '../../../styles/Analytics.css';
import type { PassRushPanel } from './passRushModel';

function Value({ text, className }: { text: string | null; className?: string }) {
  return text == null ? (
    <span className={className}>
      <span aria-hidden="true">—</span>
      <span className="ax-sr-only">not available</span>
    </span>
  ) : (
    <span className={className}>{text}</span>
  );
}

const count = (v: number | null) => (v == null ? null : String(v));

/** Text-equivalent metric block for one bucket. Presentational only. */
export function PassRushMetrics({ panel }: { panel: PassRushPanel }) {
  const small = panel.small;
  return (
    <div className={`ax-pr-card${small ? ' ax-pr-card--small' : ''}`}>
      <dl className="ax-pr-dl">
        <div className="ax-pr-row">
          <dt className="ax-pr-label">Completion %</dt>
          <dd className="ax-pr-dd">
            <Value text={panel.rateText} className={`num ax-pr-rate${small ? ' ax-pr-small' : ''}`} />
            {small ? <span className="viz-badge">Small sample</span> : null}
            <span className="ax-pr-body">
              {panel.attempts == null ? <Value text={null} /> : `${panel.attempts} attempts`}
            </span>
          </dd>
        </div>
        <div className="ax-pr-row">
          <dt className="ax-pr-label">Dropbacks</dt>
          <dd className="ax-pr-dd">
            <Value text={count(panel.dropbacks)} className="num ax-pr-display" />
          </dd>
        </div>
        <div className="ax-pr-row">
          <dt className="ax-pr-label">League</dt>
          <dd className="ax-pr-dd ax-pr-body">
            <Value text={panel.leagueRateText} />
          </dd>
        </div>
        <div className="ax-pr-row">
          <dt className="ax-pr-label">vs league</dt>
          <dd className="ax-pr-dd ax-pr-body">
            <Value text={panel.vsLeaguePts} />
          </dd>
        </div>
        {panel.epaPerDropback != null ? (
          <div className="ax-pr-row">
            <dt className="ax-pr-label">EPA per dropback</dt>
            <dd className="ax-pr-dd ax-pr-body">{panel.epaPerDropback}</dd>
          </div>
        ) : null}
      </dl>
    </div>
  );
}
