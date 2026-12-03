import './coverage.css';
import '../../../styles/Analytics.css';
import type { CoveragePanel } from '../passRush/coverageModel';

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

function NotCharted({ text }: { text: string }) {
  return <span className="ax-pr-body cov-notcharted">{text}</span>;
}

/** Text-equivalent metric block for one rusher-count panel. Presentational only. */
export function CoverageMetrics({ panel }: { panel: CoveragePanel }) {
  const small = panel.small;
  const nc = panel.notCharted ? (panel.notChartedText ?? 'not charted') : null;
  return (
    <div className={`ax-pr-card${small ? ' ax-pr-card--small' : ''}`}>
      <dl className="ax-pr-dl">
        <div className="ax-pr-row">
          <dt className="ax-pr-label">Completion %</dt>
          <dd className="ax-pr-dd">
            {nc ? (
              <NotCharted text={nc} />
            ) : (
              <>
                <Value text={panel.rateText} className={`num ax-pr-display ax-pr-rate${small ? ' ax-pr-small' : ''}`} />
                {small ? <span className="viz-badge">Small sample</span> : null}
                <span className="ax-pr-body">
                  <Value text={panel.attemptsText} />
                </span>
              </>
            )}
          </dd>
        </div>
        <div className="ax-pr-row">
          <dt className="ax-pr-label">Sacks</dt>
          <dd className="ax-pr-dd">
            {nc ? (
              <NotCharted text={nc} />
            ) : (
              <>
                <Value text={count(panel.sacks)} className="num ax-pr-heading" />
                <span className="ax-pr-body">
                  <Value text={panel.sacksText} />
                </span>
              </>
            )}
          </dd>
        </div>
        <div className="ax-pr-row">
          <dt className="ax-pr-label">Interceptions</dt>
          <dd className="ax-pr-dd">
            {nc ? (
              <NotCharted text={nc} />
            ) : (
              <>
                <Value text={count(panel.interceptions)} className="num ax-pr-heading" />
                <span className="ax-pr-body">
                  <Value text={panel.interceptionsText} />
                </span>
              </>
            )}
          </dd>
        </div>
        <div className="ax-pr-row">
          <dt className="ax-pr-label">Dropbacks</dt>
          <dd className="ax-pr-dd">
            {nc ? <NotCharted text={nc} /> : <Value text={count(panel.dropbacks)} className="num ax-pr-display" />}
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
            <Value text={panel.vsLeague} />
          </dd>
        </div>
        {panel.epaText != null ? (
          <div className="ax-pr-row">
            <dt className="ax-pr-label">EPA per dropback</dt>
            <dd className="ax-pr-dd ax-pr-body">{panel.epaText}</dd>
          </div>
        ) : null}
      </dl>
    </div>
  );
}
