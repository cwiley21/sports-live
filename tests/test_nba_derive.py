"""Golden-value tests for the pure NBA fallback formulas (no database, no network).

Every expected number below is hand-computed; the arithmetic sits in the comment beside it so a
reader can check the formula by eye.
"""
import math

import pytest

from src.nba_analytics import derive

# --- one hand-computed game (calc v2: rebound-weighted possessions) -------------------------------
# Team A: fga 90, fgm 40, fta 20, oreb 10, tov 12 (total turnovers), dreb 37
#   pts = 2*40 + 10 + 15 = 105           (2 points per make, +1 per three, +1 per free throw)
# Team B: fga 85, fgm 38, fta 25, oreb 8,  tov 14, dreb 38
#   pts = 106 (given)
# poss = FGA + 0.44*FTA - 1.07 * OREB / (OREB + opp DREB) * (FGA - FGM) + TOV
#   A: 90 + 8.8 - 1.07 * 10 / (10 + 38) * 50 + 12 = 110.8 - 1.07 * 10.416667 = 110.8 - 11.145833
#      = 99.654167            (exactly 23917 / 240)
#   B: 85 + 11 - 1.07 * 8 / (8 + 37) * 47 + 14 = 110 - 1.07 * 8.355556 = 110 - 8.940444
#      = 101.059556           (exactly 113692 / 1125)
A = dict(fga=90, fgm=40, fta=20, oreb=10, opp_dreb=38, tov=12)
B = dict(fga=85, fgm=38, fta=25, oreb=8, opp_dreb=37, tov=14)
A_PTS, B_PTS = 105, 106
A_POSS, B_POSS = 23917 / 240, 113692 / 1125
GAME_POSS = (A_POSS + B_POSS) / 2  # = 100.356861


def test_calc_version_is_two():
    assert derive.CALC_VERSION == 2


def test_team_possessions_golden():
    assert derive.team_possessions(**A) == pytest.approx(99.65416667)
    assert derive.team_possessions(**B) == pytest.approx(101.05955556)


def test_rebound_weighting_matters():
    # No rebounds won at all: no offensive rebound ever gives the ball back, so every miss is a
    # possession ending: 90 + 8.8 - 0 + 12 = 110.8. All offensive rebounds: 1.07 x all 50 misses back.
    assert derive.team_possessions(90, 40, 20, 0, 38, 12) == pytest.approx(110.8)
    assert derive.team_possessions(90, 40, 20, 10, 0, 12) == pytest.approx(110.8 - 1.07 * 50)


def test_game_possessions_symmetric():
    own = derive.team_possessions(**A)
    opp = derive.team_possessions(**B)
    # (99.654167 + 101.059556) / 2 = 100.356861
    assert derive.game_possessions(own, opp) == pytest.approx(100.35686111)
    # swapping the two teams gives the same number: both rows of a game share one value
    assert derive.game_possessions(own, opp) == derive.game_possessions(opp, own)


def test_ratings_and_net_are_consistent():
    # ORtg A = 100 * 105 / 100.356861 = 104.626628 ; DRtg A = 100 * 106 / 100.356861 = 105.623072
    off = derive.off_rating(A_PTS, GAME_POSS)
    dfn = derive.def_rating(B_PTS, GAME_POSS)
    assert off == pytest.approx(104.62662825)
    assert dfn == pytest.approx(105.62307233)
    # net = off - def exactly (that is why the two teams share one possession number)
    assert derive.net_rating(off, dfn) == pytest.approx(off - dfn)
    assert derive.net_rating(off, dfn) == pytest.approx(-0.99644408)  # 100 * (105 - 106) / 100.356861
    # team B seen from the other side is the exact mirror
    assert derive.net_rating(derive.off_rating(B_PTS, GAME_POSS),
                             derive.def_rating(A_PTS, GAME_POSS)) == pytest.approx(0.99644408)


def test_pace_regulation_and_overtime():
    # 48 * 100.356861 / (240 / 5) = 48 * 100.356861 / 48 = 100.356861
    assert derive.pace(GAME_POSS, 240) == pytest.approx(100.35686111)
    # one overtime: 48 * 100.356861 / (265 / 5) = 4817.129333 / 53 = 90.889233
    assert derive.pace(GAME_POSS, 265) == pytest.approx(90.88923270)


def test_team_tov_rate_golden():
    # total turnovers per possession: 12 / 100.356861 = 0.119573 ; opponent 14 / 100.356861 = 0.139502
    assert derive.team_tov_rate(12, GAME_POSS) == pytest.approx(0.11957329)
    assert derive.team_tov_rate(14, GAME_POSS) == pytest.approx(0.13950217)


@pytest.mark.parametrize("minute_sum, expected", [
    (240, (240, 0)),
    (236, (240, 0)),
    (244, (240, 0)),
    (265, (265, 1)),
    (263, (265, 1)),
    (290, (290, 2)),
    (0, (240, 0)),
])
def test_ot_rule(minute_sum, expected):
    assert derive.team_minutes(minute_sum) == expected


def test_ot_rule_none_is_regulation():
    assert derive.team_minutes(None) == (240, 0)


# --- one player line --------------------------------------------------------------------------
# Player: pts 30, fgm 11, fg3m 3, fga 22, fta 8, tov 3, ast 6, minutes 36
# Team in that game: team_min 240, fga 90, fgm 40, fta 20, tov 12
PL = dict(pts=30, fgm=11, fg3m=3, fga=22, fta=8, tov=3, ast=6, minutes=36)
TM = dict(team_min=240, team_fga=90, team_fgm=40, team_fta=20, team_tov=12)


def test_ts_pct_golden():
    # 30 / (2 * (22 + 0.44*8)) = 30 / (2 * 25.52) = 30 / 51.04
    assert derive.ts_pct(30, 22, 8) == pytest.approx(30 / 51.04)


def test_efg_pct_golden():
    # (11 + 0.5*3) / 22 = 12.5 / 22
    assert derive.efg_pct(11, 3, 22) == pytest.approx(12.5 / 22)


def test_tov_rate_golden():
    # 3 / (22 + 0.44*8 + 3) = 3 / 28.52
    assert derive.tov_rate(3, 22, 8) == pytest.approx(3 / 28.52)


def test_usage_golden():
    # numerator = (22 + 3.52 + 3) * (240 / 5) = 28.52 * 48 = 1368.96
    # denominator = 36 * (90 + 0.44*20 + 12) = 36 * 110.8 = 3988.8
    num, den = derive.usage_parts(22, 8, 3, 36, 240, 90, 20, 12)
    assert num == pytest.approx(1368.96)
    assert den == pytest.approx(3988.8)
    assert derive.usage_pct(22, 8, 3, 36, 240, 90, 20, 12) == pytest.approx(1368.96 / 3988.8)


def test_ast_rate_golden():
    # denominator = (36 / (240 / 5)) * 40 - 11 = 0.75 * 40 - 11 = 19 ; 6 / 19
    num, den = derive.ast_rate_parts(6, 36, 240, 40, 11)
    assert (num, den) == (6, pytest.approx(19.0))
    assert derive.ast_rate(6, 36, 240, 40, 11) == pytest.approx(6 / 19)


# --- None on a zero denominator, 0.0 only for a true zero numerator ----------------------------
def test_zero_denominators_return_none():
    assert derive.ts_pct(0, 0, 0) is None
    assert derive.efg_pct(0, 0, 0) is None
    assert derive.tov_rate(0, 0, 0) is None
    assert derive.team_tov_rate(12, 0) is None
    assert derive.team_tov_rate(12, None) is None
    assert derive.team_tov_rate(12, float("nan")) is None
    assert derive.team_possessions(90, 40, 20, 0, 0, 12) is None  # no rebounds at all: share undefined
    assert derive.usage_pct(0, 0, 0, 0, 240, 90, 20, 12) is None  # zero minutes
    assert derive.usage_pct(5, 2, 1, 20, 240, 0, 0, 0) is None  # team has no possessions
    assert derive.ast_rate(3, 0, 240, 40, 11) is None  # zero minutes
    assert derive.off_rating(100, 0) is None
    assert derive.def_rating(100, 0) is None
    assert derive.pace(0, 240) == 0.0 and derive.pace(100, 0) is None


def test_none_inputs_return_none_never_zero():
    assert derive.ts_pct(None, 10, 2) is None
    assert derive.efg_pct(4, None, 10) is None
    assert derive.team_possessions(90, 40, 20, None, 38, 12) is None
    assert derive.team_possessions(90, 40, 20, 10, 38, None) is None
    assert derive.team_tov_rate(None, 100.0) is None
    assert derive.game_possessions(None, 100.0) is None
    assert derive.net_rating(None, 100.0) is None
    assert derive.safe_div(1, None) is None
    assert derive.safe_div(None, 5) is None
    assert derive.safe_div(1, float("nan")) is None
    assert derive.safe_div(1, math.inf) is None


def test_true_zero_numerator_is_zero_not_none():
    assert derive.ts_pct(0, 10, 2) == 0.0
    assert derive.efg_pct(0, 0, 10) == 0.0
    assert derive.tov_rate(0, 10, 2) == 0.0
    assert derive.team_tov_rate(0, 100.0) == 0.0
    assert derive.off_rating(0, 100.0) == 0.0
    assert derive.ast_rate(0, 36, 240, 40, 11) == 0.0


# --- pooling ---------------------------------------------------------------------------------
def test_pooled_efg_differs_from_mean_of_game_efgs():
    # game 1: 5 FGM, 1 three, 10 FGA -> (5 + 0.5)/10 = 0.55
    # game 2: 10 FGM, 0 threes, 40 FGA -> 10/40 = 0.25
    game_efgs = [derive.efg_pct(5, 1, 10), derive.efg_pct(10, 0, 40)]
    mean_of_games = sum(game_efgs) / 2  # 0.40
    pooled = derive.efg_pct(5 + 10, 1 + 0, 10 + 40)  # (15 + 0.5) / 50 = 0.31
    assert mean_of_games == pytest.approx(0.40)
    assert pooled == pytest.approx(0.31)
    assert pooled != pytest.approx(mean_of_games)


def test_pooled_usage_sums_numerator_and_denominator_once():
    game1 = derive.usage_parts(22, 8, 3, 36, 240, 90, 20, 12)
    game2 = derive.usage_parts(10, 2, 1, 20, 240, 85, 25, 14)
    pooled = derive.pooled_ratio([game1, game2])
    expected = (game1[0] + game2[0]) / (game1[1] + game2[1])
    assert pooled == pytest.approx(expected)
    mean_of_games = (game1[0] / game1[1] + game2[0] / game2[1]) / 2
    assert pooled != pytest.approx(mean_of_games)


def test_pooled_ratio_skips_missing_parts_and_returns_none_when_empty():
    assert derive.pooled_ratio([]) is None
    assert derive.pooled_ratio([(None, None)]) is None
    assert derive.pooled_ratio([(None, None), (3.0, 6.0)]) == pytest.approx(0.5)


# The validation map names this test in this module; the database-backed body lives with the
# rollup tests, so it is re-exported here (pytest still resolves tests/test_nba_derive.py::...).
from tests.test_nba_rollup import test_team_game_possessions  # noqa: E402,F401
