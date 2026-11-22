"""The grader and the track record: grades are inserted once after finals; every figure carries its interval."""
import math
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from src.lab import live
from tests.lab._league import seed_league
from tests.lab._live_helpers import insert_prediction, make_version, synthetic_graded

NOW = datetime(2024, 10, 1, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def league(lab_db):
    return seed_league(lab_db)


def _fixture(ns, season, week, winner):
    """The first played fixture of that week whose winner is 'home' or 'away'."""
    for fx in ns.fixtures:
        if fx["season"] == season and fx["week"] == week and fx["played"]:
            home_won = fx["home_score"] > fx["away_score"]
            if home_won == (winner == "home"):
                return fx
    raise AssertionError("no such fixture in the seed league")


def _grades(db):
    return db.execute(text("SELECT g.*, lp.game_id FROM live_prediction_grades g "
                           "JOIN live_predictions lp ON lp.id = g.prediction_id ORDER BY g.id")).mappings().all()


def test_grade_values_match_a_hand_calculation(lab_db, league):
    vid = make_version(lab_db)
    home_win = next(fx for fx in league.fixtures if fx["played"] and fx["home_score"] > fx["away_score"])
    away_win = next(fx for fx in league.fixtures if fx["played"] and fx["home_score"] < fx["away_score"])
    insert_prediction(lab_db, vid, home_win["game_id"], 0.7, market_prob=0.6)
    insert_prediction(lab_db, vid, away_win["game_id"], 0.8)   # no market price on this row
    lab_db.commit()
    result = live.grade_live_predictions(lab_db, NOW)
    assert result["graded"] == 2 and result["skipped_tie"] == 0
    by_game = {g["game_id"]: g for g in _grades(lab_db)}
    a, b = by_game[home_win["game_id"]], by_game[away_win["game_id"]]
    assert a["home_won"] == 1 and a["brier"] == pytest.approx((0.7 - 1) ** 2)
    assert a["brier_market"] == pytest.approx((0.6 - 1) ** 2) and a["logloss"] == pytest.approx(-math.log(0.7))
    assert b["home_won"] == 0 and b["brier"] == pytest.approx(0.8 ** 2)
    assert b["brier_market"] is None and b["logloss"] == pytest.approx(-math.log(1 - 0.8))
    assert a["graded_at"] == NOW


def test_a_tie_is_skipped_and_an_unfinished_game_is_not_graded(lab_db, league):
    vid = make_version(lab_db)
    fx = league.fixtures[0]
    insert_prediction(lab_db, vid, fx["game_id"], 0.6)
    unplayed = league.unplayed_ids[0]
    insert_prediction(lab_db, vid, unplayed, 0.6)
    lab_db.execute(text("UPDATE games SET home_score = 21, away_score = 21 WHERE espn_id = :e"), {"e": fx["espn"]})
    lab_db.commit()
    result = live.grade_live_predictions(lab_db, NOW)
    assert result["graded"] == 0 and result["skipped_tie"] == 1
    assert _grades(lab_db) == []


def test_grading_is_idempotent_and_never_rewrites_a_grade(lab_db, league):
    vid = make_version(lab_db)
    fx = _fixture(league, 2024, 2, "home")
    insert_prediction(lab_db, vid, fx["game_id"], 0.6)
    lab_db.commit()
    assert live.grade_live_predictions(lab_db, NOW)["graded"] == 1
    first = [dict(g) for g in _grades(lab_db)]
    assert live.grade_live_predictions(lab_db, NOW.replace(hour=15))["graded"] == 0
    assert [dict(g) for g in _grades(lab_db)] == first
    for statement in ("UPDATE live_prediction_grades SET brier = 0", "DELETE FROM live_prediction_grades"):
        with pytest.raises(DBAPIError, match="append-only"):
            with lab_db.begin_nested():
                lab_db.execute(text(statement))


def test_the_grader_ends_its_transaction_and_uses_the_nflverse_to_espn_mapping(lab_db, league):
    """live_predictions.game_id is the NFLVERSE id; the ESPN game is found through nflverse_games.espn."""
    vid = make_version(lab_db)
    fx = _fixture(league, 2024, 1, "away")
    insert_prediction(lab_db, vid, fx["game_id"], 0.55)
    lab_db.commit()
    live.grade_live_predictions(lab_db, NOW)
    assert not lab_db.in_transaction()
    assert _grades(lab_db)[0]["home_won"] == 0


# ----------------------------------------------------------------------- track record

ROWS = [(1, 0.70, 0.60), (0, 0.40, 0.50), (1, 0.55, 0.50), (0, 0.30, 0.45), (1, 0.80, 0.70), (0, 0.60, 0.55),
        (1, 0.65, 0.60), (1, 0.45, 0.50), (0, 0.35, 0.40), (1, 0.90, 0.80), (1, 0.50, None)]


def test_track_record_equals_a_hand_calculation(lab_db):
    vid = make_version(lab_db)
    synthetic_graded(lab_db, vid, ROWS)
    t = live.track_record(lab_db, vid)
    priced = [r for r in ROWS if r[2] is not None]
    correct = sum((p >= 0.5) == bool(y) for y, p, _ in ROWS)
    b_model = sum((p - y) ** 2 for y, p, _ in ROWS) / len(ROWS)
    bm_model = sum((p - y) ** 2 for y, p, _ in priced) / len(priced)
    bm_market = sum((m - y) ** 2 for y, _, m in priced) / len(priced)
    assert t["n"] == 11 and t["n_with_market"] == 10
    assert t["accuracy"] == pytest.approx(correct / 11) and correct == 9
    z, n = 1.96, 11
    phat = correct / n
    centre = (phat + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(phat * (1 - phat) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    assert t["accuracy_ci"] == pytest.approx([centre - half, centre + half])
    assert t["brier"] == pytest.approx(b_model)
    assert t["brier_model_priced"] == pytest.approx(bm_model) and t["brier_market"] == pytest.approx(bm_market)
    assert t["brier_skill"] == pytest.approx(1 - bm_model / bm_market)
    lo, hi = t["skill_ci"]
    assert lo < hi and (t["ci_lo"], t["ci_hi"]) == (lo, hi)
    assert t["skill_ci_includes_zero"] == (lo <= 0 <= hi)
    assert "11 graded games" in t["text"] and "Small sample" in t["text"]
    assert live.track_record(lab_db, vid)["skill_ci"] == t["skill_ci"]      # a fixed seed: reproducible


def test_the_skill_interval_is_wider_for_a_small_sample(lab_db):
    small, large = make_version(lab_db, "nfl_gw_matchup_perf"), make_version(lab_db, "nfl_gw_logit_perf")
    base = [r for r in ROWS if r[2] is not None]
    synthetic_graded(lab_db, small, base, prefix="S")
    synthetic_graded(lab_db, large, base * 4, prefix="L")
    a, b = live.track_record(lab_db, small), live.track_record(lab_db, large)
    assert a["brier_skill"] == pytest.approx(b["brier_skill"])
    assert (a["ci_hi"] - a["ci_lo"]) > (b["ci_hi"] - b["ci_lo"])
    assert (a["accuracy_ci"][1] - a["accuracy_ci"][0]) > (b["accuracy_ci"][1] - b["accuracy_ci"][0])


def test_an_empty_or_unpriced_record_has_no_skill_and_says_so(lab_db):
    vid = make_version(lab_db)
    empty = live.track_record(lab_db, vid)
    assert empty["n"] == 0 and empty["accuracy"] is None and empty["brier_skill"] is None
    assert "No graded games yet" in empty["text"]
    synthetic_graded(lab_db, vid, [(1, 0.6, None), (0, 0.4, None)])
    t = live.track_record(lab_db, vid)
    assert t["n"] == 2 and t["n_with_market"] == 0 and t["brier_skill"] is None and t["ci_lo"] is None
    assert "Too few games with a stored market price" in t["text"]
