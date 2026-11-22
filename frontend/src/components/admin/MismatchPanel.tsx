import { useState } from 'react';
import type { MismatchFilter, MismatchItem, MismatchStatus } from '../../api/adminMismatches';
import { useMismatches, useSetMismatchStatus } from '../../hooks/useAdminMismatches';
import { TableWrap } from './TableWrap';

const NOTE =
  'Settlement is unaffected. ESPN stays the official settlement source for NFL, NBA and MLB. Nothing on this list changes a prediction, pick or parlay result.';
const ROW_ERROR = 'Could not update this mismatch. Its status did not change. Try again.';

const STATUS_LABEL: Record<MismatchStatus, string> = {
  open: 'Open',
  acknowledged: 'Acknowledged',
  dismissed: 'Dismissed',
};
const BADGE: Record<MismatchStatus, string> = {
  open: 'admin-badge--warn',
  acknowledged: 'admin-badge--info',
  dismissed: 'admin-badge--neutral',
};
const SUCCESS: Record<MismatchStatus, string> = {
  acknowledged: 'Acknowledged. Settlement is unaffected.',
  dismissed: 'Dismissed. Settlement is unaffected.',
  open: 'Reopened.',
};

interface Action {
  label: string;
  to: MismatchStatus;
}

function actionsFor(status: MismatchStatus): Action[] {
  if (status === 'open') {
    return [
      { label: 'Acknowledge', to: 'acknowledged' },
      { label: 'Dismiss', to: 'dismissed' },
    ];
  }
  if (status === 'acknowledged') {
    return [
      { label: 'Dismiss', to: 'dismissed' },
      { label: 'Reopen', to: 'open' },
    ];
  }
  return [{ label: 'Reopen', to: 'open' }];
}

function fmtDate(iso: string | null): string {
  if (!iso) return '';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}

function score(s: { home_score: number | null; away_score: number | null }): string {
  return `${s.away_score ?? '-'} - ${s.home_score ?? '-'}`;
}

function Skeleton() {
  return (
    <div aria-busy="true">
      <span className="admin-sr-only">Loading settlement mismatches</span>
      <div className="skeleton-block" style={{ height: 44, marginBottom: 8 }} />
      <div className="skeleton-block" style={{ height: 44, marginBottom: 8 }} />
      <div className="skeleton-block" style={{ height: 44 }} />
    </div>
  );
}

export function MismatchPanel() {
  const [filter, setFilter] = useState<MismatchFilter>('open');
  const [line, setLine] = useState<string | null>(null);
  const [pendingId, setPendingId] = useState<number | null>(null);
  const [errorId, setErrorId] = useState<number | null>(null);
  const q = useMismatches(filter);
  const mut = useSetMismatchStatus();

  const change = (item: MismatchItem, to: MismatchStatus) => {
    setPendingId(item.id);
    setErrorId(null);
    setLine(null);
    mut.mutate(
      { id: item.id, status: to },
      {
        onSuccess: () => setLine(SUCCESS[to]),
        onError: () => setErrorId(item.id),
        onSettled: () => setPendingId(null),
      },
    );
  };

  const items = q.data?.items ?? [];
  const provider = items[0]?.other_provider_label ?? 'Other provider';

  return (
    <section aria-labelledby="mismatch-heading">
      <h2 id="mismatch-heading">Settlement mismatches</h2>
      <div className="admin-status">{NOTE}</div>
      <div className="admin-filters">
        <div className="admin-field">
          <label htmlFor="mismatch-status">Status</label>
          <select
            id="mismatch-status"
            className="admin-select"
            value={filter}
            onChange={(e) => {
              setFilter(e.target.value as MismatchFilter);
              setLine(null);
              setErrorId(null);
            }}
          >
            <option value="open">Open</option>
            <option value="acknowledged">Acknowledged</option>
            <option value="dismissed">Dismissed</option>
            <option value="all">All</option>
          </select>
        </div>
      </div>
      <p className="admin-status" role="status">
        {line}
      </p>
      {q.isLoading ? <Skeleton /> : null}
      {q.isError ? (
        <div className="admin-status admin-status--error" role="alert">
          <p>Could not load settlement mismatches. Try again.</p>
          <button type="button" className="admin-btn" onClick={() => void q.refetch()}>
            Try again
          </button>
        </div>
      ) : null}
      {q.data && !q.data.has_any_comparison && items.length === 0 ? (
        <div className="admin-empty">
          <h3>No other provider is compared yet</h3>
          <p>
            Final scores are compared only when another provider is enabled. Settlement is
            unaffected.
          </p>
        </div>
      ) : null}
      {q.data && q.data.has_any_comparison && items.length === 0 ? (
        <div className="admin-empty">
          <h3>No mismatches with this status</h3>
          <p>Change the status filter to see other mismatches.</p>
        </div>
      ) : null}
      {items.length > 0 ? (
        <TableWrap minWidth={760} caption="Settlement mismatches">
          <table className="admin-table">
            <thead>
              <tr>
                <th>Sport</th>
                <th>Game</th>
                <th>Detected</th>
                <th>ESPN final</th>
                <th>{provider} final</th>
                <th>Status</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {items.map((m) => {
                const busy = pendingId === m.id;
                return (
                  <tr key={m.id} aria-busy={busy || undefined}>
                    <td>{m.sport.toUpperCase()}</td>
                    <td>
                      {m.away ?? '?'} at {m.home ?? '?'}
                    </td>
                    <td title={m.detected_at}>{fmtDate(m.detected_at)}</td>
                    <td>{score(m.espn_final)}</td>
                    <td>{score(m.other_final)}</td>
                    <td>
                      <span className={`admin-badge ${BADGE[m.mismatch_status]}`}>
                        {STATUS_LABEL[m.mismatch_status]}
                      </span>
                      <div className="admin-stat-note">
                        {m.updated_by
                          ? `Last changed by ${m.updated_by} on ${fmtDate(m.updated_at)}`
                          : 'Not changed yet'}
                      </div>
                    </td>
                    <td>
                      <div className="admin-actions">
                        {actionsFor(m.mismatch_status).map((a) => (
                          <button
                            key={a.to}
                            type="button"
                            className="admin-btn"
                            disabled={busy}
                            onClick={() => change(m, a.to)}
                          >
                            {a.label}
                          </button>
                        ))}
                      </div>
                      {busy ? <p className="admin-status">Saving...</p> : null}
                      {errorId === m.id ? (
                        <p className="admin-status admin-status--error" role="alert">
                          {ROW_ERROR}
                        </p>
                      ) : null}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </TableWrap>
      ) : null}
    </section>
  );
}
