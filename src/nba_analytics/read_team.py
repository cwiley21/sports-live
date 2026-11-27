"""Team page payload for the NBA team page (Phase 14, NBAA-02). Read-only.

``build_team_page`` returns one JSON-ready dict: eight team metrics in three groups (Summary,
Offense, Defense), each ranked among all 30 teams, the four numeral-tile keys, the window toggle
labels and ``teams[]``, the list the offense-versus-defense quadrant draws.

Pooled, not averaged. A team rating is total points over total possessions, so a long overtime
game and a short one weigh by the possessions they contain. Season values pool every game; L5 and
L10 pool each team's OWN last N games (one window-function query for all 30 teams, never a loop).

Which source a metric uses (same-source rule, UI-SPEC Source Rule 3). The league average, the
rank and the quadrant are only meaningful when every team's number comes from the same place:
1. stats.nba.com (``nba_stats``) when ALL 30 current teams have a fresh Season value for the
   metric (a single season type, window Season);
2. otherwise our own calculation (``derived``) for every team, pooled live from ``nba_team_game``.
L5, L10 and the season type BOTH are always ``derived``. Net, offensive and defensive rating are
decided together (all three from one source) so that net = off - def holds on screen, and the
quadrant plots offense and defense from that one source.

Derived values are pooled live rather than read from the mirrored ``analytics_values`` rows. The
mirror writes nothing for an unchanged value, so ``metric_status`` on the derived source can read
"stale" during a quiet stretch; pooling live also lets L5 / L10 / Season share one code path.

Sportradar is never queried and ``guard_rows`` runs on every row list (T-14-43). Only the 30
current teams are accepted (T-14-44). Each source is read with one set-based query (T-14-46).

Learner note (rank of 30, ties): for a "lower is better" metric such as defensive rating, rank 1
is the lowest number. Ties share a rank and the next rank skips: values 98, 98, 99 rank 1, 1, 3.
"""
from __future__ import annotations

import dataclasses
from collections import defaultdict
from datetime import datetime
from typing import Optional, Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.analytics import registry
from src.config.settings import settings
from src.nba_analytics import derive
from src.nba_analytics.models import NbaTeamGame
from src.nba_analytics.read_common import (
    default_team_season, guard_rows, last_n_for, latest_values, metric_status, normalise_season_type,
    normalise_window, period_key, pooled_team_stats, season_label_text, season_type_ints, standardise,
    window_labels,
)
from src.nba_analytics.read_player import NBA_STATS_TEXT, _check_season, _derived_text, _distribution, _iso
from src.nba_analytics.read_leaders import build_leaders
from src.nba_analytics.read_roster import build_roster
from src.nba_analytics.teams import TEAM_INFO, current_team_ids, is_current_team

LEAGUE_SIZE = 30  # the denominator of every rank ("8th of 30")

# key, group, direction, value format, display label (UI-SPEC Surface 2 titles)
METRICS = (
    ("team_net_rating", "summary", "higher_better", "net", "Net rating"),
    ("pace", "summary", "descriptive", "decimal1", "Pace"),
    ("team_off_rating", "offense", "higher_better", "decimal1", "Offensive rating"),
    ("team_efg_pct", "offense", "higher_better", "rate", "Effective FG %"),
    ("team_tov_rate", "offense", "lower_better", "rate", "Turnover rate"),
    ("team_def_rating", "defense", "lower_better", "decimal1", "Defensive rating allowed"),
    ("team_opp_efg_pct", "defense", "lower_better", "rate", "Opponent effective FG %"),
    ("team_opp_tov_rate", "defense", "higher_better", "rate", "Opponent turnover rate forced"),
)
METRIC_KEYS = tuple(m[0] for m in METRICS)
GROUP_LABELS = {"summary": "Summary", "offense": "Offense", "defense": "Defense"}
RATING_TRIO = frozenset({"team_net_rating", "team_off_rating", "team_def_rating"})
TILE_DEFAULTS = ("team_net_rating", "team_off_rating", "team_def_rating", "pace")
MAX_TILES = 4
SEASON_ONLY_GROUPS = ["lineups", "shots"]
_DIRECTION_TEXT = {"higher_better": "Higher is better.", "lower_better": "Lower is better.",
                   "descriptive": "Describes style; neither high nor low is better."}


# ------------------------------------------------------------------ values per source

def _derived_values(pooled: list[dict]) -> dict[str, dict[str, tuple]]:
    """{metric: {team_id: (value, possessions)}} from pooled sums; formulas live only in derive.py."""
    out: dict[str, dict[str, tuple]] = {key: {} for key in METRIC_KEYS}
    for r in pooled:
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
        n = None if poss is None else float(poss)
        for key, value in values.items():
            if value is not None:
                out[key][str(r["team_id"])] = (value, n)
    return out


def _nba_stats_values(db: Session, season: int, st: str, window: str, now: datetime) -> dict[str, dict]:
    """{metric: {team_id: (value, sample, as_of)}} for metrics where ALL 30 teams have a fresh value.

    Only the Season window of a single season type can come from stats.nba.com (a stored value
    cannot be pooled across season types or over the last N games). The rating trio is kept
    together: if any one of them is incomplete none of them is used.
    """
    period = period_key(season, st)
    if window != "season" or period is None:
        return {}
    by_metric: dict[str, dict[str, dict]] = defaultdict(dict)
    for r in latest_values(db, METRIC_KEYS, "nba_stats", period, "team"):
        if r["entity_id"] in TEAM_INFO:  # the 30 current teams only (T-14-44)
            by_metric[r["metric_key"]][r["entity_id"]] = r
    complete = {m for m, found in by_metric.items()
                if len(found) == LEAGUE_SIZE and metric_status(db, m, "nba_stats", period, now) == "usable"}
    if not RATING_TRIO <= complete:
        complete -= RATING_TRIO
    return {m: {t: (r["value"], r["sample_size"], r["source_as_of"] or r["fetched_at"])
                for t, r in by_metric[m].items()} for m in complete}


# ------------------------------------------------------------------ ranks and rows

def rank_of_values(values: dict, lower_better: bool = False) -> dict:
    """{team: rank}; ties share a rank (1 + the number of teams strictly better)."""
    out = {}
    for team, v in values.items():
        out[team] = 1 + sum(1 for o in values.values() if (o < v if lower_better else o > v))
    return out


def _mean(values: Sequence[float]) -> Optional[float]:
    return sum(values) / len(values) if values else None


def _unit_word(n: Optional[int]) -> str:
    return "possession" if n == 1 else "possessions"


def _team_row(metric: tuple, source: str, vals: dict, team_id: str, calc_version: Optional[int],
              as_of) -> dict:
    """One metric row for the page team. ``vals`` is {team_id: (value, n, ...)} from ONE source."""
    key, group, direction, fmt, label = metric
    defn = registry.get_metric(key)
    lower = direction == "lower_better"
    flat = {t: v[0] for t, v in vals.items()}
    ranks = rank_of_values(flat, lower_better=lower)
    entry = vals.get(team_id)
    value = None if entry is None else entry[0]
    n = None if entry is None or entry[1] is None else int(round(entry[1]))
    dist = _distribution(list(flat.values()))
    mean = dist["mean"] if dist else None
    delta = None if value is None or mean is None else value - mean
    better = None if delta is None or direction == "descriptive" else (delta < 0 if lower else delta > 0)
    if source == "derived" and calc_version is None:
        calc_version = derive.CALC_VERSION
    return {
        "key": key, "label": label, "group": group, "value": value, "unit": defn.unit, "format": fmt,
        "n": n, "n_unit": _unit_word(n), "direction": direction, "periods": ["season", "l10", "l5"],
        "source": source, "calc_version": calc_version if source == "derived" else None,
        "league_avg": mean, "delta": delta, "better": better,
        "z": None if value is None or not dist else standardise(value, mean, dist["sd"]),
        "rank": ranks.get(team_id), "rank_of": LEAGUE_SIZE, "cohort_size": len(flat), "cohort_unit": "teams",
        "league_distribution": dist,
        "definition": f"{defn.definition_text} {_DIRECTION_TEXT[direction]}",
        "cohort_text": f"vs {len(flat)} teams" if flat else None,
        "source_text": NBA_STATS_TEXT if source == "nba_stats" else _derived_text(calc_version),
        "status": "usable" if value is not None else "missing",
        "source_as_of": _iso(as_of),
    }


def _usable(row: dict) -> bool:
    return row["status"] == "usable" and row["value"] is not None


def tile_keys(rows: list[dict], pinned: Sequence[str] = ()) -> list[str]:
    """Pinned keys lead, then the defaults; usable rows that have a same-source league reference only."""
    by_key = {r["key"]: r for r in rows}
    out: list[str] = []
    for key in list(pinned) + list(TILE_DEFAULTS):
        row = by_key.get(key)
        if row is None or key in out or not _usable(row) or row["league_avg"] is None or row["rank"] is None:
            continue
        out.append(key)
        if len(out) == MAX_TILES:
            break
    return out


def _teams_list(off_vals: dict, def_vals: dict, source: str, as_of) -> list[dict]:
    """All 30 teams for the quadrant: offense and defense come from the SAME source."""
    off_rank = rank_of_values({t: v[0] for t, v in off_vals.items()})
    def_rank = rank_of_values({t: v[0] for t, v in def_vals.items()}, lower_better=True)
    out = []
    for team_id, info in TEAM_INFO.items():
        off, dfn = off_vals.get(team_id), def_vals.get(team_id)
        n = None
        for entry in (off, dfn):
            if entry is not None and entry[1] is not None:
                n = int(round(entry[1]))
                break
        out.append({
            "id": team_id, "abbr": info.abbr, "team": dataclasses.asdict(info),
            "off_value": None if off is None else off[0], "def_value": None if dfn is None else dfn[0],
            "off_rank": off_rank.get(team_id), "def_rank": def_rank.get(team_id), "n": n,
            "usable": off is not None and dfn is not None, "source": source, "source_as_of": _iso(as_of),
        })
    return sorted(out, key=lambda t: t["abbr"])


def league_teams(db: Session, season: int, st: str, window: str, now: datetime, *,
                 pooled: Optional[list[dict]] = None, derived: Optional[dict] = None,
                 nb: Optional[dict] = None, derived_as_of=None) -> dict:
    """The 30-team offense/defense list for one season, season type and window.

    Shared by the team page quadrant and the league page. Offense and defense come from ONE source
    (the RATING_TRIO decision): stats.nba.com when all 30 teams are fresh, else derived for every
    team. Returns {"teams", "source", "as_of", "pooled", "derived", "nb"}; a caller that already
    ran the pooled / derived / nba_stats reads passes them in so nothing runs twice.
    """
    if pooled is None:
        pooled = pooled_team_stats(db, season, season_type_ints(st), last_n=last_n_for(window))
    if derived is None:
        derived = _derived_values(pooled)
    if nb is None:
        nb = _nba_stats_values(db, season, st, window, now)
    if derived_as_of is None:
        derived_as_of = max((r["last_game"] for r in pooled if r["last_game"] is not None), default=None)
    if "team_off_rating" in nb:
        source = "nba_stats"
        off_vals = {t: (v[0], v[1]) for t, v in nb["team_off_rating"].items()}
        def_vals = {t: (v[0], v[1]) for t, v in nb["team_def_rating"].items()}
        stamps = [v[2] for v in nb["team_off_rating"].values() if v[2]]
        as_of = max(stamps) if stamps else derived_as_of
    else:
        source = "derived"
        off_vals, def_vals, as_of = derived["team_off_rating"], derived["team_def_rating"], derived_as_of
    teams = guard_rows(_teams_list(off_vals, def_vals, source, as_of))
    return {"teams": teams, "source": source, "as_of": as_of, "pooled": pooled, "derived": derived, "nb": nb}


def default_league_season(db: Session, st: str) -> Optional[int]:
    """Latest season where some team has enough games for meaningful numbers, else the latest with any game."""
    types = list(season_type_ints(st))
    base = (NbaTeamGame.season >= settings.nba_first_season, NbaTeamGame.season_type.in_(types))
    full = db.execute(
        select(NbaTeamGame.season).where(*base)
        .group_by(NbaTeamGame.season, NbaTeamGame.team_id)
        .having(func.count() >= settings.nba_default_season_min_games)
        .order_by(NbaTeamGame.season.desc()).limit(1)).scalar()
    if full is not None:
        return int(full)
    any_season = db.execute(select(func.max(NbaTeamGame.season)).where(*base)).scalar()
    return None if any_season is None else int(any_season)


EARLY_SAMPLE_GAMES = 3


def _empty_league(season, st, window) -> dict:
    return {"sport": "nba", "season": season, "season_label": None if season is None else season_label_text(season),
            "season_type": st, "window": window, "windows": [], "rank_of": 0, "teams": [],
            "source": "derived", "source_as_of": None,
            "attribution": {"nba_stats": False, "derived_calc_version": None, "source_as_of": None},
            "leaders": None}


def build_league(db: Session, season: Optional[int], season_type: str, window: str, *,
                 now: Optional[datetime] = None) -> dict:
    """League page payload: 30 teams with ORtg, DRtg, net, ranks and (for a season) the leaders block.

    ``season`` None resolves with ``default_league_season``. Invalid season, season type or window
    raises ValueError. Net rank: highest net is 1 and ties share a rank.
    """
    st = normalise_season_type(season_type)
    window = normalise_window(window)
    requested = None if season is None else _check_season(season)
    now = now or datetime.utcnow()
    season = requested if requested is not None else default_league_season(db, st)
    if season is None:
        return _empty_league(None, st, window)
    pooled = pooled_team_stats(db, season, season_type_ints(st), last_n=last_n_for(window))
    if not pooled:
        return _empty_league(season, st, window)
    res = league_teams(db, season, st, window, now, pooled=pooled)
    games = {str(r["team_id"]): r["games"] for r in pooled}
    teams = []
    for t in res["teams"]:
        g = games.get(t["id"])
        usable = t["usable"]
        teams.append({**t, "games": g, "early_sample": g is not None and g < EARLY_SAMPLE_GAMES,
                      "net": t["off_value"] - t["def_value"] if usable else None, "net_rank": None})
    nets = {t["id"]: t["net"] for t in teams if t["net"] is not None}
    ranks = rank_of_values(nets)
    for t in teams:
        t["net_rank"] = ranks.get(t["id"])
    teams.sort(key=lambda t: (t["net_rank"] is None, t["net_rank"] or 0, t["abbr"]))
    if window == "season":
        max_games = max((g for g in games.values() if g), default=0)
    else:  # the toggle labels depend on the longest season, not on the window being shown
        per_team = (select(func.count().label("n")).where(
            NbaTeamGame.season == season, NbaTeamGame.season_type.in_(list(season_type_ints(st))),
            NbaTeamGame.team_id.in_(sorted(current_team_ids()))).group_by(NbaTeamGame.team_id).subquery())
        max_games = int(db.execute(select(func.max(per_team.c.n))).scalar() or 0)
    as_of = _iso(res["as_of"])
    return {
        "sport": "nba", "season": season, "season_label": season_label_text(season),
        "season_type": st, "window": window, "windows": window_labels(max_games, requested=window),
        "rank_of": len(nets), "teams": teams, "source": res["source"], "source_as_of": as_of,
        "attribution": {"nba_stats": res["source"] == "nba_stats",
                        "derived_calc_version": max((r["calc_version"] for r in pooled if r["calc_version"]),
                                                    default=None) if res["source"] == "derived" else None,
                        "source_as_of": as_of},
        "leaders": build_leaders(db, season, "REG"),
    }


# ------------------------------------------------------------------ payload

def _team_seasons(db: Session, team_id: str) -> list[int]:
    stmt = (select(NbaTeamGame.season)
            .where(NbaTeamGame.team_id == team_id, NbaTeamGame.season >= settings.nba_first_season)
            .group_by(NbaTeamGame.season).order_by(NbaTeamGame.season.desc()))
    return [int(s) for s in db.execute(stmt).scalars() if s is not None]


def _games_completed(db: Session, team_id: str, season: int, types) -> int:
    stmt = select(func.count()).select_from(NbaTeamGame).where(
        NbaTeamGame.team_id == team_id, NbaTeamGame.season == season, NbaTeamGame.season_type.in_(list(types)))
    return int(db.execute(stmt).scalar() or 0)


def _empty(info: dict, season, st, window, seasons, pinned) -> dict:
    return {"team": info, "season": season, "season_label": None if season is None else season_label_text(season),
            "seasons": seasons, "season_type": st, "window": window, "windows": [], "games_completed": 0,
            "window_games": 0, "groups": [], "tile_keys": [], "pinned_keys": list(pinned), "teams": [],
            "shots": None, "lineups": [], "roster": [],
            "takeaways": {"t4": None, "t5": None, "ts1": None},
            "season_only_groups": list(SEASON_ONLY_GROUPS) if window != "season" else [],
            "has_usable_group": False,
            "attribution": {"nba_stats": False, "derived_calc_version": None, "source_as_of": None}}


def build_team_page(db: Session, espn_team_id, season: Optional[int], season_type: str, window: str,
                    pinned: Sequence[str] = (), *, now: Optional[datetime] = None) -> Optional[dict]:
    """The team page payload for one NBA team, or None for an id outside the 30 current teams.

    ``season`` is the ESPN end-year label (2026 = 2025-26); None picks the latest season in which
    the team has at least ``nba_default_season_min_games`` games, else the latest season with any
    game. ``season_type`` is REG, POST or BOTH and ``window`` season, l10 or l5. An invalid
    season, season type or window raises ValueError.
    """
    st = normalise_season_type(season_type)
    window = normalise_window(window)
    requested = None if season is None else _check_season(season)
    now = now or datetime.utcnow()
    team_id = str(espn_team_id).strip()
    if not is_current_team(team_id):
        return None
    pinned = [k for k in dict.fromkeys(pinned) if k in METRIC_KEYS]  # ignore unknown keys
    info = dataclasses.asdict(TEAM_INFO[team_id])
    seasons = _team_seasons(db, team_id)
    if requested is not None:
        season = requested
    else:
        season = default_team_season(db, team_id, st) or (seasons[0] if seasons else None)
    if season is None:
        return _empty(info, None, st, window, seasons, pinned)
    types = season_type_ints(st)
    games_completed = _games_completed(db, team_id, season, types)
    if games_completed == 0:
        return _empty(info, season, st, window, seasons, pinned)

    k = last_n_for(window)
    pooled = pooled_team_stats(db, season, types, last_n=k)
    own = next((r for r in pooled if str(r["team_id"]) == team_id), None)
    derived = _derived_values(pooled)
    nb = _nba_stats_values(db, season, st, window, now)
    derived_as_of = None if own is None else own["last_game"]
    calc_version = None if own is None else own["calc_version"]

    by_key, sources = {}, {}
    for metric in METRICS:
        key = metric[0]
        if key in nb:
            sources[key] = "nba_stats"
            vals = {t: (v[0], v[1]) for t, v in nb[key].items()}
            as_of = nb[key][team_id][2] if team_id in nb[key] else None
            by_key[key] = (_team_row(metric, "nba_stats", vals, team_id, None, as_of), vals)
        else:
            sources[key] = "derived"
            by_key[key] = (_team_row(metric, "derived", derived[key], team_id, calc_version, derived_as_of),
                           derived[key])
    rows_all = [by_key[key][0] for key in METRIC_KEYS]

    groups = []
    for gkey, glabel in GROUP_LABELS.items():
        rows = guard_rows([r for r in rows_all if r["group"] == gkey])
        if not any(_usable(r) for r in rows):
            continue
        texts = {r["source_text"] for r in rows if _usable(r)}
        groups.append({"key": gkey, "label": glabel, "rows": rows,
                       "source_text": next(iter(texts)) if len(texts) == 1 else None})

    # Quadrant axes: off and def are decided together (RATING_TRIO), so they share one source.
    teams = league_teams(db, season, st, window, now, pooled=pooled, derived=derived, nb=nb,
                         derived_as_of=derived_as_of)["teams"]

    shown = [r for g in groups for r in g["rows"] if _usable(r)]
    versions = [r["calc_version"] for r in shown if r["source"] == "derived" and r["calc_version"]]
    as_ofs = [r["source_as_of"] for r in shown if r["source_as_of"]]
    return {
        "team": info, "season": season, "season_label": season_label_text(season), "seasons": seasons,
        "season_type": st, "window": window,
        "windows": window_labels(games_completed, requested=window), "games_completed": games_completed,
        "window_games": games_completed if k is None else min(k, games_completed),
        "groups": groups, "tile_keys": tile_keys(rows_all, pinned), "pinned_keys": pinned, "teams": teams,
        "shots": None, "lineups": [], "roster": build_roster(db, team_id, season, st, window),
        "takeaways": {"t4": None, "t5": None, "ts1": None},
        "season_only_groups": list(SEASON_ONLY_GROUPS) if window != "season" else [],
        "has_usable_group": bool(groups),
        "attribution": {"nba_stats": any(r["source"] == "nba_stats" for r in shown),
                        "derived_calc_version": max(versions) if versions else None,
                        "source_as_of": max(as_ofs) if as_ofs else None},
    }
