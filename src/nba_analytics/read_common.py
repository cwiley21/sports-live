"""Shared read helpers for the NBA Advanced pages (Phase 14, NBAA-02): source guard, floors,
windows, default season, metric status and pooled last-N-game sums.

Read-only: no writes, no network, no commits.

Why the source guard lives here (T-14-39). The analytics store holds Sportradar trial values in the
same table as the public ones. The NBA read paths query ONLY the ``nba_stats`` and ``derived``
source keys, and ``guard_rows`` removes anything else from a row list before it is serialized. The
guard runs on the server for every viewer, analysts included, so a change in the frontend cannot
leak a restricted value. Do NOT call ``src.analytics.read.read_metric`` from NBA reads: it returns
the first fresh source in the registry's preferred order, and Sportradar is listed first.

Same-source rule: a value, its peer average, its league average and its percentile must all come
from one source. The helpers here take ONE source key per call so mixing is hard to write by
accident.

Learner note (a "window function"): ``ROW_NUMBER() OVER (PARTITION BY player ORDER BY date DESC)``
numbers each player's games newest-first, restarting at 1 for every player. Keeping ``rn <= 5``
gives every player their own last five games in a single query, with no Python loop per player.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Iterable, Optional, Sequence

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from src.analytics import registry
from src.analytics.nfl.windows import (  # noqa: F401  (re-exported for the NBA read modules)
    mid_rank_percentile, normalise_season_type, normalise_window, percentile_for, standardise,
    window_labels,
)
from src.config.settings import settings
from src.models import AnalyticsValue, Player, ProviderHealth
from src.nba_analytics import derive
from src.nba_analytics.models import NbaPlayerGame, NbaTeamGame
from src.nba_analytics.teams import current_team_ids

SPORT = "nba"
PROVIDER = "nba_stats"

# The only source keys an NBA read may serve (T-14-39).
ALLOWED_SOURCES = frozenset({"nba_stats", "derived"})

# ESPN season_type integers per request value (REG regular season, POST postseason, BOTH pools both).
SEASON_TYPE_INTS = {"REG": (2,), "POST": (3,), "BOTH": (2, 3)}

# Volume floors in minutes (UI-SPEC Q11): Season F; L10 = max(ceil(0.4 F), 50); L5 = max(ceil(0.2 F), 50).
SEASON_FLOOR_MINUTES = 500
FLOORS = {
    "season": SEASON_FLOOR_MINUTES,
    "l10": max(math.ceil(0.4 * SEASON_FLOOR_MINUTES), 50),
    "l5": max(math.ceil(0.2 * SEASON_FLOOR_MINUTES), 50),
}
LAST_N = {"season": None, "l10": 10, "l5": 5}

_POSITION_GROUPS = {
    "PG": "guards", "SG": "guards", "G": "guards",
    "SF": "forwards", "PF": "forwards", "F": "forwards",
    "C": "centers",
}
_SINGULAR = {"guards": "guard", "forwards": "forward", "centers": "center"}


def guard_rows(rows: Iterable[dict]) -> list[dict]:
    """Drop every row whose ``source`` is not nba_stats or derived (Sportradar included)."""
    return [r for r in rows if r.get("source") in ALLOWED_SOURCES]


def floor_for(window: str) -> int:
    """Minimum minutes for a cohort member in this window (500 / 200 / 100)."""
    return FLOORS[normalise_window(window)]


def last_n_for(window: str) -> Optional[int]:
    """Number of games a window covers: 5, 10 or None (the whole season)."""
    return LAST_N[normalise_window(window)]


def season_type_ints(season_type: str) -> tuple[int, ...]:
    return SEASON_TYPE_INTS[normalise_season_type(season_type)]


def period_key(season: int, season_type: str) -> Optional[str]:
    """analytics_values period key ('2026' or '2026:PST'); None for BOTH (a stored value cannot be pooled)."""
    st = normalise_season_type(season_type)
    if st == "BOTH":
        return None
    return str(int(season)) if st == "REG" else f"{int(season)}:PST"


def position_group(abbr: Optional[str]) -> Optional[str]:
    """ESPN position abbreviation to guards / forwards / centers; None for NA or unknown."""
    if abbr is None:
        return None
    return _POSITION_GROUPS.get(str(abbr).strip().upper())


def cohort_word(group: Optional[str], *, plural: bool = False) -> str:
    """'guard' for chips, 'guards' for cohort lines; 'player(s)' when the position is unknown."""
    if group is None:
        return "players" if plural else "player"
    return group if plural else _SINGULAR[group]


def season_label_text(label: int) -> str:
    """ESPN end-year label to display text: 2026 -> '2025-26'."""
    year = int(label)
    return f"{year - 1}-{str(year)[-2:]}"


def season_options(db: Session) -> list[int]:
    """ESPN season labels from nba_first_season to the latest season with rollup data, newest first."""
    latest = max(
        (v for v in (db.execute(select(func.max(NbaTeamGame.season))).scalar(),
                     db.execute(select(func.max(NbaPlayerGame.season))).scalar()) if v is not None),
        default=None)
    if latest is None or latest < settings.nba_first_season:
        return []
    return list(range(int(latest), settings.nba_first_season - 1, -1))


def default_team_season(db: Session, team_id: str, season_type: str = "REG") -> Optional[int]:
    """Latest season in which the team has at least nba_default_season_min_games completed games.

    Counts rows of nba_team_game, which holds completed games only. A season with a handful of
    games (the new season in October) does not become the default until it has enough games to
    show meaningful numbers; the previous full season shows instead. None when no season qualifies.
    """
    types = season_type_ints(season_type)
    stmt = (select(NbaTeamGame.season)
            .where(NbaTeamGame.team_id == str(team_id), NbaTeamGame.season_type.in_(types),
                   NbaTeamGame.season >= settings.nba_first_season)
            .group_by(NbaTeamGame.season)
            .having(func.count() >= settings.nba_default_season_min_games)
            .order_by(NbaTeamGame.season.desc()).limit(1))
    value = db.execute(stmt).scalar()
    return None if value is None else int(value)


def _entity_id(entity_key: str) -> str:
    return entity_key.split(":", 1)[1] if ":" in entity_key else entity_key


def latest_values(db: Session, metric_keys: Sequence[str], source: str, period: str, entity_type: str,
                  *, entity_keys: Optional[Sequence[str]] = None, min_sample: Optional[int] = None,
                  always_entity_keys: Sequence[str] = ()) -> list[dict]:
    """The LATEST stored value per (metric, entity) from ONE source for one period.

    analytics_values is append-only: a correction adds a row instead of changing one, and a new
    calc_version starts a new series. "Latest" therefore means the highest calc_version, then the
    highest version, then the newest available_at and id (the same order the store's
    latest_rows uses, so a reader never sees a superseded calc version). Only numeric values are
    returned. For players each row also carries ``position_abbr`` from the players table.

    ``min_sample`` keeps only entities whose LATEST sample_size reaches it (the volume floor,
    applied after the latest row is chosen), plus any key in ``always_entity_keys`` (the subject,
    who is shown even below the floor). This keeps the peer pool at a few hundred rows.
    """
    if source not in ALLOWED_SOURCES:
        raise ValueError(f"source must be one of {sorted(ALLOWED_SOURCES)}")  # T-14-39
    if entity_type not in ("player", "team"):
        raise ValueError("entity_type must be player or team")
    av = AnalyticsValue
    stmt = (select(av.metric_key, av.entity_key, av.value_num, av.sample_size, av.calc_version, av.version,
                   av.source_as_of, av.fetched_at, av.available_at)
            .where(av.sport == SPORT, av.entity_type == entity_type, av.source_key == source,
                   av.scope == "season", av.period_key == period, av.metric_key.in_(list(metric_keys)),
                   av.value_num.is_not(None)))
    if entity_keys is not None:
        stmt = stmt.where(av.entity_key.in_(list(entity_keys)))
    stmt = (stmt.distinct(av.metric_key, av.entity_key)
            .order_by(av.metric_key, av.entity_key, av.calc_version.desc(), av.version.desc(),
                      av.available_at.desc(), av.id.desc()))
    latest = stmt.subquery()
    keep = None
    if min_sample is not None:
        keep = latest.c.sample_size >= min_sample
        if always_entity_keys:
            keep = or_(keep, latest.c.entity_key.in_(list(always_entity_keys)))
    if entity_type == "player":
        outer = (select(latest, Player.position_abbr)
                 .select_from(latest.outerjoin(
                     Player, and_(Player.sport == SPORT,
                                  Player.espn_id == func.substr(latest.c.entity_key, 6)))))
    else:
        outer = select(latest)
    if keep is not None:
        outer = outer.where(keep)
    out = []
    for r in db.execute(outer).mappings():
        out.append({
            "metric_key": r["metric_key"], "entity_key": r["entity_key"],
            "entity_id": _entity_id(r["entity_key"]), "value": r["value_num"],
            "sample_size": r["sample_size"], "calc_version": r["calc_version"], "version": r["version"],
            "source": source, "source_as_of": r["source_as_of"], "fetched_at": r["fetched_at"],
            "available_at": r["available_at"],
            "position_abbr": r["position_abbr"] if entity_type == "player" else None,
        })
    return out


def metric_status(db: Session, metric_key: str, source: str, period: str,
                  now: Optional[datetime] = None) -> str:
    """missing | failed | stale | usable for one metric, source and period (vocabulary of nfl/status.py).

    usable: at least one value was fetched within the binding's stale_after_seconds.
    stale: values exist but the newest is older than that.
    failed: no fresh value exists AND provider health records a failure newer than the last success
            (only nba_stats has health; the derived source has no outside provider to fail).
    missing: no values at all and no recorded failure.
    A fresh value stays usable even when a later refresh failed: the data is still good.
    """
    if source not in ALLOWED_SOURCES:
        raise ValueError(f"source must be one of {sorted(ALLOWED_SOURCES)}")
    now = now or datetime.utcnow()
    binding = next((b for b in registry.get_metric(metric_key).sources if b.source_key == source), None)
    if binding is None:
        return "missing"
    av = AnalyticsValue
    newest = db.execute(
        select(func.max(av.fetched_at)).where(
            av.sport == SPORT, av.source_key == source, av.metric_key == metric_key,
            av.scope == "season", av.period_key == period, av.value_num.is_not(None))).scalar()
    if newest is not None and (now - newest) <= timedelta(seconds=binding.stale_after_seconds):
        return "usable"
    failed = False
    if binding.freshness_job_type:
        health = db.get(ProviderHealth, (source, binding.freshness_job_type))
        if health is not None and health.last_failure_at is not None and (
                health.last_success_at is None or health.last_failure_at > health.last_success_at):
            failed = True
    if failed:
        return "failed"
    return "missing" if newest is None else "stale"


# ------------------------------------------------------------------ pooled last-N-game sums

_PLAYER_SUMS = ("minutes", "pts", "fga", "fgm", "fg3m", "fta", "ftm", "ast", "tov",
                "usage_num", "usage_den", "ast_num", "ast_den")


def _player_game_columns(p):
    """Per-game columns plus the four usage / assist-rate parts, computed in SQL.

    The parts mirror derive.usage_parts and derive.ast_rate_parts (a test pins them against the
    pure functions): a game whose denominator is not positive contributes nothing to either side.
    """
    w = derive.FT_POSSESSION_WEIGHT
    team_plays = p.team_fga + w * p.team_fta + p.team_tov
    usage_den = p.minutes * team_plays
    usage_ok = and_(p.team_min.is_not(None), p.minutes > 0, usage_den > 0)
    ast_den = (p.minutes / (p.team_min / 5.0)) * p.team_fgm - p.fgm
    ast_ok = and_(p.team_min.is_not(None), p.team_min > 0, p.minutes > 0, ast_den > 0)
    return [
        p.player_id.label("player_id"), p.game_id.label("game_id"), p.game_date.label("game_date"),
        p.minutes.label("minutes"), p.pts.label("pts"), p.fga.label("fga"), p.fgm.label("fgm"),
        p.fg3m.label("fg3m"), p.fta.label("fta"), p.ftm.label("ftm"), p.ast.label("ast"),
        p.tov.label("tov"), p.calc_version.label("calc_version"),
        case((usage_ok, (p.fga + w * p.fta + p.tov) * (p.team_min / 5.0)), else_=0.0).label("usage_num"),
        case((usage_ok, usage_den), else_=0.0).label("usage_den"),
        case((ast_ok, p.ast * 1.0), else_=0.0).label("ast_num"),
        case((ast_ok, ast_den), else_=0.0).label("ast_den"),
    ]


def pooled_player_stats(db: Session, season: int, season_types: Sequence[int], *,
                        last_n: Optional[int] = None, min_minutes: Optional[float] = None,
                        player_ids: Optional[Sequence[int]] = None,
                        include_ids: Sequence[int] = ()) -> list[dict]:
    """One row per player: counters pooled over the season or over each player's own last N games.

    Games with zero minutes are excluded, so "last 5" is five games the player actually played.
    Games are ordered newest first by game_date, then game_id. ``min_minutes`` keeps players whose
    pooled minutes reach it, plus any id in ``include_ids`` (the subject, who is shown even below
    the floor). Divide once, after pooling: a season TS% is total points over total attempts, not
    the mean of game percentages. Set-based: one aggregate query, never a loop per player.
    """
    p = NbaPlayerGame
    cols = _player_game_columns(p)
    where = [p.season == int(season), p.season_type.in_(list(season_types)), p.minutes > 0]
    if player_ids is not None:
        where.append(p.player_id.in_(list(player_ids)))
    if last_n:
        cols.append(func.row_number().over(
            partition_by=p.player_id,
            order_by=(p.game_date.desc().nulls_last(), p.game_id.desc())).label("rn"))
    sub = select(*cols).where(*where).subquery()
    c = sub.c
    stmt = (select(c.player_id, func.count().label("games"),
                   *[func.sum(c[name]).label(name) for name in _PLAYER_SUMS],
                   func.max(c.calc_version).label("calc_version"),
                   func.max(c.game_date).label("last_game"))
            .group_by(c.player_id).order_by(c.player_id))
    if last_n:
        stmt = stmt.where(c.rn <= int(last_n))
    if min_minutes is not None:
        keep = [func.sum(c.minutes) >= min_minutes]
        if include_ids:
            keep.append(c.player_id.in_(list(include_ids)))
        stmt = stmt.having(or_(*keep))
    return [dict(r) for r in db.execute(stmt).mappings()]


_TEAM_SUMS = ("pts", "opp_pts", "fga", "fgm", "fg3m", "fta", "ftm", "tov", "opp_fga", "opp_fgm",
              "opp_fg3m", "opp_fta", "opp_ftm", "opp_tov", "poss_game", "team_min")


def pooled_team_stats(db: Session, season: int, season_types: Sequence[int], *,
                      last_n: Optional[int] = None, team_ids: Optional[Sequence[str]] = None) -> list[dict]:
    """One row per CURRENT team: own and opponent counters, possessions and minutes pooled over the
    season or over each team's last N games (newest first by game_date, then game_id)."""
    t = NbaTeamGame
    cols = [t.team_id.label("team_id"), t.game_id.label("game_id"), t.game_date.label("game_date"),
            t.calc_version.label("calc_version"), *[getattr(t, name).label(name) for name in _TEAM_SUMS]]
    allowed = sorted(current_team_ids() if team_ids is None else set(map(str, team_ids)) & current_team_ids())
    where = [t.season == int(season), t.season_type.in_(list(season_types)), t.team_id.in_(allowed)]
    if last_n:
        cols.append(func.row_number().over(
            partition_by=t.team_id,
            order_by=(t.game_date.desc().nulls_last(), t.game_id.desc())).label("rn"))
    sub = select(*cols).where(*where).subquery()
    c = sub.c
    stmt = (select(c.team_id, func.count().label("games"),
                   *[func.sum(c[name]).label(name) for name in _TEAM_SUMS],
                   func.max(c.calc_version).label("calc_version"),
                   func.max(c.game_date).label("last_game"))
            .group_by(c.team_id).order_by(c.team_id))
    if last_n:
        stmt = stmt.where(c.rn <= int(last_n))
    return [dict(r) for r in db.execute(stmt).mappings()]
