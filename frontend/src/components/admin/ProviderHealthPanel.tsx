import { useState } from 'react';
import { adminErrorCode, adminStatus } from '../../api/adminClient';
import type { JobRow, JobStatus, ProviderRow } from '../../api/adminProviders';
import { useProviderStatus, useRetryJob } from '../../hooks/useAdminProviders';
import { fmtDate } from './adminFormat';
import { SportradarTrialBlock } from './SportradarTrialBlock';
import { TableWrap } from './TableWrap';

type RetryState = 'pending' | 'queued' | 'already' | 'error' | 'gone';

const JOB_BADGE: Record<JobStatus, { label: string; cls: string }> = {
  failed: { label: 'Failed', cls: 'admin-badge--warn' },
  exhausted: { label: 'Exhausted', cls: 'admin-badge--error' },
  resumable: { label: 'Resumable', cls: 'admin-badge--neutral' },
  queued: { label: 'Queued', cls: 'admin-badge--info' },
  running: { label: 'Running', cls: 'admin-badge--info' },
};

function ErrorText({ text }: { text: string }) {
  return (
    <div className="admin-clamp-2" title={text}>
      {text}
    </div>
  );
}

function StateCell({ p }: { p: ProviderRow }) {
  if (!p.enabled) {
    return (
      <>
        <span style={{ color: 'var(--text-secondary)' }}>Disabled</span>
        <div className="admin-stat-note">Turned off in settings.</div>
      </>
    );
  }
  if (!p.configured) {
    return (
      <>
        <span style={{ color: 'var(--text-muted)' }}>Not configured</span>
        <div className="admin-stat-note">
          {p.provider === 'sportradar'
            ? 'No trial key set. Nothing is fetched.'
            : 'No credentials set. Nothing is fetched.'}
        </div>
      </>
    );
  }
  if (p.auth_rejected) {
    return (
      <>
        <span className="admin-badge admin-badge--warn">Key rejected</span>
        <div className="admin-stat-note">
          Sportradar refused the key. The trial may have ended. Calls are not retried.
        </div>
      </>
    );
  }
  return <>Enabled</>;
}

function BudgetCell({ p }: { p: ProviderRow }) {
  const b = p.budget;
  if (!b || (b.cap === null && b.used === null && b.reported)) return <>No budget set</>;
  // Persisted-counter budgets (Sportradar) report reported=false but know `used` from the ledger;
  // provider-reported budgets set reported=false exactly when used is null.
  if (b.used === null) return <>Usage not reported</>;
  if (b.cap === null) return <>{b.used} used</>;
  const text = `${b.used} of ${b.cap} used`;
  const capNote =
    p.provider === 'sportradar' ? (
      <div className="admin-stat-note">Daily cap, resets at UTC midnight</div>
    ) : null;
  if (b.cap > 0 && b.used >= b.cap) {
    return (
      <>
        <span className="admin-badge admin-badge--error">{text}</span>
        <div className="admin-stat-note">Budget reached</div>
        {capNote}
      </>
    );
  }
  if (b.cap > 0 && b.used / b.cap >= 0.8) {
    return (
      <>
        <span className="admin-badge admin-badge--warn">{text}</span>
        {capNote}
      </>
    );
  }
  return (
    <>
      {text}
      {capNote}
    </>
  );
}

function FailuresCell({ p }: { p: ProviderRow }) {
  if (p.failures_24h <= 0) return <>None in the last 24 hours</>;
  return (
    <>
      <span style={{ color: 'var(--warning, #b7791f)' }}>
        {p.failures_24h} in the last 24 hours
      </span>
      {p.last_error ? <ErrorText text={p.last_error} /> : null}
      {p.auth_rejected ? (
        <div className="admin-stat-note">Trial keys stop returning data after 30 days.</div>
      ) : null}
    </>
  );
}

function ProviderTable({ providers }: { providers: ProviderRow[] }) {
  return (
    <TableWrap minWidth={880} caption="Provider status">
      <table className="admin-table">
        <thead>
          <tr>
            <th>Provider</th>
            <th>State</th>
            <th>Last success</th>
            <th>Recent failures</th>
            <th>Budget</th>
            <th>Jobs</th>
          </tr>
        </thead>
        <tbody>
          {providers.map((p) => (
            <tr key={p.provider}>
              <th scope="row" className="admin-table__sticky">
                {p.provider_label}
                {p.access_class === 'restricted' ? (
                  <div className="admin-stat-note">Restricted: admin and analyst only</div>
                ) : null}
              </th>
              <td>
                <StateCell p={p} />
              </td>
              <td title={p.last_success_at ?? undefined}>
                {p.last_success_at ? fmtDate(p.last_success_at) : 'No success recorded'}
              </td>
              <td>
                <FailuresCell p={p} />
              </td>
              <td>
                <BudgetCell p={p} />
              </td>
              <td>
                {p.jobs_needing_attention > 0
                  ? `${p.jobs_needing_attention} need attention`
                  : 'None'}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </TableWrap>
  );
}

function RetryMessage({ state }: { state: RetryState | undefined }) {
  if (state === 'queued') {
    return <p className="admin-status">Retry queued. It runs on the next scheduler pass.</p>;
  }
  if (state === 'already') {
    return (
      <p className="admin-status admin-status--info">
        This job is waiting or running. No second copy was added.
      </p>
    );
  }
  if (state === 'gone') {
    return <p className="admin-status">This job no longer exists. Refresh status.</p>;
  }
  if (state === 'error') {
    return (
      <p className="admin-status admin-status--error" role="alert">
        Retry failed. Nothing was queued. Try again.
      </p>
    );
  }
  return null;
}

function retryLabel(state: RetryState | undefined): string {
  if (state === 'pending') return 'Retrying...';
  if (state === 'queued') return 'Queued';
  if (state === 'already') return 'Already queued';
  return 'Retry';
}

function JobsTable({
  jobs,
  states,
  onRetry,
}: {
  jobs: JobRow[];
  states: Record<number, RetryState>;
  onRetry: (id: number) => void;
}) {
  return (
    <TableWrap minWidth={760} caption="Jobs that need attention">
      <table className="admin-table">
        <thead>
          <tr>
            <th>Provider</th>
            <th>Job</th>
            <th>Status</th>
            <th>Attempts</th>
            <th>Last error</th>
            <th>Action</th>
          </tr>
        </thead>
        <tbody>
          {jobs.map((j) => {
            const st = states[j.id];
            const badge = JOB_BADGE[j.status];
            const done = st === 'queued' || st === 'already' || st === 'pending';
            return (
              <tr key={j.id} aria-busy={st === 'pending' || undefined}>
                <th scope="row" className="admin-table__sticky">
                  {j.provider_label || 'General'}
                </th>
                <td>
                  {j.job_type}
                  {j.partition_label ? (
                    <div className="admin-stat-note">{j.partition_label}</div>
                  ) : null}
                </td>
                <td>
                  <span className={`admin-badge ${badge.cls}`}>{badge.label}</span>
                  {j.status === 'exhausted' ? (
                    <div className="admin-stat-note">Out of attempts</div>
                  ) : null}
                  {j.status === 'resumable' && j.cursor_label ? (
                    <div className="admin-stat-note">Stopped at {j.cursor_label}</div>
                  ) : null}
                </td>
                <td>
                  {j.attempts} of {j.max_attempts}
                </td>
                <td>{j.last_error ? <ErrorText text={j.last_error} /> : null}</td>
                <td>
                  {j.can_retry && st !== 'gone' ? (
                    <button
                      type="button"
                      className="admin-btn"
                      disabled={done}
                      aria-busy={st === 'pending' || undefined}
                      onClick={() => onRetry(j.id)}
                    >
                      {retryLabel(st)}
                    </button>
                  ) : null}
                  <RetryMessage state={st} />
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </TableWrap>
  );
}

export function ProviderHealthPanel() {
  const q = useProviderStatus();
  const retry = useRetryJob();
  const [states, setStates] = useState<Record<number, RetryState>>({});

  const setState = (id: number, s: RetryState) => setStates((prev) => ({ ...prev, [id]: s }));

  const onRetry = (id: number) => {
    setState(id, 'pending');
    retry.mutate(id, {
      onSuccess: () => setState(id, 'queued'),
      onError: (err) => {
        if (adminErrorCode(err) === 'already_queued') setState(id, 'already');
        else if (adminStatus(err) === 404) setState(id, 'gone');
        else setState(id, 'error');
      },
    });
  };

  const refresh = () => {
    setStates({});
    void q.refetch();
  };

  const data = q.data;
  return (
    <section aria-labelledby="providers-heading">
      <h2 id="providers-heading">Provider health</h2>
      <p className="admin-intro">
        Status of each data provider and its background jobs. A disabled or unconfigured
        provider is not an error.
      </p>
      <div className="admin-actions">
        <button type="button" className="admin-btn" disabled={q.isFetching} onClick={refresh}>
          {q.isFetching ? 'Refreshing...' : 'Refresh status'}
        </button>
        {data ? (
          <span className="admin-status" title={data.generated_at}>
            Updated {fmtDate(data.generated_at)}
          </span>
        ) : null}
      </div>
      {q.isLoading ? (
        <div aria-busy="true">
          <span className="admin-sr-only">Loading provider status</span>
          <div className="skeleton-block" style={{ height: 44, marginBottom: 8 }} />
          <div className="skeleton-block" style={{ height: 44 }} />
        </div>
      ) : null}
      {q.isError ? (
        <div className="admin-status admin-status--error" role="alert">
          <p>Could not load provider status. Try again.</p>
          <button type="button" className="admin-btn" onClick={() => void q.refetch()}>
            Try again
          </button>
        </div>
      ) : null}
      {data ? (
        <>
          <ProviderTable providers={data.providers} />
          <h3>Jobs that need attention</h3>
          {data.jobs.length === 0 ? (
            <div className="admin-empty">
              <p>No jobs need attention.</p>
            </div>
          ) : (
            <JobsTable jobs={data.jobs} states={states} onRetry={onRetry} />
          )}
          <SportradarTrialBlock
            provider={data.providers.find((x) => x.provider === 'sportradar')}
          />
        </>
      ) : null}
    </section>
  );
}
