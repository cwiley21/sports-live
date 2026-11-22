"""The NBA grader: one insert-only grade per completed NBA prediction, ESPN-id join, sport isolation."""
import math
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from src.lab import live, publish as publishing
from src.lab.nba import live as nba_live
from tests.lab._live_helpers import done_backtest, insert_prediction, make_version
from tests.lab._nba_helpers import seed_nba_league

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
KEY = "nba_gw_logit_perf"


@pytest.fixture
def league(lab_db):
    ns = seed_nba_league(lab_db)
    lab_db.commit()
    return ns


def _winner(db, espn):
    r = db.execute(text("SELECT home_score, away_score FROM games WHERE espn_id = :e AND sport = 'nba'"),
                   {"e": espn}).one()
    return int(r.home_score > r.away_score)


def _grades(db):
    return db.execute(text("SELECT g.*, lp.game_id FROM live_prediction_grades g "
                           "JOIN live_predictions lp ON lp.id = g.prediction_id ORDER BY g.id")).mappings().all()


def test_grade_values_match_a_hand_calculation(lab_db, league):
    vid = make_version(lab_db, KEY, sport="nba")
    home = next(e for e in league.played if _winner(lab_db, e) == 1)
    away = next(e for e in league.played if _winner(lab_db, e) == 0)
    insert_prediction(lab_db, vid, home, 0.7, market_prob=0.6)
    insert_prediction(lab_db, vid, away, 0.8)
    lab_db.commit()
    result = nba_live.grade_nba_live_predictions(lab_db, NOW)
    assert result["graded"] == 2 and result["skipped_tie"] == 0
    by_game = {g["game_id"]: g for g in _grades(lab_db)}
    a, b = by_game[home], by_game[away]
    assert a["home_won"] == 1 and a["brier"] == pytest.approx(0.09) and a["brier_market"] == pytest.approx(0.16)
    assert a["logloss"] == pytest.approx(-math.log(0.7)) and a["graded_at"] == NOW
    assert b["home_won"] == 0 and b["brier"] == pytest.approx(0.64) and b["brier_market"] is None
    assert b["logloss"] == pytest.approx(-math.log(0.2))


def test_grading_twice_inserts_one_grade_row(lab_db, league):
    vid = make_version(lab_db, KEY, sport="nba")
    insert_prediction(lab_db, vid, league.played[0], 0.6)
    lab_db.commit()
    assert nba_live.grade_nba_live_predictions(lab_db, NOW)["graded"] == 1
    again = nba_live.grade_nba_live_predictions(lab_db, NOW)
    assert again["graded"] == 0 and again["candidates"] == 0
    assert len(_grades(lab_db)) == 1


def test_an_incomplete_game_is_not_graded(lab_db, league):
    vid = make_version(lab_db, KEY, sport="nba")
    insert_prediction(lab_db, vid, league.unplayed[0], 0.6)
    lab_db.commit()
    assert nba_live.grade_nba_live_predictions(lab_db, NOW)["graded"] == 0
    assert _grades(lab_db) == []


def test_the_nfl_grader_leaves_nba_rows_alone_and_does_not_fail(lab_db, league):
    vid = make_version(lab_db, KEY, sport="nba")
    insert_prediction(lab_db, vid, league.played[0], 0.6)
    lab_db.commit()
    result = live.grade_live_predictions(lab_db, NOW)
    assert result["graded"] == 0 and _grades(lab_db) == []


def test_the_nba_grader_ignores_nfl_versions(lab_db, league):
    vid = make_version(lab_db, "nfl_gw_matchup_perf")
    insert_prediction(lab_db, vid, league.played[0], 0.6)   # an id that exists as an NBA game, but an NFL version
    lab_db.commit()
    assert nba_live.grade_nba_live_predictions(lab_db, NOW)["graded"] == 0


def test_five_graded_nba_predictions_and_a_done_backtest_make_the_gate_provisional(lab_db, league):
    vid = make_version(lab_db, KEY, sport="nba")
    done_backtest(lab_db, KEY)
    for e in league.played[:5]:
        y = _winner(lab_db, e)
        insert_prediction(lab_db, vid, e, 0.8 if y else 0.2, market_prob=0.5)
    lab_db.commit()
    assert nba_live.grade_nba_live_predictions(lab_db, NOW)["graded"] == 5
    gate = publishing.evaluate_gate(lab_db, vid)
    assert gate["ok"] is True and gate["mode"] == "provisional", gate
