import { useEffect, useMemo } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import type { NbaSeasonRow, NbaSeasons, NbaSlateGame } from '../../../api/nbaPublic';
import { gamePath } from '../../../config/sports';
import { useNbaTeams } from '../../../hooks/useNbaAnalytics';
import { useNbaGameLookup, useNbaSeasons, useNbaSlate } from '../../../hooks/useNbaPublic';
import { GameModelsPanel } from '../../game/GameModelsPanel';
import { PageSkeleton } from '../../PageSkeleton';
import { TeamLogo } from '../../TeamLogo';
import { Side, toTeam, sameParams, withSection } from './publicShared';

const SPORT = 'nba' as const;
const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
const GAME_RE = /^\d{1,12}$/;

const parseSeasonParam = (v: string | null): number | null => {
  if (v == null || !/^\d{4}$/.test(v)) return null;
  const n = Number(v);
  return n >= 2017 && n <= 2100 ? n : null;
};

/** A strict YYYY-MM-DD that is a real calendar date; anything else is ignored. */
const parseDateParam = (v: string | null): string | null => {
  if (v == null || !DATE_RE.test(v)) return null;
  const d = new Date(`${v}T00:00:00Z`);
  return !Number.isNaN(d.getTime()) && d.toISOString().slice(0, 10) === v ? v : null;
};

const parseGameParam = (v: string | null): string | null => (v && GAME_RE.test(v) ? v : null);

const shiftDay = (date: string, delta: number): string => {
  const d = new Date(`${date}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + delta);
  return d.toISOString().slice(0, 10);
};

const seasonOf = (data: NbaSeasons, date: string): NbaSeasonRow | undefined =>
  data.seasons.find((s) => s.first_date <= date && date <= s.last_date);

const dayGap = (a: string, b: string): number => Math.abs(Date.parse(`${a}T00:00:00Z`) - Date.parse(`${b}T00:00:00Z`));

/** The season whose first or last date is closest to an off-season date. */
const nearestSeason = (data: NbaSeasons, date: string): NbaSeasonRow | undefined => {
  let best: NbaSeasonRow | undefined;
  let gap = Infinity;
  for (const s of data.seasons) {
    const g = Math.min(dayGap(date, s.first_date), dayGap(date, s.last_date));
    if (g < gap) {
      gap = g;
      best = s;
    }
  }
  return best;
};

function statusText(g: NbaSlateGame): string {
  const score = `${g.away_score ?? 0}–${g.home_score ?? 0}`;
  if (g.status === 'final') return `Final ${score}`;
  if (g.status === 'live') return `Live ${score}`;
  if (g.status === 'postponed') return 'Postponed';
  if (g.tip_off_utc) {
    const d = new Date(g.tip_off_utc);
    if (!Number.isNaN(d.getTime())) return d.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
  }
  return 'Scheduled';
}

const windowClosed = (g: NbaSlateGame): boolean =>
  g.status !== 'scheduled' || (g.tip_off_utc != null && Date.parse(g.tip_off_utc) <= Date.now());

export function NbaPublicView() {
  const [params, setParams] = useSearchParams();
  const seasonsQ = useNbaSeasons();
  const teamsQ = useNbaTeams();
  const teams = useMemo(() => new Map((teamsQ.data ?? []).map((t) => [t.abbr, t])), [teamsQ.data]);

  const seasonP = parseSeasonParam(params.get('season'));
  const dateP = parseDateParam(params.get('date'));
  const gameP = parseGameParam(params.get('game'));

  // A link that carries only ?game=: find its season and date.
  const needLookup = !!gameP && dateP == null;
  const lookup = useNbaGameLookup(gameP, needLookup);
  const lookupPending = needLookup && lookup.isLoading;

  const seasons = seasonsQ.data ?? null;
  const current = seasons?.current ?? null;
  let rawDate: string | null = null;
  if (dateP) rawDate = dateP;
  else if (lookup.data) rawDate = lookup.data.date;
  else if (!needLookup) rawDate = current?.date ?? null;

  const seasonRow: NbaSeasonRow | undefined = useMemo(() => {
    if (!seasons) return undefined;
    const bySeason = (n: number | null) => (n == null ? undefined : seasons.seasons.find((s) => s.season === n));
    return (
      (rawDate ? seasonOf(seasons, rawDate) : undefined) ??
      bySeason(seasonP) ??
      bySeason(lookup.data?.season ?? null) ??
      (rawDate ? nearestSeason(seasons, rawDate) : undefined) ??
      bySeason(current?.season ?? null)
    );
  }, [seasons, rawDate, seasonP, lookup.data, current]);

  // A date outside every season (the off-season) is clamped into the chosen season, so the URL,
  // the date input's min/max and the day steppers all agree; the URL sync then writes the clamped date.
  let date = rawDate;
  if (date && seasonRow) {
    if (date < seasonRow.first_date) date = seasonRow.first_date;
    else if (date > seasonRow.last_date) date = seasonRow.last_date;
  }

  const slateQ = useNbaSlate(seasons ? date : null);
  const loaded = !!date && slateQ.data?.date === date;
  const list = useMemo(() => (loaded ? slateQ.data!.games : []), [loaded, slateQ.data]);

  const selected: NbaSlateGame | undefined = useMemo(() => {
    if (gameP) return list.find((g) => g.espn_id === gameP);
    return list.find((g) => g.model_eligible) ?? list[0];
  }, [list, gameP]);

  // Keep season, date and game in the URL. Replace, so Back does not step through defaults.
  useEffect(() => {
    if (!date || !loaded || !seasonRow) return;
    const want: Record<string, string> = { sport: SPORT, season: String(seasonRow.season), date };
    const game = gameP ?? selected?.espn_id;
    if (game) want.game = game;
    // Keep the page's section key; compare without caring about order (and without .size, missing before Safari 17).
    const next = withSection(want, params);
    if (!sameParams(next, params)) setParams(next, { replace: true });
  }, [date, loaded, seasonRow, selected, gameP, params, setParams]);

  const goTo = (season: number, d: string) => setParams(withSection({ sport: SPORT, season: String(season), date: d }, params));
  const browseCurrent = () => {
    if (current) goTo(current.season, current.date);
  };
  const chooseGame = (g: NbaSlateGame) => {
    if (!date || !seasonRow) return;
    setParams(withSection({ sport: SPORT, season: String(seasonRow.season), date, game: g.espn_id }, params));
  };
  const pickSeason = (season: number) => {
    const row = seasons?.seasons.find((s) => s.season === season);
    if (!row) return;
    goTo(season, current?.season === season ? current.date : row.first_date);
  };
  const pickDate = (d: string) => {
    if (!seasonRow || !parseDateParam(d) || d < seasonRow.first_date || d > seasonRow.last_date) return;
    goTo(seasonRow.season, d);
  };

  let body;
  if (seasonsQ.isError) {
    body = <p className="gd-muted" role="alert">The schedule is unavailable right now.</p>;
  } else if (seasonsQ.isPending || lookupPending) {
    body = <PageSkeleton />;
  } else if (needLookup && lookup.isError) {
    body = (
      <div className="analytics-lookup-error">
        <p className="gd-muted" role="alert">We couldn’t load this game. Try again or choose another game.</p>
        <button type="button" className="analytics-action" onClick={() => void lookup.refetch()}>Retry</button>
        {current && (
          <button type="button" className="analytics-action" onClick={browseCurrent}>Browse the current date</button>
        )}
      </div>
    );
  } else if (!date) {
    body = <p className="gd-muted" role="status">No NBA schedule is available yet.</p>;
  } else if (slateQ.isError) {
    body = <p className="gd-muted" role="alert">Games are unavailable right now.</p>;
  } else if (!loaded) {
    body = <PageSkeleton />;
  } else if (list.length === 0) {
    body = <p className="gd-muted" role="status">No games on this date.</p>;
  } else {
    body = (
      <>
        <div className="analytics-picker" role="group" aria-label="Choose a game">
          {list.map((g) => (
            <span key={g.espn_id} className="analytics-pick__wrap">
              <button
                type="button"
                className="analytics-pick"
                aria-pressed={g.espn_id === selected?.espn_id}
                onClick={() => chooseGame(g)}
              >
                <span className="analytics-pick__teams">
                  <TeamLogo
                    logo={g.away ? teams.get(g.away)?.logo : null}
                    logoDark={g.away ? teams.get(g.away)?.logo_dark : null}
                    abbreviation={g.away}
                    size={20}
                  />
                  {g.away ?? '?'}
                  <span className="gd-muted">@</span>
                  <TeamLogo
                    logo={g.home ? teams.get(g.home)?.logo : null}
                    logoDark={g.home ? teams.get(g.home)?.logo_dark : null}
                    abbreviation={g.home}
                    size={20}
                  />
                  {g.home ?? '?'}
                </span>
                <span className="analytics-pick__meta">{statusText(g)}</span>
              </button>
            </span>
          ))}
        </div>
        {selected ? (
          <>
            <section className="gd-card analytics-matchup" aria-label="Selected game">
              <div>
                <div className="analytics-matchup__teams">
                  <Side abbr={selected.away} info={selected.away ? teams.get(selected.away) : undefined} size={32} />
                  {selected.status === 'final' ? <span>{selected.away_score}</span> : null}
                  <span className="gd-muted" aria-label="at">@</span>
                  <Side abbr={selected.home} info={selected.home ? teams.get(selected.home) : undefined} size={32} />
                  {selected.status === 'final' ? <span>{selected.home_score}</span> : null}
                </div>
                <div className="analytics-matchup__meta">{statusText(selected)}</div>
              </div>
              <Link className="analytics-open-game" to={gamePath(SPORT, selected.espn_id)}>
                Open game page →
              </Link>
            </section>
            <GameModelsPanel
              game={{
                id: selected.espn_id,
                predictionWindowClosed: windowClosed(selected),
                homeTeam: toTeam(selected.home, selected.home_score, selected.home ? teams.get(selected.home) : undefined),
                awayTeam: toTeam(selected.away, selected.away_score, selected.away ? teams.get(selected.away) : undefined),
              }}
              sport={SPORT}
            />
          </>
        ) : (
          <p className="gd-muted" role="status">The game in this link is not on this date.</p>
        )}
      </>
    );
  }

  return (
    <>
      <p className="ax-note analytics-intro">Choose a season and date, then a game, to see the model's win probabilities alongside the odds-implied chance.</p>
      {seasons && seasonRow && date ? (
        <div className="analytics-controls" role="group" aria-label="Season and date">
          <label className="analytics-controls__field">
            <span className="ax-label">Season</span>
            <select className="ax-select" value={seasonRow.season} onChange={(e) => pickSeason(Number(e.target.value))}>
              {seasons.seasons.map((s) => (
                <option key={s.season} value={s.season}>{s.season}</option>
              ))}
            </select>
          </label>
          <div className="analytics-controls__weekrow">
            <button
              type="button"
              className="analytics-step"
              aria-label="Previous day"
              disabled={date <= seasonRow.first_date}
              onClick={() => pickDate(shiftDay(date, -1))}
            >
              ◀
            </button>
            <label className="analytics-controls__field analytics-controls__week">
              <span className="ax-label">Date</span>
              <input
                className="ax-select"
                type="date"
                value={date}
                min={seasonRow.first_date}
                max={seasonRow.last_date}
                onChange={(e) => pickDate(e.target.value)}
              />
            </label>
            <button
              type="button"
              className="analytics-step"
              aria-label="Next day"
              disabled={date >= seasonRow.last_date}
              onClick={() => pickDate(shiftDay(date, 1))}
            >
              ▶
            </button>
          </div>
        </div>
      ) : null}
      {body}
    </>
  );
}
