import { useEffect, useRef, useState } from 'react';
import '../styles/Admin.css';
import { useSportradarPreview } from '../hooks/useSportradarPreview';
import { RestrictedNotice } from '../components/sportradar/RestrictedNotice';
import { PreviewFilters, type PreviewFilterValue } from '../components/sportradar/PreviewFilters';
import { PreviewTable } from '../components/sportradar/PreviewTable';

// Real offset paging: the server caps `limit` at 200, so growing `limit` broke past row 200.
const PAGE = 50;

export function SportradarPreviewPage() {
  const [filters, setFilters] = useState<PreviewFilterValue>({
    period_key: undefined,
    entity_type: 'team',
    metric_key: undefined,
    q: '',
  });
  const [offset, setOffset] = useState(0);
  const adopted = useRef(false);

  const query = useSportradarPreview({
    period_key: filters.period_key,
    entity_type: filters.entity_type,
    metric_key: filters.metric_key,
    q: filters.q || undefined,
    limit: PAGE,
    offset,
  });
  const data = query.data;

  useEffect(() => {
    if (adopted.current || !data) return;
    adopted.current = true;
    setFilters((f) => ({
      ...f,
      period_key: data.applied.period_key ?? undefined,
      entity_type: data.applied.entity_type,
      metric_key: data.applied.metric_key ?? undefined,
    }));
  }, [data]);

  // A refresh can shrink the result set below the current page: go back to the first page.
  useEffect(() => {
    if (data && offset > 0 && offset >= data.total) setOffset(0);
  }, [data, offset]);

  const change = (next: PreviewFilterValue) => {
    setFilters(next);
    setOffset(0);
  };
  const clearFilters = () => change({ ...filters, q: '' });
  const refresh = () => {
    void query.refetch();
  };

  const rows = data?.rows ?? [];
  const total = data?.total ?? 0;
  const adminNotes = data?.admin_notes;
  const noSeasons = !!data && data.season_options.length === 0;
  const seasonLabel =
    data?.season_options.find((s) => s.period_key === filters.period_key)?.label ?? 'this season';
  const metricLabel =
    data?.metric_options.find((m) => m.metric_key === filters.metric_key)?.label ?? 'metric';
  const partial = rows.find((r) => r.teams_stored < 30);

  const takeaway = !data
    ? ''
    : noSeasons
      ? 'No Sportradar NBA values are stored yet.'
      : `${total} NBA ${metricLabel} values stored for ${seasonLabel}. Evaluation only.`;

  return (
    <main className="admin-page">
      <h1 className="admin-title">Sportradar preview</h1>
      {takeaway ? (
        <p>
          <strong>{takeaway}</strong>
        </p>
      ) : null}
      <RestrictedNotice />
      <p className="admin-intro">
        Sportradar is enrichment only. It does not change any pick, result or payout.
      </p>

      {query.isError ? (
        <>
          <p className="admin-status admin-status--error" role="status">
            The preview could not load. Refresh status.
          </p>
          <button
            type="button"
            className="admin-btn admin-btn--link"
            onClick={refresh}
            disabled={query.isFetching}
          >
            {query.isFetching ? 'Refreshing...' : 'Refresh status'}
          </button>
        </>
      ) : null}

      {data && !noSeasons ? (
        <>
          <PreviewFilters
            seasonOptions={data.season_options}
            metricOptions={data.metric_options}
            value={filters}
            onChange={change}
            onRefresh={refresh}
            refreshing={query.isFetching}
          />
          <p className="admin-status" aria-live="polite">
            {rows.length > 0
              ? `Showing ${offset + 1}-${offset + rows.length} of ${total} values.`
              : `Showing 0 of ${total} values.`}
          </p>
          {partial ? (
            <p className="admin-status">
              Only {partial.teams_stored} of 30 teams are imported for this season. League averages
              wait until all 30 are in.
            </p>
          ) : null}
        </>
      ) : null}

      {adminNotes ? (
        <>
          {adminNotes.unlinked_count > 0 ? (
            <p className="admin-status">
              {adminNotes.unlinked_count} players are not linked to the app and are not shown.
            </p>
          ) : null}
          {adminNotes.key_rejected ? (
            <p className="admin-status admin-status--warn">
              The trial key was refused. Values may be out of date.
            </p>
          ) : null}
          {!adminNotes.provider_enabled && total > 0 ? (
            <div className="admin-status admin-status--warn">
              <h2 className="admin-subtitle">Sportradar is off</h2>
              <p>
                Stored values stay visible until the purge. Turn the source on in settings to import
                again.
              </p>
            </div>
          ) : null}
        </>
      ) : null}

      {data && noSeasons ? (
        <div>
          <h2 className="admin-subtitle">No Sportradar values yet</h2>
          <p>
            {adminNotes
              ? 'Values appear after the first NBA season import. Turn the source on in settings and add a trial key.'
              : 'Values are not available right now.'}
          </p>
        </div>
      ) : null}

      {data && !noSeasons && total === 0 && !query.isFetching ? (
        <div>
          <h2 className="admin-subtitle">No values for this filter</h2>
          <p>Clear the player name or pick another season or metric.</p>
          <button type="button" className="admin-btn admin-btn--link" onClick={clearFilters}>
            Clear filters
          </button>
        </div>
      ) : null}

      {(!data && !query.isError) || (data && !noSeasons && total > 0) ? (
        <div
          aria-busy={query.isFetching || undefined}
          style={{ opacity: data && query.isFetching ? 0.6 : 1 }}
        >
          <PreviewTable rows={rows} loading={!data} />
        </div>
      ) : null}

      {data && total > PAGE ? (
        <nav aria-label="Preview pages">
          <button
            type="button"
            className="admin-btn admin-btn--link"
            disabled={offset === 0 || query.isFetching}
            onClick={() => setOffset(Math.max(offset - PAGE, 0))}
          >
            Previous page
          </button>{' '}
          <button
            type="button"
            className="admin-btn admin-btn--link"
            disabled={offset + PAGE >= total || query.isFetching}
            onClick={() => setOffset(offset + PAGE)}
          >
            Next page
          </button>
        </nav>
      ) : null}

      <p className="admin-hint">
        Values keep their source time and calculation version. League averages use only values
        stored for the same season and type.
      </p>
    </main>
  );
}
