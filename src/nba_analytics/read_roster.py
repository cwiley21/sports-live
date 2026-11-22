"""Roster block for the NBA team page (Phase 14, NBAA-02). Read-only.

``build_roster`` lists the players who played for the team in the chosen season and window,
grouped Guards, Forwards, Centers, each with a headline true shooting % (TS%) pooled over the
games they played FOR THIS TEAM in the window. The TS% is our own calculation (``derived``,
pooled from ``nba_player_game``), and the position average beside it is from the same source:
the unweighted mean over every league player of that position group who reached the minutes floor
(500 Season, 200 L10, 100 L5) in the same season and window, the same cohort the player page uses.

Window. L5 / L10 mean the TEAM's last N games (not each player's own last N). Zero-minute games
are never stored, so a player with no minutes in those games simply has no row. ``n`` is the
player's minutes with this team in the window.

Set-based (T-14-46): one aggregate over the team's player-games, one league-wide pooled query for
the peer averages, one lookup of player names. No loop issues a query per player.
Sportradar is never queried and ``guard_rows`` runs on every row list (T-14-43).
"""
from __future__ import annotations

from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.models import Player
from src.nba_analytics import derive
from src.nba_analytics.models import NbaPlayerGame, NbaTeamGame
from src.nba_analytics.read_common import (
    floor_for, guard_rows, last_n_for, normalise_season_type, normalise_window, pooled_player_stats,
    position_group, season_type_ints,
)
from src.nba_analytics.teams import is_current_team

GROUPS = (("guards", "Guards"), ("forwards", "Forwards"), ("centers", "Centers"))
MAX_ROWS = 25
HEADLINE_METRIC = "ts_pct"


def _team_window_rows(db: Session, team_id: str, season: int, types, last_n: Optional[int]) -> list[dict]:
    """Per-player sums of the games played for this team (the team's last N games when last_n is set)."""
    p = NbaPlayerGame
    where = [p.team_id == team_id, p.season == int(season), p.season_type.in_(list(types)), p.minutes > 0]
    if last_n:
        t = NbaTeamGame
        recent = (select(t.game_id)
                  .where(t.team_id == team_id, t.season == int(season), t.season_type.in_(list(types)))
                  .order_by(t.game_date.desc().nulls_last(), t.game_id.desc()).limit(int(last_n)))
        where.append(p.game_id.in_(recent))
    stmt = (select(p.player_id, func.sum(p.minutes).label("minutes"), func.sum(p.pts).label("pts"),
                   func.sum(p.fga).label("fga"), func.sum(p.fta).label("fta"),
                   func.max(p.calc_version).label("calc_version"))
            .where(*where).group_by(p.player_id))
    return [dict(r) for r in db.execute(stmt).mappings()]


def _peer_averages(groups: dict[int, Optional[str]], league: list[dict]) -> dict[str, float]:
    """{position group: mean TS%} over league players who reached the minutes floor in this window."""
    values: dict[str, list[float]] = {}
    for r in league:
        group = groups.get(r["player_id"])
        ts = derive.ts_pct(r["pts"], r["fga"], r["fta"])
        if group is not None and ts is not None:
            values.setdefault(group, []).append(ts)
    return {g: sum(v) / len(v) for g, v in values.items()}


def build_roster(db: Session, espn_team_id, season: int, season_type: str, window: str) -> list[dict]:
    """[{key, label, source, calc_version, source_text, floor, rows}] for Guards, Forwards, Centers.

    Row fields match the frontend RosterRow: espn_id, name, position, headshot, value (TS%, a
    fraction, None when the player has no shot attempts), format "rate", peer_avg, n (minutes with
    this team), n_unit "minutes". An id outside the 30 current teams gives an empty list.
    """
    st = normalise_season_type(season_type)
    window = normalise_window(window)
    team_id = str(espn_team_id).strip()
    if not is_current_team(team_id) or season is None:
        return []
    types = season_type_ints(st)
    k = last_n_for(window)
    floor = floor_for(window)
    team_rows = _team_window_rows(db, team_id, season, types, k)
    league = pooled_player_stats(db, season, types, last_n=k, min_minutes=floor)
    ids = {r["player_id"] for r in team_rows} | {r["player_id"] for r in league}
    info = {}
    if ids:
        info = {row.id: row for row in db.execute(
            select(Player.id, Player.espn_id, Player.name, Player.position_abbr, Player.headshot_url)
            .where(Player.sport == "nba", Player.id.in_(ids))).all()}
    group_of = {pid: position_group(row.position_abbr) for pid, row in info.items()}
    peer = _peer_averages(group_of, league)

    buckets: dict[str, list[dict]] = {key: [] for key, _ in GROUPS}
    versions: dict[str, list[int]] = {key: [] for key, _ in GROUPS}
    for r in team_rows:
        row = info.get(r["player_id"])
        group = group_of.get(r["player_id"])
        if row is None or group is None:
            continue  # unnamed players and position NA are not listed
        buckets[group].append({
            # players.name is nullable and the response model needs text: show a placeholder, not a 500
            "espn_id": row.espn_id, "name": row.name or f"Player {row.espn_id}", "position": row.position_abbr,
            "headshot": row.headshot_url, "headline_metric": HEADLINE_METRIC, "unit": "pct",
            "value": derive.ts_pct(r["pts"], r["fga"], r["fta"]), "format": "rate",
            "peer_avg": peer.get(group), "n": int(round(r["minutes"])), "n_unit": "minutes",
            "source": "derived", "calc_version": r["calc_version"],
        })
        if r["calc_version"] is not None:
            versions[group].append(r["calc_version"])
    out = []
    for key, label in GROUPS:
        rows = guard_rows(buckets[key])
        rows.sort(key=lambda x: (-x["n"], x["name"] or "", x["espn_id"]))
        calc = max(versions[key]) if versions[key] else derive.CALC_VERSION
        out.append({"key": key, "label": label, "source": "derived", "calc_version": calc,
                    "source_text": f"Source: our calculation (v{calc}) from ESPN box scores.",
                    "floor": floor, "rows": rows[:MAX_ROWS]})
    return out
