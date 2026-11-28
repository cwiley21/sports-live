import { useEffect, useMemo } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Side, toTeam, sameParams, withSection } from './publicShared';
import type { ScheduleGame, ScheduleSeason, ScheduleWeeks, TeamInfo } from '../../../api/nflAnalytics';
import { SlateBody, SlateHeader } from './NflSlate';
import { GameModelsPanel } from '../../game/GameModelsPanel';
import { PageSkeleton } from '../../PageSkeleton';
import { TeamLogo } from '../../TeamLogo';
import { gamePath } from '../../../config/sports';
import { useGameLookup, useNflTeams, useScheduleWeeks, useWeekGames } from '../../../hooks/useNflAnalytics';

// Only NFL has model predictions for now.
const SPORT = 'nfl' as const;
// Matches the backend path pattern for the models route; anything else in ?game= is ignored.
const GAME_ID = /^[A-Za-z0-9_-]{1,40}$/;

interface Slot {
  season: number;
  week: number;
}

const intParam = (v: string | null, lo: number, hi: number): number | null => {
  if (v == null || !/^\d{1,4}$/.test(v)) return null;
  const n = Number(v);
  return n >= lo && n <= hi ? n : null;
};

/** Every (season, week) that has games, oldest first, for the previous/next arrows. */
const flatten = (seasons: ScheduleSeason[]): Slot[] =>
  [...seasons]
    .sort((a, b) => a.season - b.season)
    .flatMap((s) => s.weeks.map((w) => ({ season: s.season, week: w.week })));

function kickoffText(g: ScheduleGame, long: boolean): string {
  if (g.kickoff_precision === 'time' && g.kickoff_utc) {
    const d = new Date(g.kickoff_utc);
    if (!Number.isNaN(d.getTime())) {
      return d.toLocaleString(
        undefined,
        long
          ? { weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }
          : { weekday: 'short', hour: 'numeric', minute: '2-digit' },
      );
    }
  }
  if (g.gameday) {
    // A bare date: parse as a local calendar day so it never slips a day with the time zone.
    const d = new Date(`${g.gameday}T00:00:00`);
    if (!Number.isNaN(d.getTime())) {
      return d.toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' });
    }
  }
  return '';
}

const scoreText = (g: ScheduleGame): string => `${g.away_score ?? 0}–${g.home_score ?? 0}`;

function metaText(g: ScheduleGame, long: boolean): string {
  if (g.status === 'final') return `Final ${scoreText(g)}`;
  return kickoffText(g, long);
}

function Matchup({ game, teams }: { game: ScheduleGame; teams: Map<string, TeamInfo> }) {
  const decided = game.status === 'final';
  return (
    <section className="gd-card analytics-matchup" aria-label="Selected game">
      <div>
        <div className="analytics-matchup__teams">
          <Side abbr={game.away} info={game.away ? teams.get(game.away) : undefined} size={32} />
          {decided ? <span>{game.away_score}</span> : null}
          <span className="gd-muted" aria-label="at">
            @
          </span>
          <Side abbr={game.home} info={game.home ? teams.get(game.home) : undefined} size={32} />
          {decided ? <span>{game.home_score}</span> : null}
        </div>
        <div className="analytics-matchup__meta">
          {decided ? `Final · ${kickoffText(game, true)}` : kickoffText(game, true)}
        </div>
      </div>
      {game.espn_id ? (
        <Link className="analytics-open-game" to={gamePath(SPORT, game.espn_id)}>
          Open game page →
        </Link>
      ) : null}
    </section>
  );
}

function WeekControls({
  weeks,
  sel,
  current,
  onPick,
}: {
  weeks: ScheduleWeeks;
  sel: Slot;
  current: Slot | null;
  onPick: (s: Slot) => void;
}) {
  const flat = useMemo(() => flatten(weeks.seasons), [weeks.seasons]);
  const idx = flat.findIndex((s) => s.season === sel.season && s.week === sel.week);
  const prev = idx > 0 ? flat[idx - 1] : null;
  const next = idx >= 0 && idx < flat.length - 1 ? flat[idx + 1] : null;
  const seasonRow = weeks.seasons.find((s) => s.season === sel.season);

  const pickSeason = (season: number) => {
    const row = weeks.seasons.find((s) => s.season === season);
    if (!row || row.weeks.length === 0) return;
    // The current season opens on the current week; others open on the same week number if it exists.
    const target =
      current?.season === season
        ? current.week
        : (row.weeks.find((w) => w.week === sel.week) ?? row.weeks[0]).week;
    onPick({ season, week: target });
  };

  return (
    <div className="analytics-controls" role="group" aria-label="Season and week">
      <label className="analytics-controls__field">
        <span className="ax-label">Season</span>
        <select className="ax-select" value={sel.season} onChange={(e) => pickSeason(Number(e.target.value))}>
          {weeks.seasons.map((s) => (
            <option key={s.season} value={s.season}>
              {s.season}
            </option>
          ))}
        </select>
      </label>
      <div className="analytics-controls__weekrow">
        <button
          type="button"
          className="analytics-step"
          aria-label="Previous week"
          disabled={!prev}
          onClick={() => prev && onPick(prev)}
        >
          ◀
        </button>
        <label className="analytics-controls__field analytics-controls__week">
          <span className="ax-label">Week</span>
          <select
            className="ax-select"
            value={sel.week}
            onChange={(e) => onPick({ season: sel.season, week: Number(e.target.value) })}
          >
            {(seasonRow?.weeks ?? []).map((w) => (
              <option key={w.week} value={w.week}>
                {w.label}
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          className="analytics-step"
          aria-label="Next week"
          disabled={!next}
          onClick={() => next && onPick(next)}
        >
          ▶
        </button>
      </div>
    </div>
  );
}

export function NflPublicView() {
  const [params, setParams] = useSearchParams();
  const weeksQ = useScheduleWeeks();
  const teamsQ = useNflTeams();
  const teams = useMemo(() => new Map((teamsQ.data ?? []).map((t) => [t.abbr, t])), [teamsQ.data]);

  const seasonP = intParam(params.get('season'), 1999, 2100);
  const weekP = intParam(params.get('week'), 1, 30);
  const rawGame = params.get('game');
  const gameP = rawGame && GAME_ID.test(rawGame) ? rawGame : null;

  // A link that carries only ?game= (e.g. "Open in Analytics" from a game page): find its week.
  const needLookup = !!gameP && (seasonP == null || weekP == null);
  const lookup = useGameLookup(gameP, needLookup);
  const lookupPending = needLookup && lookup.isLoading;

  const current = weeksQ.data?.current ?? null;
  let sel: Slot | null = null;
  if (seasonP != null && weekP != null) sel = { season: seasonP, week: weekP };
  else if (lookup.data) sel = { season: lookup.data.season, week: lookup.data.week };
  else if (!needLookup) sel = current;

  const gamesQ = useWeekGames(sel?.season ?? null, sel?.week ?? null);
  const loaded = gamesQ.data && sel && gamesQ.data.season === sel.season && gamesQ.data.week === sel.week;
  const list = useMemo(() => (loaded ? gamesQ.data!.games : []), [loaded, gamesQ.data]);

  // Only games linked to ESPN can open the predictions panel.
  const selected: ScheduleGame | undefined = useMemo(() => {
    const linked = list.filter((g) => g.espn_id);
    if (gameP) return linked.find((g) => g.espn_id === gameP);
    return linked.find((g) => g.status === 'scheduled') ?? linked[linked.length - 1];
  }, [list, gameP]);

  // Keep season, week and game in the URL. Replace, so Back does not step through defaults.
  useEffect(() => {
    if (!sel || !loaded) return;
    const want: Record<string, string> = { season: String(sel.season), week: String(sel.week) };
    const game = gameP ?? selected?.espn_id;
    if (game) want.game = game;
    // Keep the page's section key; compare without caring about order (and without .size, missing before Safari 17).
    const next = withSection(want, params);
    if (!sameParams(next, params)) setParams(next, { replace: true });
  }, [sel, loaded, selected, gameP, params, setParams]);

  const goTo = (s: Slot) => setParams(withSection({ season: String(s.season), week: String(s.week) }, params));
  const chooseGame = (g: ScheduleGame) => {
    if (!sel || !g.espn_id) return;
    setParams(withSection({ season: String(sel.season), week: String(sel.week), game: g.espn_id }, params));
  };

  let body;
  if (weeksQ.isError) {
    body = (
      <p className="gd-muted" role="alert">
        The schedule is unavailable right now.
      </p>
    );
  } else if (weeksQ.isPending || lookupPending) {
    body = <PageSkeleton />;
  } else if (needLookup && lookup.isError) {
    body = (
      <div>
        <p className="gd-muted" role="alert">Could not find the game from this link.</p>
        <button type="button" className="analytics-step" onClick={() => void lookup.refetch()}>Retry</button>
        {current && (
          <button type="button" className="analytics-step" onClick={() => goTo(current)}>Browse current week</button>
        )}
      </div>
    );
  } else if (!sel) {
    body = (
      <p className="gd-muted" role="status">
        No NFL schedule is available yet.
      </p>
    );
  } else if (gamesQ.isError) {
    body = (
      <p className="gd-muted" role="alert">
        Games are unavailable right now.
      </p>
    );
  } else if (!loaded) {
    body = <PageSkeleton />;
  } else if (list.length === 0) {
    body = (
      <p className="gd-muted" role="status">
        No games found for this week.
      </p>
    );
  } else {
    body = (
      <>
        <div className="analytics-picker" role="group" aria-label="Choose a game">
          {list.map((g) => {
            const linked = !!g.espn_id;
            return (
              <span key={g.game_id} title={linked ? undefined : 'Not linked yet'} className="analytics-pick__wrap">
                <button
                  type="button"
                  className="analytics-pick"
                  aria-pressed={linked ? g.espn_id === selected?.espn_id : undefined}
                  disabled={!linked}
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
                  <span className="analytics-pick__meta">{linked ? metaText(g, false) : 'Not linked yet'}</span>
                </button>
              </span>
            );
          })}
        </div>
        {selected ? (
          <>
            <Matchup game={selected} teams={teams} />
            <GameModelsPanel
              game={{
                id: selected.espn_id as string,
                predictionWindowClosed: selected.status === 'final' || (
                  selected.kickoff_utc != null && Date.parse(selected.kickoff_utc) <= Date.now()
                ),
                homeTeam: toTeam(selected.home, selected.home_score, selected.home ? teams.get(selected.home) : undefined),
                awayTeam: toTeam(selected.away, selected.away_score, selected.away ? teams.get(selected.away) : undefined),
              }}
              sport={SPORT}
            />
          </>
        ) : (
          <p className="gd-muted" role="status">
            {gameP ? 'The game in this link is unavailable for this week.'
              : 'None of this week’s games are linked to ESPN yet, so no predictions can be shown.'}
          </p>
        )}
      </>
    );
  }

  return (
    <>
      <p className="ax-note analytics-intro">Choose a season and week to see the model's win probabilities alongside the odds-implied chance.</p>
      {sel && weeksQ.data ? <SlateHeader season={sel.season} week={sel.week} /> : null}
      {weeksQ.data && sel ? <WeekControls weeks={weeksQ.data} sel={sel} current={current} onPick={goTo} /> : null}
      {sel && weeksQ.data ? <SlateBody season={sel.season} week={sel.week} /> : null}
      {body}
    </>
  );
}
