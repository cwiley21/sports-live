"""Derived-versus-official reference check (plan 14-09, Success Criterion 1).

Compares OUR pooled values (tests/fixtures/stats_nba/captured/derived_reference.json, exported
read-only, see below) with stats.nba.com's own 2025-26 numbers for all 30 teams.
Tolerances are the plan's and are NOT widened: ratings and pace within 1.0, percentages and
rates within 0.005 (as fractions). Every miss is printed as a table.

MEASURED RESULT (capture 2026-11-17, 30 teams). Largest |ours - official| over the 30 teams:

    metric         calc v1 (first export)    calc v2 (now)      tolerance
    OFF_RATING     1.99  (24 of 30 miss)     0.61               1.0
    DEF_RATING     2.20  (25 of 30 miss)     0.64               1.0
    NET_RATING     0.49                      0.41               1.0
    PACE           1.91  (18 of 30 miss)     0.53               1.0
    EFG_PCT        0.0010                    0.0010             0.005
    OPP_EFG_PCT    0.0011                    0.0011             0.005
    TM_TOV_PCT     0.0313 (30 of 30 miss)    0.0022             0.005
    OPP_TOV_PCT    0.0266 (30 of 30 miss)    0.0018             0.005
    TS_PCT         (not exported yet)        0.0010             0.005

Why v1 missed, and what v2 changed (derive.py, rollup.py):
- Possessions. v1's FGA - OREB + TOV + 0.44 FTA ran about 1.2% above the official POSS (mean +90 on
  ~8,200 per team), so the same points gave OFF/DEF about 1.2 low and PACE about 1.1 high. v2 uses
  FGA + 0.44 FTA - 1.07 x OREB / (OREB + opp DREB) x (FGA - FGM) + TOV, averaged over both teams.
- Turnovers. Official TM_TOV_PCT is turnovers per POSSESSION, and the official turnover count
  includes team turnovers. ESPN's typed team `turnovers` leaves team turnovers out (`totalTurnovers`
  = `turnovers` + `teamTurnovers`, +0.71 per game). Season totals of ESPN totalTurnovers / official
  POSS differ from official TM_TOV_PCT by a mean of -0.0001 (max 0.0023); v1's own formula with the
  typed count was 0.022 low, and swapping only the count (not the denominator) still left 0.017.
- Two teams (ESPN ids 18 and 24) carry 83 regular-season games here against 82 officially, most
  likely the NBA Cup final (not verified), which stats.nba.com leaves out. One game in 83 moves a
  pooled rating by roughly 0.1 at most, and both teams are inside tolerance, so it is left alone.
- Player comparison: derived_reference.json has no players (stats.nba.com player ids were not
  yet linked to ESPN players on the live database), so that test is skipped with that reason.

The reference file was produced with `export-derived --season 2026 --in-memory` (one READ ONLY
transaction; team-game rows rebuilt from stored ESPN box scores by rollup.build_season, nothing
written). Once the live rollup has been rebuilt at calc v2, the plain `export-derived` gives the
same numbers.
"""
import pytest

from src.nba_analytics import derive
from tests._nba_captured import load, miss_table, result_set

RATING_TOL = 1.0
PCT_TOL = 0.005


def _reference():
    return load("derived_reference.json")


def _official(filename):
    return {str(r["TEAM_ID"]): r for r in result_set(filename, "LeagueDashTeamStats")}


def _misses(metrics):
    """metrics: [(ours key, official file, official column, tolerance)] -> (rows compared, misses)."""
    ours = _reference()["teams"]
    misses, compared = [], 0
    for key, filename, column, tol in metrics:
        official = _official(filename)
        for team_id, mine in sorted(ours.items()):
            if mine.get(key) is None or official[team_id][column] is None:
                continue
            compared += 1
            delta = mine[key] - official[team_id][column]
            if abs(delta) > tol:
                misses.append((team_id, column, mine[key], official[team_id][column], delta, tol))
    return compared, misses


def _assert_within(metrics):
    compared, misses = _misses(metrics)
    assert compared >= 30, f"only {compared} comparisons; the reference is incomplete"
    assert not misses, f"{len(misses)} of {compared} comparisons outside tolerance:\n{miss_table(misses)}"


def test_reference_covers_all_thirty_teams():
    ours, official = _reference()["teams"], _official("team_advanced.json")
    assert set(ours) == set(official) and len(ours) == 30


def test_net_rating_and_shooting_match_official():
    _assert_within([
        ("net_rating", "team_advanced.json", "NET_RATING", RATING_TOL),
        ("efg_pct", "team_advanced.json", "EFG_PCT", PCT_TOL),
        ("opp_efg_pct", "team_four_factors.json", "OPP_EFG_PCT", PCT_TOL),
    ])


def test_off_def_rating_and_pace_match_official():
    _assert_within([
        ("off_rating", "team_advanced.json", "OFF_RATING", RATING_TOL),
        ("def_rating", "team_advanced.json", "DEF_RATING", RATING_TOL),
        ("pace", "team_advanced.json", "PACE", RATING_TOL),
    ])


def test_turnover_rates_match_official():
    _assert_within([
        ("tov_rate", "team_advanced.json", "TM_TOV_PCT", PCT_TOL),
        ("opp_tov_rate", "team_four_factors.json", "OPP_TOV_PCT", PCT_TOL),
    ])


def test_reference_is_calc_version_two():
    assert _reference()["calc_version"] == derive.CALC_VERSION == 2


def test_team_ts_pct_matches_official():
    _assert_within([("ts_pct", "team_advanced.json", "TS_PCT", PCT_TOL)])


def test_player_rates_match_official():
    players = {k: v for k, v in _reference()["players"].items() if not k.startswith("_")}
    if not players:
        pytest.skip("derived_reference.json has no players: stats.nba.com player ids are not yet "
                    "linked to ESPN players in the database (identity linking is a pending approval)")
    official = {str(r["PLAYER_ID"]): r for r in result_set("player_advanced.json", "LeagueDashPlayerStats")}
    pairs = [("ts_pct", "TS_PCT"), ("efg_pct", "EFG_PCT"), ("usage_pct", "USG_PCT"),
             ("ast_rate", "AST_PCT"), ("tov_rate", "TM_TOV_PCT")]
    misses = []
    for pid, mine in sorted(players.items()):
        for key, column in pairs:
            if mine.get(key) is None or official[pid][column] is None:
                continue
            delta = mine[key] - official[pid][column]
            if abs(delta) > PCT_TOL:
                misses.append((pid, column, mine[key], official[pid][column], delta, PCT_TOL))
    assert not misses, f"{len(misses)} player comparisons outside tolerance:\n{miss_table(misses)}"
