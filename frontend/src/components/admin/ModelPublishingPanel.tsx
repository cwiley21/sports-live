import { useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { AxError, AxSkeleton } from '../analytics/AxStates';
import { gateFromError, labErrorCodes } from '../../api/labClient';
import type { GateView, LabVersionView, RegistryEntry, RunView } from '../../api/labClient';
import { useLabRuns } from '../../hooks/useLab';
import { targetLabel } from '../lab/RunsList';
import {
  useFreezeModel,
  useFreezeRun,
  useLabVersions,
  usePublishVersion,
  useRetireVersion,
} from '../../hooks/useLabAdmin';
import { ConfirmDialog } from './ConfirmDialog';
import { TableWrap } from './TableWrap';

const NOT_READY = 'This version isn’t ready to publish. Review the gate results below.';
const RETIRE_BODY = 'Retire this model? It will stop appearing in public Analytics.';

const ERROR_TEXT: Record<string, string> = {
  gate_not_met: 'The gate is not met, so nothing was published. The gate results are shown below.',
  already_published: 'This version is already published. The list was refreshed.',
  not_published: 'This version is not published. The list was refreshed.',
  freeze_conflict: 'Another freeze took the version number. The list was refreshed. Try again.',
  unknown_model: 'This model is not in the registry. Nothing was frozen.',
  unknown_version: 'This version no longer exists. The list was refreshed.',
  run_unavailable: 'This run no longer exists. The list was refreshed.',
  run_not_found: 'This run no longer exists. The list was refreshed.',
  run_not_done: 'This run has not finished successfully, so it cannot be frozen.',
  spec_invalid: 'This run’s settings are no longer valid, so it cannot be frozen.',
  artifact_missing: 'This run has no saved model file, so it cannot be frozen. Run it again.',
  artifact_invalid: 'This run’s saved model file failed its check, so it cannot be frozen. Run it again.',
  already_frozen: 'This run is already frozen. The list was refreshed.',
  network: 'Could not reach the server. Nothing changed. Try again.',
};

function errorText(err: unknown): string {
  for (const code of labErrorCodes(err)) {
    if (Object.prototype.hasOwnProperty.call(ERROR_TEXT, code)) return ERROR_TEXT[code];
  }
  return 'The action failed. Nothing changed. Try again.';
}

function backtestText(v: LabVersionView): string {
  if (!v.gate.backtest_ok) return 'No matching backtest';
  const n = v.gate.backtest?.n_predictions;
  return typeof n === 'number' ? `Done, ${n} predictions` : 'Done';
}

function intervalText(g: GateView): string {
  if (g.brier_skill === null || g.ci_lo === null || g.ci_hi === null) return 'Interval unavailable';
  return `${g.brier_skill.toFixed(3)} (95% ${g.ci_lo.toFixed(3)} to ${g.ci_hi.toFixed(3)})`;
}

function GateBlock({ gate }: { gate: GateView }) {
  return (
    <div className="admin-gate">
      <p className="admin-gate__verdict">
        <span className={`admin-badge ${gate.ok ? 'admin-badge--info' : 'admin-badge--warn'}`}>
          {gate.ok ? 'Gate passed' : 'Gate not met'}
        </span>{' '}
        Mode: {gate.mode}
      </p>
      {gate.reasons.length > 0 ? (
        <ul className="admin-gate__list">
          {gate.reasons.map((r) => (
            <li key={r}>{r}</li>
          ))}
        </ul>
      ) : null}
      {gate.notes.length > 0 ? (
        <ul className="admin-gate__list">
          {gate.notes.map((n) => (
            <li key={n}>{n}</li>
          ))}
        </ul>
      ) : null}
      {gate.ok && gate.mode === 'provisional' ? (
        <p className="admin-stat-note">
          Provisional publication shows the backtest record until {gate.min_predictions} graded live
          predictions exist
        </p>
      ) : null}
    </div>
  );
}

const canFreeze = (r: RunView) =>
  r.status === 'succeeded' && r.artifact_available === true && (r.frozen_version_id ?? null) === null;
const needsArtifactNote = (r: RunView) =>
  r.status === 'succeeded' && r.artifact_available !== true && (r.frozen_version_id ?? null) === null;

function RunsReadyToFreeze({
  isBusy,
  onFreeze,
}: {
  isBusy: (key: string) => boolean;
  onFreeze: (id: number) => void;
}) {
  const [pages, setPages] = useState(1);
  const runs = useLabRuns(pages);
  const ready = (runs.data?.runs ?? []).filter((r) => canFreeze(r) || needsArtifactNote(r));
  const hasMore = runs.data?.hasMore ?? false;
  const loaded = runs.data?.runs.length ?? 0;
  const more = hasMore ? (
    <button
      type="button"
      className="admin-btn"
      disabled={runs.isPlaceholderData}
      aria-busy={runs.isPlaceholderData || undefined}
      onClick={() => setPages((p) => p + 1)}
    >
      {runs.isPlaceholderData ? 'Loading older runs' : 'Check older runs'}
    </button>
  ) : null;
  return (
    <>
      <h2 className="admin-subtitle">Runs ready to freeze</h2>
      {runs.isLoading ? (
        <p className="admin-status">Loading runs.</p>
      ) : runs.isError ? (
        <p className="admin-status">Could not load runs. Reload the page to try again.</p>
      ) : ready.length === 0 ? (
        hasMore ? (
          <>
            <p className="admin-status">
              None of the {loaded} newest runs is waiting to be frozen. Older runs have not been checked yet.
            </p>
            {more}
          </>
        ) : (
          <p className="admin-status">No finished runs are waiting to be frozen.</p>
        )
      ) : (
        <ul className="admin-reg-list">
          {ready.map((r) => (
            <li key={r.id} className="admin-reg-row" data-run-id={r.id}>
              <div className="admin-reg-row__text">
                <strong>
                  {(r.summary.sport ?? '').toUpperCase()} {targetLabel(r.summary.target, r.summary.stat)} ·{' '}
                  {r.summary.model_type ?? 'model'}
                </strong>
                <div className="admin-stat-note">
                  Run {r.id}, created by {r.creator ?? 'unknown'}
                  {r.requested_at ? `, requested ${new Date(r.requested_at).toLocaleString()}` : ''}
                </div>
                <Link to={{ pathname: '/analytics', search: `?tab=lab&run=${r.id}` }} className="admin-link">
                  View run result
                </Link>
                {!canFreeze(r) ? (
                  <div className="admin-stat-note">{r.artifact_note ?? 'This run has no saved model file.'}</div>
                ) : null}
              </div>
              {canFreeze(r) ? (
                <button
                  type="button"
                  className="admin-btn"
                  disabled={isBusy(`run:${r.id}`)}
                  aria-busy={isBusy(`run:${r.id}`) || undefined}
                  onClick={() => onFreeze(r.id)}
                >
                  Freeze version
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      )}
      {ready.length > 0 && more ? (
        <>
          <p className="admin-status">Only the {loaded} newest runs are checked. Older runs may also be ready.</p>
          {more}
        </>
      ) : null}
    </>
  );
}

function VersionCard({
  v,
  pending,
  refusal,
  onPublish,
  onRetireAsk,
  retireRef,
}: {
  v: LabVersionView;
  pending: boolean;
  refusal: GateView | null;
  onPublish: () => void;
  onRetireAsk: () => void;
  retireRef: (el: HTMLButtonElement | null) => void;
}) {
  const g = refusal ?? v.gate;
  let action;
  if (v.published) {
    action = (
      <button
        type="button"
        className="admin-btn admin-btn--danger"
        ref={retireRef}
        disabled={pending}
        aria-busy={pending || undefined}
        onClick={onRetireAsk}
      >
        Retire model
      </button>
    );
  } else if (v.gate.ok) {
    action = (
      <button
        type="button"
        className="admin-btn admin-btn--primary"
        disabled={pending}
        aria-busy={pending || undefined}
        onClick={onPublish}
      >
        {v.gate.mode === 'provisional' ? 'Publish provisional model' : 'Publish model'}
      </button>
    );
  } else {
    action = <p className="admin-status">{NOT_READY}</p>;
  }
  return (
    <article className="admin-version" aria-label={`${v.display_name} version ${v.version}`}>
      <h3 className="admin-version__title">
        {v.display_name} version {v.version}
      </h3>
      {v.published ? (
        <p className="admin-status">
          Published in {v.published.mode} mode, record shown: {v.published.record_mode ?? 'none'}.
        </p>
      ) : null}
      <div className="admin-version__actions">{action}</div>
      <GateBlock gate={g} />
    </article>
  );
}

function RegistryRow({
  r,
  pending,
  onFreeze,
}: {
  r: RegistryEntry;
  pending: boolean;
  onFreeze: () => void;
}) {
  return (
    <li className="admin-reg-row">
      <div className="admin-reg-row__text">
        <strong>{r.display_name}</strong>
        <div className="admin-stat-note">
          {r.latest_version === null ? 'Not frozen yet' : `Latest version ${r.latest_version}`}
          {!r.live_only && r.backtest === null
            ? '. No finished backtest of the current recipe exists, so the version will not be publishable.'
            : ''}
        </div>
      </div>
      <button
        type="button"
        className="admin-btn"
        disabled={pending}
        aria-busy={pending || undefined}
        onClick={onFreeze}
      >
        Freeze version
      </button>
    </li>
  );
}

export function ModelPublishingPanel() {
  const q = useLabVersions();
  const freeze = useFreezeModel();
  const freezeRun = useFreezeRun();
  const publish = usePublishVersion();
  const retire = useRetireVersion();
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refusals, setRefusals] = useState<Record<number, GateView>>({});
  const [retireId, setRetireId] = useState<number | null>(null);
  // One entry per in-flight action, so starting a second action never re-enables the first one's button.
  const [busy, setBusy] = useState<ReadonlySet<string>>(() => new Set());
  // Synchronous copy, so two clicks in the same render cannot both start the same action.
  const inFlight = useRef<Set<string>>(new Set());
  const triggers = useRef<Record<number, HTMLButtonElement | null>>({});
  const returnRef = useRef<HTMLElement | null>(null);

  if (q.isLoading) return <AxSkeleton label="Loading model versions" />;
  if (q.isError || !q.data) {
    return <AxError message="Could not load model versions." onRetry={() => void q.refetch()} />;
  }
  const { versions, registry } = q.data;

  const fail = (err: unknown) => {
    setMessage(null);
    setError(errorText(err));
  };
  const ok = (text: string) => {
    setError(null);
    setMessage(text);
  };

  const isBusy = (key: string) => busy.has(key);
  const markBusy = (key: string, on: boolean) =>
    setBusy((prev) => {
      const next = new Set(prev);
      if (on) next.add(key);
      else next.delete(key);
      return next;
    });
  /**
   * Run one action and report its own result. mutateAsync is used instead of mutate()'s per-call
   * callbacks, which TanStack Query only runs for the latest call on a hook.
   */
  const run = async <T,>(key: string, action: () => Promise<T>, onOk: (r: T) => void, onErr?: (err: unknown) => void) => {
    if (inFlight.current.has(key)) return;
    inFlight.current.add(key);
    markBusy(key, true);
    try {
      onOk(await action());
    } catch (err) {
      onErr?.(err);
      fail(err);
    } finally {
      inFlight.current.delete(key);
      markBusy(key, false);
    }
  };

  const doFreeze = (key: string) =>
    void run(`model:${key}`, () => freeze.mutateAsync(key), (r) => ok(`Frozen as version ${r.version}.`));
  const doFreezeRun = (runId: number) =>
    void run(`run:${runId}`, () => freezeRun.mutateAsync(runId), (r) => ok(`Frozen as version ${r.version}.`));
  const doPublish = (v: LabVersionView) =>
    void run(
      `version:${v.id}`,
      () => publish.mutateAsync(v.id),
      () => {
        setRefusals((p) => {
          const rest = { ...p };
          delete rest[v.id];
          return rest;
        });
        ok('Published.');
      },
      (err) => {
        const gate = gateFromError(err);
        if (gate) setRefusals((p) => ({ ...p, [v.id]: gate }));
      },
    );
  const doRetire = () => {
    if (retireId === null) return;
    const id = retireId;
    // Keep the dialog open (and busy) until this retire settles; close it only if it still shows this version.
    const close = () => setRetireId((cur) => (cur === id ? null : cur));
    void run(
      `version:${id}`,
      () => retire.mutateAsync(id),
      () => {
        close();
        ok('Retired. The version stays in this list.');
      },
      close,
    );
  };

  return (
    <section aria-label="Model publishing">
      <div role="status" aria-live="polite" className="admin-live">
        {message}
      </div>
      <div role="alert" className="admin-live admin-live--error">
        {error}
      </div>
      <h2 className="admin-subtitle">Frozen versions</h2>
      {versions.length === 0 ? (
        <p className="admin-status">No frozen versions yet. Freeze a model below.</p>
      ) : (
        <>
          <TableWrap minWidth={880} caption="Frozen model versions">
            <table className="admin-table admin-table--num">
              <thead>
                <tr>
                  <th>Model</th>
                  <th>Version</th>
                  <th>Recipe</th>
                  <th>Backtest</th>
                  <th>Graded live</th>
                  <th>Brier skill</th>
                  <th>Published</th>
                </tr>
              </thead>
              <tbody>
                {versions.map((v) => (
                  <tr key={v.id}>
                    <th scope="row" className="admin-table__sticky">
                      {v.display_name}
                      <div className="admin-stat-note">{v.variant}</div>
                    </th>
                    <td>{v.version}</td>
                    <td title={v.spec_hash}>{v.spec_hash.slice(0, 8)}</td>
                    <td>{backtestText(v)}</td>
                    <td>
                      {v.gate.n_graded} of {v.gate.min_predictions}
                    </td>
                    <td>{intervalText(v.gate)}</td>
                    <td>{v.published ? `Published, ${v.published.mode}` : 'Not published'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableWrap>
          <div className="admin-versions">
            {versions.map((v) => (
              <VersionCard
                key={v.id}
                v={v}
                pending={isBusy(`version:${v.id}`)}
                refusal={refusals[v.id] ?? null}
                onPublish={() => doPublish(v)}
                onRetireAsk={() => {
                  returnRef.current = triggers.current[v.id] ?? null;
                  setRetireId(v.id);
                }}
                retireRef={(el) => {
                  triggers.current[v.id] = el;
                }}
              />
            ))}
          </div>
        </>
      )}
      <RunsReadyToFreeze isBusy={isBusy} onFreeze={doFreezeRun} />
      <h2 className="admin-subtitle">Registry models</h2>
      <ul className="admin-reg-list">
        {registry.map((r) => (
          <RegistryRow
            key={r.model_key}
            r={r}
            pending={isBusy(`model:${r.model_key}`)}
            onFreeze={() => doFreeze(r.model_key)}
          />
        ))}
      </ul>
      <ConfirmDialog
        open={retireId !== null}
        title="Retire this model?"
        body={RETIRE_BODY}
        primaryLabel="Retire model"
        variant="danger"
        busy={retireId !== null && isBusy(`version:${retireId}`)}
        onConfirm={doRetire}
        onCancel={() => setRetireId(null)}
        returnFocusRef={returnRef}
      />
    </section>
  );
}
