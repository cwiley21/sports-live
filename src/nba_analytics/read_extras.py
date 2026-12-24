"""Season-only NBA reads: lineups and shot zones (stats.nba.com data only, no derived fallback).

Read-only, no network, no commits. Every function returns a payload fragment (list or None); the
API plan composes them into the player and team payloads and decides how an empty result hides a
section (UI-SPEC D-06 lineups, D-07 shots).

Learner note (why lineups come per team): the league-wide lineup call truncates at 2,000 rows, so
the job imports lineups team by team. This module then serves only the top five per entity by
minutes together, which keeps the payload tiny.

Learner note (zone deltas are percentage points): a 38.1% zone against a 31.9% league average is
+6.2 points (delta = 0.062 as a fraction), easier to read than a ratio.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Optional

from sqlalchemy import Text, case, cast, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from src.config.settings import settings
from src.linking.keys import DECIDED_STATUSES
from src.models import Player, ProviderIdLink
from src.nba_analytics import teams
from src.nba_analytics.models import NbaLineupSeason, NbaShot, NbaShotLeagueZone
from src.nba_analytics.read_common import latest_values, period_key, season_type_ints
from src.nba_analytics.teams import is_current_team

SPORT = "nba"
PROVIDER = "nba_stats"

# Fixed zone order of the table and the court; Backcourt is last and only present when returned.
ZONE_ORDER = (
    "Restricted Area",
    "In The Paint (Non-RA)",
    "Mid-Range",
    "Left Corner 3",
    "Right Corner 3",
    "Above the Break 3",
    "Backcourt",
)
MIN_LINEUP_MINUTES = 20
LINEUP_LIMIT = 5
MAX_SHOT_POINTS = 2500


class TooManyAttempts(Exception):
    """A player has more shot attempts than the makes-and-misses view will serve (performance guard)."""


# ------------------------------------------------------------------ small helpers

def _check_season(season) -> int:
    """Range-check a requested season label (same bounds as the player and team builders)."""
    if isinstance(season, bool):
        raise ValueError("season must be an integer")
    try:
        value = int(season)
    except (TypeError, ValueError):
        raise ValueError("season must be an integer") from None
    if not settings.nba_first_season <= value <= datetime.utcnow().year + 1:
        raise ValueError(f"season must be between {settings.nba_first_season} and {datetime.utcnow().year + 1}")
    return value


def check_zone(zone: str) -> str:
    """Zone names are an allowlist (T-14-51): anything else is a ValueError."""
    if zone not in ZONE_ORDER:
        raise ValueError(f"unknown shot zone {zone!r}")
    return zone


def nba_person_id(db: Session, espn_id) -> Optional[str]:
    """NBA.com person id for an ESPN player id, through the decided nba_stats link; None without one."""
    return db.execute(
        select(ProviderIdLink.provider_key).where(
            ProviderIdLink.provider == PROVIDER, ProviderIdLink.sport == SPORT,
            ProviderIdLink.entity_type == "player", ProviderIdLink.internal_key == f"espn:{espn_id}",
            ProviderIdLink.status.in_(DECIDED_STATUSES))
    ).scalars().first()


def shot_player_key(db: Session, espn_id) -> str:
    """Key for nba_shot.nba_player_id: the linked NBA.com id, else the ESPN-sourced 'espn:<id>' key."""
    return nba_person_id(db, espn_id) or f"espn:{espn_id}"


def team_shot_source(db: Session, nba_team: str, season: int, season_type: str) -> str:
    """'nba_stats' when the team has stats.nba.com shots, else 'espn'. Never both: the same shot
    stored by both feeds would be counted twice."""
    s = NbaShot
    found = db.execute(select(s.season).where(
        s.season == season, s.season_type.in_(season_type_ints(season_type)), s.nba_team_id == nba_team,
        ~s.nba_player_id.startswith("espn:")).limit(1)).first()
    return PROVIDER if found else "espn"


def shot_source(db: Session, entity_type: str, entity_id, season, season_type: str = "REG") -> str:
    """Which feed the entity's shots come from ('nba_stats' or 'espn'), for the source line."""
    if entity_type == "team":
        return team_shot_source(db, _nba_team_id(entity_id), _check_season(season), season_type)
    return "espn" if shot_player_key(db, entity_id).startswith("espn:") else PROVIDER


def _nba_team_id(espn_team_id) -> Optional[str]:
    if espn_team_id is None or not is_current_team(str(espn_team_id)):
        return None
    return teams.espn_to_nba(str(espn_team_id))


def _round(value, digits: int = 3):
    return None if value is None else round(float(value), digits)


# ------------------------------------------------------------------ lineups

def _weighted(col, weight):
    """Possession-weighted mean of a rating over the grouped rows (None when no row has a rating)."""
    return (func.sum(case((col.is_not(None), col * weight), else_=0))
            / func.nullif(func.sum(case((col.is_not(None), weight), else_=0)), 0))


def _lineup_rows(db: Session, season: int, season_type: str, *, nba_team: Optional[str] = None,
                 nba_player: Optional[str] = None) -> list[dict]:
    """Top lineups by minutes for one team or one player, pooled over the season types asked for."""
    t = NbaLineupSeason
    weight = func.coalesce(t.poss, t.minutes)
    stmt = (select(t.nba_team_id, t.group_id,
                   func.max(t.group_name).label("group_name"),
                   func.min(cast(t.player_ids, Text)).label("player_ids"),
                   func.sum(t.minutes).label("minutes"),
                   _weighted(t.off_rating, weight).label("off"),
                   _weighted(t.def_rating, weight).label("dfn"),
                   _weighted(t.net_rating, weight).label("net"))
            .where(t.season == season, t.season_type.in_(season_type_ints(season_type)),
                   func.jsonb_array_length(cast(t.player_ids, JSONB)) == 5)
            .group_by(t.nba_team_id, t.group_id)
            .having(func.sum(t.minutes) >= MIN_LINEUP_MINUTES)
            .order_by(func.sum(t.minutes).desc(), t.nba_team_id, t.group_id)
            .limit(LINEUP_LIMIT))
    if nba_team is not None:
        stmt = stmt.where(t.nba_team_id == nba_team)
    if nba_player is not None:
        stmt = stmt.where(cast(t.player_ids, JSONB).contains([str(nba_player)]))
    return [dict(r) for r in db.execute(stmt).mappings()]


def _resolve_players(db: Session, person_ids: set[str]) -> dict[str, dict]:
    """person id -> {espn_id, name} for the ones linked to an ESPN player (two set-based queries)."""
    if not person_ids:
        return {}
    links = db.execute(
        select(ProviderIdLink.provider_key, ProviderIdLink.internal_key).where(
            ProviderIdLink.provider == PROVIDER, ProviderIdLink.sport == SPORT,
            ProviderIdLink.entity_type == "player", ProviderIdLink.status.in_(DECIDED_STATUSES),
            ProviderIdLink.provider_key.in_(sorted(person_ids)))).all()
    by_espn = {key.split(":", 1)[1]: pid for pid, key in links if key and key.startswith("espn:")}
    if not by_espn:
        return {}
    players = db.execute(select(Player.espn_id, Player.name).where(
        Player.sport == SPORT, Player.espn_id.in_(list(by_espn)))).all()
    return {by_espn[e]: {"espn_id": e, "name": n} for e, n in players}


def _players_for(row: dict, ids: list[str], known: dict[str, dict]) -> list[dict]:
    """Five {name, espn_id} entries. A linked player shows the app name; the rest keep the feed's text."""
    names = [n.strip() for n in (row.get("group_name") or "").split(" - ")]
    paired = len(names) == len(ids)
    out = []
    for i, pid in enumerate(ids):
        hit = known.get(pid)
        if hit is not None:
            # players.name is nullable: fall back to the feed's text, then the id (the model needs text)
            feed = names[i] if paired and names[i] else str(pid)
            out.append({"name": hit["name"] or feed, "espn_id": hit["espn_id"]})
        else:
            out.append({"name": names[i] if paired and names[i] else str(pid), "espn_id": None})
    return out


def _shape_lineups(db: Session, rows: list[dict], season: int, season_type: str) -> list[dict]:
    if not rows:
        return []
    parsed = [json.loads(r["player_ids"]) for r in rows]
    known = _resolve_players(db, {str(p) for ids in parsed for p in ids})
    # Same-source reference: the team's stats.nba.com net rating for the same season (None for BOTH).
    period = period_key(season, season_type)
    team_net: dict[str, Optional[float]] = {}
    espn_by_nba: dict[str, Optional[str]] = {}
    for r in rows:
        try:
            espn_by_nba[r["nba_team_id"]] = teams.nba_to_espn(r["nba_team_id"])
        except teams.UnknownTeamCode:
            espn_by_nba[r["nba_team_id"]] = None
    keys = [f"espn:{e}" for e in espn_by_nba.values() if e]
    if period is not None and keys:
        for v in latest_values(db, ["team_net_rating"], PROVIDER, period, "team", entity_keys=keys):
            team_net[v["entity_id"]] = v["value"]
    out = []
    for r, ids in zip(rows, parsed):
        espn_team = espn_by_nba.get(r["nba_team_id"])
        out.append({
            "group_id": r["group_id"],
            "team_id": espn_team,
            "team_abbr": teams.espn_abbr(espn_team) if espn_team else None,
            "players": _players_for(r, [str(p) for p in ids], known),
            "minutes": _round(r["minutes"]),
            "net": _round(r["net"]), "off": _round(r["off"]), "def": _round(r["dfn"]),
            "team_net": team_net.get(espn_team) if espn_team else None,
        })
    return out


def team_lineups(db: Session, espn_team_id, season, season_type: str = "REG") -> list[dict]:
    """The team's top five lineups with at least 20 minutes together; [] hides the section."""
    season = _check_season(season)
    season_type_ints(season_type)  # ValueError for a bad type before any SQL
    nba_team = _nba_team_id(espn_team_id)
    if nba_team is None:
        return []
    return _shape_lineups(db, _lineup_rows(db, season, season_type, nba_team=nba_team), season, season_type)


def player_lineups(db: Session, espn_id, season, season_type: str = "REG") -> list[dict]:
    """Top five qualifying lineups that include the player; [] when the player has no NBA.com link."""
    season = _check_season(season)
    season_type_ints(season_type)
    person = nba_person_id(db, espn_id)
    if person is None:
        return []
    return _shape_lineups(db, _lineup_rows(db, season, season_type, nba_player=person), season, season_type)


# ------------------------------------------------------------------ shots

def _zone_rows(db: Session, season: int, season_type: str, *, nba_player: Optional[str] = None,
               nba_team: Optional[str] = None) -> list[dict]:
    s, lg = NbaShot, NbaShotLeagueZone
    types = season_type_ints(season_type)
    mine = (select(s.zone_basic.label("zone"), func.count().label("fga"),
                   func.sum(case((s.made.is_(True), 1), else_=0)).label("fgm"))
            .where(s.season == season, s.season_type.in_(types), s.zone_basic.in_(ZONE_ORDER)))
    if nba_player is not None:
        mine = mine.where(s.nba_player_id == nba_player)
    if nba_team is not None:
        is_espn = s.nba_player_id.startswith("espn:")
        mine = mine.where(s.nba_team_id == nba_team,
                          is_espn if team_shot_source(db, nba_team, season, season_type) == "espn" else ~is_espn)
    mine = mine.group_by(s.zone_basic).subquery()
    league = (select(lg.zone_basic.label("zone"), func.sum(lg.fga).label("lfga"), func.sum(lg.fgm).label("lfgm"))
              .where(lg.season == season, lg.season_type.in_(types)).group_by(lg.zone_basic).subquery())
    stmt = (select(mine.c.zone, mine.c.fga, mine.c.fgm, league.c.lfga, league.c.lfgm)
            .select_from(mine.outerjoin(league, league.c.zone == mine.c.zone)))
    out = []
    for r in db.execute(stmt).mappings():
        fga, fgm = int(r["fga"]), int(r["fgm"] or 0)
        if fga < 1:
            continue
        pct = fgm / fga
        league_pct = (int(r["lfgm"]) / int(r["lfga"])) if r["lfga"] else None
        out.append({"zone": r["zone"], "fgm": fgm, "fga": fga, "pct": pct, "league_pct": league_pct,
                    "delta": None if league_pct is None else pct - league_pct})
    out.sort(key=lambda z: ZONE_ORDER.index(z["zone"]))
    return out


def player_shot_zones(db: Session, espn_id, season, season_type: str = "REG") -> list[dict]:
    """Zone aggregates for a player with the league comparison; [] when no shots or no link."""
    season = _check_season(season)
    season_type_ints(season_type)
    return _zone_rows(db, season, season_type, nba_player=shot_player_key(db, espn_id))


def team_shot_zones(db: Session, espn_team_id, season, season_type: str = "REG") -> list[dict]:
    """Zone aggregates for a team (shots taken while with the team); [] for an unknown team."""
    season = _check_season(season)
    season_type_ints(season_type)
    nba_team = _nba_team_id(espn_team_id)
    if nba_team is None:
        return []
    return _zone_rows(db, season, season_type, nba_team=nba_team)


def player_shot_points(db: Session, espn_id, season, season_type: str = "REG") -> list[dict]:
    """Every shot as {x, y, made} in tenths of feet (basket at 0, 0). TooManyAttempts above 2,500.

    The cap is checked with a count BEFORE the points are read, so an oversized request never loads
    the rows. Teams deliberately have no points function (zone view only).
    """
    season = _check_season(season)
    types = season_type_ints(season_type)
    person = shot_player_key(db, espn_id)
    s = NbaShot
    base = (s.season == season, s.season_type.in_(types), s.nba_player_id == person)
    attempts = db.execute(select(func.count()).select_from(s).where(*base)).scalar_one()
    if attempts > MAX_SHOT_POINTS:
        raise TooManyAttempts(f"{attempts} attempts exceeds {MAX_SHOT_POINTS}")
    rows = db.execute(select(s.loc_x, s.loc_y, s.made).where(*base, s.loc_x.is_not(None), s.loc_y.is_not(None))
                      .order_by(s.game_id, s.game_event_id)).all()
    return [{"x": int(x), "y": int(y), "made": bool(m)} for x, y, m in rows]


def shot_status(db: Session, entity_type: str, entity_id, season, season_type: str = "REG") -> str:
    """'usable' when shot rows exist for the entity and season, else 'missing' (the block is hidden)."""
    season = _check_season(season)
    types = season_type_ints(season_type)
    if entity_type == "player":
        key, col = shot_player_key(db, entity_id), NbaShot.nba_player_id
    elif entity_type == "team":
        key, col = _nba_team_id(entity_id), NbaShot.nba_team_id
    else:
        raise ValueError("entity_type must be player or team")
    if key is None:
        return "missing"
    found = db.execute(select(NbaShot.season).where(
        NbaShot.season == season, NbaShot.season_type.in_(types), col == key).limit(1)).first()
    return "usable" if found else "missing"
