"""League leaders for the NBA analytics hub (Phase 19, HUB-02 / HUB-04). Read-only.

Four categories, top five each: points, true shooting, assists and rebounds per game. Leaders always
cover the whole regular season (no window) and only players with at least 500 pooled minutes, the
same floor the Advanced tab uses. Every row carries its rank and each category the number of
qualifying players, so the page can say "1st of 84".

Sources. Points, assists and TS% pool ``nba_player_game`` (the same rollup the Advanced tab reads).
That table has no rebounds column, so rebounds per game come from ``player_game_stats`` (sport nba,
regular season, inside the date window of the rollup's season).

Learner note (competition ranking): ties share a rank and the next rank skips, so values
30, 28, 28, 25 rank 1, 2, 2, 4. Rank is computed over ALL qualifiers, then the first five are kept.
"""
from __future__ import annotations

from datetime import datetime, time
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.models import Player, PlayerGameStat
from src.nba_analytics import derive
from src.nba_analytics.models import NbaPlayerGame
from src.nba_analytics.read_common import SEASON_FLOOR_MINUTES, pooled_player_stats

TOP_N = 5
TS_MIN_FGA = 300  # true shooting also needs volume, so low-attempt bigs do not top the list
FLOOR_TEXT = ("Minimum 500 minutes played (true shooting also needs 300 shot attempts). "
              "Ranks are among qualifying players.")
REGULAR_SEASON = 2

# key, label, format
CATEGORIES = (
    ("ppg", "Points per game", "decimal1"),
    ("ts_pct", "True shooting (TS%)", "percent1"),
    ("apg", "Assists per game", "decimal1"),
    ("rpg", "Rebounds per game", "decimal1"),
)


def _rank_top(values: dict[int, tuple[float, int]]) -> tuple[list[dict], int]:
    """{player_id: (value, games)} to (top rows with competition ranks, qualifier count)."""
    ordered = sorted(values.items(), key=lambda kv: (-kv[1][0], kv[0]))
    rows = []
    for pid, (value, games) in ordered[:TOP_N]:
        rank = 1 + sum(1 for _, (v, _g) in ordered if v > value)
        rows.append({"rank": rank, "player_id": pid, "value": float(value), "games": int(games)})
    return rows, len(ordered)


def _rebounds(db: Session, season: int) -> dict[int, tuple[float, int]]:
    """{player_id: (rebounds per game, games)} for players with at least 500 minutes."""
    span = db.execute(
        select(func.min(NbaPlayerGame.game_date), func.max(NbaPlayerGame.game_date))
        .where(NbaPlayerGame.season == int(season), NbaPlayerGame.season_type == REGULAR_SEASON)).one()
    first, last = span
    if first is None or last is None:
        return {}
    if not isinstance(last, datetime):  # a plain date: include the whole last day
        last = datetime.combine(last, time.max)
    elif last.time() == time.min:
        last = datetime.combine(last.date(), time.max)
    g = PlayerGameStat
    stmt = (select(g.player_id, func.sum(g.min).label("minutes"), func.sum(g.reb).label("reb"),
                   func.count(g.reb).label("games"))
            .where(g.sport == "nba", g.season_type == REGULAR_SEASON, g.game_date >= first,
                   g.game_date <= last, g.min > 0, g.did_not_play.is_not(True))
            .group_by(g.player_id)
            .having(func.sum(g.min) >= SEASON_FLOOR_MINUTES))
    out = {}
    for r in db.execute(stmt).mappings():
        if r["games"]:
            out[int(r["player_id"])] = (float(r["reb"] or 0) / r["games"], int(r["games"]))
    return out


def build_leaders(db: Session, season: Optional[int], season_type: str = "REG") -> dict:
    """The leaders block for one season (regular season always; ``season_type`` is accepted for symmetry)."""
    ppg: dict[int, tuple[float, int]] = {}
    apg: dict[int, tuple[float, int]] = {}
    ts: dict[int, tuple[float, int]] = {}
    rpg: dict[int, tuple[float, int]] = {}
    if season is not None:
        pooled = pooled_player_stats(db, season, (REGULAR_SEASON,), min_minutes=SEASON_FLOOR_MINUTES)
        for r in pooled:
            pid, games = int(r["player_id"]), int(r["games"] or 0)
            if games <= 0:
                continue
            if r["pts"] is not None:
                ppg[pid] = (float(r["pts"]) / games, games)
            if r["ast"] is not None:
                apg[pid] = (float(r["ast"]) / games, games)
            value = derive.ts_pct(r["pts"], r["fga"], r["fta"])
            if value is not None and float(r["fga"] or 0) >= TS_MIN_FGA:
                ts[pid] = (float(value), games)
        rpg = _rebounds(db, season)
    ranked = {"ppg": _rank_top(ppg), "ts_pct": _rank_top(ts), "apg": _rank_top(apg), "rpg": _rank_top(rpg)}

    ids = {row["player_id"] for rows, _n in ranked.values() for row in rows}
    names: dict[int, tuple] = {}
    if ids:
        for pid, espn_id, name, abbr in db.execute(
                select(Player.id, Player.espn_id, Player.name, Player.current_team_abbr)
                .where(Player.id.in_(sorted(ids)))):
            names[int(pid)] = (espn_id, name, abbr)
    categories = []
    for key, label, fmt in CATEGORIES:
        rows, count = ranked[key]
        out_rows = []
        for row in rows:
            espn_id, name, abbr = names.get(row["player_id"], (None, None, None))
            out_rows.append({**row, "espn_id": espn_id, "name": name or "Unknown", "team_abbr": abbr})
        categories.append({"key": key, "label": label, "format": fmt, "rank_of": count, "rows": out_rows})
    return {"floor_minutes": SEASON_FLOOR_MINUTES, "floor_text": FLOOR_TEXT, "categories": categories}
