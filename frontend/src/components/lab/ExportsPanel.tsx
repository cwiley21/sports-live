import { useEffect, useRef, useState, type FormEvent } from 'react';
import { AxError, AxSkeleton } from '../analytics/AxStates';
import { useCreateExport, useExportDatasets, useExports } from '../../hooks/useLab';
import {
  LAB_PAUSED_COPY,
  exportFieldError,
  hasLabErrorCode,
  labExportAPI,
  saveBlob,
  type ExportDatasetDef,
  type ExportFilterDef,
  type ExportFilters,
  type ExportStatus,
  type ExportView,
} from '../../api/labClient';

export const EXPORT_FAIL_COPY = "We couldn't prepare this export. Check the filters or try again.";
export const EXPORT_EMPTY_COPY = 'No exports yet. Choose a dataset and format to export.';
export const EXPORT_EXPIRED_COPY = 'This download expired. Export the dataset again to get a new link.';
/** A failed export is final: its download answers 409 export_failed and only a new export helps. */
export function exportFailedCopy(error: string | null | undefined): string {
  if (error === 'export interrupted') {
    return 'This export was interrupted before it finished (export interrupted). Export the dataset again.';
  }
  return error ? `This export failed (${error}). Export the dataset again.` : 'This export failed. Export the dataset again.';
}
export const EXPORT_LIMIT_COPY = 'You have too many exports in progress. Wait for one to finish, then try again.';

const FORMAT_LABEL: Record<string, string> = { csv: 'CSV', parquet: 'Parquet' };
const FILTER_LABEL: Record<string, string> = {
  sport: 'Sport',
  season_from: 'First season',
  season_to: 'Last season',
  season_type: 'Season type',
  team: 'Team',
  game_id: 'Game ID',
  player_id: 'Player ID',
  fetched_from: 'Fetched from',
  fetched_to: 'Fetched to',
};
export const filterLabel = (name: string) =>
  FILTER_LABEL[name] ?? name.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase());

const CODE_COPY: Record<string, string> = {
  format_unavailable: 'This format is not available right now. Choose another format.',
  unknown_dataset: 'Choose a dataset from the list.',
};

type FormValues = Record<string, string>;

const idOf = (field: string) => `lab-x-${field}`;
const errId = (field: string) => `lab-x-${field}-err`;

/** Turn the text form values into the filters object the server validates; blank values are dropped. */
export function buildFilters(ds: ExportDatasetDef, values: FormValues): ExportFilters {
  const out: ExportFilters = {};
  for (const f of ds.filters) {
    const raw = (values[f.name] ?? '').trim();
    if (!raw) continue;
    out[f.name] = f.kind === 'int' ? Number(raw) : raw;
  }
  return out;
}

function FilterControl({
  def,
  value,
  onChange,
  error,
}: {
  def: ExportFilterDef;
  value: string;
  onChange: (v: string) => void;
  error?: string;
}) {
  const common = {
    id: idOf(def.name),
    'aria-invalid': error ? (true as const) : undefined,
    'aria-describedby': error ? errId(def.name) : undefined,
  };
  let control;
  if (def.kind === 'choice') {
    control = (
      <select {...common} value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">Any</option>
        {(def.choices ?? []).map((c) => (
          <option key={c} value={c}>
            {c}
          </option>
        ))}
      </select>
    );
  } else if (def.kind === 'int') {
    control = (
      <input
        {...common}
        type="number"
        inputMode="numeric"
        min={def.min}
        max={def.max}
        step={1}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    );
  } else if (def.kind === 'date') {
    control = <input {...common} type="date" value={value} onChange={(e) => onChange(e.target.value)} />;
  } else {
    control = (
      <input
        {...common}
        type="text"
        autoComplete="off"
        maxLength={80}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    );
  }
  return (
    <div className="lab-field">
      <label htmlFor={common.id}>{filterLabel(def.name)}</label>
      {control}
      {def.kind === 'int' && def.min !== undefined && def.max !== undefined ? (
        <p className="lab-hint">
          {def.min} to {def.max}
        </p>
      ) : null}
      {error ? (
        <p id={errId(def.name)} className="lab-field__err">
          {error}
        </p>
      ) : null}
    </div>
  );
}

const STATUS_LABEL: Record<ExportStatus, string> = {
  queued: 'Queued',
  running: 'Running',
  done: 'Done',
  failed: 'Failed',
  expired: 'Expired',
};
const STATUS_MARK: Record<ExportStatus, string> = { queued: '○', running: '◐', done: '✓', failed: '✕', expired: '⏱' };

const fmtBytes = (n: number | null): string =>
  n === null ? '' : n >= 1_048_576 ? `${(n / 1_048_576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`;

function filtersSummary(f: ExportFilters | undefined): string {
  const parts = Object.entries(f ?? {}).map(([k, v]) => `${filterLabel(k)} ${v}`);
  return parts.length ? parts.join(', ') : 'No filters';
}

function ExportRow({
  item,
  label,
  expired,
  failed,
  onExpired,
  onFailed,
  onAgain,
  againBusy,
}: {
  item: ExportView;
  label: string;
  expired: boolean;
  /** The download answered 409 export_failed, so the row is failed even before the list re-reads. */
  failed: boolean;
  onExpired: (id: number) => void;
  onFailed: (id: number) => void;
  onAgain: (item: ExportView) => void;
  againBusy: boolean;
}) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const status: ExportStatus = expired ? 'expired' : failed ? 'failed' : item.status;
  const when = item.requested_at ? new Date(item.requested_at) : null;
  const exp = item.expires_at ? new Date(item.expires_at) : null;

  const download = async () => {
    if (busy) return;
    setBusy(true);
    setErr(null);
    try {
      saveBlob(await labExportAPI.download(item.id, item.format));
    } catch (e) {
      if (hasLabErrorCode(e, 'export_expired')) onExpired(item.id);
      else if (hasLabErrorCode(e, 'export_failed')) onFailed(item.id);
      else setErr(EXPORT_FAIL_COPY);
    } finally {
      setBusy(false);
    }
  };

  return (
    <li className="lab-run" data-export-id={item.id}>
      <div className="lab-run__top">
        <strong>
          {label} · {FORMAT_LABEL[item.format] ?? item.format}
        </strong>
        <span className={`lab-status lab-status--${status === 'done' ? 'succeeded' : status}`}>
          <span aria-hidden="true">{STATUS_MARK[status]}</span> {STATUS_LABEL[status]}
        </span>
      </div>
      <p className="lab-run__meta">
        <span>{filtersSummary(item.filters)}</span>
        {when ? <span>Requested {when.toLocaleString()}</span> : null}
        {status === 'done' && item.row_count !== null ? (
          <span className="lab-num">
            {item.row_count.toLocaleString()} rows, {fmtBytes(item.size_bytes)}
          </span>
        ) : null}
        {exp && status !== 'failed' ? (
          <span>
            {status === 'expired' ? 'Expired' : 'Expires'}{' '}
            <time dateTime={item.expires_at ?? undefined} title={item.expires_at ?? undefined}>
              {exp.toLocaleString()}
            </time>
          </span>
        ) : null}
      </p>
      {status === 'done' ? (
        <button type="button" className="lab-submit" onClick={download} disabled={busy} aria-busy={busy || undefined}>
          Download export
        </button>
      ) : null}
      {status === 'failed' ? (
        <>
          <p className="lab-run__fail">{exportFailedCopy(item.error)}</p>
          <button type="button" className="lab-submit" onClick={() => onAgain(item)} disabled={againBusy}>
            Export again
          </button>
        </>
      ) : null}
      {status === 'expired' ? (
        <>
          <p className="lab-run__note">{EXPORT_EXPIRED_COPY}</p>
          <button type="button" className="lab-submit" onClick={() => onAgain(item)} disabled={againBusy}>
            Export again
          </button>
        </>
      ) : null}
      {err ? (
        <p className="lab-run__fail" role="alert">
          {err}
        </p>
      ) : null}
    </li>
  );
}

function ExportsList({
  defs,
  onAgain,
  againBusy,
}: {
  defs: ExportDatasetDef[];
  onAgain: (i: ExportView) => void;
  againBusy: boolean;
}) {
  const list = useExports();
  const [expiredIds, setExpiredIds] = useState<number[]>([]);
  const [failedIds, setFailedIds] = useState<number[]>([]);
  const seen = useRef<Record<number, ExportStatus>>({});
  const [announce, setAnnounce] = useState('');
  const items = list.data?.exports;

  useEffect(() => {
    let msg = '';
    for (const it of items ?? []) {
      const prev = seen.current[it.id];
      if (prev !== undefined && prev !== it.status) msg = `Export ${it.id} is now ${STATUS_LABEL[it.status].toLowerCase()}.`;
      seen.current[it.id] = it.status;
    }
    if (msg) setAnnounce(msg);
  }, [items]);

  return (
    <section className="lab-exports__list" aria-labelledby="lab-exports-list-h">
      <h3 id="lab-exports-list-h" className="lab-h">
        Your exports
      </h3>
      <div className="ax-sr-only" role="status" aria-live="polite">
        {announce}
      </div>
      {list.isLoading ? (
        <AxSkeleton label="Loading exports" />
      ) : list.isError ? (
        <AxError message="Your exports could not be loaded. Try again in a moment." onRetry={() => list.refetch()} />
      ) : !items || items.length === 0 ? (
        <p className="muted">{EXPORT_EMPTY_COPY}</p>
      ) : (
        <ul className="lab-runlist">
          {items.map((it) => (
            <ExportRow
              key={it.id}
              item={it}
              label={defs.find((d) => d.id === it.dataset)?.label ?? it.dataset}
              expired={expiredIds.includes(it.id)}
              failed={failedIds.includes(it.id)}
              onExpired={(id) => setExpiredIds((cur) => [...cur, id])}
              onFailed={(id) => {
                setFailedIds((cur) => [...cur, id]);
                void list.refetch();
              }}
              onAgain={onAgain}
              againBusy={againBusy}
            />
          ))}
        </ul>
      )}
    </section>
  );
}

export function ExportsPanel() {
  const datasets = useExportDatasets();
  const create = useCreateExport();
  const [datasetId, setDatasetId] = useState('');
  const [format, setFormat] = useState('csv');
  const [values, setValues] = useState<FormValues>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const inFlight = useRef(false);

  const defs = datasets.data?.datasets ?? [];
  const ds = defs.find((d) => d.id === (datasetId || defs[0]?.id)) ?? null;
  const formats = ds?.formats?.length ? ds.formats : (datasets.data?.formats ?? ['csv']);
  const chosenFormat = formats.includes(format) ? format : (formats[0] ?? 'csv');

  const focusFirstInvalid = (errs: Record<string, string>) => {
    const order = ['dataset', 'format', ...(ds?.filters.map((f) => f.name) ?? [])];
    const first = order.find((k) => k in errs) ?? Object.keys(errs)[0];
    const el = first ? document.getElementById(idOf(first)) : null;
    requestAnimationFrame(() => el?.focus());
  };

  const onSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!ds || inFlight.current) return;
    inFlight.current = true;
    setErrors({});
    setSubmitError(null);
    setNotice(null);
    try {
      const res = await create.mutateAsync({ dataset: ds.id, format: chosenFormat, filters: buildFilters(ds, values) });
      if (res.kind === 'file') {
        saveBlob(res.file);
        setNotice(`Download started: ${res.file.filename}`);
      } else {
        setNotice('Export queued. It will appear in the list below when it is ready.');
      }
    } catch (err) {
      const fe = exportFieldError(err);
      if (hasLabErrorCode(err, 'lab_runner_disabled')) {
        setSubmitError(LAB_PAUSED_COPY);
        return;
      }
      if (hasLabErrorCode(err, 'too_many_open_exports')) {
        setSubmitError(EXPORT_LIMIT_COPY);
        return;
      }
      setSubmitError(EXPORT_FAIL_COPY);
      if (fe) {
        const field = fe.field && (fe.field === 'format' || fe.field === 'dataset' || ds.filters.some((f) => f.name === fe.field))
          ? fe.field
          : null;
        if (field) {
          const next = { [field]: (fe.code && CODE_COPY[fe.code]) || 'Check this value.' };
          setErrors(next);
          focusFirstInvalid(next);
        }
      }
    } finally {
      inFlight.current = false;
    }
  };

  const exportAgain = async (item: ExportView) => {
    if (inFlight.current) return;
    inFlight.current = true;
    setSubmitError(null);
    setNotice(null);
    try {
      const res = await create.mutateAsync({ dataset: item.dataset, format: item.format, filters: item.filters ?? {} });
      if (res.kind === 'file') saveBlob(res.file);
      setNotice(
        res.kind === 'file'
          ? `Download started: ${res.file.filename}`
          : 'Export queued. It will appear in the list when it is ready.',
      );
    } catch (err) {
      setSubmitError(
        hasLabErrorCode(err, 'lab_runner_disabled')
          ? LAB_PAUSED_COPY
          : hasLabErrorCode(err, 'too_many_open_exports')
            ? EXPORT_LIMIT_COPY
            : EXPORT_FAIL_COPY,
      );
    } finally {
      inFlight.current = false;
    }
  };

  if (datasets.isLoading) return <AxSkeleton label="Loading exports" />;
  if (datasets.isError || !ds) {
    return <AxError message="Exports are unavailable right now. Try again in a moment." onRetry={() => datasets.refetch()} />;
  }

  const pending = create.isPending;
  const ctl = (field: string) => ({
    id: idOf(field),
    'aria-invalid': errors[field] ? (true as const) : undefined,
    'aria-describedby': errors[field] ? errId(field) : undefined,
  });

  return (
    <div className="lab-exports">
      <form className="lab-builder" onSubmit={onSubmit} noValidate aria-labelledby="lab-exports-h">
        <h3 id="lab-exports-h" className="lab-h">
          Export data
        </h3>
        <div className="lab-grid">
          <div className="lab-field">
            <label htmlFor={idOf('dataset')}>Dataset</label>
            <select
              {...ctl('dataset')}
              value={ds.id}
              onChange={(e) => {
                setDatasetId(e.target.value);
                setErrors({});
                setSubmitError(null);
              }}
            >
              {defs.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.label}
                </option>
              ))}
            </select>
            {errors.dataset ? (
              <p id={errId('dataset')} className="lab-field__err">
                {errors.dataset}
              </p>
            ) : null}
          </div>
          <fieldset className="lab-fieldset">
            <legend>Format</legend>
            {formats.map((f, i) => (
              <label key={f} className="lab-check">
                <input
                  type="radio"
                  name="lab-export-format"
                  value={f}
                  checked={chosenFormat === f}
                  onChange={() => setFormat(f)}
                  {...(i === 0 ? { id: idOf('format') } : {})}
                  aria-invalid={errors.format ? true : undefined}
                />
                {FORMAT_LABEL[f] ?? f}
              </label>
            ))}
            {errors.format ? (
              <p id={errId('format')} className="lab-field__err">
                {errors.format}
              </p>
            ) : null}
          </fieldset>
        </div>

        <div className="lab-grid">
          {ds.filters.map((f) => (
            <FilterControl
              key={`${ds.id}:${f.name}`}
              def={f}
              value={values[f.name] ?? ''}
              error={errors[f.name]}
              onChange={(v) => setValues((cur) => ({ ...cur, [f.name]: v }))}
            />
          ))}
        </div>

        <details className="lab-feature__more">
          <summary>Available fields ({ds.columns.length})</summary>
          <ul className="lab-list">
            {ds.columns.map((c) => (
              <li key={c.name}>
                {c.name} <span className="muted">({c.kind})</span>
              </li>
            ))}
          </ul>
        </details>
        <p className="lab-hint">
          Provenance columns are always included: {(datasets.data?.provenance_columns ?? []).join(', ')}.
        </p>

        <button type="submit" className="lab-submit" disabled={pending} aria-busy={pending || undefined}>
          {pending ? 'Preparing export' : 'Export data'}
        </button>
        {submitError ? (
          <p className="lab-field__err" role="alert">
            {submitError}
          </p>
        ) : null}
        <p className="lab-hint" role="status" aria-live="polite">
          {notice}
        </p>
      </form>
      <ExportsList defs={defs} onAgain={exportAgain} againBusy={create.isPending} />
    </div>
  );
}

export type { ExportView };
