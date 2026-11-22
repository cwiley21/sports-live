"""Player Advanced payload (UI-SPEC Surface 1): registry-driven rows, windows, form and tiles.

DB-only. Rows carry value, n, peer/league averages, their percentile positions, the player's
percentile, cohort copy, status and the source release time; the UI never branches per metric.
season_type is one of REG | POST | BOTH on every call (D-11).
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.analytics.nfl import queries as q
from src.analytics.nfl import takeaways
from src.analytics.nfl.catalog import CATALOG, CatalogEntry
from src.analytics.nfl.status import metric_season_status
from src.analytics.nfl.windows import (
    mid_rank_percentile, normalise_season_type, normalise_window, window_games, window_labels,
)
from src.models import NflversePlayer

GROUP_ORDER = ("efficiency", "volume", "passing", "receiving", "ngs")
GROUP_LABELS = {"efficiency": "Efficiency", "passing": "Passing", "receiving": "Receiving",
                "ngs": "Next Gen Stats", "volume": "Volume (per game)"}
NOUNS = {"QB": "QBs", "RB": "running backs", "REC": "receivers"}
POSITION_PLURAL = {"QB": "QB", "RB": "RB", "REC": "receiver"}
RB_EXTRA = ("target_share",)
PRIMARY_KEY = {"QB": "epa_per_dropback", "RB": "epa_per_rush", "REC": "epa_per_target"}
TILE_DEFAULTS = {
    "QB": ("epa_per_dropback", "cpoe", "success_rate_dropback", "adot", "ngs_time_to_throw"),
    "RB": ("epa_per_rush", "success_rate_rush", "ngs_ryoe_per_att", "target_share"),
    "REC": ("epa_per_target", "success_rate_target", "target_share", "wopr", "air_yards_share",
            "ngs_yac_above_expectation", "ngs_separation"),
}
MAX_TILES = 4
DEFINITIONS = {
    "epa_per_dropback": "Expected points added per QB dropback, including sacks and scrambles.",
    "success_rate_dropback": "Share of dropbacks that gained enough expected points to count as a success.",
    "cpoe": "Completion percentage over expected, in percentage points.",
    "adot": "Average depth of target: air yards per pass attempt.",
    "epa_per_rush": "Expected points added per designed rush.",
    "success_rate_rush": "Share of rushes that counted as successful plays.",
    "epa_per_target": "Expected points added per target.",
    "success_rate_target": "Share of targets that counted as successful plays.",
    "target_share": "Share of the team's targets, as published for the season.",
    "air_yards_share": "Share of the team's air yards on the player's targets, as published.",
    "wopr": "Weighted opportunity rating: 1.5 x target share + 0.7 x air-yards share.",
    "ngs_time_to_throw": "Average time from snap to throw, from NFL Next Gen Stats.",
    "ngs_separation": "Average yards of separation at the catch point, from NFL Next Gen Stats.",
    "ngs_yac_above_expectation": "Yards after catch above the tracked expectation, from NFL Next Gen Stats.",
    "ngs_ryoe_per_att": "Rushing yards over expected per attempt, from NFL Next Gen Stats.",
}
SOURCE_TEXT = {"pbp": "Source: nflfastR play-by-play via nflverse.",
               "published": "Source: nflverse published player stats.",
               "ngs": "Source: NFL Next Gen Stats via nflverse."}
DIRECTION_TEXT = {"higher_better": "Higher is better.", "lower_better": "Lower is better.",
                  "descriptive": "Neither higher nor lower is better."}


def _entries(group: str) -> list:
    out = [e for e in CATALOG.values() if e.entity == "player"
           and (group in e.position_groups or (group == "RB" and e.key in RB_EXTRA))]
    return sorted(out, key=lambda e: (GROUP_ORDER.index(e.group) if e.group in GROUP_ORDER else 99))


def _cohort_text(entry: CatalogEntry, group: str, coh, subject_in: bool, below: bool) -> str:
    unit = entry.n_unit[1]
    noun = NOUNS[group]
    if entry.source_kind == "ngs":
        return f"vs {coh.size} qualified players" if coh.size > (1 if subject_in else 0) \
            else "No other qualified players yet."
    if below:
        return f"Below {coh.floor} {unit} for a percentile"
    if coh.size - (1 if subject_in else 0) <= 0:
        return f"No other {noun} meet {coh.floor}+ {unit} yet."
    return f"vs {coh.size} {noun} with {coh.floor}+ {unit}"


def _pct_of(value, coh, entry) -> Optional[int]:
    if value is None or not coh.values:
        return None
    return mid_rank_percentile(value, coh.values.values(), entry.direction != "lower_better")


def _row(db, entry: CatalogEntry, group: str, gsis: str, season: int, st: str, window: str,
         now: datetime) -> dict:
    spec = q.SPECS[entry.key]
    coh = q.cohort_for(db, entry.key, season, st, window, group)
    value, n = coh.all_values.get(gsis), coh.ns.get(gsis)
    status = metric_season_status(db, entry.key, season, st, now, has_value=value is not None)
    subject_in = gsis in coh.values
    below = value is not None and bool(coh.floor) and (n or 0) < coh.floor
    others = coh.size - (1 if subject_in else 0)
    pct = None if (value is None or below or others <= 0) else _pct_of(value, coh, entry)
    league_avg = None
    if spec.league and group in spec.league:
        lc = q.cohort_for(db, entry.key, season, st, window, q.LEAGUE)
        if lc.mean is not None and set(lc.values) != set(coh.values):
            league_avg = lc.mean
    peer_avg = coh.mean
    return {
        "key": entry.key, "label": entry.label, "group": entry.group, "value": value,
        "unit": entry.unit, "format": entry.format, "n": None if n is None else int(n),
        "n_unit": entry.n_unit[0] if n == 1 else entry.n_unit[1], "direction": entry.direction,
        "periods": list(entry.periods), "peer_avg": peer_avg, "league_avg": league_avg,
        "peer_avg_pct": _pct_of(peer_avg, coh, entry) if peer_avg is not None else None,
        "league_avg_pct": _pct_of(league_avg, coh, entry) if league_avg is not None else None,
        "percentile": pct, "cohort_size": coh.size, "cohort_floor": coh.floor,
        "cohort_unit": NOUNS[group] if entry.source_kind != "ngs" else "qualified players",
        "below_floor": below,
        "definition": f"{_definition(entry)} {DIRECTION_TEXT[entry.direction]}",
        "cohort_text": _cohort_text(entry, group, coh, subject_in, below),
        "source_text": ("Source: NFL weekly player stats via nflverse." if entry.group == "volume"
                        else SOURCE_TEXT[entry.source_kind]), "status": status,
        "source_as_of": q.asset_as_of(db, entry.key, season),
    }


def _definition(entry: CatalogEntry) -> str:
    if entry.group == "volume":
        from src.analytics.metrics.nfl_advanced import DEFINITIONS as registered
        return registered[entry.key]
    return DEFINITIONS[entry.key]


def _usable(row: dict) -> bool:
    return row["status"] == "usable" and row["value"] is not None


def tile_keys(group: str, rows: list, pinned_keys=()) -> list:
    """Pinned keys lead, then ordered defaults; usable rows with a reference only; never padded."""
    by_key = {r["key"]: r for r in rows}
    out: list = []
    for key in list(pinned_keys) + list(TILE_DEFAULTS.get(group, ())):
        row = by_key.get(key)
        if row is None or key in out or not _usable(row):
            continue
        if row["peer_avg"] is None and row["league_avg"] is None:
            continue
        out.append(key)
        if len(out) == MAX_TILES:
            break
    return out


def _form(db, gsis, group, season, st, window, c) -> dict:
    key = PRIMARY_KEY[group]
    role = q.PRIMARY_ROLE[group]
    series = q.game_series(db, gsis, season, st, role)
    k = window_games(window, c) if window != "season" else len(series)
    points = []
    for i, g in enumerate(series):
        value = g["sum_epa"] / g["n_epa"] if g["n_epa"] else None
        date = g["game_date"]
        points.append({"date": date.isoformat() if hasattr(date, "isoformat") else date,
                       "opp_abbr": g["opp"], "value": value, "n": g["n"],
                       "in_window": i >= len(series) - k})
    coh = q.cohort_for(db, key, season, st, "season", group)
    band = q.quartiles(coh.values.values())
    league_band = {"p25": band[0], "p75": band[1], "mean": coh.mean} if band else None
    return {"key": key, "points": points, "league_band": league_band}


def _value_text(row: dict) -> str:
    if row.get("format") == "rate":  # rates are fractions (0.31 = 31.0%)
        return f"{row['value'] * 100:.1f}%"
    return f"{row['value']:.1f} {row['unit']}"


def _t1_text(pick: dict, group: str, window_k):
    """T1 for the picked row. Descriptive metrics use wording made for that metric (time to
    throw is not 'throws deeper'); one without its own wording gets no sentence."""
    if pick["direction"] != "descriptive":
        return takeaways.t1(pick["percentile"], POSITION_PLURAL[group], pick["label"], window_k=window_k)
    phrases = takeaways.DESCRIPTIVE_PHRASES.get(pick["key"])
    if phrases is None:
        return None
    return takeaways.t1(pick["percentile"], POSITION_PLURAL[group], pick["label"], descriptive=True,
                        value_text=_value_text(pick), high_phrase=phrases[0], low_phrase=phrases[1],
                        window_k=window_k)


def _takeaways(db, gsis, group, season, st, window, c, rows) -> dict:
    window_k = None if window == "season" else window_games(window, c)
    pool = [r for r in rows if r["group"] != "volume" and _usable(r) and r["percentile"] is not None]
    pick = takeaways.pick_takeaway_metric(pool)
    t1 = None if pick is None else _t1_text(pick, group, window_k)
    t3 = None
    primary = next((r for r in rows if r["key"] == PRIMARY_KEY[group]), None)
    if window_k and primary is not None and _usable(primary):
        season_val = q.cohort_for(db, primary["key"], season, st, "season", group).all_values.get(gsis)
        if season_val is not None:
            t3 = takeaways.t3(window_k, primary["value"], season_val, primary["unit"])
    return {"t1": t1, "t3": t3}


def _empty(gsis, season, st, window, player, seasons, pinned) -> dict:
    return {"gsis_id": gsis, "player": player, "season": season, "seasons": seasons,
            "season_type": st, "window": window, "windows": [], "games_completed": 0, "groups": [],
            "tile_keys": [], "pinned_keys": list(pinned), "form": None,
            "takeaways": {"t1": None, "t3": None}, "season_only_note": False,
            "has_usable_group": False, "volume_takeaway": None,
            "attribution": {"nflverse": True, "ngs": False, "ftn": False, "source_as_of": None}}


def build_player_advanced(db: Session, gsis_id: str, season: Optional[int], season_type: str,
                          window: str, *, pinned_keys=(), now: datetime) -> dict:
    st = normalise_season_type(season_type)
    window = normalise_window(window)
    group = q.position_group_of(db, gsis_id)
    prow = db.execute(select(NflversePlayer.name, NflversePlayer.position,
                             NflversePlayer.position_group, NflversePlayer.latest_team)
                      .where(NflversePlayer.gsis_id == gsis_id)).first()
    player = None if prow is None else {"name": prow[0], "position": prow[1],
                                        "position_group": prow[2], "team": prow[3]}
    seasons = q.seasons_with_data(db, gsis_id)
    if season is None and seasons:
        season = seasons[0]
    if group is None or season is None:
        return _empty(gsis_id, season, st, window, player, seasons, pinned_keys)
    c = q.games_completed(db, gsis_id, season, st, q.PRIMARY_ROLE[group])
    rows, skipped = [], False
    for entry in _entries(group):
        if window not in entry.periods:
            skipped = True
            continue
        rows.append(_row(db, entry, group, gsis_id, season, st, window, now))
    groups = [{"key": g, "label": GROUP_LABELS[g], "rows": [r for r in rows if r["group"] == g]}
              for g in GROUP_ORDER]
    groups = [g for g in groups if g["rows"] and (g["key"] != "volume"
              or any(r["value"] is not None for r in g["rows"]))]
    usable = any(_usable(r) for r in rows)
    ngs_rows = [r for r in rows if r["group"] == "ngs" and _usable(r)]
    pbp_row = next((r for r in rows if r["source_as_of"]), None)
    volume_pick = takeaways.pick_takeaway_metric(
        [r for r in rows if r["group"] == "volume" and _usable(r) and r["percentile"] is not None])
    volume_takeaway = None if volume_pick is None else takeaways.t9(
        volume_pick["label"], f'{volume_pick["value"]:.1f}', volume_pick["percentile"], NOUNS[group],
        descriptive=volume_pick["direction"] == "descriptive",
        window_k=None if window == "season" else window_games(window, c))
    return {
        "volume_takeaway": volume_takeaway,
        "gsis_id": gsis_id, "player": player, "season": season, "seasons": seasons,
        "season_type": st, "window": window, "windows": window_labels(c, requested=window),
        "games_completed": c, "groups": groups,
        "tile_keys": tile_keys(group, rows, pinned_keys), "pinned_keys": list(pinned_keys),
        "form": _form(db, gsis_id, group, season, st, window, c),
        "takeaways": _takeaways(db, gsis_id, group, season, st, window, c, rows),
        "season_only_note": skipped, "has_usable_group": usable,
        "attribution": {"nflverse": True, "ngs": bool(ngs_rows), "ftn": False,
                        "source_as_of": pbp_row["source_as_of"] if pbp_row else None},
    }
