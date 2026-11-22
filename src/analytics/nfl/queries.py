"""Read-time pooled windows and cohorts over the nflverse rollups (DB-only, no network).

Windows pool sums over an entity's last N role games (rates are never averages of per-game
rates). Cohorts, percentiles and averages are derived views computed here in SQL plus a small
in-process TTLCache keyed by the data generation, so a swap invalidates them implicitly.
SQL text is chosen from fixed strings; only int/str values are bound (T-12-29).
Volume uses published weekly rows for REG or POST; BOTH is empty under the published-source rule.
"""
from __future__ import annotations

import math
import threading
from dataclasses import dataclass, field
from typing import Optional

from cachetools import TTLCache
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from src.analytics.nfl.catalog import CATALOG, floor_for
from src.analytics.nfl.windows import normalise_season_type, normalise_window
from src.models import NflverseAsset, NflverseNgs, NflversePlayer, NflversePlayerStat

SEASON_GAMES = 1000
_WINDOW_GAMES = {"l5": 5, "l10": 10, "season": SEASON_GAMES}

_COLS = ("n", "sum_epa", "n_epa", "sum_succ", "n_succ", "sum_cpoe", "n_cpoe", "sum_air", "n_air")
_AGG = ", ".join(f"SUM(r.{c}) AS {c}" for c in _COLS)
_TAIL = ("SELECT r.gsis_id AS gsis_id, " + _AGG + ", COUNT(*) AS games, "
         "MIN(p.position_group) AS position_group, MIN(p.position) AS position "
         "FROM r LEFT JOIN nflverse_players p ON p.gsis_id = r.gsis_id "
         "WHERE r.rn <= :n_games GROUP BY r.gsis_id")
_BASE = ("WITH r AS (SELECT t.*, ROW_NUMBER() OVER (PARTITION BY t.gsis_id "
         "ORDER BY t.game_date DESC, t.game_id DESC) AS rn FROM nflverse_player_game t "
         "WHERE t.season = :season AND t.role = :role")
_SQL = {
    True: text(_BASE + ") " + _TAIL),  # BOTH: no season_type predicate
    False: text(_BASE + " AND t.season_type = :stype) " + _TAIL),
}


@dataclass(frozen=True)
class Spec:
    kind: str  # rollup | stat | ngs | volume
    role: Optional[str] = None
    num: Optional[str] = None
    den: Optional[str] = None
    ncol: Optional[str] = None
    family: Optional[str] = None
    league: Optional[tuple] = None  # wider catalog groups for the league average


_WIDE = ("REC", "RB")
SPECS: dict[str, Spec] = {
    "epa_per_dropback": Spec("rollup", "dropback", "sum_epa", "n_epa", "n"),
    "success_rate_dropback": Spec("rollup", "dropback", "sum_succ", "n_succ", "n"),
    "cpoe": Spec("rollup", "dropback", "sum_cpoe", "n_cpoe", "n_cpoe"),
    "adot": Spec("rollup", "dropback", "sum_air", "n_air", "n_air"),
    "epa_per_rush": Spec("rollup", "rush", "sum_epa", "n_epa", "n"),
    "success_rate_rush": Spec("rollup", "rush", "sum_succ", "n_succ", "n"),
    "epa_per_target": Spec("rollup", "target", "sum_epa", "n_epa", "n", league=_WIDE),
    "success_rate_target": Spec("rollup", "target", "sum_succ", "n_succ", "n", league=_WIDE),
    "target_share": Spec("stat", num="target_share", ncol="targets", league=_WIDE),
    "air_yards_share": Spec("stat", num="air_yards_share", ncol="targets", league=_WIDE),
    "wopr": Spec("stat", num="wopr", ncol="targets", league=_WIDE),
    "ngs_time_to_throw": Spec("ngs", num="avg_time_to_throw", ncol="attempts", family="passing"),
    "ngs_separation": Spec("ngs", num="avg_separation", ncol="targets", family="receiving"),
    "ngs_yac_above_expectation": Spec("ngs", num="avg_yac_above_expectation", ncol="receptions",
                                      family="receiving"),
    "ngs_ryoe_per_att": Spec("ngs", num="rush_yards_over_expected_per_att", ncol="rush_attempts",
                             family="rushing"),
}

SPECS.update({
    "vol_qb_pass_att_pg": Spec("volume", num="attempts", ncol="attempts"),
    "vol_qb_pass_yds_pg": Spec("volume", num="passing_yards", ncol="attempts"),
    "vol_qb_pass_td_pg": Spec("volume", num="passing_tds", ncol="attempts"),
    "vol_rb_carries_pg": Spec("volume", num="carries", ncol="carries"),
    "vol_rb_rush_yds_pg": Spec("volume", num="rushing_yards", ncol="carries"),
    "vol_rb_targets_pg": Spec("volume", num="targets", ncol="targets"),
    "vol_rec_targets_pg": Spec("volume", num="targets", ncol="targets"),
    "vol_rec_receptions_pg": Spec("volume", num="receptions", ncol="targets"),
    "vol_rec_rec_yds_pg": Spec("volume", num="receiving_yards", ncol="targets"),
    "vol_rec_air_yds_pg": Spec("volume", num="receiving_air_yards", ncol="targets"),
})

PRIMARY_ROLE = {"QB": "dropback", "RB": "rush", "REC": "target"}
LEAGUE = "LEAGUE"


def catalog_group(position_group, position) -> Optional[str]:
    """QB | RB | REC (WR+TE) from nflverse position data; None for anyone else."""
    pg = str(position_group or position or "").strip().upper()
    if pg == "QB":
        return "QB"
    if pg in ("RB", "FB"):
        return "RB"
    if pg in ("WR", "TE"):
        return "REC"
    return None


def position_group_of(db: Session, gsis_id: str) -> Optional[str]:
    row = db.execute(select(NflversePlayer.position_group, NflversePlayer.position)
                     .where(NflversePlayer.gsis_id == gsis_id)).first()
    return catalog_group(row[0], row[1]) if row else None


def pooled_window(db: Session, season: int, season_type: str, role: str, window: str,
                  n_games_hint: Optional[int] = None) -> dict:
    """{gsis_id: row dict of window sums} over each player's last N role games."""
    st = normalise_season_type(season_type)
    n_games = int(n_games_hint) if n_games_hint else _WINDOW_GAMES[normalise_window(window)]
    params = {"season": int(season), "role": str(role), "n_games": n_games}
    if st != "BOTH":
        params["stype"] = st
    out = {}
    for row in db.execute(_SQL[st == "BOTH"], params).mappings():
        d = dict(row)
        d["group"] = catalog_group(d.pop("position_group"), d.pop("position"))
        out[d.pop("gsis_id")] = d
    return out


def games_completed(db: Session, gsis_id: str, season: int, season_type: str, role: str) -> int:
    st = normalise_season_type(season_type)
    sql = ("SELECT COUNT(*) FROM nflverse_player_game WHERE gsis_id = :g AND season = :s "
           "AND role = :role" + ("" if st == "BOTH" else " AND season_type = :st"))
    params = {"g": gsis_id, "s": int(season), "role": role}
    if st != "BOTH":
        params["st"] = st
    return int(db.execute(text(sql), params).scalar() or 0)


def quartiles(values) -> Optional[tuple]:
    """(p25, p75) with linear interpolation; None for an empty input."""
    vals = sorted(values)
    if not vals:
        return None

    def at(q):
        pos = q * (len(vals) - 1)
        lo, hi = math.floor(pos), math.ceil(pos)
        return vals[lo] + (vals[hi] - vals[lo]) * (pos - lo)
    return at(0.25), at(0.75)


# ------------------------------------------------------------------ cohorts

@dataclass(frozen=True)
class Cohort:
    values: dict  # gsis -> value, only entities at or above the floor (the percentile pool)
    ns: dict  # gsis -> sample n for everyone with a value
    all_values: dict  # gsis -> value, including below-floor entities (subject lookups)
    floor: int
    unit: str
    size: int
    mean: Optional[float]  # pooled mean (rollups) or plain mean (published) over `values`
    subject_included_rule: str = "at_or_above_floor"
    extra: dict = field(default_factory=dict)


_CACHE: TTLCache = TTLCache(maxsize=512, ttl=900)
_LOCK = threading.Lock()


def clear_cohort_cache() -> None:
    with _LOCK:
        _CACHE.clear()


def generation_key(db: Session, season: int) -> tuple:
    """Generations of every partition a cohort depends on; changes on any swap."""
    wanted = {("pbp", str(season)), ("stats", str(season)), ("ngs", "all"), ("ref", "all")}
    rows = db.execute(select(NflverseAsset.dataset, NflverseAsset.partition,
                             NflverseAsset.generation)).all()
    found = {(d, p): g for d, p, g in rows}
    return tuple(int(found.get(k) or 0) for k in sorted(wanted))


def _cached(key, build):
    with _LOCK:
        hit = _CACHE.get(key)
    if hit is not None:
        return hit
    value = build()
    with _LOCK:
        _CACHE[key] = value
    return value


def asset_as_of(db: Session, key: str, season: int) -> Optional[str]:
    """ISO release_updated_at of the partition the metric's value comes from."""
    kind = CATALOG[key].source_kind
    ds, part = {"pbp": ("pbp", str(season)), "published": ("stats", str(season)),
                "ngs": ("ngs", "all"), "ftn": ("ftn", str(season))}[kind]
    ts = db.execute(select(NflverseAsset.release_updated_at).where(
        NflverseAsset.dataset == ds, NflverseAsset.partition == part)).scalar_one_or_none()
    return ts.isoformat() if ts is not None else None


def _pooled_cached(db, season, st, role, window):
    key = ("pool", generation_key(db, season), season, st, window, role)
    return _cached(key, lambda: pooled_window(db, season, st, role, window))


def _stat_rows(db, spec: Spec, season: int, st: str) -> dict:
    """{gsis: (value, n, group)} from the published week-0 rows or NGS season rows."""
    if spec.kind == "stat":
        model, col, ncol = NflversePlayerStat, getattr(NflversePlayerStat, spec.num), \
            getattr(NflversePlayerStat, spec.ncol)
        extra = [model.season == season, model.season_type == st, model.week == 0]
    else:
        model, col, ncol = NflverseNgs, getattr(NflverseNgs, spec.num), getattr(NflverseNgs, spec.ncol)
        extra = [model.season == season, model.season_type == st, model.week == 0,
                 model.family == spec.family]
    q = (select(model.gsis_id, col, ncol, NflversePlayer.position_group, NflversePlayer.position)
         .outerjoin(NflversePlayer, NflversePlayer.gsis_id == model.gsis_id)
         .where(*extra, col.is_not(None)))
    return {g: (float(v), float(n or 0), catalog_group(pg, pos)) for g, v, n, pg, pos in db.execute(q)}


def _empty(floor, unit) -> Cohort:
    return Cohort({}, {}, {}, floor, unit, 0, None)


def _volume_rows(db, spec: Spec, season: int, st: str, window: str) -> dict:
    """Window sums and game counts from weekly appearances, including zero-volume games.

    Column names come exclusively from SPECS. A NULL stat sum remains NULL for unreimported
    partitions; it is never fabricated as zero. Season summary rows (week 0) are excluded.
    """
    model = NflversePlayerStat
    ranked = select(
        model.gsis_id, getattr(model, spec.num).label("stat"),
        getattr(model, spec.ncol).label("opportunities"),
        func.row_number().over(partition_by=model.gsis_id, order_by=model.week.desc()).label("rn"),
    ).where(model.season == int(season), model.season_type == st, model.week > 0).subquery()
    statement = (select(
        ranked.c.gsis_id, func.sum(ranked.c.stat), func.coalesce(func.sum(ranked.c.opportunities), 0),
        func.count(), NflversePlayer.position_group, NflversePlayer.position,
    ).outerjoin(NflversePlayer, NflversePlayer.gsis_id == ranked.c.gsis_id)
        .where(ranked.c.rn <= _WINDOW_GAMES[window])
        .group_by(ranked.c.gsis_id, NflversePlayer.position_group, NflversePlayer.position))
    return {g: (float(total), float(n), int(games), catalog_group(pg, pos))
            for g, total, n, games, pg, pos in db.execute(statement) if total is not None}


def _build(db, key, season, st, window, group) -> Cohort:
    entry, spec = CATALOG[key], SPECS[key]
    floor = floor_for(key, window) or 0
    unit = entry.cohort_unit
    groups = None if group is None else ((spec.league or ()) if group == LEAGUE else (group,))
    if spec.kind == "rollup":
        rows = _pooled_cached(db, season, st, spec.role, window)
        picked = {g: r for g, r in rows.items() if groups is None or r["group"] in groups}
        vals = {g: (r[spec.num] or 0.0) / r[spec.den] for g, r in picked.items() if r[spec.den]}
        ns = {g: float(picked[g][spec.ncol] or 0) for g in vals}
        pool = {g: v for g, v in vals.items() if ns[g] >= floor}
        den = sum(picked[g][spec.den] for g in pool)
        mean = sum(picked[g][spec.num] or 0.0 for g in pool) / den if den else None
        return Cohort(pool, ns, vals, floor, unit, len(pool), mean)
    if spec.kind == "volume":
        if st == "BOTH":
            return _empty(floor, unit)
        rows = _volume_rows(db, spec, season, st, window)
        picked = {g: r for g, r in rows.items() if groups is None or r[3] in groups}
        vals = {g: r[0] / r[2] for g, r in picked.items() if r[2]}
        ns = {g: picked[g][1] for g in vals}
        pool = {g: v for g, v in vals.items() if ns[g] >= floor}
        games = {g: picked[g][2] for g in vals}
        den = sum(games[g] for g in pool)
        mean = sum(picked[g][0] for g in pool) / den if den else None
        return Cohort(pool, ns, vals, floor, unit, len(pool), mean, extra={"games": games})
    if window != "season" or st == "BOTH" or (spec.kind == "ngs" and st != "REG"):
        return _empty(floor, unit)
    rows = _stat_rows(db, spec, season, st)
    picked = {g: r for g, r in rows.items() if groups is None or r[2] in groups}
    vals = {g: r[0] for g, r in picked.items()}
    ns = {g: r[1] for g, r in picked.items()}
    pool = {g: v for g, v in vals.items() if ns[g] >= floor}
    mean = sum(pool.values()) / len(pool) if pool else None
    return Cohort(pool, ns, vals, floor, unit, len(pool), mean)


def cohort_for(db: Session, key: str, season: int, season_type: str, window: str,
               position_group: Optional[str]) -> Cohort:
    """Cohort for one metric: position_group is QB|RB|REC, LEAGUE (the metric's wider group) or None."""
    st = normalise_season_type(season_type)
    window = normalise_window(window)
    ck = ("cohort", generation_key(db, season), int(season), st, window, key, position_group)
    return _cached(ck, lambda: _build(db, key, int(season), st, window, position_group))


def game_series(db: Session, gsis_id: str, season: int, season_type: str, role: str) -> list:
    """Per-game rollup rows [(game_date, opp, sums dict)] in (game_date, game_id) order."""
    st = normalise_season_type(season_type)
    sql = ("SELECT game_date, opp, " + ", ".join(_COLS) + " FROM nflverse_player_game "
           "WHERE gsis_id = :g AND season = :s AND role = :role"
           + ("" if st == "BOTH" else " AND season_type = :st") + " ORDER BY game_date, game_id")
    params = {"g": gsis_id, "s": int(season), "role": role}
    if st != "BOTH":
        params["st"] = st
    return [dict(r) for r in db.execute(text(sql), params).mappings()]


def seasons_with_data(db: Session, gsis_id: str) -> list:
    rows = db.execute(text("SELECT DISTINCT season FROM nflverse_player_game WHERE gsis_id = :g "
                           "ORDER BY season DESC"), {"g": gsis_id}).all()
    return [int(r[0]) for r in rows]
