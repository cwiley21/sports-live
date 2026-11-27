"""Team page, roster and pregame outlook payloads (UI-SPEC Surfaces 2 and 3), DB-only.

Reads only the nflverse_team_game rollup aggregates (never raw FTN rows, D-09) and the
published/player tables for the roster. Windows pool sums over each team's last N completed
games; ranks and the league mean / population sd are computed inside the selected season type
(D-11) over the teams that have data in that window. SQL text is fixed; only int/str binds.
"""
from __future__ import annotations

import math
from datetime import datetime
from typing import Optional

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from src.analytics.nfl import queries as q
from src.analytics.nfl import takeaways
from src.analytics.nfl.catalog import CATALOG
from src.analytics.nfl.status import metric_season_status
from src.analytics.nfl.windows import (
    edge_verdict, normalise_season_type, normalise_window, standardise, window_labels,
)
from src.lab.outlook import build_lab_outlook, strength_vs_weakness
from src.models import Game, Player
from src.nflverse import identity
from src.nflverse.teams import UnknownTeamCode, normalise_abbr, resolve_team, team_info

# key -> (side, numerator column, denominator column)
TEAM_METRICS = {
    "team_off_epa_per_play": ("off", "sum_epa", "n_epa"),
    "team_off_success_rate": ("off", "sum_succ", "n_succ"),
    "team_def_epa_per_play_allowed": ("def", "sum_epa", "n_epa"),
    "team_def_success_rate_allowed": ("def", "sum_succ", "n_succ"),
    "team_def_blitz_rate": ("def", "blitz_n", "blitz_d"),
}
LEGACY_TEAM_KEYS = tuple(TEAM_METRICS)
TEAM_METRICS.update({
    "team_off_plays_pg": ("off", "plays", "games"),
    "team_def_plays_pg_faced": ("def", "plays", "games"),
    "team_off_pass_att_pg": ("off", "pass_att", "games"),
    "team_def_pass_att_pg_faced": ("def", "pass_att", "games"),
    "team_off_rush_att_pg": ("off", "rush_att", "games"),
    "team_def_rush_att_pg_faced": ("def", "rush_att", "games"),
    "team_off_dropbacks_pg": ("off", "dropbacks", "games"),
    "team_def_dropbacks_pg_faced": ("def", "dropbacks", "games"),
    "team_off_pace": ("off", "pace_sec", "pace_n"),
    "team_off_pace_neutral": ("off", "npace_sec", "npace_n"),
    "team_off_pass_rate": ("off", "dropbacks", "plays"),
    "team_def_pass_rate_faced": ("def", "dropbacks", "plays"),
    "team_off_proe": ("off", "sum_pass_oe", "n_pass_oe"),
    "team_off_early_down_pass_rate": ("off", "early_db", "early_n"),
    "team_def_early_down_pass_rate_faced": ("def", "early_db", "early_n"),
    "team_off_neutral_pass_rate": ("off", "neu_db", "neu_n"),
    "team_def_neutral_pass_rate_faced": ("def", "neu_db", "neu_n"),
    "team_off_fourth_down_go_rate": ("off", "g4_go", "g4_n"),
    "team_off_adot": ("off", "air_sum", "air_n"),
    "team_def_adot_faced": ("def", "air_sum", "air_n"),
    "team_off_deep_pass_rate": ("off", "deep_n", "air_n"),
    "team_def_deep_pass_rate_faced": ("def", "deep_n", "air_n"),
    "team_off_shotgun_rate": ("off", "shotgun_n", "plays"),
    "team_off_play_action_rate": ("off", "pa_n", "pa_d"),
    "team_def_play_action_rate_faced": ("def", "pa_n", "pa_d"),
    "team_off_screen_rate": ("off", "scr_n", "scr_d"),
    "team_def_screen_rate_faced": ("def", "scr_n", "scr_d"),
    "team_off_rpo_rate": ("off", "rpo_n", "rpo_d"),
    "team_def_rpo_rate_faced": ("def", "rpo_n", "rpo_d"),
    "team_off_no_huddle_rate": ("off", "nohuddle_n", "plays"),
    "team_off_yards_per_play": ("off", "yards", "plays"),
    "team_def_yards_per_play_allowed": ("def", "yards", "plays"),
    "team_off_explosive_rate": ("off", "expl", "plays"),
    "team_def_explosive_rate_allowed": ("def", "expl", "plays"),
    "team_off_sack_rate": ("off", "sacks", "sack_d"),
    "team_def_sack_rate": ("def", "sacks", "sack_d"),
    "team_off_scramble_rate": ("off", "scrambles", "dropbacks"),
    "team_def_scramble_rate_faced": ("def", "scrambles", "dropbacks"),
    "team_off_turnover_rate": ("off", "turnovers", "plays"),
    "team_def_takeaway_rate": ("def", "turnovers", "plays"),
    "team_off_third_down_rate": ("off", "t3_conv", "t3_att"),
    "team_def_third_down_rate_allowed": ("def", "t3_conv", "t3_att"),
    "team_off_red_zone_td_rate": ("off", "rz_td", "rz_trips"),
    "team_def_red_zone_td_rate_allowed": ("def", "rz_td", "rz_trips"),
    "team_def_pass_rushers": ("def", "rush_sum", "rush_n"),
})
TILE_DEFAULTS = ("team_off_epa_per_play", "team_off_success_rate",
                 "team_def_epa_per_play_allowed", "team_def_success_rate_allowed")
GROUP_OF = {"off": "offense", "def": "defense"}
_WINDOW_N = {"l5": 5, "l10": 10, "season": 1000}
DEFINITIONS = {
    "team_off_epa_per_play": "Expected points added per offensive pass or run play.",
    "team_off_success_rate": "Share of offensive pass and run plays that counted as successful.",
    "team_def_epa_per_play_allowed": "Expected points added per play allowed by the defense.",
    "team_def_success_rate_allowed": "Share of plays against the defense that counted as successful.",
    "team_def_blitz_rate": ("Share of opponent dropbacks where the defense sent 1 or more extra rushers, "
                            "computed by NFL-Live from FTN charting. Compare teams only within a season."),
}
DIRECTION_TEXT = {"higher_better": "Higher is better.", "lower_better": "Lower is better.",
                  "descriptive": "Neither higher nor lower is better."}
SOURCE_TEXT = "Source: nflfastR play-by-play via nflverse."
FTN_SOURCE_TEXT = "Source: FTN Data via nflverse (CC BY-SA 4.0)."
ROSTER_GROUPS = (("QB", "Quarterbacks"), ("RB", "Running backs"), ("REC", "Receivers"))
HEADLINE = {"QB": "epa_per_dropback", "RB": "epa_per_rush", "REC": "epa_per_target"}

_BASE = ("WITH r AS (SELECT t.*, ROW_NUMBER() OVER (PARTITION BY t.team "
         "ORDER BY t.game_date DESC, t.game_id DESC) AS rn FROM nflverse_team_game t "
         "WHERE t.season = :season AND t.side = :side")
_SUM_COLUMNS = ('plays', 'sum_epa', 'n_epa', 'sum_succ', 'n_succ', 'dropbacks', 'blitz_n', 'blitz_d', 'pass_att', 'rush_att', 'pace_sec', 'pace_n', 'npace_sec', 'npace_n', 'sum_pass_oe', 'n_pass_oe', 'early_db', 'early_n', 'neu_db', 'neu_n', 'g4_go', 'g4_n', 'air_sum', 'air_n', 'deep_n', 'shotgun_n', 'pa_n', 'pa_d', 'scr_n', 'scr_d', 'rpo_n', 'rpo_d', 'nohuddle_n', 'yards', 'expl', 'sacks', 'sack_d', 'scrambles', 'turnovers', 't3_conv', 't3_att', 'rz_td', 'rz_trips', 'rush_sum', 'rush_n')
_TAIL = (") SELECT team, " + ", ".join(f"SUM({c}) AS {c}" for c in _SUM_COLUMNS)
         + ", COUNT(*) AS games FROM r WHERE rn <= :n_games GROUP BY team")
_SQL = {True: text(_BASE + _TAIL), False: text(_BASE + " AND t.season_type = :stype" + _TAIL)}


def pooled_team(db: Session, season: int, season_type: str, side: str, window: str) -> dict:
    """{team: sums dict} pooled over each team's last N completed games."""
    st = normalise_season_type(season_type)
    params = {"season": int(season), "side": "def" if side == "def" else "off",
              "n_games": _WINDOW_N[normalise_window(window)]}
    if st != "BOTH":
        params["stype"] = st
    return {r["team"]: dict(r) for r in db.execute(_SQL[st == "BOTH"], params).mappings()}


def team_values(db: Session, key: str, season: int, season_type: str, window: str) -> dict:
    """{team: (value, n)} for one team metric; teams without a denominator are absent."""
    side, num, den = TEAM_METRICS[key]
    out = {}
    for team, r in pooled_team(db, season, season_type, side, window).items():
        if r[den] and r[num] is not None:
            out[team] = ((r[num] or 0.0) / r[den], int(r[den]))
    return out


def rank_of_values(values: dict, lower_better: bool = False) -> dict:
    """{team: (rank, rank_of)}; ties share rank (1 + teams strictly better)."""
    total = len(values)
    out = {}
    for team, v in values.items():
        better = sum(1 for o in values.values() if (o < v if lower_better else o > v))
        out[team] = (better + 1, total)
    return out


def league_distribution(values) -> Optional[dict]:
    """Mean, population sd, min, max over the team values; None when empty."""
    vals = list(values)
    if not vals:
        return None
    mean = sum(vals) / len(vals)
    sd = math.sqrt(sum((v - mean) ** 2 for v in vals) / len(vals))
    return {"mean": mean, "sd": sd, "min": min(vals), "max": max(vals)}


def team_code(db: Session, espn_team_id) -> Optional[str]:
    """Display code (LAR/WSH) via the Phase 11 link, falling back to the reviewed static table."""
    code = identity.nfl_team_for_espn(db, espn_team_id)
    if code:
        return normalise_abbr(code)
    try:
        return team_info(espn_team_id)["abbr"]
    except UnknownTeamCode:
        return None


def team_games_completed(db: Session, code: str, season: int, season_type: str) -> int:
    st = normalise_season_type(season_type)
    sql = ("SELECT COUNT(*) FROM nflverse_team_game WHERE team = :t AND season = :s AND side = 'off'"
           + ("" if st == "BOTH" else " AND season_type = :st"))
    params = {"t": code, "s": int(season)}
    if st != "BOTH":
        params["st"] = st
    return int(db.execute(text(sql), params).scalar() or 0)


def team_seasons(db: Session, code: str) -> list:
    rows = db.execute(text("SELECT DISTINCT season FROM nflverse_team_game WHERE team = :t "
                           "ORDER BY season DESC"), {"t": code}).all()
    return [int(r[0]) for r in rows]


def blitz_seasons(db: Session) -> list:
    """Seasons that actually have charted blitz data (not the catalog's first FTN season)."""
    rows = db.execute(text("SELECT DISTINCT season FROM nflverse_team_game WHERE blitz_d > 0 "
                           "ORDER BY season")).all()
    return [int(r[0]) for r in rows]


def season_spans(seasons) -> str:
    """'2022 to 2023 and 2025', '2024 to 2026' or '2025' from a sorted list of seasons."""
    spans, start = [], None
    for i, s in enumerate(seasons):
        start = s if start is None else start
        if i + 1 == len(seasons) or seasons[i + 1] != s + 1:
            spans.append(str(s) if s == start else f"{start} to {s}")
            start = None
    return spans[0] if len(spans) == 1 else ", ".join(spans[:-1]) + " and " + spans[-1]


def blitz_coverage_text(db: Session) -> Optional[str]:
    seasons = blitz_seasons(db)
    return f"Blitz rate is available for {season_spans(seasons)}." if seasons else None

def _team_row(db, key: str, code: str, vals: dict, season: int, st: str, now: datetime) -> Optional[dict]:
    entry = CATALOG[key]
    value, n = vals.get(code, (None, None))
    status = metric_season_status(db, key, season, st, now, has_value=value is not None)
    if key == "team_def_blitz_rate" and status == "missing":
        return None
    lower = entry.direction == "lower_better"
    ranks = rank_of_values({t: v for t, (v, _) in vals.items()}, lower_better=lower)
    rank, rank_of = ranks.get(code, (None, len(vals)))
    dist = league_distribution(v for v, _ in vals.values())
    mean = dist["mean"] if dist else None
    delta = None if value is None or mean is None else value - mean
    better = None if delta is None or entry.direction == "descriptive" else (delta < 0 if lower else delta > 0)
    ftn = entry.source_kind == "ftn"
    return {
        "key": key, "label": entry.label, "group": entry.group, "side": GROUP_OF[TEAM_METRICS[key][0]],
        "value": value, "unit": entry.unit, "format": entry.format, "n": n,
        "n_unit": entry.n_unit[0] if n == 1 else entry.n_unit[1], "direction": entry.direction,
        "periods": list(entry.periods), "league_avg": mean, "delta": delta, "better": better,
        "z": None if value is None or not dist else standardise(value, mean, dist["sd"]),
        "rank": rank, "rank_of": rank_of, "cohort_size": rank_of, "cohort_unit": "teams",
        "league_distribution": dist,
        "definition": f"{DEFINITIONS[key]} {DIRECTION_TEXT[entry.direction]}",
        "cohort_text": f"vs {rank_of} teams with data",
        "source_text": FTN_SOURCE_TEXT if ftn else SOURCE_TEXT,
        "coverage_text": blitz_coverage_text(db) if ftn else None,
        "status": status, "source_as_of": q.asset_as_of(db, key, season),
    }


def _usable(row: Optional[dict]) -> bool:
    return row is not None and row["status"] == "usable" and row["value"] is not None


def _lead(rows: list, pinned) -> list:
    """Pinned keys first (in pin order), then the rest in default order."""
    order = {k: i for i, k in enumerate(pinned)}
    return sorted(rows, key=lambda r: order.get(r["key"], len(order)))


def _tiles(rows_by_key: dict, pinned) -> list:
    out: list = []
    for key in list(pinned) + list(TILE_DEFAULTS):
        if key in TEAM_METRICS and key not in out and _usable(rows_by_key.get(key)):
            out.append(key)
        if len(out) == 4:
            break
    return out

def _empty_page(team, season, seasons, st, window, pinned) -> dict:
    return {"team": team, "season": season, "seasons": seasons, "season_type": st, "window": window,
            "windows": [], "games_completed": 0, "tile_keys": [], "pinned_keys": list(pinned),
            "rows": {"offense": [], "defense": [], "charting": []}, "teams": [], "tendencies": None,
            "takeaways": {"t4": None, "t5": None}, "season_only_note": False, "has_usable_data": False,
            "attribution": {"nflverse": True, "ngs": False, "ftn": False, "source_as_of": None}}


def _league_entries(vals_off: dict, vals_def: dict, season: int, as_of) -> list:
    """Shared 32-team EPA table builder used by the team page and the league endpoint."""
    return _teams_table(vals_off, vals_def, season, as_of)


def league_teams(db: Session, season: int, season_type: str, window: str):
    """(teams, as_of) from the two EPA/play queries; entries match the team page table."""
    vals_off = team_values(db, "team_off_epa_per_play", season, season_type, window)
    vals_def = team_values(db, "team_def_epa_per_play_allowed", season, season_type, window)
    as_of = q.asset_as_of(db, "team_off_epa_per_play", season)
    return _league_entries(vals_off, vals_def, season, as_of), as_of


def _latest_season(db: Session, season_type: str) -> Optional[int]:
    st = normalise_season_type(season_type)
    sql = "SELECT max(season) FROM nflverse_team_game"
    params: dict = {}
    if st != "BOTH":
        sql += " WHERE season_type = :st"
        params["st"] = st
    value = db.execute(text(sql), params).scalar()
    return int(value) if value is not None else None


def build_league(db: Session, season: Optional[int], season_type: str, window: str) -> dict:
    """League-wide EPA/play table with net and ranks; DB only, three SQL statements plus as-of."""
    st, window = normalise_season_type(season_type), normalise_window(window)
    if season is None:
        season = _latest_season(db, st)
    if season is None:
        return {"sport": "nfl", "season": None, "season_type": st, "window": window, "windows": [],
                "rank_of": 0, "teams": [], "source_as_of": None,
                "attribution": {"nflverse": True, "source_as_of": None}}
    vals_off = team_values(db, "team_off_epa_per_play", season, st, window)
    vals_def = team_values(db, "team_def_epa_per_play_allowed", season, st, window)
    pool = pooled_team(db, season, st, "off", window)
    as_of = q.asset_as_of(db, "team_off_epa_per_play", season)
    teams = _league_entries(vals_off, vals_def, season, as_of)
    net = {t["abbr"]: t["off_value"] - t["def_value"] for t in teams
           if t["off_value"] is not None and t["def_value"] is not None}
    net_rank = rank_of_values(net)
    for t in teams:
        games = pool.get(t["abbr"], {}).get("games")
        games = int(games) if games is not None else None
        t["games"] = games
        t["early_sample"] = games is not None and games < 3
        t["net"] = net.get(t["abbr"])
        t["net_rank"] = net_rank[t["abbr"]][0] if t["abbr"] in net_rank else None
    teams.sort(key=lambda t: (t["net_rank"] is None, t["net_rank"] or 0, t["abbr"]))
    most = max((int(r["games"]) for r in pool.values() if r.get("games")), default=0)
    return {"sport": "nfl", "season": season, "season_type": st, "window": window,
            "windows": window_labels(most, requested=window) if most else [],
            "rank_of": len(vals_off), "teams": teams, "source_as_of": as_of,
            "attribution": {"nflverse": True, "source_as_of": as_of}}


def _teams_table(vals_off: dict, vals_def: dict, season: int, as_of) -> list:
    off_rank = rank_of_values({t: v for t, (v, _) in vals_off.items()})
    def_rank = rank_of_values({t: v for t, (v, _) in vals_def.items()}, lower_better=True)
    out = []
    for code in sorted(set(vals_off) | set(vals_def)):
        try:
            tid = resolve_team(code)
        except UnknownTeamCode:
            continue
        out.append({
            "id": tid, "abbr": code, "team": team_info(tid),
            "off_value": vals_off.get(code, (None, None))[0], "def_value": vals_def.get(code, (None, None))[0],
            "off_rank": off_rank.get(code, (None, None))[0], "def_rank": def_rank.get(code, (None, None))[0],
            "n": vals_off.get(code, (None, None))[1], "source_as_of": as_of})
    return out


def _team_takeaways(code, rows_by_key, c, window) -> dict:
    window_k = None if window == "season" else min(c, _WINDOW_N[window])
    epa = [rows_by_key.get(k) for k in ("team_off_epa_per_play", "team_def_epa_per_play_allowed")]
    pool = [r for r in epa if _usable(r)]
    t4 = None
    pick = takeaways.pick_takeaway_metric(pool, by="z")
    if pick is not None:
        t4 = takeaways.t4(code, pick["side"], pick["rank"], abs(pick["delta"]), bool(pick["better"]),
                          metric_label="EPA/play", n_teams=pick["rank_of"], window_k=window_k)
    t5 = None
    off, dfn = epa
    if _usable(off) and _usable(dfn):
        strong_o, strong_d = off["rank"] * 2 <= off["rank_of"], dfn["rank"] * 2 <= dfn["rank_of"]
        quadrant = f"{'strong' if strong_o else 'weak'} offense, {'strong' if strong_d else 'weak'} defense"
        t5 = takeaways.t5(code, quadrant, off["rank"], dfn["rank"])
    return {"t4": t4, "t5": t5}


def build_team_page(db: Session, espn_team_id, season: Optional[int], season_type: str, window: str,
                    *, pinned_keys=(), now: datetime) -> Optional[dict]:
    """Team page payload; None for a team the reviewed table does not know."""
    st, window = normalise_season_type(season_type), normalise_window(window)
    code = team_code(db, espn_team_id)
    if code is None:
        return None
    team = team_info(str(espn_team_id))
    seasons = team_seasons(db, code)
    if season is None and seasons:
        season = seasons[0]
    if season is None:
        return _empty_page(team, None, seasons, st, window, pinned_keys)
    c = team_games_completed(db, code, season, st)
    if c == 0:
        return _empty_page(team, season, seasons, st, window, pinned_keys)
    vals = {k: team_values(db, k, season, st, window) for k in LEGACY_TEAM_KEYS}
    rows_by_key = {}
    for key in LEGACY_TEAM_KEYS:
        row = _team_row(db, key, code, vals[key], season, st, now)
        if row is not None:
            rows_by_key[key] = row
    ordered = _lead(list(rows_by_key.values()), pinned_keys)
    rows = {"offense": [], "defense": [], "charting": []}
    for r in ordered:
        rows["charting" if r["group"] == "charting" else r["side"]].append(r)
    as_of = q.asset_as_of(db, "team_off_epa_per_play", season)
    blitz = rows_by_key.get("team_def_blitz_rate")
    from src.analytics.nfl import tendencies
    tendency_block = tendencies.build_block(db, code, team, season, st, window, c, now)
    return {
        "tendencies": tendency_block,
        "team": team, "season": season, "seasons": seasons, "season_type": st, "window": window,
        "windows": window_labels(c, requested=window), "games_completed": c,
        "tile_keys": _tiles(rows_by_key, pinned_keys), "pinned_keys": list(pinned_keys), "rows": rows,
        "teams": _league_entries(vals["team_off_epa_per_play"], vals["team_def_epa_per_play_allowed"], season, as_of),
        "takeaways": _team_takeaways(code, rows_by_key, c, window), "season_only_note": False,
        "has_usable_data": any(_usable(r) for r in rows_by_key.values()),
        "attribution": {"nflverse": True, "ngs": False,
                        "ftn": _usable(blitz) or any(r['source'] == 'ftn' and _usable(r) for r in tendency_block['rows']),
                        "source_as_of": as_of},
    }

# ------------------------------------------------------------------ roster

def _headline(db, gsis, group, season, st, window, now):
    """(metric key, value, n, peer_avg) for one player, applying the share-or-EPA rule."""
    keys = [HEADLINE[group]]
    if group == "REC" and window == "season" and st in ("REG", "POST"):
        keys.insert(0, "target_share")
    for key in keys:
        coh = q.cohort_for(db, key, season, st, window, group)
        value = coh.all_values.get(gsis)
        if value is None or metric_season_status(db, key, season, st, now, has_value=True) != "usable":
            continue
        others = coh.size - (1 if gsis in coh.values else 0)
        return key, value, int(coh.ns.get(gsis) or 0), (coh.mean if others > 0 else None)
    return HEADLINE[group], None, None, None


def roster_for_team(db: Session, espn_team_id, season: Optional[int], season_type: str, window: str,
                    *, now: Optional[datetime] = None) -> list:
    """[{key, label, rows}] for Quarterbacks / Running backs / Receivers, sample-ordered."""
    st, window = normalise_season_type(season_type), normalise_window(window)
    now = now or datetime.utcnow()
    players = db.execute(select(Player).where(Player.sport == "nfl",
                                              Player.current_team_id == str(espn_team_id))
                         .order_by(Player.name)).scalars().all()
    buckets = {key: [] for key, _ in ROSTER_GROUPS}
    for p in players:
        group = q.catalog_group(None, p.position_abbr)
        if group is None:
            continue
        gsis = identity.gsis_for_espn_player(db, p.espn_id)
        key, value, n, peer = (HEADLINE[group], None, None, None)
        if gsis is not None and season is not None:
            key, value, n, peer = _headline(db, gsis, group, season, st, window, now)
        entry = CATALOG[key]
        buckets[group].append({
            "espn_id": p.espn_id, "name": p.name, "position": p.position_abbr, "headshot": p.headshot_url,
            "headline_metric": key, "value": value, "peer_avg": peer, "n": n, "unit": entry.unit,
            "format": entry.format, "n_unit": entry.n_unit[0] if n == 1 else entry.n_unit[1]})
    for rows in buckets.values():
        rows.sort(key=lambda r: (r["n"] is None, -(r["n"] or 0)))
    return [{"key": key, "label": label, "rows": buckets[key]} for key, label in ROSTER_GROUPS]

# ------------------------------------------------------------------ outlook

TAPE_PAIRS = (("team_off_epa_per_play", "team_def_epa_per_play_allowed", "EPA/play"),
              ("team_off_success_rate", "team_def_success_rate_allowed", "Success rate"))
OUTLOOK_KEYS = tuple(k for pair in TAPE_PAIRS for k in pair[:2])
# R-06 situational pairs: (offense key, defense key, label). The sack pair uses sacks only; anything
# charted needs FTN data, which stays out of this module.
SITUATIONAL_PAIRS = (
    ("team_off_third_down_rate", "team_def_third_down_rate_allowed", "3rd-down conversion"),
    ("team_off_red_zone_td_rate", "team_def_red_zone_td_rate_allowed", "Red-zone TDs"),
    ("team_off_explosive_rate", "team_def_explosive_rate_allowed", "Explosive plays"),
    ("team_off_sack_rate", "team_def_sack_rate", "Sacks"),
    ("team_off_turnover_rate", "team_def_takeaway_rate", "Turnovers"),
)


def _side_info(key: str, code: str, vals: dict, dists: dict) -> Optional[dict]:
    """Value, rank, delta and an oriented z (higher is better for that unit) for one team metric."""
    value, n = vals[key].get(code, (None, None))
    dist = dists[key]
    if value is None or dist is None:
        return None
    lower = CATALOG[key].direction == "lower_better"
    rank, rank_of = rank_of_values({t: v for t, (v, _) in vals[key].items()}, lower_better=lower)[code]
    z = standardise(value, dist["mean"], dist["sd"])
    delta = value - dist["mean"]
    return {"key": key, "value": value, "n": n, "rank": rank, "rank_of": rank_of, "delta": delta,
            "better": delta < 0 if lower else delta > 0, "z": -z if lower else z}


def _fmt(value: float, key: str) -> str:
    return f"{value * 100:.1f}%" if "success" in key else f"{value:+.2f} EPA/play"


def _group_verdict(off_abbr, def_abbr, off_z, def_z) -> dict:
    v = edge_verdict(off_z, def_z)
    if v["verdict"] == "even":
        text_ = "Even matchup"
    elif v["side"] == "offense":
        text_ = f"{off_abbr} offense has the edge"
    else:
        text_ = f"{def_abbr} defense has the edge"
    return {"text": text_, "verdict": v["verdict"], "side": v["side"], "gap": v["gap"]}


def _tape_row(pair, off_info, def_info, off_is_away: bool) -> dict:
    off_key, def_key, label = pair
    o, d = off_info[off_key], def_info[def_key]
    away, home = (o, d) if off_is_away else (d, o)
    entry = CATALOG[off_key]
    return {"key": off_key, "defense_key": def_key, "label": label, "format": entry.format,
            "unit": entry.unit, "away_value": away["value"], "home_value": home["value"],
            "away_z": away["z"], "home_z": home["z"], "offense_value": o["value"], "defense_value": d["value"],
            "offense_z": o["z"], "defense_z": d["z"]}

def _pregame(db, espn_game_id):
    game = db.execute(select(Game).where(Game.espn_id == str(espn_game_id), Game.sport == "nfl")
                      ).scalar_one_or_none()
    if game is None or game.state != "pre" or game.completed or game.season is None:
        return None
    return game


def build_outlook(db: Session, espn_game_id, window: str, now: datetime, *, pinned_keys=()) -> Optional[dict]:
    """Pregame matchup card for a scheduled NFL game; None (hidden) when it cannot be shown honestly."""
    window = normalise_window(window)
    game = _pregame(db, espn_game_id)
    if game is None:
        return None
    ids = {"away": str(game.away_team_id), "home": str(game.home_team_id)}
    codes = {s: team_code(db, i) for s, i in ids.items()}
    if not all(codes.values()):
        return None
    season, st = int(game.season), "REG"  # REG data of this season only, no silent fallback (A-5)
    counts = {s: team_games_completed(db, codes[s], season, st) for s in ids}
    c = min(counts.values())
    if c == 0:
        return None
    vals = {k: team_values(db, k, season, st, window) for k in OUTLOOK_KEYS}
    if any(metric_season_status(db, k, season, st, now, has_value=bool(vals[k])) != "usable"
           for k in OUTLOOK_KEYS):
        return None
    dists = {k: league_distribution(v for v, _ in vals[k].values()) for k in OUTLOOK_KEYS}
    info = {s: {k: _side_info(k, codes[s], vals, dists) for k in OUTLOOK_KEYS} for s in ids}
    if any(v is None for s in info.values() for v in s.values()):
        return None
    payload = _outlook_payload(db, game, ids, codes, info, season, st, window, c, pinned_keys)
    payload.update(_lab_fields(db, game, codes, season, st, window, now))
    return payload

def _outlook_payload(db, game, ids, codes, info, season, st, window, c, pinned) -> dict:
    as_of = q.asset_as_of(db, "team_off_epa_per_play", season)
    order = {k: i for i, k in enumerate(pinned)}
    specs = (("away", "team_off_epa_per_play", "offense"), ("home", "team_def_epa_per_play_allowed", "defense"),
             ("home", "team_off_epa_per_play", "offense"), ("away", "team_def_epa_per_play_allowed", "defense"))
    tiles = []
    for side, key, unit_side in specs:
        i, entry = info[side][key], CATALOG[key]
        tiles.append({
            "key": key, "side": side, "team_side": unit_side, "abbr": codes[side], "team": team_info(ids[side]),
            "label": f"{codes[side]} {unit_side} {'EPA/play' if unit_side == 'offense' else 'EPA/play allowed'}",
            "value": i["value"], "unit": entry.unit, "format": entry.format, "delta": i["delta"],
            "better": i["better"], "rank": i["rank"], "rank_of": i["rank_of"], "n": i["n"],
            "n_unit": entry.n_unit[1], "source_as_of": as_of})
    tiles.sort(key=lambda t: order.get(t["key"], len(order)))
    groups = []
    for off_s, def_s in (("away", "home"), ("home", "away")):
        o, d = codes[off_s], codes[def_s]
        rows = [_tape_row(p, info[off_s], info[def_s], off_s == "away") for p in TAPE_PAIRS]
        rows.sort(key=lambda r: min(order.get(r["key"], len(order)), order.get(r["defense_key"], len(order))))
        verdict = _group_verdict(o, d, info[off_s][TAPE_PAIRS[0][0]]["z"], info[def_s][TAPE_PAIRS[0][1]]["z"])
        groups.append({"key": f"{off_s}_offense_vs_{def_s}_defense", "label": f"{o} offense vs {d} defense",
                       "offense_abbr": o, "defense_abbr": d, "offense_side": off_s, "rows": rows,
                       "verdict": verdict})
    lead = max(range(2), key=lambda i: (abs(groups[i]["verdict"]["gap"]), -i))
    return {
        "game_id": str(game.espn_id), "season": season, "season_type": st, "window": window,
        "windows": window_labels(c, requested=window), "games_completed": c,
        "away": {"id": ids["away"], "abbr": codes["away"], "team": team_info(ids["away"])},
        "home": {"id": ids["home"], "abbr": codes["home"], "team": team_info(ids["home"])},
        "tiles": tiles, "tape": groups, "verdict": groups[lead]["verdict"], "pinned_keys": list(pinned),
        "t6": _t6(groups[lead], info), "attribution": {"nflverse": True, "ngs": False, "ftn": False,
                                                      "source_as_of": as_of},
    }


def _t6(group, info) -> str:
    off_s = group["offense_side"]
    def_s = "home" if off_s == "away" else "away"
    o, d = group["offense_abbr"], group["defense_abbr"]
    oi, di = info[off_s]["team_off_epa_per_play"], info[def_s]["team_def_epa_per_play_allowed"]
    if group["verdict"]["side"] == "defense":
        return takeaways.t6("defense", d, _fmt(di["value"], di["key"]) + " allowed", di["rank"], o, oi["rank"])
    return takeaways.t6("offense", o, _fmt(oi["value"], oi["key"]), oi["rank"], d, di["rank"])



# ------------------------------------------------------------------ R-06 additions (additive)

def _pool_values(pool: dict, key: str) -> dict:
    """{team: (value, n)} for one key from an already pooled side (same rule as team_values)."""
    _, num, den = TEAM_METRICS[key]
    return {t: ((r[num] or 0.0) / r[den], int(r[den])) for t, r in pool.items() if r[den] and r[num] is not None}


def _situational_matchups(db, codes, season, st, window, now) -> list:
    """Both directions of every situational pair whose two metrics are usable; others are left out."""
    pools = {side: pooled_team(db, season, st, side, window) for side in ("off", "def")}
    rows = []
    for pair in SITUATIONAL_PAIRS:
        off_key, def_key, label = pair
        vals = {k: _pool_values(pools[TEAM_METRICS[k][0]], k) for k in (off_key, def_key)}
        if any(metric_season_status(db, k, season, st, now, has_value=bool(vals[k])) != "usable"
               for k in (off_key, def_key)):
            continue
        dists = {k: league_distribution(v for v, _ in vals[k].values()) for k in (off_key, def_key)}
        info = {s: {k: _side_info(k, codes[s], vals, dists) for k in (off_key, def_key)} for s in codes}
        if any(v is None for side in info.values() for v in side.values()):
            continue
        for off_s, def_s in (("away", "home"), ("home", "away")):
            o, d = codes[off_s], codes[def_s]
            off_z, def_z = info[off_s][off_key]["z"], info[def_s][def_key]["z"]
            verdict = _group_verdict(o, d, off_z, def_z)
            row = _tape_row(pair, info[off_s], info[def_s], off_s == "away")
            row["label"] = f"{label}: {o} offense vs {d} defense"
            rows.append({
                "key": f"{off_s}_{off_key}_vs_{def_s}_{def_key}", "label": row["label"],
                "source": "situational", "topic": label[0].lower() + label[1:],
                "unit": None, "offense_side": off_s, "defense_side": def_s,
                "offense_abbr": o, "defense_abbr": d,
                "off_value": info[off_s][off_key]["value"], "def_value": info[def_s][def_key]["value"],
                "off_z": off_z, "def_z": def_z, "gap": verdict["gap"], "verdict": verdict,
                "flag": strength_vs_weakness(off_z, def_z), "row": row,
            })
    return rows


def _adjusted_row(m: dict) -> dict:
    """The adjusted pass or rush matchup in the TapeRow shape so the frontend can reuse AxTapeRow."""
    away = m["offense_side"] == "away"
    o, d, oz, dz = m["off_value"], m["def_value"], m["off_z"], m["def_z"]
    return {"key": f"adj_{m['unit']}_off", "defense_key": f"adj_{m['unit']}_def", "label": m["label"],
            "format": "epa", "unit": "EPA/play",
            "away_value": o if away else d, "home_value": d if away else o,
            "away_z": oz if away else dz, "home_z": dz if away else oz,
            "offense_value": o, "defense_value": d, "offense_z": oz, "defense_z": dz}


def _lab_fields(db, game, codes, season, st, window, now) -> dict:
    """takeaway, unit_matchups, adjusted, projection, market, drivers, track, track_text. Each is None when
    its data is missing; nothing is fitted here (the stored weekly fit is only read)."""
    lab = build_lab_outlook(db, game.espn_id, codes, now=now)
    matchups = []
    for m in lab["adjusted_matchups"] or []:
        verdict = _group_verdict(m["offense_abbr"], m["defense_abbr"], m["off_z"], m["def_z"])
        matchups.append({**m, "source": "adjusted", "verdict": verdict, "row": _adjusted_row(m)})
    matchups += _situational_matchups(db, codes, season, st, window, now)
    matchups.sort(key=lambda m: (-abs(m["gap"] or 0.0), m["label"]))
    drivers = lab["drivers"]
    for d in drivers or []:
        d["text"] = takeaways.driver_text(d["key"], d["team_abbr"], d["opp_abbr"], d["team_points"])
    return {
        "takeaway": takeaways.mismatch(matchups[0]) if matchups else None,
        "unit_matchups": matchups or None,
        "adjusted": lab["adjusted"], "projection": lab["projection"], "market": lab["market"],
        "drivers": drivers, "track": lab["track"], "track_text": takeaways.track_text(lab["track"]),
    }
