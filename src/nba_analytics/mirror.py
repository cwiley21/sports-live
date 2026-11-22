"""Mirror our own (derived) NBA season values into the shared analytics_values store (Phase 14, NBAA-01/02).

``mirror_season`` reads the rollup tables (``nba_team_game`` and ``nba_player_game``, built by
rollup.rebuild_season from stored ESPN box scores) and writes ONE season number per team or
player and metric with ``source_key="derived"`` and ``calc_version=derive.CALC_VERSION``. The
admin freshness view and the read layer then see the derived source like any other source.

Pooled, never averaged: the database adds up the parts (``SUM`` per team or player) and the
formulas in derive.py divide once. A season TS% is total points over total shooting attempts,
not the mean of 82 game percentages. The formulas live only in derive.py; this module just feeds
them pooled sums, so the numbers cannot drift from the pure functions the tests pin.

What is written (percentages and usage are fractions, 0-1):
- team (sample_size = pooled possessions): team_off_rating, team_def_rating, team_net_rating
  (off - def exactly), pace, team_efg_pct, team_tov_rate, team_opp_efg_pct, team_opp_tov_rate
- player (sample_size = total minutes): ts_pct, efg_pct, usage_pct, ast_rate, tov_rate

Team turnover rates are total turnovers per pooled possession (calc v2, matches stats.nba.com
TM_TOV_PCT / OPP_TOV_PCT); the player turnover rate keeps the per-play denominator.

Versioning: ``calc_version`` is part of the store's series key, so a v2 value is a NEW series
(version 1, counted as ``written``), not a correction of the v1 value; v1 rows stay and readers
take the highest calc_version. A rerun at the same calc_version is ``unchanged`` or a correction.

A value whose denominator is zero is None in derive.py and is skipped here (never written as 0).
Only players that exist in ``players`` with a usable ESPN id are written; the rest are counted.

Nothing here commits: the job runner owns the transaction, so these values and the job cursor are
saved together. The store is append-only: an identical value inserts nothing, a changed value
inserts the next version (a "correction"), and old versions stay.

Learner note: SUM(...) GROUP BY team_id means "one output row per team, with each counter added up
over all of that team's games". That one row is all the formulas need.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Optional

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from src.analytics import store
from src.analytics.metrics.nba_sportradar_catalog import period_key_for
from src.models import Player
from src.nba_analytics import derive
from src.nba_analytics.models import NbaPlayerGame, NbaTeamGame
from src.nba_analytics.teams import current_team_ids

SPORT = "nba"
SEASON_TYPE_INT = {"REG": 2, "PST": 3}  # ESPN season_type integers (REG regular season, PST postseason)
_KEY_PART = re.compile(r"^[A-Za-z0-9_.-]+$")  # the store's entity_key charset

COUNT_KEYS = ("written", "unchanged", "corrections", "skipped_zero", "skipped_unknown_player")


def _count(counts: dict, result) -> None:
    if result.reason == "unchanged":
        counts["unchanged"] += 1
    elif result.reason == "correction":
        counts["corrections"] += 1
    else:
        counts["written"] += 1


def _write(db: Session, counts: dict, *, metric_key: str, entity_type: str, entity_id: str,
           value: Optional[float], sample: Optional[float], season: int, season_type: str,
           as_of: Optional[datetime], now: datetime, job_id: Optional[int]) -> None:
    """One value through the store; a None value (zero denominator) is counted and skipped."""
    if value is None:
        counts["skipped_zero"] += 1
        return
    result = store.write_value(
        db,
        store.AnalyticsValueIn(
            metric_key=metric_key, source_key="derived", sport=SPORT, entity_type=entity_type,
            entity_key=f"espn:{entity_id}", scope="season",
            period_key=period_key_for(season, season_type), value_num=float(value),
            sample_size=None if sample is None else int(round(sample)),
            source_as_of=as_of, fetched_at=now, available_at=now,
            source_ref=f"derived:nba_rollup:v{derive.CALC_VERSION}:{season}:{season_type}",
            job_id=job_id),
        calc_version=derive.CALC_VERSION)
    _count(counts, result)


def _mirror_teams(db: Session, counts: dict, season: int, season_type: str, now: datetime,
                  job_id: Optional[int]) -> None:
    t = NbaTeamGame
    sums = {name: func.sum(getattr(t, name)).label(name) for name in (
        "pts", "opp_pts", "fga", "fgm", "fg3m", "fta", "tov",
        "opp_fga", "opp_fgm", "opp_fg3m", "opp_fta", "opp_tov", "poss_game", "team_min")}
    stmt = (select(t.team_id, func.max(t.game_date).label("as_of"), *sums.values())
            .where(t.season == season, t.season_type == SEASON_TYPE_INT[season_type],
                   t.team_id.in_(sorted(current_team_ids())))
            .group_by(t.team_id).order_by(t.team_id))
    for r in db.execute(stmt).mappings():
        poss = r["poss_game"]
        off = derive.off_rating(r["pts"], poss)
        dfn = derive.def_rating(r["opp_pts"], poss)
        values = {
            "team_off_rating": off,
            "team_def_rating": dfn,
            "team_net_rating": derive.net_rating(off, dfn),
            "pace": derive.pace(poss, r["team_min"]),
            "team_efg_pct": derive.efg_pct(r["fgm"], r["fg3m"], r["fga"]),
            "team_tov_rate": derive.team_tov_rate(r["tov"], poss),
            "team_opp_efg_pct": derive.efg_pct(r["opp_fgm"], r["opp_fg3m"], r["opp_fga"]),
            "team_opp_tov_rate": derive.team_tov_rate(r["opp_tov"], poss),
        }
        for key, value in values.items():
            _write(db, counts, metric_key=key, entity_type="team", entity_id=str(r["team_id"]),
                   value=value, sample=poss, season=season, season_type=season_type,
                   as_of=r["as_of"], now=now, job_id=job_id)


def _player_parts(db: Session, season: int, season_type_int: int) -> dict[int, dict]:
    """Pooled usage and assist-rate parts per player: sum the per-game numerators and denominators.

    Both rates need team totals from the same game, so the parts are built one game at a time by
    derive.usage_parts / derive.ast_rate_parts and added up here (divide once, in the caller).
    """
    p = NbaPlayerGame
    stmt = select(p.player_id, p.fga, p.fta, p.tov, p.fgm, p.ast, p.minutes, p.team_min,
                  p.team_fga, p.team_fta, p.team_tov, p.team_fgm).where(
        p.season == season, p.season_type == season_type_int)
    out: dict[int, dict] = {}
    for r in db.execute(stmt).mappings():
        acc = out.setdefault(r["player_id"], {"usage": [], "ast": []})
        acc["usage"].append(derive.usage_parts(
            r["fga"], r["fta"], r["tov"], r["minutes"], r["team_min"],
            r["team_fga"], r["team_fta"], r["team_tov"]))
        acc["ast"].append(derive.ast_rate_parts(
            r["ast"], r["minutes"], r["team_min"], r["team_fgm"], r["fgm"]))
    return out


def _mirror_players(db: Session, counts: dict, season: int, season_type: str, now: datetime,
                    job_id: Optional[int]) -> None:
    p = NbaPlayerGame
    season_type_int = SEASON_TYPE_INT[season_type]
    parts = _player_parts(db, season, season_type_int)
    stmt = (select(p.player_id, Player.espn_id, func.max(p.game_date).label("as_of"),
                   func.sum(p.minutes).label("minutes"), func.sum(p.pts).label("pts"),
                   func.sum(p.fga).label("fga"), func.sum(p.fgm).label("fgm"),
                   func.sum(p.fg3m).label("fg3m"), func.sum(p.fta).label("fta"),
                   func.sum(p.tov).label("tov"))
            .select_from(p).outerjoin(Player, and_(Player.id == p.player_id, Player.sport == SPORT))
            .where(p.season == season, p.season_type == season_type_int)
            .group_by(p.player_id, Player.espn_id).order_by(p.player_id))
    for r in db.execute(stmt).mappings():
        espn_id = r["espn_id"]
        if espn_id is None or not _KEY_PART.match(str(espn_id)):
            counts["skipped_unknown_player"] += 1
            continue
        mine = parts.get(r["player_id"], {"usage": [], "ast": []})
        values = {
            "ts_pct": derive.ts_pct(r["pts"], r["fga"], r["fta"]),
            "efg_pct": derive.efg_pct(r["fgm"], r["fg3m"], r["fga"]),
            "usage_pct": derive.pooled_ratio(mine["usage"]),
            "ast_rate": derive.pooled_ratio(mine["ast"]),
            "tov_rate": derive.tov_rate(r["tov"], r["fga"], r["fta"]),
        }
        for key, value in values.items():
            _write(db, counts, metric_key=key, entity_type="player", entity_id=str(espn_id),
                   value=value, sample=r["minutes"], season=season, season_type=season_type,
                   as_of=r["as_of"], now=now, job_id=job_id)


def mirror_season(db: Session, season: int, season_type: str, now: datetime,
                  job_id: Optional[int] = None) -> dict:
    """Write one (season, season_type) of derived team and player values; returns counts. No commit.

    `season_type` is "REG" (ESPN 2) or "PST" (ESPN 3); the period key is "2026" or "2026:PST".
    Re-running with unchanged rollups writes nothing new (`unchanged`); a changed rollup writes
    the next version of each changed value (`corrections`).
    """
    if season_type not in SEASON_TYPE_INT:
        raise ValueError("season_type must be REG or PST")
    season = int(season)
    db.flush()  # make rollup rows added earlier in this session visible to the reads below
    counts = dict.fromkeys(COUNT_KEYS, 0)
    _mirror_teams(db, counts, season, season_type, now, job_id)
    _mirror_players(db, counts, season, season_type, now, job_id)
    return counts
