"""Per-game rollups rebuilt per season from nflverse_plays (plan 12-08).

Player rows carry one role each: dropback (QB credit, `qb_epa`), rush and target (`epa`). Team
rows carry side `off` (as posteam) and `def` (as defteam) plus FTN blitz counts. Rates are never
stored: only pooled sums and counts, so any window pools exactly (sum / count).

Phase 12.1 team counters (P filter + FTN join): pass_att, rush_att, sacks, sack_d, scrambles,
early_n/db, neu_n/db, sum_pass_oe/n_pass_oe, yards, expl, turnovers, shotgun_n, nohuddle_n,
air_sum/air_n/deep_n, t3_conv/t3_att, pa_n/pa_d, scr_n/scr_d, rpo_n/rpo_d, rush_sum/rush_n. The
rz_* count drives reaching the opponent 20 and their offensive touchdowns. g4_* count all
fourth-down pass/run/punt/field-goal decisions. Pace measures clock gaps to the next snap in
the same drive, excluding drive-ending plays and NULL play types. Gaps are not capped (a small
fraction are negative or over 60 seconds). Every rebuilt counter is non-NULL, including zeros.

The dropback role includes scrambles and sacks and excludes spikes and two-point tries. Published
`passing_epa` credits only pass/spike plays (tests/test_nflverse_reference.py proves that
definition separately); the dropback role is the metric NFL-Live shows for "EPA per dropback".

Only completed games count: a pbp game needs a row in nflverse_games with a non-null home_score,
so a partial live game never reaches a rollup. Target counts use the published weekly `targets`
when one exists (pbp receiver recounts differ in about 2% of player-games); `n_epa` stays the
pbp count. FTN rows are read here only to aggregate blitz_n / blitz_d. Nothing here commits.
"""
from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session


_COMPLETED = ("JOIN nflverse_games g ON g.game_id = p.game_id AND g.home_score IS NOT NULL "
              "WHERE p.season = :season")

_PLAYER_COLS = ("season, season_type, game_id, gsis_id, role, week, game_date, team, opp, n, "
                "sum_epa, n_epa, sum_succ, n_succ, sum_cpoe, n_cpoe, sum_air, n_air")


def _player_sql(role: str, id_col: str, epa: str, cond: str, n_expr: str, join: str,
                cpoe: bool, air: bool) -> str:
    cpoe_sum = "COALESCE(SUM(p.cpoe), 0.0), COUNT(p.cpoe)" if cpoe else "0.0, 0"
    air_sum = ("COALESCE(SUM(CASE WHEN p.pass_attempt = 1 THEN p.air_yards END), 0.0), "
               "COUNT(CASE WHEN p.pass_attempt = 1 THEN p.air_yards END)") if air else "0.0, 0"
    return (
        f"INSERT INTO nflverse_player_game ({_PLAYER_COLS}) "
        f"SELECT p.season, p.season_type, p.game_id, p.{id_col}, '{role}', MAX(p.week), "
        f"MAX(p.game_date), MAX(p.posteam), MAX(p.defteam), {n_expr}, "
        f"COALESCE(SUM(p.{epa}), 0.0), COUNT(p.{epa}), COALESCE(SUM(p.success), 0.0), "
        f"COUNT(p.success), {cpoe_sum}, {air_sum} "
        f"FROM nflverse_plays p {join} {_COMPLETED} AND p.{id_col} IS NOT NULL AND {cond} "
        f"GROUP BY p.season, p.season_type, p.game_id, p.{id_col}"
    )


def _player_statements() -> list[str]:
    flags = "COALESCE(p.two_point_attempt, 0) = 0"
    dropback = _player_sql(
        "dropback", "id", "qb_epa",
        f"p.qb_dropback = 1 AND COALESCE(p.qb_spike, 0) = 0 AND {flags}",
        "COUNT(*)", "", True, True)
    rush = _player_sql(
        "rush", "rusher_player_id", "epa",
        f"p.play_type = 'run' AND COALESCE(p.qb_scramble, 0) = 0 AND {flags}",
        "COUNT(*)", "", False, False)
    published = ("LEFT JOIN nflverse_player_stats s ON s.season = p.season AND "
                 "s.season_type = p.season_type AND s.week = p.week AND s.gsis_id = p.receiver_player_id")
    target = _player_sql(
        "target", "receiver_player_id", "epa", f"p.play_type = 'pass' AND {flags}",
        "COALESCE(CAST(MAX(s.targets) AS INTEGER), COUNT(*))", published, False, False)
    return [dropback, rush, target]


def _cnt(cond: str) -> str:
    return f"COALESCE(SUM(CASE WHEN {cond} THEN 1 ELSE 0 END), 0)"


def _fsum(expr: str, cond: str | None = None) -> str:
    inner = f"CASE WHEN {cond} THEN {expr} END" if cond else expr
    return f"COALESCE(SUM({inner}), 0.0)"


def _fcnt(expr: str, cond: str) -> str:
    return f"COUNT(CASE WHEN {cond} THEN {expr} END)"


_NEUTRAL = ("p.down IN (1, 2) AND p.wp BETWEEN 0.2 AND 0.8 "
            "AND p.half_seconds_remaining > 120 AND p.qtr <= 4")
_AIR = "p.pass_attempt = 1 AND COALESCE(p.sack, 0) = 0 AND p.air_yards IS NOT NULL"

# (column, SQL aggregate) in INSERT order. The first 15 are the Phase 12 columns, unchanged.
_TEAM_EXPRS: list[tuple[str, str]] = [
    ("game_id", "p.game_id"),
    ("team", "{team}"),
    ("side", "'{side}'"),
    ("season", "p.season"),
    ("season_type", "p.season_type"),
    ("week", "MAX(p.week)"),
    ("game_date", "MAX(p.game_date)"),
    ("opp", "MAX(p.{opp})"),
    ("plays", "COUNT(*)"),
    ("sum_epa", "COALESCE(SUM(p.epa), 0.0)"),
    ("n_epa", "COUNT(p.epa)"),
    ("sum_succ", "COALESCE(SUM(p.success), 0.0)"),
    ("n_succ", "COUNT(p.success)"),
    ("dropbacks", _cnt("p.qb_dropback = 1")),
    ("blitz_n", _cnt("p.qb_dropback = 1 AND f.n_blitzers >= 1")),
    ("blitz_d", _cnt("p.qb_dropback = 1 AND f.n_blitzers IS NOT NULL")),
]

# Phase 12.1 additive counters from the P play filter (pass/run, non two-point) and the FTN join.
# NULL = season not rebuilt; once written they are never NULL. rz_*, g4_* and pace_* come from the
# drive-level step (plan 12.1-03) and stay NULL until then.
_TEAM_EXPRS += [
    ("pass_att", _cnt("p.pass_attempt = 1 AND COALESCE(p.sack, 0) = 0")),
    ("rush_att", _cnt("p.rush_attempt = 1")),
    ("sacks", _cnt("p.sack = 1")),
    ("sack_d", _cnt("(p.pass_attempt = 1 AND COALESCE(p.sack, 0) = 0) OR p.sack = 1")),
    ("scrambles", _cnt("p.qb_scramble = 1")),
    ("early_n", _cnt("p.down IN (1, 2)")),
    ("early_db", _cnt("p.down IN (1, 2) AND p.qb_dropback = 1")),
    ("neu_n", _cnt(_NEUTRAL)),
    ("neu_db", _cnt(f"{_NEUTRAL} AND p.qb_dropback = 1")),
    ("sum_pass_oe", "COALESCE(SUM(p.pass_oe), 0.0)"),
    ("n_pass_oe", "COUNT(p.pass_oe)"),
    ("yards", "COALESCE(SUM(p.yards_gained), 0.0)"),
    ("expl", _cnt("(p.play_type = 'pass' AND p.yards_gained >= 20) "
                  "OR (p.play_type = 'run' AND p.yards_gained >= 10)")),
    ("turnovers", _cnt("p.interception = 1 OR p.fumble_lost = 1")),
    ("shotgun_n", _cnt("p.shotgun = 1")),
    ("nohuddle_n", _cnt("p.no_huddle = 1")),
    ("air_sum", _fsum("p.air_yards", _AIR)),
    ("air_n", _fcnt("p.air_yards", _AIR)),
    ("deep_n", _cnt(f"{_AIR} AND p.air_yards >= 20")),
    ("t3_conv", _cnt("p.third_down_converted = 1")),
    ("t3_att", _cnt("p.third_down_converted = 1 OR p.third_down_failed = 1")),
    ("pa_n", _cnt("p.qb_dropback = 1 AND f.is_play_action = 1")),
    ("pa_d", _cnt("p.qb_dropback = 1 AND f.is_play_action IS NOT NULL")),
    ("scr_n", _cnt("p.qb_dropback = 1 AND f.is_screen_pass = 1")),
    ("scr_d", _cnt("p.qb_dropback = 1 AND f.is_screen_pass IS NOT NULL")),
    ("rpo_n", _cnt("f.is_rpo = 1")),
    ("rpo_d", _cnt("f.is_rpo IS NOT NULL")),
    ("rush_sum", _fsum("f.n_pass_rushers", "p.qb_dropback = 1")),
    ("rush_n", _fcnt("f.n_pass_rushers", "p.qb_dropback = 1")),
]


_TEAM_EXPRS += [
    (col, f"COALESCE(MAX({alias}.{col}), {zero})")
    for alias, columns in (("rz", ("rz_trips", "rz_td")),
                           ("g4", ("g4_go", "g4_n")),
                           ("pc", ("pace_sec", "pace_n", "npace_sec", "npace_n")))
    for col in columns for zero in ("0.0" if col.endswith("sec") else "0",)
]

_DRIVE_JOINS = f"""
LEFT JOIN (
 SELECT game_id, team, SUM(trip) AS rz_trips,
        SUM(CASE WHEN trip = 1 AND result = 'Touchdown' THEN 1 ELSE 0 END) AS rz_td
 FROM (
  SELECT p.game_id, p.posteam AS team, p.fixed_drive,
         MAX(CASE WHEN p.yardline_100 <= 20 THEN 1 ELSE 0 END) AS trip,
         MAX(p.fixed_drive_result) AS result
  FROM nflverse_plays p {_COMPLETED}
   AND p.posteam IS NOT NULL AND p.fixed_drive IS NOT NULL
   AND p.play_type IN ('pass', 'run') AND COALESCE(p.two_point_attempt, 0) = 0
  GROUP BY p.game_id, p.posteam, p.fixed_drive
 ) AS drive_rows GROUP BY game_id, team
) rz ON rz.game_id = p.game_id AND rz.team = p.posteam
LEFT JOIN (
 SELECT p.game_id, p.posteam AS team, COUNT(*) AS g4_n,
        SUM(CASE WHEN p.play_type IN ('pass', 'run') THEN 1 ELSE 0 END) AS g4_go
 FROM nflverse_plays p {_COMPLETED}
  AND p.posteam IS NOT NULL AND p.down = 4
  AND p.play_type IN ('pass', 'run', 'punt', 'field_goal')
  AND COALESCE(p.two_point_attempt, 0) = 0
 GROUP BY p.game_id, p.posteam
) g4 ON g4.game_id = p.game_id AND g4.team = p.posteam
LEFT JOIN (
 SELECT p.game_id, p.posteam AS team,
        SUM(p.game_seconds_remaining - p.next_gsr) AS pace_sec, COUNT(*) AS pace_n,
        SUM(CASE WHEN {_NEUTRAL} THEN p.game_seconds_remaining - p.next_gsr ELSE 0 END) AS npace_sec,
        SUM(CASE WHEN {_NEUTRAL} THEN 1 ELSE 0 END) AS npace_n
 FROM (
  SELECT p.*, LEAD(p.game_seconds_remaining) OVER (
   PARTITION BY p.game_id, p.fixed_drive, p.posteam ORDER BY p.play_id) AS next_gsr
  FROM nflverse_plays p {_COMPLETED}
   AND p.posteam IS NOT NULL AND p.play_type IS NOT NULL AND p.fixed_drive IS NOT NULL
 ) p
 WHERE p.play_type IN ('pass', 'run') AND COALESCE(p.two_point_attempt, 0) = 0
  AND p.game_seconds_remaining IS NOT NULL AND p.next_gsr IS NOT NULL
 GROUP BY p.game_id, p.posteam
) pc ON pc.game_id = p.game_id AND pc.team = p.posteam
"""


def _team_sql(side: str, team_col: str, opp_col: str) -> str:
    cols = ", ".join(c for c, _ in _TEAM_EXPRS)
    sel = ", ".join(e.format(team=f"p.{team_col}", side=side, opp=opp_col) for _, e in _TEAM_EXPRS)
    return (
        f"INSERT INTO nflverse_team_game ({cols}) SELECT {sel} "
        f"FROM nflverse_plays p "
        f"LEFT JOIN nflverse_ftn_plays f ON f.game_id = p.game_id AND f.play_id = p.play_id "
        f"{_DRIVE_JOINS} "
        f"{_COMPLETED} AND p.{team_col} IS NOT NULL AND p.play_type IN ('pass', 'run') "
        f"AND COALESCE(p.two_point_attempt, 0) = 0 "
        f"GROUP BY p.season, p.season_type, p.game_id, p.{team_col}"
    )


def rebuild_season(db: Session, season: int) -> dict:
    """Delete and rebuild both rollup tables for one season; returns row counts. No commit."""
    season = int(season)
    db.flush()
    params = {"season": season}
    db.execute(text("DELETE FROM nflverse_player_game WHERE season = :season"), params)
    db.execute(text("DELETE FROM nflverse_team_game WHERE season = :season"), params)
    for sql in _player_statements():
        db.execute(text(sql), params)
    db.execute(text(_team_sql("off", "posteam", "defteam")), params)
    db.execute(text(_team_sql("def", "defteam", "posteam")), params)
    counts = {}
    for key, table in (("player_game", "nflverse_player_game"), ("team_game", "nflverse_team_game")):
        counts[key] = db.execute(text(f"SELECT COUNT(*) FROM {table} WHERE season = :season"),
                                 params).scalar() or 0
    return {"season": season, **counts}


def rebuild_all(db: Session) -> dict:
    """Rebuild every season present in nflverse_plays; returns {season: counts}."""
    seasons = [r[0] for r in db.execute(text("SELECT DISTINCT season FROM nflverse_plays ORDER BY season"))]
    return {s: rebuild_season(db, s) for s in seasons}
