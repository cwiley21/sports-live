"""Compose the NBA player and team payloads for the API (Phase 14, NBAA-02). Read-only.

The builders in read_player.py and read_team.py return the metric groups with empty placeholders for
the parts that need other reads (takeaway sentences, lineups, shot zones). This module fills them:

* ``compose_player(db, payload, window)`` adds takeaways T1 (percentile), T3 (recent form), TS1
  (best shooting zone), the player's top lineups and the shot-zone block.
* ``compose_team(db, payload, window)`` adds T4 (largest directional gap), T5 (quadrant corner),
  TS1 (team variant), the team's top lineups and the zone block (zones only, no points).

Lineups, zones and on/off are stats.nba.com Season values with no derived fallback, so a non-Season
window removes them and lists them in ``season_only_groups`` for the UI note. A block with no usable
data is None or [], never a placeholder, so the page hides it (UI-SPEC D-06, D-07).

Learner note: the takeaway sentences are built here from the numbers already in the payload, so the
sentence and the row beside it can never disagree. T3 compares two averages of the same per-game
series (the form chart), which is why it can differ slightly from the pooled Season row above it.
"""
from __future__ import annotations

from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.nba_analytics import read_extras, takeaways
from src.nba_analytics.models import NbaShot
from src.nba_analytics.read_common import cohort_word, guard_rows, last_n_for, season_type_ints
from src.nba_analytics.read_player import SEASON_ONLY_GROUPS as PLAYER_SEASON_ONLY
from src.nba_analytics.read_team import SEASON_ONLY_GROUPS as TEAM_SEASON_ONLY

RECENT_FORM_GAMES = 5  # T3 under the Season window compares the last min(5, c) games to the season
MIN_FORM_POINTS = 2  # T3 needs a form series with at least two games (the chart is hidden below that)

# T1 names the metric in the sentence. assist rate is descriptive and has no natural "uses more ..."
# wording, so it is not a T1 candidate (usage rate and the four efficiency rates are).
_T1_LABELS = {"ts_pct": "true shooting", "efg_pct": "effective field goal percentage",
              "usage_pct": "usage", "tov_rate": "turnover rate"}
_T1_ORDER = ("ts_pct", "efg_pct", "tov_rate", "usage_pct")


def team_nickname(name: Optional[str]) -> Optional[str]:
    """'Boston Celtics' -> 'Celtics'; 'Portland Trail Blazers' -> 'Trail Blazers'."""
    if not name:
        return None
    if name.endswith("Trail Blazers"):
        return "Trail Blazers"
    return name.rsplit(" ", 1)[-1]


def _window_k(window: str, games: int) -> Optional[int]:
    """Real game count of a non-Season window (None for the whole season)."""
    k = last_n_for(window)
    return None if k is None else min(k, int(games))


def _rows_of(payload: dict, group: Optional[str] = None) -> list[dict]:
    return [r for g in payload.get("groups", []) if group is None or g["key"] == group for r in g["rows"]]


def _usable(row: dict) -> bool:
    return row.get("status") == "usable" and row.get("value") is not None


# ------------------------------------------------------------------ player takeaways

def _t1(payload: dict, window: str) -> Optional[str]:
    rows = {r["key"]: r for r in _rows_of(payload, "efficiency") if _usable(r) and r.get("percentile") is not None}
    key = next((k for k in _T1_ORDER if k in rows), None)
    if key is None:
        return None
    row = rows[key]
    group = (payload.get("player") or {}).get("position_group")
    return takeaways.t1(
        row["percentile"], cohort_word(group, plural=True), cohort_word(group),
        descriptive=row["direction"] == "descriptive",
        window_k=_window_k(window, payload["games_completed"]), metric_label=_T1_LABELS[key])


def _t3(payload: dict, window: str) -> Optional[str]:
    points = [p for p in ((payload.get("form") or {}).get("points") or []) if p.get("value") is not None]
    if len(points) < MIN_FORM_POINTS:
        return None
    if window == "season":
        recent = points[-min(RECENT_FORM_GAMES, len(points)):]
    else:
        recent = [p for p in points if p.get("in_window")]
    if not recent:
        return None
    season_value = sum(p["value"] for p in points) / len(points)
    window_value = sum(p["value"] for p in recent) / len(recent)
    return takeaways.t3(window_value, season_value, len(recent))


def _shot_attempts(db: Session, espn_id: str, season: int, season_type: str) -> int:
    """Attempts the lazy points view would have to serve (the same count the 2,500 cap uses)."""
    person = read_extras.shot_player_key(db, espn_id)
    s = NbaShot
    return int(db.execute(select(func.count()).select_from(s).where(
        s.season == int(season), s.season_type.in_(season_type_ints(season_type)),
        s.nba_player_id == person)).scalar_one())


def _shots_block(zones: list[dict], status: str, points_available: bool, source: str) -> Optional[dict]:
    if status != "usable" or not zones:
        return None  # nothing usable: hide the section rather than draw an empty court
    return {"zones": zones, "status": status, "points_available": points_available, "season_only": True,
            "source": source}


def compose_player(db: Session, payload: dict, window: str) -> dict:
    """Fill takeaways, lineups, shots and season_only_groups on a build_player_advanced payload."""
    window = (window or payload.get("window") or "season").strip().lower()
    for group in payload.get("groups", []):
        group["rows"] = guard_rows(group["rows"])
    payload["takeaways"] = {"t1": _t1(payload, window), "t3": _t3(payload, window), "ts1": None}
    payload["lineups"], payload["shots"] = [], None
    season, st, espn_id = payload.get("season"), payload["season_type"], payload["espn_id"]

    if window != "season":
        payload["season_only_groups"] = list(PLAYER_SEASON_ONLY)  # all three, blocks removed
        return payload
    payload["season_only_groups"] = []
    if season is None or not payload.get("games_completed"):
        return payload

    payload["lineups"] = read_extras.player_lineups(db, espn_id, season, st)
    zones = read_extras.player_shot_zones(db, espn_id, season, st)
    if zones:
        status = read_extras.shot_status(db, "player", espn_id, season, st)
        attempts = _shot_attempts(db, espn_id, season, st)
        payload["shots"] = _shots_block(zones, status, attempts <= read_extras.MAX_SHOT_POINTS,
                                        read_extras.shot_source(db, "player", espn_id, season, st))
    best = takeaways.pick_best_zone(zones)
    if best is not None and payload["shots"] is not None:
        payload["takeaways"]["ts1"] = takeaways.ts1(best["zone"], best["pct"], best["delta"])
    return payload


# ------------------------------------------------------------------ team takeaways

def _rank_order(row: dict) -> str:
    return "highest_first" if row.get("direction") == "descriptive" else "best_first"


def _t4(payload: dict, window: str, nickname: Optional[str]) -> Optional[str]:
    row = takeaways.pick_takeaway_metric([r for r in _rows_of(payload) if _usable(r)])
    if row is None or row.get("delta") is None or row["delta"] == 0 or row.get("better") is None:
        return None
    return takeaways.t4(nickname, row["key"], row.get("rank"), row["delta"],
                        "better" if row["better"] else "worse",
                        _window_k(window, payload["games_completed"]))


def _t5(payload: dict, nickname: Optional[str]) -> Optional[str]:
    entry = next((t for t in payload.get("teams", []) if t["id"] == payload["team"]["id"]), None)
    if entry is None or not entry.get("usable"):
        return None
    return takeaways.t5(nickname, entry.get("off_rank"), entry.get("def_rank"))


def compose_team(db: Session, payload: dict, window: str) -> dict:
    """Fill takeaways, lineups, shot zones and season_only_groups on a build_team_page payload."""
    window = (window or payload.get("window") or "season").strip().lower()
    for group in payload.get("groups", []):
        group["rows"] = guard_rows(group["rows"])
        for row in group["rows"]:
            row["rank_order"] = _rank_order(row)
    payload["teams"] = guard_rows(payload.get("teams", []))
    nickname = team_nickname(payload["team"].get("name"))
    payload["takeaways"] = {"t4": _t4(payload, window, nickname), "t5": _t5(payload, nickname), "ts1": None}
    payload["lineups"], payload["shots"] = [], None
    season, st, team_id = payload.get("season"), payload["season_type"], payload["team"]["id"]

    if window != "season":
        payload["season_only_groups"] = list(TEAM_SEASON_ONLY)  # lineups and shots, blocks removed
        return payload
    payload["season_only_groups"] = []
    if season is None or not payload.get("games_completed"):
        return payload

    payload["lineups"] = read_extras.team_lineups(db, team_id, season, st)
    zones = read_extras.team_shot_zones(db, team_id, season, st)
    if zones:
        status = read_extras.shot_status(db, "team", team_id, season, st)
        payload["shots"] = _shots_block(zones, status, False,  # a team has zones only, never points
                                        read_extras.shot_source(db, "team", team_id, season, st))
    best = takeaways.pick_best_zone(zones, team=True)
    if best is not None and payload["shots"] is not None:
        payload["takeaways"]["ts1"] = takeaways.ts1(best["zone"], best["pct"], best["delta"],
                                                    name=nickname, team=True)
    return payload
