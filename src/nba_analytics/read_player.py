"""Player Advanced payload for the NBA player page (Phase 14, NBAA-02). Read-only.

``build_player_advanced`` returns one JSON-ready dict: metric rows grouped for the UI, the numeral
tile keys, the window toggle labels, a per-game true-shooting series and the source attribution.
Every number carries its own source, and every comparison on a row (peer average, league average,
percentile) comes from that SAME source (UI-SPEC Source Rule 3). The rule is enforced here, not
left to the frontend.

Which source a Season row uses, per metric:
1. stats.nba.com (``nba_stats``) when the subject has a fresh value there AND at least two other
   players of the same position group with enough minutes also have one (a reference exists);
2. otherwise our own calculation (``derived``), pooled live from the ``nba_player_game`` rollups;
3. otherwise the stats.nba.com value alone, with no reference, as a last resort.
L5 and L10 are always ``derived`` (pooled over each player's own last N games). The season
type BOTH is always ``derived`` because stored stats.nba.com values cannot be pooled across types.

Cohorts. "Percentile" means better than X% of players at the same position group (guards, forwards
or centers) who played enough minutes (500 Season, 200 L10, 100 L5). The subject is counted in the
cohort when they meet the floor; a subject below it still shows value and sample but no percentile.
``peer_avg`` is the unweighted mean over that position cohort and ``league_avg`` the unweighted mean
over every qualifying player. For turnover rate (lower is better) the percentile is flipped so a
higher percentile is always better.

Sportradar is never queried and ``guard_rows`` runs on every row list before it is returned
(T-14-39). Peer pools are set-based aggregates (one pooled SQL query, or one DISTINCT ON query over
the analytics store), never a loop over player games (T-14-42). The season and window arguments are
validated before they reach SQL, and all values are bound parameters (T-14-40).
"""
from __future__ import annotations

import dataclasses
import math
from datetime import datetime
from typing import Optional, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.analytics import registry
from src.config.settings import settings
from src.models import AnalyticsValue, Player
from src.nba_analytics import derive
from src.nba_analytics.models import NbaPlayerGame, NbaTeamGame
from src.nba_analytics.read_common import (
    cohort_word, floor_for, guard_rows, last_n_for, latest_values, metric_status, mid_rank_percentile,
    normalise_season_type, normalise_window, percentile_for, period_key, pooled_player_stats,
    position_group, season_label_text, season_type_ints, window_labels,
)
from src.nba_analytics.teams import TEAM_INFO

EFFICIENCY = ("ts_pct", "efg_pct", "usage_pct", "ast_rate", "tov_rate")
ONOFF = ("onoff_on", "onoff_off", "onoff_diff")
DIRECTION = {"ts_pct": "higher_better", "efg_pct": "higher_better", "usage_pct": "descriptive",
             "ast_rate": "descriptive", "tov_rate": "lower_better",
             "onoff_on": "higher_better", "onoff_off": "higher_better", "onoff_diff": "higher_better"}
TILE_DEFAULTS = ("ts_pct", "usage_pct", "efg_pct", "tov_rate")
MAX_TILES = 4
GROUP_LABELS = {"efficiency": "Efficiency", "onoff": "On/off"}
SEASON_ONLY_GROUPS = ["onoff", "lineups", "shots"]
MIN_PEERS_FOR_REFERENCE = 2  # same-source peers needed before stats.nba.com is used for a Season row
NBA_STATS_TEXT = "Source: stats.nba.com"


def _derived_text(calc_version: int) -> str:
    return f"Source: our calculation (v{calc_version}) from ESPN box scores."


def _iso(value) -> Optional[str]:
    return value.isoformat() if hasattr(value, "isoformat") else value


def _mean(values: Sequence[float]) -> Optional[float]:
    return sum(values) / len(values) if values else None


def _distribution(values: Sequence[float]) -> Optional[dict]:
    if not values:
        return None
    mean = sum(values) / len(values)
    sd = math.sqrt(sum((v - mean) ** 2 for v in values) / len(values))
    return {"mean": mean, "sd": sd, "min": min(values), "max": max(values)}


def _check_season(season) -> int:
    """Range-check a requested season label (T-14-40); ValueError when it is not a plausible label."""
    if isinstance(season, bool):
        raise ValueError("season must be an integer")
    try:
        value = int(season)
    except (TypeError, ValueError):
        raise ValueError("season must be an integer") from None
    if not settings.nba_first_season <= value <= datetime.utcnow().year + 1:
        raise ValueError(f"season must be between {settings.nba_first_season} and {datetime.utcnow().year + 1}")
    return value


def _rates(row: dict) -> dict:
    """The five efficiency values from one pooled row. The formulas live only in derive.py."""
    return {
        "ts_pct": derive.ts_pct(row["pts"], row["fga"], row["fta"]),
        "efg_pct": derive.efg_pct(row["fgm"], row["fg3m"], row["fga"]),
        "usage_pct": derive.safe_div(row["usage_num"], row["usage_den"]),
        "ast_rate": derive.safe_div(row["ast_num"], row["ast_den"]),
        "tov_rate": derive.tov_rate(row["tov"], row["fga"], row["fta"]),
    }


def _team_block(team_id) -> Optional[dict]:
    info = TEAM_INFO.get(str(team_id)) if team_id is not None else None
    return None if info is None else dataclasses.asdict(info)


def _player_seasons(db: Session, player_id: int) -> list[int]:
    stmt = (select(NbaPlayerGame.season).where(NbaPlayerGame.player_id == player_id,
                                               NbaPlayerGame.season >= settings.nba_first_season)
            .group_by(NbaPlayerGame.season).order_by(NbaPlayerGame.season.desc()))
    return [int(s) for s in db.execute(stmt).scalars() if s is not None]


# ------------------------------------------------------------------ candidate pools

def _derived_pool(db: Session, season: int, types, window: str, floor: int, subject_id: int) -> dict:
    """metric -> list of {espn_id, group, value, n, calc_version} for qualifying players + the subject."""
    rows = pooled_player_stats(db, season, types, last_n=last_n_for(window), min_minutes=floor,
                               include_ids=[subject_id])
    ids = [r["player_id"] for r in rows]
    info = {}
    if ids:
        info = {pid: (espn, pos) for pid, espn, pos in db.execute(
            select(Player.id, Player.espn_id, Player.position_abbr)
            .where(Player.sport == "nba", Player.id.in_(ids)))}
    pool: dict[str, list[dict]] = {m: [] for m in EFFICIENCY}
    for r in rows:
        if r["player_id"] not in info:
            continue  # a game row without a players row cannot be named or grouped
        espn, pos = info[r["player_id"]]
        rates = _rates(r)
        for metric in EFFICIENCY:
            pool[metric].append({
                "espn_id": espn, "group": position_group(pos), "value": rates[metric],
                "n": float(r["minutes"]), "calc_version": r["calc_version"],
                "source_as_of": r["last_game"]})
    return pool


def _nba_stats_pool(db: Session, period: str, floor: int, subject_key: str) -> dict:
    pool: dict[str, list[dict]] = {m: [] for m in EFFICIENCY}
    for r in latest_values(db, EFFICIENCY, "nba_stats", period, "player",
                           min_sample=floor, always_entity_keys=[subject_key]):
        pool[r["metric_key"]].append({
            "espn_id": r["entity_id"], "group": position_group(r["position_abbr"]), "value": r["value"],
            "n": float(r["sample_size"] or 0), "calc_version": None,
            "source_as_of": r["source_as_of"] or r["fetched_at"]})
    return pool


def _qualifying(entries: list[dict], floor: int) -> list[dict]:
    return [e for e in entries if e["value"] is not None and e["n"] >= floor]


def _has_reference(entries: list[dict], subject_id: str, group: Optional[str], floor: int) -> bool:
    """True when at least two OTHER qualifying players of the subject's position group exist."""
    if group is None:
        return False
    others = [e for e in _qualifying(entries, floor) if e["group"] == group and e["espn_id"] != subject_id]
    return len(others) >= MIN_PEERS_FOR_REFERENCE


# ------------------------------------------------------------------ rows

def _cohort_text(group: Optional[str], floor: int, size: int, subject_in: bool, below: bool) -> str:
    if group is None:
        return "Position unavailable for a percentile"
    if below:
        return f"Below {floor} minutes for a percentile"
    if size - (1 if subject_in else 0) <= 0:
        return f"No other {cohort_word(group, plural=True)} meet {floor}+ minutes yet."
    return f"vs {size} {cohort_word(group, plural=True)} with {floor}+ minutes"


def _efficiency_row(metric: str, source: str, entries: list[dict], subject_id: str, group: Optional[str],
                    floor: int, status: str) -> dict:
    defn = registry.get_metric(metric)
    direction = DIRECTION[metric]
    subject = next((e for e in entries if e["espn_id"] == subject_id), None)
    value = None if subject is None else subject["value"]
    n = None if subject is None else int(round(subject["n"]))
    qualifying = _qualifying(entries, floor)
    cohort = [e for e in qualifying if group is not None and e["group"] == group]
    values = [e["value"] for e in cohort]
    subject_in = any(e["espn_id"] == subject_id for e in cohort)
    below = value is not None and (subject["n"] < floor)
    others = len(cohort) - (1 if subject_in else 0)
    higher_better = direction != "lower_better"  # descriptive metrics order like higher-is-better
    percentile = None
    if value is not None and not below and others > 0:
        percentile = percentile_for(value, values, higher_better=higher_better, n=subject["n"],
                                    floor=floor)["percentile"]
    peer_avg = _mean(values) if others > 0 else None
    league_values = [e["value"] for e in qualifying]
    league_others = len([e for e in qualifying if e["espn_id"] != subject_id])
    same_set = {e["espn_id"] for e in qualifying} == {e["espn_id"] for e in cohort}
    league_avg = _mean(league_values) if league_others > 0 and not same_set else None

    def pct_of(avg):
        return None if avg is None or not values else mid_rank_percentile(avg, values, higher_better)

    calc_version = subject["calc_version"] if (source == "derived" and subject is not None) else None
    if source == "derived" and calc_version is None:
        calc_version = derive.CALC_VERSION
    as_of = None if subject is None else subject["source_as_of"]
    return {
        "key": metric, "label": defn.label, "group": "efficiency", "value": value, "unit": defn.unit,
        "format": "rate", "n": n, "n_unit": "minutes", "direction": direction,
        "periods": ["season", "l10", "l5"], "source": source, "calc_version": calc_version,
        "peer_avg": peer_avg, "league_avg": league_avg,
        "peer_avg_pct": pct_of(peer_avg), "league_avg_pct": pct_of(league_avg),
        "percentile": percentile, "cohort_size": len(cohort), "cohort_floor": floor,
        "cohort_unit": cohort_word(group, plural=True),
        "below_floor": below, "definition": defn.definition_text,
        "cohort_text": _cohort_text(group, floor, len(cohort), subject_in, below),
        "source_text": NBA_STATS_TEXT if source == "nba_stats" else _derived_text(calc_version),
        "status": status if value is not None else "missing",
        "source_as_of": _iso(as_of), "league_distribution": _distribution(league_values),
    }


def _efficiency_rows(db: Session, espn_id: str, group: Optional[str], season: int, st: str, window: str,
                     types, player_id: int, now: datetime) -> list[dict]:
    floor = floor_for(window)
    subject_key = f"espn:{espn_id}"
    derived = _derived_pool(db, season, types, window, floor, player_id)
    period = period_key(season, st) if window == "season" else None  # stats.nba.com has Season values only
    nb = _nba_stats_pool(db, period, floor, subject_key) if period is not None else None
    rows = []
    for metric in EFFICIENCY:
        d_entries = derived[metric]
        d_subject = next((e for e in d_entries if e["espn_id"] == espn_id and e["value"] is not None), None)
        choice, status = "derived", "usable"
        nb_status = None
        if nb is not None:
            n_subject = next((e for e in nb[metric] if e["espn_id"] == espn_id and e["value"] is not None), None)
            nb_status = metric_status(db, metric, "nba_stats", period, now) if n_subject is not None else None
            usable = nb_status == "usable"
            if usable and _has_reference(nb[metric], espn_id, group, floor):
                choice, status = "nba_stats", "usable"
            elif d_subject is None and usable:
                choice, status = "nba_stats", "usable"  # no derived value at all: show it without a reference
        entries = nb[metric] if choice == "nba_stats" else d_entries
        rows.append(_efficiency_row(metric, choice, entries, espn_id, group, floor, status))
    return rows


def _onoff_stint(db: Session, espn_id: str, period: str) -> tuple[Optional[str], dict]:
    """The on/off values of the player's main team stint: (period key, {metric: latest row}).

    On/off is stored per team stint (period '2026:T<nba team id>', see stats_writers.onoff_period_key)
    because stats.nba.com reports it one team at a time and a traded player has two. One stint is
    shown: the one with the most on-court minutes (ties go to the lower period key), so every value
    on the row set comes from one team and one sample. (None, {}) when nothing is stored.
    """
    av = AnalyticsValue
    stmt = (select(av.metric_key, av.period_key, av.value_num, av.sample_size, av.source_as_of, av.fetched_at)
            .where(av.sport == "nba", av.entity_type == "player", av.source_key == "nba_stats",
                   av.scope == "season", av.entity_key == f"espn:{espn_id}",
                   av.metric_key.in_(list(ONOFF)), av.value_num.is_not(None),
                   av.period_key.like(f"{period}:T%"))
            .distinct(av.metric_key, av.period_key)
            .order_by(av.metric_key, av.period_key, av.calc_version.desc(), av.version.desc(),
                      av.available_at.desc(), av.id.desc()))
    stints: dict[str, dict] = {}
    for r in db.execute(stmt).mappings():
        stints.setdefault(r["period_key"], {})[r["metric_key"]] = {
            "value": r["value_num"], "sample_size": r["sample_size"],
            "source_as_of": r["source_as_of"], "fetched_at": r["fetched_at"]}
    if not stints:
        return None, {}

    def minutes(item) -> float:
        return max((m["sample_size"] or 0) for m in item[1].values())

    best = min(stints.items(), key=lambda item: (-minutes(item), item[0]))
    return best[0], best[1]


def _onoff_rows(db: Session, espn_id: str, season: int, st: str, now: datetime) -> list[dict]:
    period = period_key(season, st)
    if period is None:
        return []
    stint_period, found = _onoff_stint(db, espn_id, period)
    if stint_period is None:
        return []
    rows = []
    for metric in ONOFF:
        r = found.get(metric)
        if r is None:
            continue
        defn = registry.get_metric(metric)
        rows.append({
            "key": metric, "label": defn.label, "group": "onoff", "value": r["value"], "unit": defn.unit,
            "format": "net", "n": None if r["sample_size"] is None else int(r["sample_size"]),
            "n_unit": "minutes", "direction": DIRECTION[metric], "periods": ["season"],
            "source": "nba_stats", "calc_version": None, "peer_avg": None, "league_avg": None,
            "peer_avg_pct": None, "league_avg_pct": None, "percentile": None, "cohort_size": 0,
            "cohort_floor": None, "cohort_unit": None, "below_floor": False,
            "definition": defn.definition_text, "cohort_text": None, "source_text": NBA_STATS_TEXT,
            "status": metric_status(db, metric, "nba_stats", stint_period, now),
            "source_as_of": _iso(r["source_as_of"] or r["fetched_at"]), "league_distribution": None,
        })
    return rows


def _usable(row: dict) -> bool:
    return row["status"] == "usable" and row["value"] is not None


def tile_keys(rows: list[dict], pinned: Sequence[str] = ()) -> list[str]:
    """Pinned keys lead, then the defaults; usable rows that have a same-source reference only."""
    by_key = {r["key"]: r for r in rows if r["group"] == "efficiency"}
    out: list[str] = []
    for key in list(pinned) + list(TILE_DEFAULTS):
        row = by_key.get(key)
        if row is None or key in out or not _usable(row):
            continue
        if row["peer_avg"] is None and row["league_avg"] is None:
            continue
        out.append(key)
        if len(out) == MAX_TILES:
            break
    return out


# ------------------------------------------------------------------ form series

def _form(db: Session, player_id: int, season: int, types, window: str) -> dict:
    p = NbaPlayerGame
    stmt = (select(p.game_id, p.game_date, p.minutes, p.pts, p.fga, p.fta, p.calc_version, NbaTeamGame.opp_team_id)
            .select_from(p).outerjoin(NbaTeamGame, (NbaTeamGame.game_id == p.game_id) & (NbaTeamGame.team_id == p.team_id))
            .where(p.player_id == player_id, p.season == season, p.season_type.in_(list(types)), p.minutes > 0)
            .order_by(p.game_date, p.game_id))
    games = db.execute(stmt).mappings().all()
    k = last_n_for(window)
    first_in_window = 0 if k is None else max(0, len(games) - k)
    points = []
    if len(games) >= 2:
        for i, g in enumerate(games):
            value = derive.ts_pct(g["pts"], g["fga"], g["fta"])
            if value is None:
                continue  # no shot attempts: a true-shooting point cannot be drawn
            info = TEAM_INFO.get(str(g["opp_team_id"])) if g["opp_team_id"] is not None else None
            points.append({"date": _iso(g["game_date"]), "opp_abbr": None if info is None else info.abbr,
                           "value": value, "n": int(round(g["minutes"])), "in_window": i >= first_in_window})
    calc = max((g["calc_version"] for g in games), default=None)
    return {"key": "ts_pct", "source": "derived", "calc_version": calc, "points": points, "league_band": None}


# ------------------------------------------------------------------ payload

def _empty(espn_id, season, st, window, player, seasons, pinned) -> dict:
    return {"espn_id": espn_id, "player": player, "season": season,
            "season_label": None if season is None else season_label_text(season), "seasons": seasons,
            "season_type": st, "window": window, "windows": [], "games_completed": 0, "groups": [],
            "tile_keys": [], "pinned_keys": list(pinned), "form": None, "shots": None, "lineups": [],
            "takeaways": {"t1": None, "t3": None, "ts1": None},
            "season_only_groups": list(SEASON_ONLY_GROUPS) if window != "season" else [],
            "has_usable_group": False,
            "attribution": {"nba_stats": False, "derived_calc_version": None, "source_as_of": None}}


def build_player_advanced(db: Session, espn_id, season: Optional[int], season_type: str, window: str,
                          pinned: Sequence[str] = (), *, now: Optional[datetime] = None) -> Optional[dict]:
    """The Advanced payload for one NBA player, or None for an unknown player or a non-NBA id.

    ``season`` is the ESPN end-year label (2026 = 2025-26); None means the latest season in which
    the player has data. ``season_type`` is REG, POST or BOTH and ``window`` season, l10 or l5.
    A request that names an invalid season, season type or window raises ValueError.
    """
    st = normalise_season_type(season_type)
    window = normalise_window(window)
    requested = None if season is None else _check_season(season)
    now = now or datetime.utcnow()
    espn_id = str(espn_id)
    player = db.execute(select(Player).where(Player.sport == "nba", Player.espn_id == espn_id)).scalars().first()
    if player is None:
        return None
    pinned = [k for k in dict.fromkeys(pinned) if k in EFFICIENCY]  # ignore unknown keys
    group = position_group(player.position_abbr)
    info = {"espn_id": player.espn_id, "name": player.name, "position": player.position_abbr,
            "position_group": group, "jersey": player.jersey, "headshot": player.headshot_url,
            "team": _team_block(player.current_team_id)}
    seasons = _player_seasons(db, player.id)
    season = requested if requested is not None else (seasons[0] if seasons else None)
    if season is None:
        return _empty(espn_id, None, st, window, info, seasons, pinned)
    types = season_type_ints(st)
    own = pooled_player_stats(db, season, types, player_ids=[player.id])
    games_completed = int(own[0]["games"]) if own else 0
    if games_completed == 0:
        return _empty(espn_id, season, st, window, info, seasons, pinned)

    rows = _efficiency_rows(db, espn_id, group, season, st, window, types, player.id, now)
    onoff = _onoff_rows(db, espn_id, season, st, now) if window == "season" else []
    groups = []
    for key, group_rows in (("efficiency", rows), ("onoff", onoff)):
        group_rows = guard_rows(group_rows)
        if not any(_usable(r) for r in group_rows):
            continue
        texts = {r["source_text"] for r in group_rows if _usable(r)}
        groups.append({"key": key, "label": GROUP_LABELS[key], "rows": group_rows,
                       "source_text": next(iter(texts)) if len(texts) == 1 else None})
    shown = [r for g in groups for r in g["rows"] if _usable(r)]
    derived_versions = [r["calc_version"] for r in shown if r["source"] == "derived" and r["calc_version"]]
    as_of = [r["source_as_of"] for r in shown if r["source_as_of"]]
    all_rows = [r for g in groups for r in g["rows"]]
    return {
        "espn_id": espn_id, "player": info, "season": season, "season_label": season_label_text(season),
        "seasons": seasons, "season_type": st, "window": window,
        "windows": window_labels(games_completed, requested=window), "games_completed": games_completed,
        "groups": groups, "tile_keys": tile_keys(all_rows, pinned), "pinned_keys": pinned,
        "form": _form(db, player.id, season, types, window),
        "shots": None, "lineups": [], "takeaways": {"t1": None, "t3": None, "ts1": None},
        "season_only_groups": list(SEASON_ONLY_GROUPS) if window != "season" else [],
        "has_usable_group": bool(groups),
        "attribution": {"nba_stats": any(r["source"] == "nba_stats" for r in shown),
                        "derived_calc_version": max(derived_versions) if derived_versions else None,
                        "source_as_of": max(as_of) if as_of else None},
    }
