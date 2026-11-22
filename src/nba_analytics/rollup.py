"""Roll stored ESPN NBA box scores up into per-game team and player counters (Phase 14, NBAA-02).

``rebuild_season`` fills ``nba_team_game`` and ``nba_player_game`` for one season from
``games``, ``team_game_stats`` and ``player_game_stats``. It stores counters only, never rates
(rates are computed at read time from pooled sums; see derive.py), and labels every row with
``derive.CALC_VERSION``.

Why upserts: the writes are INSERT ... ON CONFLICT DO UPDATE (on_conflict_do_update) keyed on the primary key, so
running the derive twice (or daily) never duplicates a row, and a corrected ESPN stat simply
overwrites the old value. Rows whose game is no longer eligible are pruned in the same call so
the tables mirror the current ESPN data for the season, EXCEPT when the build looks incomplete
(it produced nothing, or far fewer rows than are stored): then nothing is pruned and the number of
rows left in place is reported as skipped_prune_*. A transient gap in the ESPN data (a re-ingest in
flight) must never wipe a season; the next healthy run prunes normally.

Like the nflverse rollup this function never commits and never opens a transaction: the job
runner owns the transaction. It reads everything first, computes in Python, then writes in
chunks, so it holds no work between statements.

A game is built only when it is completed, has ``box_ingested_at`` set, is a regular-season or
postseason game (season_type 2 or 3), both teams are among the 30 reviewed current teams, both
teams have a team box row with the typed counters, and both team rows carry parsable offensive and
defensive rebound counts. Anything else is skipped and counted, never filled with an assumed 0.

Calc v2: the game possession count is rebound-weighted and needs each side's opponent's defensive
rebounds, and the team ``tov`` counter is ESPN's ``totalTurnovers`` (team turnovers included, the
official definition), not the typed ``turnovers``; see derive.py.
"""
from __future__ import annotations

import logging
import re
from collections import defaultdict
from datetime import datetime
from typing import Iterable, Optional

from sqlalchemy import select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from src.models import Game, PlayerGameStat, TeamGameStat
from src.nba_analytics import derive
from src.nba_analytics.models import NbaPlayerGame, NbaTeamGame
from src.nba_analytics.teams import current_team_ids

logger = logging.getLogger("nfl_live.nba_rollup")

CHUNK = 500
# Prune guard: with at least `ratio_min_existing` rows stored (about 10 games: 2 team rows and
# roughly 10 player rows a game), a build that would keep fewer than PRUNE_MIN_KEEP_RATIO of them
# is treated as incomplete and prunes nothing. Below that size (a season's first weeks) one game
# changing is a large fraction, so only an empty build is blocked.
PRUNE_MIN_KEEP_RATIO = 0.9
TEAM_RATIO_MIN_EXISTING = 20
PLAYER_RATIO_MIN_EXISTING = 100
SEASON_TYPES = (2, 3)  # regular season, postseason (preseason and play-in labels excluded)
_INT = re.compile(r"^\d{1,3}$")  # a team's offensive rebounds are a small whole number

# Counters that must be present on a team row for the game to be usable.
_REQUIRED_TEAM = ("fgm", "fga", "fg3m", "fta", "ftm", "tov", "points_for")


def _parse_count(raw) -> Optional[int]:
    """A small whole-number counter from the raw ESPN display string; None when absent or unparsable."""
    if raw is None:
        return None
    text = str(raw).strip()
    return int(text) if _INT.match(text) else None


def _chunks(rows: list, size: int = CHUNK) -> Iterable[list]:
    for start in range(0, len(rows), size):
        yield rows[start:start + size]


def _upsert(db: Session, model, rows: list[dict], pk: tuple[str, ...]) -> None:
    """Insert rows; on a primary-key clash overwrite every non-key column."""
    for chunk in _chunks(rows):
        stmt = pg_insert(model).values(chunk)
        update = {c.name: stmt.excluded[c.name] for c in model.__table__.columns if c.name not in pk}
        db.execute(stmt.on_conflict_do_update(index_elements=list(pk), set_=update))


def _prune(db: Session, model, pk: tuple[str, ...], season: int, keep: set[tuple],
           ratio_min_existing: int) -> tuple[int, int]:
    """Delete this season's rows whose key was not produced in this run.

    Returns (pruned, left_in_place). The delete is skipped, and the stale rows are counted in
    left_in_place, when the build looks incomplete (see PRUNE_MIN_KEEP_RATIO).
    """
    cols = [getattr(model, name) for name in pk]
    existing = set(db.execute(select(*cols).where(model.season == season)).tuples().all())
    stale = sorted(existing - keep)
    if not stale:
        return 0, 0
    surviving = len(existing) - len(stale)
    if surviving == 0 or (len(existing) >= ratio_min_existing
                          and surviving < PRUNE_MIN_KEEP_RATIO * len(existing)):
        logger.warning("nba rollup: build for season %s looks incomplete (%d of %d %s rows); prune skipped",
                       season, surviving, len(existing), model.__tablename__)
        return 0, len(stale)
    for chunk in _chunks(stale):
        db.execute(model.__table__.delete().where(tuple_(*cols).in_(chunk)))
    return len(stale), 0


def _eligible_games(season: int):
    return (
        Game.sport == "nba",
        Game.season == season,
        Game.completed.is_(True),
        Game.box_ingested_at.is_not(None),
        Game.season_type.in_(SEASON_TYPES),
    )


def build_season(db: Session, season: int) -> dict:
    """Compute the season's nba_team_game and nba_player_game rows in memory. Reads only, writes nothing.

    Returns {"team_out", "player_out", "skipped_incomplete", "skipped_no_oreb", "skipped_no_dreb"}.
    rebuild_season stores these rows; the developer export script calls this directly so a
    reference can be produced inside a READ ONLY transaction.
    """
    season = int(season)
    db.flush()  # make rows added earlier in this session visible to the reads below
    current = current_team_ids()

    games = {
        g.id: g
        for g in db.execute(select(Game).where(*_eligible_games(season))).scalars()
        if str(g.home_team_id) in current and str(g.away_team_id) in current
        and g.home_team_id != g.away_team_id
    }
    game_ids = select(Game.id).where(*_eligible_games(season))

    # Team box rows. OREB, DREB and total turnovers are not typed columns: read them from the raw
    # ESPN stats map in SQL and parse them here so a missing or odd value is skipped (rebounds) or
    # falls back to the typed count (turnovers) instead of becoming 0.
    raw_stats = TeamGameStat.raw_json["stats"]
    oreb_expr = raw_stats["offensiveRebounds"].as_string()
    dreb_expr = raw_stats["defensiveRebounds"].as_string()
    ttov_expr = raw_stats["totalTurnovers"].as_string()
    team_cols = [getattr(TeamGameStat, c) for c in _REQUIRED_TEAM]
    team_rows: dict[int, dict[str, dict]] = defaultdict(dict)
    for row in db.execute(
        select(TeamGameStat.game_id, TeamGameStat.team_id, *team_cols,
               oreb_expr.label("oreb_raw"), dreb_expr.label("dreb_raw"),
               ttov_expr.label("ttov_raw")).where(TeamGameStat.game_id.in_(game_ids))
    ).mappings():
        team_rows[row["game_id"]][str(row["team_id"])] = dict(row)

    # Player lines with minutes. Did-not-play rows and zero-minute rows never enter the rollup.
    player_rows: dict[tuple[int, str], list] = defaultdict(list)
    for p in db.execute(
        select(PlayerGameStat.game_id, PlayerGameStat.player_id, PlayerGameStat.team_id,
               PlayerGameStat.min, PlayerGameStat.pts, PlayerGameStat.fga, PlayerGameStat.fgm,
               PlayerGameStat.fg3m, PlayerGameStat.fta, PlayerGameStat.ftm, PlayerGameStat.ast,
               PlayerGameStat.tov)
        .where(PlayerGameStat.game_id.in_(game_ids), PlayerGameStat.min > 0,
               PlayerGameStat.did_not_play.is_not(True))
    ).mappings():
        player_rows[(p["game_id"], str(p["team_id"]))].append(dict(p))

    now = datetime.utcnow()
    team_out: list[dict] = []
    player_out: list[dict] = []
    skipped_incomplete = skipped_no_oreb = skipped_no_dreb = 0

    for game_id, game in sorted(games.items()):
        home, away = str(game.home_team_id), str(game.away_team_id)
        sides = {tid: team_rows.get(game_id, {}).get(tid) for tid in (home, away)}
        minutes = {tid: sum(p["min"] for p in player_rows.get((game_id, tid), ())) for tid in (home, away)}
        if (any(s is None for s in sides.values())
                or any(s[c] is None for s in sides.values() for c in _REQUIRED_TEAM)
                or any(m <= 0 for m in minutes.values())):
            skipped_incomplete += 1  # missing opponent box row, missing counters or no player minutes
            continue
        oreb = {tid: _parse_count(s["oreb_raw"]) for tid, s in sides.items()}
        missing = sum(1 for v in oreb.values() if v is None)
        if missing:
            skipped_no_oreb += missing  # counted per team row; the whole game is left out
            continue
        dreb = {tid: _parse_count(s["dreb_raw"]) for tid, s in sides.items()}
        missing = sum(1 for v in dreb.values() if v is None)
        if missing:
            skipped_no_dreb += missing  # the possession estimate needs the opponent's DREB
            continue
        # Total turnovers (team turnovers included) is the official count; a box score without it
        # keeps the typed count, which is the same number minus team turnovers (a few per game).
        tov = {tid: (t if (t := _parse_count(s["ttov_raw"])) is not None else s["tov"])
               for tid, s in sides.items()}

        # Both teams share one minutes figure and one possession number (symmetric game values).
        team_min, ot = derive.team_minutes(sum(minutes.values()) / 2)
        oid_of = {home: away, away: home}
        poss = {tid: derive.team_possessions(sides[tid]["fga"], sides[tid]["fgm"], sides[tid]["fta"],
                                             oreb[tid], dreb[oid_of[tid]], tov[tid]) for tid in sides}
        game_poss = derive.game_possessions(poss[home], poss[away])
        if game_poss is None:  # a game with no rebounds at all has no usable possession estimate
            skipped_incomplete += 1
            continue

        for tid, oid in ((home, away), (away, home)):
            own, opp = sides[tid], sides[oid]
            team_out.append({
                "game_id": game_id, "team_id": tid, "opp_team_id": oid,
                "season": game.season, "season_type": game.season_type, "game_date": game.game_date,
                "is_home": tid == home,
                "fga": own["fga"], "fgm": own["fgm"], "fg3m": own["fg3m"], "fta": own["fta"],
                "ftm": own["ftm"], "oreb": oreb[tid], "tov": tov[tid], "pts": own["points_for"],
                "opp_fga": opp["fga"], "opp_fgm": opp["fgm"], "opp_fg3m": opp["fg3m"],
                "opp_fta": opp["fta"], "opp_ftm": opp["ftm"], "opp_oreb": oreb[oid],
                "opp_tov": tov[oid], "opp_pts": opp["points_for"],
                "team_min": team_min, "ot_periods": ot, "poss_game": game_poss,
                "calc_version": derive.CALC_VERSION, "built_at": now,
            })
            for p in player_rows.get((game_id, tid), ()):
                player_out.append({
                    "game_id": game_id, "player_id": p["player_id"], "team_id": tid,
                    "season": game.season, "season_type": game.season_type,
                    "game_date": game.game_date, "minutes": float(p["min"]),
                    "pts": p["pts"] or 0, "fga": p["fga"] or 0, "fgm": p["fgm"] or 0,
                    "fg3m": p["fg3m"] or 0, "fta": p["fta"] or 0, "ftm": p["ftm"] or 0,
                    "ast": p["ast"] or 0, "tov": p["tov"] or 0,
                    "team_min": team_min, "team_fga": own["fga"], "team_fgm": own["fgm"],
                    "team_fta": own["fta"], "team_tov": tov[tid],
                    "calc_version": derive.CALC_VERSION, "built_at": now,
                })

    return {"team_out": team_out, "player_out": player_out, "skipped_incomplete": skipped_incomplete,
            "skipped_no_oreb": skipped_no_oreb, "skipped_no_dreb": skipped_no_dreb}


def rebuild_season(db: Session, season: int) -> dict:
    """Upsert nba_team_game and nba_player_game for one season; returns counts. No commit."""
    season = int(season)
    built = build_season(db, season)
    team_out, player_out = built["team_out"], built["player_out"]
    _upsert(db, NbaTeamGame, team_out, ("game_id", "team_id"))
    _upsert(db, NbaPlayerGame, player_out, ("game_id", "player_id"))
    pruned_team, kept_team = _prune(db, NbaTeamGame, ("game_id", "team_id"), season,
                         {(r["game_id"], r["team_id"]) for r in team_out}, TEAM_RATIO_MIN_EXISTING)
    pruned_player, kept_player = _prune(db, NbaPlayerGame, ("game_id", "player_id"), season,
                           {(r["game_id"], r["player_id"]) for r in player_out}, PLAYER_RATIO_MIN_EXISTING)
    return {
        "season": season,
        "team_games": len(team_out),
        "player_games": len(player_out),
        "skipped_incomplete": built["skipped_incomplete"],
        "skipped_no_oreb": built["skipped_no_oreb"],
        "skipped_no_dreb": built["skipped_no_dreb"],
        "pruned_team_games": pruned_team,
        "pruned_player_games": pruned_player,
        "skipped_prune_team_games": kept_team,  # stale rows left in place because the build looked incomplete
        "skipped_prune_player_games": kept_player,
    }


def rebuild_seasons(db: Session, seasons: Iterable[int]) -> dict:
    """Run rebuild_season for each season; returns {season: counts}. Caller commits."""
    return {int(s): rebuild_season(db, int(s)) for s in seasons}
