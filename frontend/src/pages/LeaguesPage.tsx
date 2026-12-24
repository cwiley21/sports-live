import { useEffect, useRef } from 'react';
import { useSearchParams } from 'react-router-dom';
import '../styles/pages.css';
import '../styles/AnalyticsPage.css';
import '../styles/Leagues.css';
import { AxSkeleton } from '../components/analytics/AxStates';
import { DivisionsView } from '../components/leagues/DivisionsView';
import { ConferenceView } from '../components/leagues/ConferenceView';
import { PlayoffsView } from '../components/leagues/PlayoffsView';
import { useDefaultSport, useStandings } from '../hooks/useStandings';
import { useDocumentTitle } from '../hooks/useDocumentTitle';
import type { StandingsResult, StandingsSport } from '../api/standings';

type View = 'divisions' | 'conference' | 'playoffs';

const SPORTS: readonly StandingsSport[] = ['nfl', 'nba', 'mlb'];
const VIEWS: readonly { id: View; label: string }[] = [
  { id: 'divisions', label: 'Divisions' },
  { id: 'conference', label: 'Conference' },
  { id: 'playoffs', label: 'Playoffs' },
];

// Whitelists: unknown URL values fall back to defaults.
const parseSport = (v: string | null): StandingsSport | null =>
  SPORTS.find((s) => s === v) ?? null;
const parseView = (v: string | null): View | null => VIEWS.find((x) => x.id === v)?.id ?? null;

const UNAVAILABLE_NOTE =
  'Regular-season standings are not available for this season; showing the bracket.';

const DB_NOTE = 'Tiebreakers not applied';

function formatDate(iso: string): string | null {
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return null;
  return new Date(t).toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    timeZone: 'UTC',
  });
}

function relativeTime(iso: string): string {
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return 'recently';
  const mins = Math.max(0, Math.round((Date.now() - t) / 60000));
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins} min ago`;
  const hrs = Math.round(mins / 60);
  if (hrs < 24) return `${hrs} hr ago`;
  const days = Math.round(hrs / 24);
  return `${days} d ago`;
}

export default function LeaguesPage() {
  useDocumentTitle('Leagues');
  const [params, setParams] = useSearchParams();
  const defaultSport = useDefaultSport();

  const paramSport = parseSport(params.get('sport'));
  const sport: StandingsSport = paramSport ?? defaultSport.data?.sport ?? 'nfl';
  const paramView = parseView(params.get('view'));
  const sportKnown = paramSport !== null || !defaultSport.isPending;

  const standings = useStandings(sport);
  const data: StandingsResult | undefined = standings.data;
  const unavailable = data?.regular_season_available === false;
  const view: View = paramView ?? (unavailable ? 'playoffs' : 'divisions');

  // First load: write the resolved sport and view so a copied link reproduces the page.
  const synced = useRef(false);
  useEffect(() => {
    if (synced.current || !sportKnown || standings.isPending) return;
    synced.current = true;
    if (params.get('sport') !== sport || params.get('view') !== view) {
      setParams({ sport, view }, { replace: true });
    }
  }, [sportKnown, standings.isPending, sport, view, params, setParams]);

  const chooseSport = (next: StandingsSport) => {
    if (next === sport && paramSport === next) return;
    setParams({ sport: next, view });
  };
  const chooseView = (next: View) => {
    if (next === view && paramView === next) return;
    setParams({ sport, view: next }, { replace: true });
  };

  const onTabKey = (e: React.KeyboardEvent<HTMLButtonElement>, index: number) => {
    let next = index;
    if (e.key === 'ArrowRight') next = (index + 1) % VIEWS.length;
    else if (e.key === 'ArrowLeft') next = (index - 1 + VIEWS.length) % VIEWS.length;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = VIEWS.length - 1;
    else if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      chooseView(VIEWS[index].id);
      return;
    } else return;
    e.preventDefault();
    chooseView(VIEWS[next].id);
    document.getElementById(`leagues-tab-${VIEWS[next].id}`)?.focus();
  };

  const sportLabel = sport.toUpperCase();
  const loading = standings.isPending && !data;
  const busy = standings.isPlaceholderData;
  const empty = data !== undefined && data.conferences.length === 0 && !unavailable;

  const renderPanel = (id: View) => {
    if (!data) return null;
    if (id !== 'playoffs' && unavailable) return <p className="ax-note">{UNAVAILABLE_NOTE}</p>;
    if (id === 'divisions') return <DivisionsView data={data} />;
    if (id === 'conference') return <ConferenceView data={data} />;
    return <PlayoffsView data={data} sport={sport} />;
  };

  return (
    <div className="page analytics-page leagues-page">
      <div className="analytics-page__head">
        <h2 className="analytics-page__title">Leagues</h2>
        <div className="analytics-sportswitch" role="group" aria-label="Sport">
          {SPORTS.map((s) => (
            <button
              key={s}
              type="button"
              className="analytics-sportswitch__btn"
              aria-pressed={sport === s}
              onClick={() => chooseSport(s)}
            >
              {s.toUpperCase()}
            </button>
          ))}
        </div>
      </div>
      <p className="ax-note">Standings, playoff picture and bracket for the NFL, NBA and MLB.</p>

      <div className="tabs ax-tabs" role="tablist" aria-label="Standings view">
        {VIEWS.map((v, i) => (
          <button
            key={v.id}
            id={`leagues-tab-${v.id}`}
            type="button"
            role="tab"
            className={view === v.id ? 'tab active' : 'tab'}
            aria-selected={view === v.id}
            aria-controls={`leagues-panel-${v.id}`}
            tabIndex={view === v.id ? 0 : -1}
            onClick={() => chooseView(v.id)}
            onKeyDown={(e) => onTabKey(e, i)}
          >
            {v.label}
          </button>
        ))}
      </div>

      {data && (
        <div className="leagues-page__status">
          <span className="leagues-page__chip">{data.chip}</span>
          {data.liveSource === 'db' ? (
            <span className="ax-note">
              {data.sport === 'nba' && formatDate(data.updated_at)
                ? `Updated ${formatDate(data.updated_at)} · ${DB_NOTE}`
                : DB_NOTE}
            </span>
          ) : (
            <span className="ax-note">Updated {relativeTime(data.updated_at)}</span>
          )}
          {data.phase === 'offseason' && (
            <p className="ax-note">
              Final standings and bracket for the completed {data.season} {sportLabel} season. Next
              season&apos;s standings appear when it starts.
            </p>
          )}
        </div>
      )}

      {data?.is_stale === true && (
        <p className="ax-note" role="status">
          Showing standings from {relativeTime(data.updated_at)}. Live update failed, so this may be
          out of date.
        </p>
      )}

      <div
        className="leagues-page__content"
        aria-busy={busy || loading}
        style={busy ? { opacity: 0.6 } : undefined}
      >
        {loading && <AxSkeleton label="Loading standings" />}
        {standings.isError && !data && (
          <div className="ax-root ax-state" role="alert">
            {sport === 'mlb' ? (
              <>
                <h2 className="lg-h2">MLB standings are unavailable right now.</h2>
                <p className="muted">
                  MLB standings come from a live data source that is not reachable right now. Try
                  again later.
                </p>
              </>
            ) : (
              <p className="muted">Standings are unavailable right now.</p>
            )}
            <button type="button" className="back-btn" onClick={() => void standings.refetch()}>
              Retry standings
            </button>
          </div>
        )}
        {empty && (
          <p className="ax-note">
            {sportLabel} standings appear when the {data.season} season starts.
          </p>
        )}
        {data &&
          !empty &&
          VIEWS.map((v) => (
            <div
              key={v.id}
              id={`leagues-panel-${v.id}`}
              role="tabpanel"
              aria-labelledby={`leagues-tab-${v.id}`}
              hidden={view !== v.id}
            >
              {view === v.id ? renderPanel(v.id) : null}
            </div>
          ))}
      </div>
    </div>
  );
}
