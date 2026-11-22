import type { RefObject } from 'react';
import type { Candidate, LinkDetail } from '../../api/adminIds';
import { TableWrap } from './TableWrap';

export type CompareAction =
  | { kind: 'confirm'; candidate: Candidate }
  | { kind: 'reject' }
  | { kind: 'create' };

interface Props {
  detail: LinkDetail;
  headingRef: RefObject<HTMLHeadingElement>;
  busy: boolean;
  statusLine: string | null;
  reviewError: string | null;
  onAction: (action: CompareAction, opener: HTMLElement) => void;
  onReviewConflict: () => void;
}

const norm = (v: string | null | undefined) => (v ?? '').trim().toLowerCase();

function Cell({ value, base }: { value: string | null; base?: string | null }) {
  if (!value) return <span className="admin-missing">Not provided</span>;
  const differs = base !== undefined && norm(value) !== norm(base);
  return (
    <>
      {value}
      {differs && (
        <>
          {' '}
          <span className="admin-differs">Differs</span>
        </>
      )}
    </>
  );
}

function IdList({ ids }: { ids: { label: string; value: string }[] }) {
  if (!ids.length) return <span className="admin-missing">Not provided</span>;
  return (
    <>
      {ids.map((p) => (
        <div key={`${p.label}:${p.value}`}>
          {p.label}: {p.value}
        </div>
      ))}
    </>
  );
}

function matchedOn(c: Candidate): string {
  const m = c.matched_on;
  if (!m) return '';
  return Array.isArray(m) ? m.join(', ') : m;
}

const FIELDS = [
  ['Name', 'name'],
  ['Team', 'team'],
  ['Position', 'position'],
  ['Birth date', 'birth_date'],
] as const;

export function IdCompare({
  detail,
  headingRef,
  busy,
  statusLine,
  reviewError,
  onAction,
  onReviewConflict,
}: Props) {
  const { provider_record: rec, candidates, conflict } = detail;
  const entity = detail.entity_type;
  const unreviewed = conflict && !conflict.reviewed;
  const hasCandidates = candidates.length > 0;

  return (
    <div>
      <h2 className="admin-title" tabIndex={-1} ref={headingRef}>
        {detail.provider_label} {entity} {detail.provider_key}
      </h2>
      {statusLine && (
        <p className="admin-status" role="status">
          {statusLine}
        </p>
      )}
      {unreviewed && conflict && (
        <section className="admin-status admin-status--warn" aria-label="Conflict">
          <h3>Conflict with a manual decision</h3>
          <p>
            A later import disagrees with a manual decision. The manual mapping stays in force:{' '}
            {conflict.manual_internal_name ?? 'Unknown'} ({conflict.manual_internal_id ?? 'n/a'}).
          </p>
          {conflict.changed_fields && conflict.changed_fields.length > 0 && (
            <p>Changed in the later import: {conflict.changed_fields.join(', ')}</p>
          )}
          <p className="admin-hint">Mapping unchanged. Marking reviewed clears this flag only.</p>
          <button type="button" className="admin-btn" disabled={busy} onClick={onReviewConflict}>
            {busy ? 'Saving...' : 'Mark reviewed'}
          </button>
          {reviewError && (
            <p className="admin-status admin-status--error" role="alert">
              {reviewError}
            </p>
          )}
        </section>
      )}
      {!hasCandidates && (
        <p className="admin-status">
          {detail.can_create_new
            ? `No internal candidates were found. Reject the record or create a new ${entity}.`
            : 'No internal candidates were found. Reject the record.'}
        </p>
      )}
      <TableWrap minWidth={816} caption="Provider record compared with internal candidates">
        <table className="admin-compare">
          <caption className="admin-sr-only">Provider record compared with internal candidates</caption>
          <thead>
            <tr>
              <td className="admin-compare__label" />
              <th scope="col">Provider record</th>
              {hasCandidates &&
                candidates.map((c, i) => (
                  <th scope="col" key={c.internal_key}>
                    Candidate {i + 1}
                  </th>
                ))}
            </tr>
          </thead>
          <tbody>
            {FIELDS.map(([title, key]) => (
              <tr key={key}>
                <th scope="row" className="admin-compare__label">
                  {title}
                </th>
                <td>
                  <Cell value={rec[key]} />
                </td>
                {candidates.map((c) => (
                  <td key={c.internal_key}>
                    <Cell value={c[key]} base={rec[key]} />
                  </td>
                ))}
              </tr>
            ))}
            <tr>
              <th scope="row" className="admin-compare__label">
                IDs
              </th>
              <td>
                <IdList ids={rec.ids} />
              </td>
              {candidates.map((c) => (
                <td key={c.internal_key}>
                  <IdList ids={c.ids} />
                </td>
              ))}
            </tr>
            {hasCandidates && (
              <tr>
                <th scope="row" className="admin-compare__label">
                  Matched on
                </th>
                <td />
                {candidates.map((c) => (
                  <td key={c.internal_key}>{matchedOn(c) || <span className="admin-missing">Not provided</span>}</td>
                ))}
              </tr>
            )}
            {hasCandidates && !unreviewed && detail.status === 'quarantined' && (
              <tr>
                <td className="admin-compare__label" />
                <td />
                {candidates.map((c) => (
                  <td key={c.internal_key}>
                    <button
                      type="button"
                      className="admin-btn admin-btn--primary"
                      aria-label={`Confirm match with ${c.name ?? c.internal_key}`}
                      onClick={(e) => onAction({ kind: 'confirm', candidate: c }, e.currentTarget)}
                    >
                      Confirm
                    </button>
                  </td>
                ))}
              </tr>
            )}
          </tbody>
        </table>
      </TableWrap>
      {!unreviewed && detail.status === 'quarantined' && (
        <div className="admin-actions">
          <button
            type="button"
            className="admin-btn admin-btn--danger"
            onClick={(e) => onAction({ kind: 'reject' }, e.currentTarget)}
          >
            Reject
          </button>
          {detail.can_create_new && (
            <button
              type="button"
              className="admin-btn"
              onClick={(e) => onAction({ kind: 'create' }, e.currentTarget)}
            >
              Create new
            </button>
          )}
        </div>
      )}
    </div>
  );
}
