"""Live per-leg progress from a box score payload (pure; no DB, no network).

Mirrors the shape served by GET /games/{id}/boxscore:
{"teams": [{"categories": [{"name", "athletes": [{"id", "name", "stats": {label: value}}]}]}]}

Only markets with an unambiguous live label are mapped; everything else yields None
so the UI shows no progress rather than a wrong number. Keys must stay a subset of
sgp.STAT_COLUMNS (enforced by tests).
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping, Optional

from src.ingest.parse_util import fold_name

# (category or None for any, ESPN label, part); part is "made"/"att" for "x-y" strings, else None
Part = tuple[Optional[str], str, Optional[str]]

LIVE_LABELS: dict[str, dict[str, tuple[Part, ...]]] = {
    "nba": {
        "player_points": ((None, "PTS", None),),
        "player_rebounds": ((None, "REB", None),),
        "player_assists": ((None, "AST", None),),
        "player_threes": ((None, "3PT", "made"),),
        "player_blocks": ((None, "BLK", None),),
        "player_steals": ((None, "STL", None),),
        "player_turnovers": ((None, "TO", None),),
        "player_field_goals": ((None, "FG", "made"),),
        "player_frees_made": ((None, "FT", "made"),),
        "player_frees_attempts": ((None, "FT", "att"),),
        "player_points_rebounds_assists": ((None, "PTS", None), (None, "REB", None), (None, "AST", None)),
        "player_points_rebounds": ((None, "PTS", None), (None, "REB", None)),
        "player_points_assists": ((None, "PTS", None), (None, "AST", None)),
        "player_rebounds_assists": ((None, "REB", None), (None, "AST", None)),
        "player_blocks_steals": ((None, "BLK", None), (None, "STL", None)),
    },
    "nfl": {
        "player_pass_yds": (("passing", "YDS", None),),
        "player_pass_tds": (("passing", "TD", None),),
        "player_pass_attempts": (("passing", "C/ATT", "att"),),
        "player_pass_completions": (("passing", "C/ATT", "made"),),
        "player_pass_interceptions": (("passing", "INT", None),),
        "player_rush_yds": (("rushing", "YDS", None),),
        "player_rush_attempts": (("rushing", "CAR", None),),
        "player_rush_tds": (("rushing", "TD", None),),
        "player_rush_longest": (("rushing", "LONG", None),),
        "player_receptions": (("receiving", "REC", None),),
        "player_reception_yds": (("receiving", "YDS", None),),
        "player_reception_tds": (("receiving", "TD", None),),
        "player_reception_longest": (("receiving", "LONG", None),),
        "player_pass_rush_yds": (("passing", "YDS", None), ("rushing", "YDS", None)),
        "player_rush_reception_yds": (("rushing", "YDS", None), ("receiving", "YDS", None)),
        "player_pass_rush_reception_yds": (
            ("passing", "YDS", None), ("rushing", "YDS", None), ("receiving", "YDS", None)),
        "player_rush_reception_tds": (("rushing", "TD", None), ("receiving", "TD", None)),
        "player_pass_rush_reception_tds": (
            ("passing", "TD", None), ("rushing", "TD", None), ("receiving", "TD", None)),
        "player_sacks": (("defensive", "SACKS", None),),
        "player_solo_tackles": (("defensive", "SOLO", None),),
        "player_defensive_interceptions": (("interceptions", "INT", None),),
        "player_kicking_points": (("kicking", "PTS", None),),
    },
    "mlb": {
        "batter_hits": (("batting", "H", None),),
        "batter_home_runs": (("batting", "HR", None),),
        "batter_rbis": (("batting", "RBI", None),),
        "batter_walks": (("batting", "BB", None),),
        "batter_strikeouts": (("batting", "K", None),),
        "batter_runs_scored": (("batting", "R", None),),
        "pitcher_strikeouts": (("pitching", "K", None),),
        "pitcher_hits_allowed": (("pitching", "H", None),),
        "pitcher_walks": (("pitching", "BB", None),),
        "pitcher_earned_runs": (("pitching", "ER", None),),
    },
}


def _get(leg: Any, name: str) -> Any:
    if isinstance(leg, Mapping):
        return leg.get(name)
    return getattr(leg, name, None)


def _athlete_rows(boxscore: Mapping) -> list[tuple[str, Mapping]]:
    rows: list[tuple[str, Mapping]] = []
    for team in (boxscore or {}).get("teams") or []:
        for cat in (team or {}).get("categories") or []:
            cname = str((cat or {}).get("name") or "").lower()
            for ath in (cat or {}).get("athletes") or []:
                rows.append((cname, ath))
    return rows


def _find(rows, espn_id: Any, name: Any):
    if espn_id is not None and str(espn_id) != "":
        hit = [r for r in rows if r[1].get("id") is not None and str(r[1]["id"]) == str(espn_id)]
        if hit:
            return hit
    folded = fold_name(name)
    if not folded:
        return None
    hit = [r for r in rows if fold_name(r[1].get("name")) == folded]
    if not hit:
        return None
    # ambiguous when the folded name maps to more than one distinct athlete
    ids = {str(r[1].get("id")) if r[1].get("id") is not None else "name:" + folded for r in hit}
    return hit if len(ids) == 1 else None


def _num(raw: Any, part: Optional[str]) -> Optional[float]:
    if raw is None:
        return None
    s = str(raw).strip()
    try:
        if part is None:
            return float(s)
        for sep in ("-", "/"):
            pieces = s.split(sep)
            if len(pieces) == 2:
                return float(pieces[0] if part == "made" else pieces[1])
        return None
    except ValueError:
        return None


def live_leg_values(sport: str, boxscore: Mapping, legs: Iterable[Any]) -> dict[Any, Optional[float]]:
    """Map leg key -> current stat value, or None when it cannot be determined safely."""
    labels = LIVE_LABELS.get(sport, {})
    rows = _athlete_rows(boxscore)
    out: dict[Any, Optional[float]] = {}
    for leg in legs:
        key = _get(leg, "key")
        out[key] = None
        parts = labels.get(_get(leg, "stat_type"))
        if not parts:
            continue
        mine = _find(rows, _get(leg, "player_espn_id"), _get(leg, "player_name"))
        if not mine:
            continue
        total: Optional[float] = 0.0
        for cat, label, part in parts:
            vals = []
            for cname, ath in mine:
                if cat is not None and cname != cat:
                    continue
                stats = ath.get("stats") or {}
                if label in stats:
                    vals.append(_num(stats[label], part))
            if len(vals) != 1 or vals[0] is None:
                total = None
                break
            total += vals[0]
        out[key] = total
    return out
