import { useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { adminErrorCode } from '../../api/adminClient';
import type { LinkDetail, LinkListItem } from '../../api/adminIds';
import {
  ADMIN_LINKS_KEY,
  useConfirmLink,
  useCreateLink,
  useLinkDetail,
  useLinkList,
  useRejectLink,
  useReviewConflict,
} from '../../hooks/useAdminIds';
import { ConfirmDialog } from './ConfirmDialog';
import { IdCompare, type CompareAction } from './IdCompare';

const SAVE_ERROR = 'Could not save this decision. Nothing changed. Try again.';
const DECIDED_ERROR =
  'This record was already decided by another admin. Refresh the queue to see its current state.';

type Notice = 'decided' | 'occupied' | null;

function candidatesLabel(n: number): string {
  if (n === 0) return 'No candidates';
  return n === 1 ? '1 candidate' : `${n} candidates`;
}

function QueueSkeleton() {
  return (
    <div aria-busy="true">
      <span className="admin-sr-only">Loading review queue</span>
      <div className="skeleton-block" style={{ height: 56, marginBottom: 8 }} />
      <div className="skeleton-block" style={{ height: 56, marginBottom: 8 }} />
      <div className="skeleton-block" style={{ height: 56 }} />
    </div>
  );
}

function entityWord(d: LinkDetail): string {
  return d.entity_type;
}

function dialogCopy(action: CompareAction, d: LinkDetail) {
  const e = entityWord(d);
  const who = `${d.provider_label} ${e} ${d.provider_key}`;
  if (action.kind === 'confirm') {
    const c = action.candidate;
    return {
      title: 'Confirm this match?',
      body: `Link ${who} to ${c.name ?? c.internal_key} (${c.internal_id ?? 'n/a'}). Later imports keep this link. This page cannot undo it.`,
      primary: 'Confirm match',
      variant: 'primary' as const,
    };
  }
  if (action.kind === 'reject') {
    return {
      title: 'Reject this record?',
      body: `${who} will be marked as matching no internal record. Later imports keep this decision.`,
      primary: 'Reject record',
      variant: 'danger' as const,
    };
  }
  return {
    title: `Create a new ${e}?`,
    body: `A new internal ${e} will be created from ${who}. Later imports link to it. This page cannot undo it.`,
    primary: `Create new ${e}`,
    variant: 'primary' as const,
  };
}

export function IdReviewPanel() {
  const [sp, setSp] = useSearchParams();
  const qc = useQueryClient();
  const provider = sp.get('provider') ?? '';
  const sport = sp.get('sport') ?? '';
  const type = sp.get('type') ?? '';
  const conflictsOnly = sp.get('conflicts') === '1';
  const page = Math.max(1, Number(sp.get('page')) || 1);
  const recordParam = Number(sp.get('record')) || null;

  const list = useLinkList({
    provider,
    sport,
    entity_type: type,
    conflicts_only: conflictsOnly,
    page,
  });
  const items: LinkListItem[] = list.data?.items ?? [];
  const total = list.data?.total ?? 0;
  const pageSize = list.data?.page_size ?? 50;
  const selectedId = recordParam ?? items[0]?.id ?? null;
  const detail = useLinkDetail(selectedId);

  const confirmM = useConfirmLink();
  const rejectM = useRejectLink();
  const createM = useCreateLink();
  const reviewM = useReviewConflict();

  const [action, setAction] = useState<CompareAction | null>(null);
  const [dialogError, setDialogError] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice>(null);
  const [statusLine, setStatusLine] = useState<string | null>(null);
  const [reviewError, setReviewError] = useState<string | null>(null);
  const openerRef = useRef<HTMLElement | null>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const focusPending = useRef(false);

  const busy = confirmM.isPending || rejectM.isPending || createM.isPending;
  const hasFilters = !!(provider || sport || type || conflictsOnly);

  // keep the selected record in the URL once the list is known
  useEffect(() => {
    if (!recordParam && items[0]) {
      const next = new URLSearchParams(sp);
      next.set('record', String(items[0].id));
      setSp(next, { replace: true });
    }
  }, [recordParam, items, sp, setSp]);

  // focus the compare heading after a user selection or decision, never on refetch
  useEffect(() => {
    if (focusPending.current && detail.data) {
      focusPending.current = false;
      headingRef.current?.focus();
    }
  }, [detail.data]);

  const update = (patch: Record<string, string | null>, resetRecord = true) => {
    const next = new URLSearchParams(sp);
    Object.entries(patch).forEach(([k, v]) => (v ? next.set(k, v) : next.delete(k)));
    if (resetRecord) next.delete('record');
    setSp(next);
  };
  const select = (id: number) => {
    focusPending.current = true;
    setNotice(null);
    setStatusLine(null);
    setReviewError(null);
    update({ record: String(id) }, false);
  };
  const nextRecordAfter = (id: number): number | null => {
    const i = items.findIndex((x) => x.id === id);
    const n = items[i + 1] ?? items[i - 1];
    return n ? n.id : null;
  };
  const refreshQueue = () => {
    setNotice(null);
    void qc.invalidateQueries({ queryKey: ADMIN_LINKS_KEY });
  };

  const afterDecision = (id: number, line: string) => {
    const next = nextRecordAfter(id);
    setAction(null);
    setDialogError(null);
    setStatusLine(line);
    focusPending.current = true;
    if (next) update({ record: String(next) }, false);
    else update({ record: null }, false);
  };

  const onDecisionError = (err: unknown) => {
    const code = adminErrorCode(err);
    if (code === 'already_decided') {
      setAction(null);
      setNotice('decided');
    } else if (code === 'target_occupied') {
      setAction(null);
      setNotice('occupied');
      void qc.invalidateQueries({ queryKey: ADMIN_LINKS_KEY });
    } else {
      setDialogError(SAVE_ERROR);
    }
  };

  const submit = () => {
    const d = detail.data;
    if (!action || !d) return;
    setDialogError(null);
    const opts = { onError: onDecisionError };
    if (action.kind === 'confirm') {
      confirmM.mutate(
        { id: d.id, candidateKey: action.candidate.internal_key },
        { ...opts, onSuccess: () => afterDecision(d.id, `Match confirmed for ${d.provider_key}. Showing the next record.`) },
      );
    } else if (action.kind === 'reject') {
      rejectM.mutate(d.id, {
        ...opts,
        onSuccess: () => afterDecision(d.id, 'Record rejected. Showing the next record.'),
      });
    } else {
      createM.mutate(d.id, {
        ...opts,
        onSuccess: () =>
          afterDecision(d.id, `New ${d.entity_type} created for ${d.provider_key}. Showing the next record.`),
      });
    }
  };

  const markReviewed = () => {
    const d = detail.data;
    if (!d) return;
    setReviewError(null);
    reviewM.mutate(d.id, {
      onSuccess: () => {
        setStatusLine('Conflict marked reviewed. The manual mapping is unchanged.');
        focusPending.current = true;
      },
      onError: (err) => {
        if (adminErrorCode(err) === 'no_conflict') refreshQueue();
        else setReviewError(SAVE_ERROR);
      },
    });
  };

  const from = total === 0 ? 0 : (page - 1) * pageSize + 1;
  const to = Math.min(total, page * pageSize);
  const copy = action && detail.data ? dialogCopy(action, detail.data) : null;

  const renderQueue = () => {
    if (list.isLoading) return <QueueSkeleton />;
    if (list.isError)
      return (
        <div className="admin-status admin-status--error" role="alert">
          <p>Could not load the review queue. Try again.</p>
          <button type="button" className="admin-btn" onClick={() => void list.refetch()}>
            Try again
          </button>
        </div>
      );
    if (items.length === 0) {
      if (conflictsOnly)
        return (
          <div className="admin-empty">
            <h3>No conflicts</h3>
            <p>No later import has disagreed with a manual decision.</p>
          </div>
        );
      if (hasFilters)
        return (
          <div className="admin-empty">
            <h3>No records match these filters</h3>
            <p>Change or clear the filters to see more records.</p>
            <button type="button" className="admin-btn" onClick={clearFilters}>
              Clear filters
            </button>
          </div>
        );
      return (
        <div className="admin-empty">
          <h3>No records waiting for review</h3>
          <p>Records that match automatically are not listed here. New items appear when an import cannot match a record.</p>
        </div>
      );
    }
    return (
      <ul className="admin-queue">
        {items.map((it) => (
          <li key={it.id}>
            <button
              type="button"
              className="admin-queue__item"
              aria-current={it.id === selectedId ? 'true' : undefined}
              aria-label={`${it.name ?? it.provider_key}, ${it.entity_type}, ${it.provider_label}, ${candidatesLabel(it.candidate_count)}${it.has_unreviewed_conflict ? ', conflict' : ''}`}
              onClick={() => select(it.id)}
            >
              <div>
                {it.entity_type} - {it.provider_label} {it.provider_key}
              </div>
              <div>
                {it.name ?? 'Not provided'}
                {it.team ? ` - ${it.team}` : ''}
                {it.sport ? ` - ${it.sport.toUpperCase()}` : ''}
              </div>
              <div>
                {candidatesLabel(it.candidate_count)}{' '}
                {it.has_unreviewed_conflict ? (
                  <span className="admin-badge admin-badge--warn">Conflict</span>
                ) : (
                  <span className="admin-badge admin-badge--neutral">Open</span>
                )}
              </div>
            </button>
          </li>
        ))}
      </ul>
    );
  };

  const clearFilters = () => update({ provider: null, sport: null, type: null, conflicts: null, page: null });

  const renderCompare = () => {
    if (notice) {
      return (
        <div className="admin-status admin-status--error" role="alert">
          <p>{notice === 'decided' ? DECIDED_ERROR : SAVE_ERROR}</p>
          <button type="button" className="admin-btn" onClick={refreshQueue}>
            Refresh queue
          </button>
        </div>
      );
    }
    if (selectedId === null) return null;
    if (detail.isLoading)
      return (
        <div aria-busy="true">
          <span className="admin-sr-only">Loading review queue</span>
          <div className="skeleton-block" style={{ height: 160 }} />
        </div>
      );
    if (detail.isError || !detail.data)
      return (
        <div className="admin-status admin-status--error" role="alert">
          <p>Could not load this record. Choose another record or try again.</p>
          <button type="button" className="admin-btn" onClick={() => void detail.refetch()}>
            Try again
          </button>
        </div>
      );
    return (
      <IdCompare
        detail={detail.data}
        headingRef={headingRef}
        busy={reviewM.isPending}
        statusLine={statusLine}
        reviewError={reviewError}
        onAction={(a, el) => {
          openerRef.current = el;
          setDialogError(null);
          setAction(a);
        }}
        onReviewConflict={markReviewed}
      />
    );
  };

  const field = (label: string, key: string, value: string, options: [string, string][]) => (
    <div className="admin-field">
      <label htmlFor={`ids-${key}`}>{label}</label>
      <select
        id={`ids-${key}`}
        className="admin-select"
        value={value}
        onChange={(e) => update({ [key]: e.target.value || null, page: null })}
      >
        {options.map(([v, l]) => (
          <option key={v} value={v}>
            {l}
          </option>
        ))}
      </select>
    </div>
  );

  return (
    <div aria-busy={list.isLoading || undefined}>
      <p className="admin-intro">
        Records from a provider that could not be matched automatically. Pick a candidate, reject the record, or
        create a new internal record.
      </p>
      <div className="admin-filters">
        {field('Provider', 'provider', provider, [
          ['', 'All providers'],
          ['espn', 'ESPN'],
          ['odds_api', 'The Odds API'],
        ])}
        {field('Sport', 'sport', sport, [
          ['', 'All sports'],
          ['nfl', 'NFL'],
          ['nba', 'NBA'],
          ['mlb', 'MLB'],
        ])}
        {field('Type', 'type', type, [
          ['', 'All types'],
          ['player', 'Player'],
          ['team', 'Team'],
          ['game', 'Game'],
        ])}
        <label>
          <input
            type="checkbox"
            checked={conflictsOnly}
            onChange={(e) => update({ conflicts: e.target.checked ? '1' : null, page: null })}
          />{' '}
          Conflicts only
        </label>
        {hasFilters && (
          <button type="button" className="admin-btn admin-btn--link" onClick={clearFilters}>
            Clear filters
          </button>
        )}
      </div>
      <div className="admin-two-col">
        <div>
          <p className="admin-status">{total} open</p>
          {renderQueue()}
          {total > 0 && (
            <div className="admin-actions">
              <button
                type="button"
                className="admin-btn"
                aria-label="Previous page"
                disabled={page <= 1}
                onClick={() => update({ page: String(page - 1) })}
              >
                Previous
              </button>
              <span>
                Showing {from}-{to} of {total}
              </span>
              <button
                type="button"
                className="admin-btn"
                aria-label="Next page"
                disabled={to >= total}
                onClick={() => update({ page: String(page + 1) })}
              >
                Next
              </button>
            </div>
          )}
        </div>
        <div aria-busy={detail.isLoading || undefined}>{renderCompare()}</div>
      </div>
      {copy && (
        <ConfirmDialog
          open
          title={copy.title}
          body={copy.body}
          primaryLabel={copy.primary}
          variant={copy.variant}
          busy={busy}
          error={dialogError}
          onConfirm={submit}
          onCancel={() => setAction(null)}
          returnFocusRef={openerRef}
        />
      )}
    </div>
  );
}
