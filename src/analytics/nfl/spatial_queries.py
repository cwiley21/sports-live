"""Spatial / charting read queries over nflverse_plays (phase 22, plans 06-08).

build_pass_rush: dropback splits by rusher count (FTN n_pass_rushers) for a defense, an offense
or a QB, plus the league baseline. Aggregates only: no row, play id or FTN field ever leaves
this module (D-09). Seasons before FTN coverage (2022) land entirely in not_charted with None
rates, never zeros. In those seasons the three rusher-count buckets carry None counts (not
0) and only not_charted holds dropbacks; the sum-to-total rule treats None as not charted.
"""
from __future__ import annotations

from typing import Optional

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from src.analytics.nfl.windows import normalise_season_type
from src.models import NflverseAsset

FIRST_FTN_SEASON = 2022

# Below this many matched FTN plays the charting aggregates are suppressed: an average or a hash
# count over one to four plays would effectively republish those plays' FTN values.
MIN_FTN_PLAYS = 5

BUCKETS = (("3_or_fewer", "3 or fewer rushers"), ("4", "4 rushers"),
           ("5_plus", "5 or more rushers"), ("not_charted", "Not charted"))

# The single bucket definition. NULL or out-of-range n_pass_rushers (or no FTN row) is not_charted.
_BUCKET_CASE = ("CASE WHEN f.n_pass_rushers BETWEEN 0 AND 3 THEN '3_or_fewer' "
                "WHEN f.n_pass_rushers = 4 THEN '4' "
                "WHEN f.n_pass_rushers BETWEEN 5 AND 11 THEN '5_plus' "
                "ELSE 'not_charted' END")

# Same play universe as src/nflverse/rollup.py (_COMPLETED + pass/run + non two-point), so the
# totals tie to nflverse_team_game.dropbacks. Dropback = qb_dropback = 1.
_BASE = ("FROM nflverse_plays p "
         "JOIN nflverse_games g ON g.game_id = p.game_id AND g.home_score IS NOT NULL ")
_FROM = (_BASE +
         "LEFT JOIN nflverse_ftn_plays f ON f.game_id = p.game_id AND f.play_id = p.play_id "
         "LEFT JOIN nflverse_participation pa ON pa.nflverse_game_id = p.game_id AND pa.play_id = p.play_id ")
_WHERE = ("p.play_type IN ('pass', 'run') AND COALESCE(p.two_point_attempt, 0) = 0 "
          "AND p.qb_dropback = 1")

# kind -> plays column holding the subject key. QB uses `id` like the rollup dropback role, so a
# scramble (passer_player_id is NULL there) is still credited to the QB.
_SUBJECT_COL = {"defense": "p.defteam", "offense": "p.posteam", "qb": "p.id"}

SOURCE_NOTE = ("was_pressure comes from NGS through 2022 and from FTN from 2023; do not compare "
               "pressure rates across 2022 and 2023.")


def _grouped(db: Session, season: int, st: str, kind: Optional[str], key: Optional[str]) -> dict:
    where = f"p.season = :season AND {_WHERE}"
    params: dict = {"season": int(season)}
    if st != "BOTH":
        where += " AND p.season_type = :st"
        params["st"] = st
    if kind is not None:
        where += f" AND {_SUBJECT_COL[kind]} = :key"
        params["key"] = key
    sql = (f"SELECT {_BUCKET_CASE} AS bucket, COUNT(*) AS dropbacks, "
           "COALESCE(SUM(CASE WHEN p.pass_attempt = 1 AND COALESCE(p.sack, 0) = 0 THEN 1 ELSE 0 END), 0) AS attempts, "
           "COALESCE(SUM(CASE WHEN p.complete_pass = 1 THEN 1 ELSE 0 END), 0) AS completions, "
           "COALESCE(SUM(p.epa), 0.0) AS epa_sum, COUNT(p.epa) AS n_epa, "
           "COALESCE(SUM(CASE WHEN pa.was_pressure = 1 THEN 1 ELSE 0 END), 0) AS pressure_dropbacks, "
           "COUNT(pa.was_pressure) AS pressure_n "
           f"{_FROM} WHERE {where} GROUP BY 1")
    return {r["bucket"]: dict(r) for r in db.execute(text(sql), params).mappings()}


def _has_participation(db: Session, season: int) -> bool:
    return db.execute(text("SELECT 1 FROM nflverse_participation WHERE season = :s LIMIT 1"),
                      {"s": int(season)}).first() is not None


def _is_charted(grouped: dict) -> bool:
    """True when any dropback landed in a charted (rusher-count) bucket."""
    return any(grouped.get(k) and int(grouped[k]["dropbacks"]) > 0 for k in ("3_or_fewer", "4", "5_plus"))


def _bucket_list(grouped: dict, with_pressure: bool, charted: bool = True) -> tuple[list[dict], dict]:
    """Bucket rows plus totals.

    charted=False (the season has no FTN rusher counts, i.e. before 2022): the three rusher-count
    buckets are not charted at all, so every count is None (not 0) and they are left out of the totals;
    not_charted holds every dropback. In a charted season an empty bucket is a real 0.
    """
    out, tot = [], {"dropbacks": 0, "attempts": 0, "completions": 0, "epa_sum": 0.0, "_n_epa": 0}
    for key, label in BUCKETS:
        g = grouped.get(key)
        if not charted and key != "not_charted":
            out.append({"key": key, "label": label, "dropbacks": None, "attempts": None,
                        "completions": None, "epa_sum": None, "epa_per_dropback": None,
                        "pressure_dropbacks": None, "pressure_n": None})
            continue
        d = int(g["dropbacks"]) if g else 0
        n_epa = int(g["n_epa"]) if g else 0
        epa_sum = float(g["epa_sum"]) if g else 0.0
        out.append({
            "key": key, "label": label, "dropbacks": d,
            "attempts": int(g["attempts"]) if g else 0,
            "completions": int(g["completions"]) if g else 0,
            "epa_sum": epa_sum,
            "epa_per_dropback": (epa_sum / n_epa) if n_epa else None,
            "pressure_dropbacks": (int(g["pressure_dropbacks"]) if g else 0) if with_pressure else None,
            "pressure_n": (int(g["pressure_n"]) if g else 0) if with_pressure else None,
        })
        tot["dropbacks"] += d
        tot["attempts"] += out[-1]["attempts"]
        tot["completions"] += out[-1]["completions"]
        tot["epa_sum"] += epa_sum
        tot["_n_epa"] += n_epa
    return out, tot


def _totals(tot: dict) -> dict:
    return {"dropbacks": tot["dropbacks"], "attempts": tot["attempts"],
            "completions": tot["completions"], "epa_sum": tot["epa_sum"]}


def _asset_as_of(db: Session, datasets: tuple, season: int) -> Optional[str]:
    """Latest release_updated_at of the active assets for these datasets in the bare season partition
    (NflverseAsset is keyed (dataset, partition) with partition = str(season); same field as
    queries.asset_as_of)."""
    ts = db.execute(select(func.max(NflverseAsset.release_updated_at)).where(
        NflverseAsset.dataset.in_(datasets), NflverseAsset.partition == str(season),
        NflverseAsset.state == "active")).scalar()
    return ts.isoformat() if ts is not None else None


def _source_as_of(db: Session, season: int) -> Optional[str]:
    return _asset_as_of(db, ("pbp", "ftn", "participation"), season)


def subject_seasons(db: Session, kind: str, key: str) -> list[int]:
    sql = (f"SELECT DISTINCT p.season {_BASE} "
           f"WHERE {_WHERE} AND {_SUBJECT_COL[kind]} = :key ORDER BY p.season DESC")
    return [r[0] for r in db.execute(text(sql), {"key": key})]


def build_pass_rush(db: Session, kind: str, key: str, season: Optional[int],
                    season_type: str = "REG", display_key: Optional[str] = None) -> Optional[dict]:
    """Dropback split by rusher count for a subject plus the league baseline. None when unknown."""
    if kind not in _SUBJECT_COL:
        raise ValueError(f"kind must be one of {sorted(_SUBJECT_COL)}")
    st = normalise_season_type(season_type)
    seasons = subject_seasons(db, kind, key)
    if not seasons:
        return None
    season = int(season) if season is not None else seasons[0]
    with_pressure = _has_participation(db, season)
    league_grouped = _grouped(db, season, st, None, None)
    # A season is charted when the league has FTN rusher counts in it; the subject buckets follow suit.
    season_charted = _is_charted(league_grouped)
    buckets, tot = _bucket_list(_grouped(db, season, st, kind, key), with_pressure, season_charted)
    league, ltot = _bucket_list(league_grouped, with_pressure, season_charted)
    charted = season_charted
    c_where = f"p.season = :season AND {_WHERE} AND {_SUBJECT_COL[kind]} = :key"
    c_params: dict = {"season": int(season), "key": key}
    if st != "BOTH":
        c_where += " AND p.season_type = :st"
        c_params["st"] = st
    charting, ftn_matched = _charting(db, c_where, c_params, "")
    attribution = {
        "nflverse": True,
        "ftn": bool(charted or (with_pressure and season >= 2023) or ftn_matched),
        "ngs": bool(with_pressure and season <= 2022),
        "source_as_of": _source_as_of(db, season),
    }
    return {
        "subject": {"kind": kind, "key": display_key or key},
        "season": season, "season_type": st, "seasons": seasons,
        # Same convention as throw-zones/run-gaps: an explicit season the subject never played
        # reports available=False rather than an all-zero 200.
        "available": season in seasons, "last_completed_season": _last_completed(db),
        "buckets": buckets, "total": _totals(tot),
        "league": league, "league_total": _totals(ltot),
        "source_note": SOURCE_NOTE if with_pressure else None,
        "charting": charting,
        "attribution": attribution,
    }


# ---------------------------------------------------------------------------------------------
# Plan 22-07: throw-zone grid, run-gap buckets, route tree (DATA-04, DATA-02 consumer).
# Same play universe as the rollup (completed games, pass/run, non two-point). Aggregates only.
# ---------------------------------------------------------------------------------------------

LANES = (("left", "Left"), ("middle", "Middle"), ("right", "Right"), ("not_recorded", "Not recorded"))
DEPTHS = (("behind_los", "Behind LOS"), ("short", "Short"), ("intermediate", "Intermediate"),
          ("deep", "Deep"), ("not_recorded", "Not recorded"))

# kind -> plays column. Throw attempts credit the passer (sacks excluded, so scrambles never count).
_THROW_COL = {"qb": "p.passer_player_id", "receiver": "p.receiver_player_id",
              "offense": "p.posteam", "defense": "p.defteam"}
_GAP_COL = {"rusher": "p.rusher_player_id", "offense": "p.posteam", "defense": "p.defteam"}

_UNIVERSE = "p.play_type IN ('pass', 'run') AND COALESCE(p.two_point_attempt, 0) = 0"
_ATTEMPT = "p.pass_attempt = 1 AND COALESCE(p.sack, 0) = 0"

# Unexpected spellings fall into not_recorded rather than raising.
_LANE_CASE = ("CASE WHEN p.pass_location IN ('left', 'middle', 'right') THEN p.pass_location "
              "ELSE 'not_recorded' END")
# Half-open air_yards bands (D-7). NULL air_yards is not_recorded; the pass-length column is never used.
_DEPTH_CASE = ("CASE WHEN p.air_yards IS NULL THEN 'not_recorded' "
               "WHEN p.air_yards < 0 THEN 'behind_los' "
               "WHEN p.air_yards < 10 THEN 'short' "
               "WHEN p.air_yards < 20 THEN 'intermediate' "
               "ELSE 'deep' END")

GAP_BUCKETS = (
    ("left_end", "Left end", "left", "end"), ("left_tackle", "Left tackle", "left", "tackle"),
    ("left_guard", "Left guard", "left", "guard"), ("middle", "Middle (no gap)", "middle", None),
    ("right_guard", "Right guard", "right", "guard"), ("right_tackle", "Right tackle", "right", "tackle"),
    ("right_end", "Right end", "right", "end"),
    ("left_unknown_gap", "Left (gap not recorded)", "left", None),
    ("right_unknown_gap", "Right (gap not recorded)", "right", None),
    ("not_recorded", "Not recorded", None, None),
)
_GAP_CASE = ("CASE WHEN p.run_location = 'middle' THEN 'middle' "
             "WHEN p.run_location IN ('left', 'right') AND p.run_gap IN ('end', 'guard', 'tackle') "
             "THEN p.run_location || '_' || p.run_gap "
             "WHEN p.run_location IN ('left', 'right') THEN p.run_location || '_unknown_gap' "
             "ELSE 'not_recorded' END")


def _scope(season: int, st: str, col: Optional[str], key: Optional[str]) -> tuple[str, dict]:
    """Shared play filter: season, season type and optional subject column (bound parameters only)."""
    where = f"p.season = :season AND {_UNIVERSE}"
    params: dict = {"season": int(season)}
    if st != "BOTH":
        where += " AND p.season_type = :st"
        params["st"] = st
    if col is not None:
        where += f" AND {col} = :key"
        params["key"] = key
    return where, params


def _subject_seasons_for(db: Session, cond: str, col: str, key: str) -> list[int]:
    sql = (f"SELECT DISTINCT p.season {_BASE} WHERE {_UNIVERSE} AND {cond} AND {col} = :key "
           "ORDER BY p.season DESC")
    return [r[0] for r in db.execute(text(sql), {"key": key})]


def _last_completed(db: Session) -> Optional[int]:
    """Latest season in which every nflverse_games row has a home_score (a partial season never counts)."""
    return db.execute(text(
        "SELECT MAX(season) FROM (SELECT season FROM nflverse_games GROUP BY season "
        "HAVING COUNT(*) = COUNT(home_score)) c")).scalar()


def _season_progress(db: Session, season: int) -> tuple[int, int]:
    """(scored_games, total_games) for the season from nflverse_games."""
    r = db.execute(text("SELECT COUNT(home_score), COUNT(*) FROM nflverse_games WHERE season = :s"),
                   {"s": int(season)}).one()
    return int(r[0]), int(r[1])


def _progress_fields(db: Session, season: int) -> dict:
    scored, total = _season_progress(db, season)
    return {"season_in_progress": total > 0 and scored < total,
            "season_games_scored": scored if total > 0 else None}


def _most_common_hash(l, m, r) -> tuple[Optional[str], bool]:
    """(hash, tied). Highest count wins; any tie for the top gives ('M', True); all zero/None gives (None, False)."""
    counts = {"L": l or 0, "M": m or 0, "R": r or 0}
    top = max(counts.values())
    if top == 0:
        return None, False
    leaders = [k for k, v in counts.items() if v == top]
    return (leaders[0], False) if len(leaders) == 1 else ("M", True)


def _charting(db: Session, where: str, params: dict, extra: str) -> tuple[dict, bool]:
    """Subject-only aggregate of FTN hash/box. Returns (charting dict, charting shown).

    SUM/AVG/COUNT only: no FTN row or per-play value is ever returned (licence isolation).
    starting_hash '0' and NULL match no CASE branch, so they are never counted. With fewer than
    MIN_FTN_PLAYS matched FTN plays everything is suppressed (counts and box_avg None, box_n 0,
    no most common hash, hash_tied False) and the second value is False.
    """
    sql = ("SELECT COALESCE(SUM(CASE WHEN f.starting_hash = 'L' THEN 1 ELSE 0 END), 0) AS hl, "
           "COALESCE(SUM(CASE WHEN f.starting_hash = 'M' THEN 1 ELSE 0 END), 0) AS hm, "
           "COALESCE(SUM(CASE WHEN f.starting_hash = 'R' THEN 1 ELSE 0 END), 0) AS hr, "
           "AVG(f.n_defense_box) AS box_avg, COUNT(f.n_defense_box) AS box_n, "
           "COUNT(*) AS ftn_matched "
           f"{_BASE} JOIN nflverse_ftn_plays f ON f.game_id = p.game_id AND f.play_id = p.play_id "
           f"WHERE {where} {extra}")
    r = db.execute(text(sql), params).mappings().one()
    matched = int(r["ftn_matched"]) >= MIN_FTN_PLAYS
    box_n = int(r["box_n"]) if matched else 0
    if not matched:
        hl = hm = hr = None
    else:
        hl, hm, hr = int(r["hl"]), int(r["hm"]), int(r["hr"])
    best, tied = _most_common_hash(hl, hm, hr)
    return ({"hash_l": hl, "hash_m": hm, "hash_r": hr, "most_common_hash": best, "hash_tied": tied,
             "box_avg": float(r["box_avg"]) if box_n and r["box_avg"] is not None else None,
             "box_n": box_n}, matched)


def _rate(num: float, n: int) -> Optional[float]:
    return (num / n) if n else None


def _throw_grouped(db: Session, season: int, st: str, col: Optional[str], key: Optional[str]) -> dict:
    where, params = _scope(season, st, col, key)
    sql = (f"SELECT {_LANE_CASE} AS lane, {_DEPTH_CASE} AS depth, COUNT(*) AS attempts, "
           "COALESCE(SUM(CASE WHEN p.complete_pass = 1 THEN 1 ELSE 0 END), 0) AS completions, "
           "COALESCE(SUM(p.epa), 0.0) AS epa_sum, COUNT(p.epa) AS n_epa "
           f"{_BASE} WHERE {where} AND {_ATTEMPT} GROUP BY 1, 2")
    return {(r["lane"], r["depth"]): dict(r) for r in db.execute(text(sql), params).mappings()}


def _cells(grouped: dict) -> tuple[list[dict], dict]:
    cells, tot = [], {"attempts": 0, "completions": 0, "epa_sum": 0.0}
    for lane, lane_label in LANES:
        for depth, depth_label in DEPTHS:
            g = grouped.get((lane, depth))
            n = int(g["attempts"]) if g else 0
            comp = int(g["completions"]) if g else 0
            epa = float(g["epa_sum"]) if g else 0.0
            n_epa = int(g["n_epa"]) if g else 0
            cells.append({"lane": lane, "depth": depth, "lane_label": lane_label,
                          "depth_label": depth_label, "attempts": n, "completions": comp,
                          "completion_pct": _rate(comp, n), "epa_sum": epa,
                          "epa_per_attempt": _rate(epa, n_epa)})
            tot["attempts"] += n
            tot["completions"] += comp
            tot["epa_sum"] += epa
    return cells, tot


def _attribution_pbp(db: Session, season: int) -> dict:
    return {"nflverse": True, "ftn": False, "ngs": False,
            "source_as_of": _asset_as_of(db, ("pbp",), season)}


def build_throw_zones(db: Session, kind: str, key: str, season: Optional[int],
                      season_type: str = "REG", display_key: Optional[str] = None) -> Optional[dict]:
    """Lane x depth grid of attempts/completions/EPA for a subject plus the league. None if unknown."""
    if kind not in _THROW_COL:
        raise ValueError(f"kind must be one of {sorted(_THROW_COL)}")
    col = _THROW_COL[kind]
    st = normalise_season_type(season_type)
    seasons = _subject_seasons_for(db, _ATTEMPT, col, key)
    if not seasons:
        return None
    season = int(season) if season is not None else seasons[0]
    cells, tot = _cells(_throw_grouped(db, season, st, col, key))
    league, ltot = _cells(_throw_grouped(db, season, st, None, None))
    return {
        "subject": {"kind": kind, "key": display_key or key},
        "season": season, "season_type": st, "seasons": seasons,
        "available": season in seasons and ltot["attempts"] > 0, "last_completed_season": _last_completed(db),
        "cells": cells, "total": tot, "league": league, "league_total": ltot,
        **_progress_fields(db, season),
        "attribution": _attribution_pbp(db, season),
    }


def _gap_grouped(db: Session, season: int, st: str, col: Optional[str], key: Optional[str]) -> dict:
    where, params = _scope(season, st, col, key)
    sql = (f"SELECT {_GAP_CASE} AS bucket, COUNT(*) AS carries, "
           "COALESCE(SUM(p.yards_gained), 0.0) AS yards, COUNT(p.yards_gained) AS n_yards, "
           "COALESCE(SUM(p.success), 0) AS success_sum, COUNT(p.success) AS success_n "
           f"{_BASE} WHERE {where} AND p.rush_attempt = 1 GROUP BY 1")
    return {r["bucket"]: dict(r) for r in db.execute(text(sql), params).mappings()}


def _gap_list(grouped: dict) -> tuple[list[dict], dict]:
    out, tot = [], {"carries": 0, "yards": 0.0}
    for key, label, location, gap in GAP_BUCKETS:
        g = grouped.get(key)
        n = int(g["carries"]) if g else 0
        yards = float(g["yards"]) if g else 0.0
        n_yards = int(g["n_yards"]) if g else 0
        s_n = int(g["success_n"]) if g else 0
        s_sum = float(g["success_sum"]) if g else 0.0
        out.append({"key": key, "label": label, "location": location, "gap": gap, "carries": n,
                    "yards": yards, "ypc": _rate(yards, n_yards), "success_n": s_n,
                    "success_pct": _rate(s_sum, s_n)})
        tot["carries"] += n
        tot["yards"] += yards
    return out, tot


def build_run_gaps(db: Session, kind: str, key: str, season: Optional[int],
                   season_type: str = "REG", display_key: Optional[str] = None) -> Optional[dict]:
    """Carries, YPC and success rate per run location/gap bucket plus the league. None if unknown."""
    if kind not in _GAP_COL:
        raise ValueError(f"kind must be one of {sorted(_GAP_COL)}")
    col = _GAP_COL[kind]
    st = normalise_season_type(season_type)
    seasons = _subject_seasons_for(db, "p.rush_attempt = 1", col, key)
    if not seasons:
        return None
    season = int(season) if season is not None else seasons[0]
    buckets, tot = _gap_list(_gap_grouped(db, season, st, col, key))
    league, ltot = _gap_list(_gap_grouped(db, season, st, None, None))
    where, params = _scope(season, st, col, key)
    charting, matched = _charting(db, where, params, "AND p.rush_attempt = 1")
    attribution = _attribution_pbp(db, season)
    attribution["ftn"] = matched
    return {
        "subject": {"kind": kind, "key": display_key or key},
        "season": season, "season_type": st, "seasons": seasons,
        "available": season in seasons and ltot["carries"] > 0, "last_completed_season": _last_completed(db),
        "buckets": buckets, "total": tot, "league": league, "league_total": ltot,
        **_progress_fields(db, season), "charting": charting,
        "attribution": attribution,
    }


ROUTE_NOTE = ("One route label per play, for the targeted receiver only. Route labels come from NGS "
              "through 2022 and FTN from 2023; do not compare across. The current season's labels "
              "arrive after it ends.")


def build_routes(db: Session, gsis: str, season: Optional[int], season_type: str = "REG",
                 display_key: Optional[str] = None) -> Optional[dict]:
    """Targets, catches and EPA per route label for a receiver. None if the receiver has no targets."""
    st = normalise_season_type(season_type)
    seasons = _subject_seasons_for(db, "p.pass_attempt = 1", "p.receiver_player_id", gsis)
    if not seasons:
        return None
    season = int(season) if season is not None else seasons[0]
    last = db.execute(text("SELECT MAX(season) FROM nflverse_participation")).scalar()
    available = _has_participation(db, season)
    out = {"subject": {"kind": "receiver", "key": display_key or gsis}, "season": season,
           "season_type": st, "seasons": seasons, "available": available,
           "last_completed_season": last, "routes": [], "total": None,
           "source_note": ROUTE_NOTE,
           "attribution": {"nflverse": True, "ftn": bool(available and season >= 2023),
                           "ngs": bool(available and season <= 2022),
                           "source_as_of": _source_as_of(db, season)}}
    if not available:
        return out
    where, params = _scope(season, st, "p.receiver_player_id", gsis)
    sql = ("SELECT COALESCE(pa.route, 'unknown') AS route, COUNT(*) AS targets, "
           "COALESCE(SUM(CASE WHEN p.complete_pass = 1 THEN 1 ELSE 0 END), 0) AS catches, "
           "COALESCE(SUM(p.epa), 0.0) AS epa_sum, COUNT(p.epa) AS n_epa "
           f"{_BASE} LEFT JOIN nflverse_participation pa ON pa.nflverse_game_id = p.game_id "
           "AND pa.play_id = p.play_id "
           f"WHERE {where} AND p.pass_attempt = 1 GROUP BY 1 ORDER BY targets DESC, route")
    tot = {"targets": 0, "catches": 0, "epa_sum": 0.0}
    for r in db.execute(text(sql), params).mappings():
        out["routes"].append({"route": r["route"], "targets": int(r["targets"]),
                              "catches": int(r["catches"]), "epa_sum": float(r["epa_sum"]),
                              "epa_per_target": _rate(float(r["epa_sum"]), int(r["n_epa"]))})
        tot["targets"] += int(r["targets"])
        tot["catches"] += int(r["catches"])
        tot["epa_sum"] += float(r["epa_sum"])
    out["total"] = tot
    return out


# ---------------------------------------------------------------------------------------------
# Phase 25.1 (COV-01): coverage x rusher-bucket cells. Coverage, man/zone flag and the rusher count
# all come from nflverse_participation. Aggregates only: the three pa.* names appear in the SELECT
# list as GROUP BY keys next to COUNT/SUM (owner approved, D-8).
# ---------------------------------------------------------------------------------------------

# Same ranges as the phase 23 bucket, re-pointed at the participation rusher count.
_COV_BUCKET_CASE = _BUCKET_CASE.replace("f.n_pass_rushers", "pa.number_of_pass_rushers")
COVERAGE_SOURCE_NOTE = ("Compare 2022 and 2023 with care: the nflverse source changes from NGS to FTN "
                        "at that boundary.")
_MAN_ZONE = {"MAN_COVERAGE": "man", "ZONE_COVERAGE": "zone"}
_CHARTED_BUCKETS = ("3_or_fewer", "4", "5_plus")


def _cov_key(raw: str) -> str:
    return str(raw).lower().replace("_", "-")


def _cov_label(raw: str) -> str:
    s = str(raw)
    if s.upper().startswith("COVER_") and s[6:].isdigit():
        return f"Cover {s[6:]}"
    if s.upper() == "2_MAN":
        return "2-Man"
    return s.replace("_", " ").title()


def _coverage_seasons(db: Session) -> list[int]:
    """Seasons with at least one labelled participation row, newest first."""
    return [r[0] for r in db.execute(text(
        "SELECT season, COUNT(*) AS n FROM nflverse_participation "
        "WHERE defense_coverage_type IS NOT NULL GROUP BY season ORDER BY season DESC"))]


def _season_clause(seasons: list[int]) -> str:
    """p.season IN (...) from int()-cast database values (never request text)."""
    return "p.season IN (" + ", ".join(str(int(s)) for s in seasons) + ")"


def _coverage_grouped(db: Session, seasons: list[int], st: str, kind: Optional[str],
                      key: Optional[str]) -> list[dict]:
    where = f"{_season_clause(seasons)} AND {_WHERE}"
    params: dict = {}
    if st != "BOTH":
        where += " AND p.season_type = :st"
        params["st"] = st
    if kind is not None:
        where += f" AND {_SUBJECT_COL[kind]} = :key"
        params["key"] = key
    sql = (f"SELECT pa.defense_coverage_type AS coverage, pa.defense_man_zone_type AS man_zone, "
           f"{_COV_BUCKET_CASE} AS bucket, COUNT(*) AS dropbacks, "
           "COALESCE(SUM(CASE WHEN p.pass_attempt = 1 AND COALESCE(p.sack, 0) = 0 THEN 1 ELSE 0 END), 0) AS attempts, "
           "COALESCE(SUM(CASE WHEN p.complete_pass = 1 THEN 1 ELSE 0 END), 0) AS completions, "
           "COALESCE(SUM(CASE WHEN p.sack = 1 THEN 1 ELSE 0 END), 0) AS sacks, "
           "COALESCE(SUM(CASE WHEN p.interception = 1 THEN 1 ELSE 0 END), 0) AS interceptions, "
           "COALESCE(SUM(p.epa), 0.0) AS epa_sum, COUNT(p.epa) AS n_epa "
           f"{_FROM} WHERE {where} GROUP BY 1, 2, 3")
    return [dict(r) for r in db.execute(text(sql), params).mappings()]


_CELL_FIELDS = ("dropbacks", "attempts", "completions", "sacks", "interceptions")


def _empty_cell() -> dict:
    return {**{f: 0 for f in _CELL_FIELDS}, "epa_sum": 0.0, "n_epa": 0}


def _add(cell: dict, row: dict) -> None:
    for f in _CELL_FIELDS:
        cell[f] += int(row[f])
    cell["epa_sum"] += float(row["epa_sum"])
    cell["n_epa"] += int(row["n_epa"])


def _shape_coverages(rows: list[dict], only: Optional[set] = None) -> tuple[dict, dict, dict]:
    """Fold (coverage, man_zone, bucket) rows into (coverages by key, unlabelled cell, total cell).

    NULL coverage (a participation row without a label, or no participation row) goes to the
    unlabelled cell and the total only. `only` restricts labelled coverages to those keys (league).
    """
    cov: dict = {}
    unlabelled, total = _empty_cell(), _empty_cell()
    for r in rows:
        _add(total, r)
        raw = r["coverage"]
        if raw is None:
            _add(unlabelled, r)
            continue
        k = _cov_key(raw)
        if only is not None and k not in only:
            continue
        c = cov.setdefault(k, {"key": k, "label": _cov_label(raw), "cells": {}, "man": 0, "zone": 0,
                               "all": _empty_cell()})
        _add(c["all"], r)
        _add(c["cells"].setdefault(r["bucket"], _empty_cell()), r)
        flag = _MAN_ZONE.get(r["man_zone"])
        if flag:
            c[flag] += int(r["dropbacks"])
    return cov, unlabelled, total


def _bucket_cells(c: dict) -> list[dict]:
    """Four bucket entries. Real zeros only when the coverage has charted rows, else None counts."""
    charted = any(c["cells"].get(k, {"dropbacks": 0})["dropbacks"] > 0 for k in _CHARTED_BUCKETS)
    out = []
    for key, label in BUCKETS:
        g = c["cells"].get(key)
        if not charted and key != "not_charted":
            out.append({"key": key, "label": label, "dropbacks": None, "attempts": None,
                        "completions": None, "sacks": None, "interceptions": None,
                        "epa_sum": None, "epa_per_dropback": None})
            continue
        g = g or _empty_cell()
        out.append({"key": key, "label": label, **{f: g[f] for f in _CELL_FIELDS},
                    "epa_sum": g["epa_sum"],
                    "epa_per_dropback": _rate(g["epa_sum"], g["n_epa"])})
    return out


def _coverage_items(subject_rows: list[dict], league_rows: list[dict]) -> tuple[list[dict], dict, dict, dict]:
    cov, unlabelled, total = _shape_coverages(subject_rows)
    lcov, _, ltotal = _shape_coverages(league_rows, set(cov))
    labelled = sum(c["all"]["dropbacks"] for c in cov.values())
    items = []
    for k, c in cov.items():
        buckets = _bucket_cells(c)
        by = {b["key"]: b for b in buckets}
        charted = sum(by[x]["dropbacks"] or 0 for x in _CHARTED_BUCKETS)
        man, zone = c["man"], c["zone"]
        a = c["all"]
        items.append({
            "key": k, "label": c["label"],
            "man_zone": "man" if man > zone else "zone" if zone > man else None,
            "man_dropbacks": man, "zone_dropbacks": zone,
            "dropbacks": a["dropbacks"], "usage_share": _rate(a["dropbacks"], labelled),
            "attempts": a["attempts"], "completions": a["completions"], "sacks": a["sacks"],
            "interceptions": a["interceptions"], "epa_sum": a["epa_sum"],
            "epa_per_dropback": _rate(a["epa_sum"], a["n_epa"]),
            "not_charted": by["not_charted"]["dropbacks"], "charted_dropbacks": charted,
            "buckets": buckets,
            "league_buckets": _bucket_cells(lcov[k]) if k in lcov else _bucket_cells(
                {"cells": {}, "man": 0, "zone": 0, "all": _empty_cell()}),
        })
    items.sort(key=lambda i: (-i["dropbacks"], i["key"]))
    return items, unlabelled, total, ltotal


def _cov_totals(cell: dict) -> dict:
    return {f: cell[f] for f in _CELL_FIELDS} | {"epa_sum": cell["epa_sum"]}


def build_coverage_pass_rush(db: Session, kind: str, key: str, season: Optional[int],
                             scope: str = "season", season_type: str = "REG",
                             display_key: Optional[str] = None) -> Optional[dict]:
    """Coverage x rusher-bucket cells for a subject plus league cells for the same coverages.

    scope "total" pools every season with coverage labels; scope "season" serves one season and
    falls back to the newest labelled season when the request is newer. None for an unknown subject.
    """
    if kind not in _SUBJECT_COL:
        raise ValueError(f"kind must be one of {sorted(_SUBJECT_COL)}")
    if scope not in ("season", "total"):
        raise ValueError("scope must be 'season' or 'total'")
    st = normalise_season_type(season_type)
    subj_seasons = subject_seasons(db, kind, key)
    if not subj_seasons:
        return None
    cov_seasons = _coverage_seasons(db)
    newest = cov_seasons[0] if cov_seasons else None
    fell_back, requested, season_range = False, None, None
    if scope == "total":
        scope_seasons = list(cov_seasons) or [subj_seasons[0]]
        served = scope_seasons[0]
        season_range = {"from": scope_seasons[-1], "to": scope_seasons[0]} if cov_seasons else None
        labels_charted = bool(cov_seasons)
    else:
        requested = int(season) if season is not None else None
        if requested is None:
            served = newest if newest is not None else subj_seasons[0]
        elif newest is not None and requested > newest:
            served, fell_back = newest, True
        else:
            served = requested
        scope_seasons = [served]
        labels_charted = served in cov_seasons
    subject_rows = _coverage_grouped(db, scope_seasons, st, kind, key)
    league_rows = _coverage_grouped(db, scope_seasons, st, None, None)
    if labels_charted:
        items, unlabelled, total, ltotal = _coverage_items(subject_rows, league_rows)
    else:
        items = []
        _, unlabelled, total = _shape_coverages(subject_rows)
        _, _, ltotal = _shape_coverages(league_rows)
        unlabelled = _empty_cell() | {"dropbacks": total["dropbacks"]}
    c_where = f"{_season_clause(scope_seasons)} AND {_WHERE} AND {_SUBJECT_COL[kind]} = :key"
    c_params: dict = {"key": key}
    if st != "BOTH":
        c_where += " AND p.season_type = :st"
        c_params["st"] = st
    charting, matched = _charting(db, c_where, c_params, "")
    return {
        "subject": {"kind": kind, "key": display_key or key},
        "season": served, "requested_season": requested, "fell_back": fell_back,
        "scope": scope, "season_range": season_range, "season_type": st,
        "seasons": [s for s in subj_seasons if s in cov_seasons],
        "coverage_seasons": cov_seasons, "last_coverage_season": newest,
        "last_completed_season": _last_completed(db),
        "labels_charted": labels_charted,
        "available": bool(labels_charted and total["dropbacks"] > 0),
        "coverages": items, "unlabelled_dropbacks": unlabelled["dropbacks"],
        "total": _cov_totals(total), "league_total": _cov_totals(ltotal),
        "source_note": (COVERAGE_SOURCE_NOTE if scope == "total" or served in (2022, 2023) else None),
        "charting": charting,
        "attribution": {"nflverse": True,
                        "ngs": any(s <= 2022 for s in scope_seasons) and labels_charted,
                        "ftn": bool(any(s >= 2023 for s in scope_seasons) or matched),
                        "source_as_of": _source_as_of(db, served)},
    }
