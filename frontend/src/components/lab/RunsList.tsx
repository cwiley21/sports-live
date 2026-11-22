import { useState } from 'react';
import { Link } from 'react-router-dom';
import { AxError, AxSkeleton } from '../analytics/AxStates';
import { useLabRuns } from '../../hooks/useLab';
import type { RunStatus, RunView } from '../../api/labClient';

const STATUS_LABEL: Record<RunStatus, string> = {
  queued: 'Queued',
  running: 'Running',
  succeeded: 'Succeeded',
  failed: 'Failed',
  timed_out: 'Timed out',
};
const STATUS_MARK: Record<RunStatus, string> = {
  queued: '○',
  running: '◐',
  succeeded: '✓',
  failed: '✕',
  timed_out: '⏱',
};

export const TIMEOUT_COPY =
  'This run reached its time limit. Review the selected seasons and features before starting a new run.';
/** A failed run's reason; a run closed after a crash or restart carries 'run interrupted'. */
export function runFailedCopy(error: string | null | undefined): string {
  if (error === 'run interrupted') return 'This run was interrupted before it finished (run interrupted). Start it again.';
  return error ?? 'This run failed.';
}
export const EMPTY_RUNS_COPY = 'No runs yet. Choose a target and features to run your first backtest.';

const TARGET_LABEL: Record<string, string> = {
  home_win: 'Home win',
  home_margin: 'Home margin',
  total_points: 'Total points',
  player_stat: 'Player stat',
};

export const targetLabel = (t: string | null, stat: string | null) =>
  `${TARGET_LABEL[t ?? ''] ?? t ?? 'Unknown target'}${stat ? ` (${stat})` : ''}`;

function seasonsText(r: RunView): string {
  const s = r.summary;
  if (s.first_test_season === null) return '';
  return s.last_season ? `${s.first_test_season}-${s.last_season}` : `${s.first_test_season}+`;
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

function RunRow({ run }: { run: RunView }) {
  const s = run.summary;
  const when = run.requested_at ? new Date(run.requested_at) : null;
  const limit = run.time_limit_seconds ? Math.max(1, Math.round(run.time_limit_seconds / 60)) : null;
  return (
    <li className="lab-run" data-run-id={run.id}>
      <div className="lab-run__top">
        <Link
          to={{ pathname: '/analytics', search: `?tab=lab&run=${run.id}` }}
          className="lab-run__link"
          data-run-link={run.id}
        >
          {(s.sport ?? '').toUpperCase()} {targetLabel(s.target, s.stat)} · {s.model_type ?? 'model'}
        </Link>
        <span className={`lab-status lab-status--${run.status}`}>
          <span aria-hidden="true">{STATUS_MARK[run.status] ?? '?'}</span> {STATUS_LABEL[run.status] ?? run.status}
        </span>
      </div>
      <p className="lab-run__meta">
        <span>{s.variant ?? ''}</span>
        <span className="lab-num">{s.n_features} features</span>
        {seasonsText(run) ? <span className="lab-num">seasons {seasonsText(run)}</span> : null}
        <span>{run.visibility === 'public' ? 'Public to analysts' : 'Private'}</span>
        {run.creator ? <span>by {run.creator}</span> : null}
        {when ? (
          <time dateTime={run.requested_at ?? undefined} title={run.requested_at ?? undefined}>
            {when.toLocaleString()}
          </time>
        ) : null}
        {limit ? <span className="lab-num">{limit} min limit</span> : null}
      </p>
      <Progress run={run} />
      {run.status === 'timed_out' ? <p className="lab-run__note">{TIMEOUT_COPY}</p> : null}
      {run.status === 'failed' && run.error ? <p className="lab-run__fail">{runFailedCopy(run.error)}</p> : null}
    </li>
  );
}

export function RunsList() {
  const [pages, setPages] = useState(1);
  const q = useLabRuns(pages);
  const runs = q.data?.runs ?? [];
  const hasMore = q.data?.hasMore ?? false;
  const announce = runs
    .filter((r) => r.status !== 'queued' && r.status !== 'running')
    .slice(0, 3)
    .map((r) => `Run ${r.id} ${(STATUS_LABEL[r.status] ?? r.status).toLowerCase()}`)
    .join('. ');

  if (q.isPending) return <AxSkeleton label="Loading runs" />;
  if (q.isError) return <AxError message="We couldn't load your runs." onRetry={() => void q.refetch()} />;

  return (
    <section className="lab-runs" aria-labelledby="lab-runs-h">
      <h3 id="lab-runs-h" className="lab-h">
        Runs
      </h3>
      <div className="ax-sr-only" role="status" aria-live="polite">
        {announce}
      </div>
      {runs.length === 0 ? (
        <p className="muted">{EMPTY_RUNS_COPY}</p>
      ) : (
        <div className="lab-scroll">
          <ul className="lab-runlist">
            {runs.map((r) => (
              <RunRow key={r.id} run={r} />
            ))}
          </ul>
          {hasMore ? (
            <button
              type="button"
              className="analytics-action"
              disabled={q.isPlaceholderData}
              aria-busy={q.isPlaceholderData || undefined}
              onClick={() => setPages((p) => p + 1)}
            >
              {q.isPlaceholderData ? 'Loading older runs' : 'Show older runs'}
            </button>
          ) : null}
        </div>
      )}
    </section>
  );
}
