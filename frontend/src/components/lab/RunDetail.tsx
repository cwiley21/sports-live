import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import type { AxiosError } from 'axios';
import { AxError, AxSkeleton } from '../analytics/AxStates';
import { AxNumeralStrip, AxNumeralTile } from '../analytics/AxNumeralTile';
import { useLabRun } from '../../hooks/useLab';
import { hasLabErrorCode, type RunResults, type RunStatus, type RunView } from '../../api/labClient';
import { TIMEOUT_COPY, runFailedCopy, targetLabel } from './RunsList';
import { CalibrationChart } from './CalibrationChart';
import { CoefficientChart } from './CoefficientChart';
import { useAppStore } from '../../store/appStore';
import { ResultsTables } from './ResultsTables';
import { fmtCi, fmtInt, fmtNum, fmtUnit } from './format';

const STATUS_LABEL: Record<RunStatus, string> = {
  queued: 'Queued',
  running: 'Running',
  succeeded: 'Succeeded',
  failed: 'Failed',
  timed_out: 'Timed out',
};
const STATUS_MARK: Record<RunStatus, string> = { queued: '○', running: '◐', succeeded: '✓', failed: '✕', timed_out: '⏱' };

export const UNAVAILABLE_COPY = 'This run is unavailable. Return to the runs list.';
const RUNS_LINK = { pathname: '/analytics', search: '?tab=lab' };

function Back() {
  return (
    <Link to={RUNS_LINK} className="lab-run__link">
      Back to runs
    </Link>
  );
}

function Progress({ run }: { run: RunView }) {
  if (run.status !== 'running' && run.status !== 'queued') return null;
  const done = run.progress?.folds_done;
  const total = run.progress?.folds_total;
  if (typeof total === 'number' && total > 0 && typeof done === 'number') {
    return (
      <div className="lab-run__progress">
        <progress value={Math.min(done, total)} max={total} aria-label="Backtest progress" />
        <span className="lab-num">
          {done} of {total} folds
        </span>
      </div>
    );
  }
  return (
    <div className="lab-run__progress">
      <progress aria-label="Backtest progress" />
      <span className="muted">
        {typeof done === 'number' ? `${done} folds done` : run.status === 'queued' ? 'Waiting for a worker' : 'Working'}
      </span>
    </div>
  );
}

function Tile({ value, caption, note, sample, lead }: { value: string; caption: string; note: string; sample?: string; lead?: boolean }) {
  return (
    <AxNumeralTile value={value} caption={caption} lead={lead} sample={sample} reference={<span className="ax-numeral__caption">{note}</span>} />
  );
}

function Summary({ r }: { r: RunResults }) {
  const continuous = r.target_kind === 'continuous' || (!!r.metrics && !r.overall);
  const folds = typeof r.n_folds === 'number' ? r.n_folds : r.folds?.length;
  const skipped = r.skipped_folds ?? 0;
  const tiles: ReactNode[] = [];
  tiles.push(<Tile key="n" value={fmtInt(r.n_predictions)} caption="Predictions scored" note="Out-of-sample games" />);
  if (continuous) {
    const m = r.metrics?.model;
    const diffs = Object.entries(r.metrics?.vs_baseline ?? {}).filter(([, d]) => d && typeof d.mae_diff === 'number');
    // Toughest baseline: the one the model beats by least (largest MAE difference).
    diffs.sort((a, b) => (a[1]?.mae_diff ?? 0) - (b[1]?.mae_diff ?? 0));
    const best = diffs[diffs.length - 1];
    const d = best?.[1];
    tiles.push(
      <Tile
        key="p"
        value={fmtUnit(m?.mae, 2, 'points')}
        caption="Mean absolute error"
        note={
          d
            ? `${fmtNum(d.mae_diff, 2, true)} points vs ${best?.[0]}; ${fmtCi(d.ci ?? null, 2, true, ' points')}`
            : 'Comparison unavailable'
        }
        sample={d?.n_common ? `${fmtInt(d.n_common)} games in common` : undefined}
        lead
      />,
    );
  } else {
    const brier = r.overall?.model?.brier;
    const hasCommon = typeof r.n_common === 'number' && r.n_common > 0;
    tiles.push(
      <Tile
        key="p"
        value={fmtNum(brier, 4)}
        caption="Brier score (lower is better)"
        note={
          hasCommon && typeof r.skill_vs_market === 'number'
            ? `Skill vs market ${fmtNum(r.skill_vs_market, 4, true)}; ${fmtCi(r.skill_ci, 4, true)}${r.skill_ci_includes_zero ? ' (includes zero)' : ''}`
            : 'Comparison unavailable'
        }
        sample={hasCommon ? `${fmtInt(r.n_common)} games with a market price` : undefined}
        lead
      />,
    );
  }
  tiles.push(
    <Tile key="f" value={fmtInt(folds)} caption="Folds" note={skipped > 0 ? `${skipped} skipped or incomplete` : 'All folds scored'} />,
  );
  return <AxNumeralStrip>{tiles}</AxNumeralStrip>;
}

function Header({ run }: { run: RunView }) {
  const s = run.summary;
  const seasons =
    s.first_test_season === null ? '' : s.last_season ? `${s.first_test_season}-${s.last_season}` : `${s.first_test_season}+`;
  return (
    <header className="lab-run lab-detail__head">
      <div className="lab-run__top">
        <h2 className="lab-h">
          {(s.sport ?? '').toUpperCase()} {targetLabel(s.target, s.stat)}
        </h2>
        <span className={`lab-status lab-status--${run.status}`}>
          <span aria-hidden="true">{STATUS_MARK[run.status] ?? '?'}</span> {STATUS_LABEL[run.status] ?? run.status}
        </span>
      </div>
      <p className="lab-run__meta">
        <span>Variant: {s.variant ?? 'unknown'}</span>
        <span>Model: {s.model_type ?? 'unknown'}</span>
        <span>{s.n_features} features</span>
        {seasons ? <span>Seasons {seasons}</span> : null}
        <span>{run.visibility === 'public' ? 'Public' : 'Private'}</span>
        {run.creator ? <span>By {run.creator}</span> : null}
        {run.requested_at ? <span>Requested {new Date(run.requested_at).toLocaleString()}</span> : null}
      </p>
      <Progress run={run} />
      {run.status === 'failed' ? <p className="lab-run__fail">{runFailedCopy(run.error)}</p> : null}
      {run.status === 'timed_out' ? <p className="lab-run__fail">{TIMEOUT_COPY}</p> : null}
    </header>
  );
}

function Publishing({ run }: { run: RunView }) {
  const isAdmin = useAppStore((s) => !!s.user?.roles?.includes('admin'));
  if (isAdmin && run.artifact_available) {
    return (
      <p>
        <Link to="/admin?panel=publishing" className="lab-run__link">
          Open Model publishing
        </Link>
      </p>
    );
  }
  if (!run.artifact_available && run.artifact_note) return <p className="lab-hint">{run.artifact_note}</p>;
  return null;
}

export function RunDetail({ runId }: { runId: number }) {
  const q = useLabRun(runId);
  if (q.isLoading) return <AxSkeleton label="Loading run" />;
  if (q.isError || !q.data) {
    const status = (q.error as AxiosError | null)?.response?.status;
    // GET /lab/runs/{id} answers 404 run_unavailable for a missing run and for one this viewer may not see.
    if (status === 404 || hasLabErrorCode(q.error, 'run_unavailable')) {
      return (
        <div className="lab-detail" role="status">
          <p>{UNAVAILABLE_COPY}</p>
          <Back />
        </div>
      );
    }
    return (
      <div className="lab-detail">
        <AxError message="The run could not be loaded." onRetry={() => void q.refetch()} />
        <Back />
      </div>
    );
  }
  const run = q.data;
  const results = run.status === 'succeeded' ? run.results ?? null : null;
  return (
    <div className="lab-detail">
      <Back />
      <Header run={run} />
      {run.status === 'succeeded' && !results ? <p className="muted">Results are not available for this run.</p> : null}
      {results ? <Summary r={results} /> : null}
      {results ? <ResultsTables r={results} /> : null}
      {results && !(results.target_kind === 'continuous' || (!!results.metrics && !results.overall)) && results.calibration?.length ? (
        <CalibrationChart bins={results.calibration} />
      ) : null}
      {results?.interpret?.items?.length ? (
        <CoefficientChart items={results.interpret.items} method={results.interpret.method} intercept={results.interpret.intercept} />
      ) : null}
      {run.status === 'succeeded' ? <Publishing run={run} /> : null}
    </div>
  );
}
