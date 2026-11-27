"""Replayed rows come from the frozen backtest run, are read-only and never enter the live record (plan 17-06)."""
from datetime import datetime, timezone

import pytest
from sqlalchemy import event

from src.lab import live, nfl_replay
from src.models import BacktestPrediction, ModelVersion
from tests.lab._live_helpers import done_backtest, insert_prediction, make_version, synthetic_graded

KICK = datetime(2026, 11, 22, 18, 0, tzinfo=timezone.utc)


def _bt(db, run_id, game_id, week, p, market=None, season=2026):
    db.add(BacktestPrediction(run_id=run_id, game_id=game_id, season=season, week=week, kickoff_utc=KICK, p_home=p,
                              y_home_win=1, y_home_margin=3.0, p_market=market))


@pytest.fixture
def world(lab_db):
    run = done_backtest(lab_db, "nfl_gw_logit_perf")
    vid = make_version(lab_db, "nfl_gw_logit_perf", backtest_run_id=run)
    _bt(lab_db, run, "2026_11_AAA_BBB", 11, 0.61, 0.58)
    _bt(lab_db, run, "2026_11_CCC_DDD", 11, 0.42)
    _bt(lab_db, run, "2026_12_AAA_CCC", 12, 0.55)
    lab_db.commit()
    return lab_db, lab_db.get(ModelVersion, vid), run


def test_rows_for_the_week_from_the_frozen_run(world):
    db, v, _run = world
    rows = nfl_replay.replayed_rows(db, v, 2026, 11)
    assert [r["game_id"] for r in rows] == ["2026_11_AAA_BBB", "2026_11_CCC_DDD"]
    assert rows[0]["p_home"] == pytest.approx(0.61) and rows[0]["p_market"] == pytest.approx(0.58)
    assert rows[1]["p_market"] is None and rows[0]["kickoff_utc"] == KICK
    assert set(rows[0]) == {"game_id", "kickoff_utc", "p_home", "p_market"}
    assert nfl_replay.replayed_rows(db, v, 2026, 13) == []                     # a week the run does not contain


def test_null_backtest_run_gives_nothing(lab_db):
    vid = make_version(lab_db, "nfl_gw_logit_perf")
    v = lab_db.get(ModelVersion, vid)
    assert v.backtest_run_id is None
    assert nfl_replay.replayed_rows(lab_db, v, 2026, 11) == []


def test_a_game_with_an_official_row_is_never_replayed(world):
    db, v, _run = world
    insert_prediction(db, v.id, "2026_11_AAA_BBB", 0.70)
    db.commit()
    assert [r["game_id"] for r in nfl_replay.replayed_rows(db, v, 2026, 11)] == ["2026_11_CCC_DDD"]


def test_only_final_games_when_the_caller_supplies_them(world):
    db, v, _run = world
    rows = nfl_replay.replayed_rows(db, v, 2026, 11, final_game_ids={"2026_11_CCC_DDD"})
    assert [r["game_id"] for r in rows] == ["2026_11_CCC_DDD"]
    assert nfl_replay.replayed_rows(db, v, 2026, 11, final_game_ids=set()) == []


def test_a_played_game_absent_from_the_run_is_not_fabricated(world):
    db, v, _run = world
    rows = nfl_replay.replayed_rows(db, v, 2026, 11, final_game_ids={"2026_11_ZZZ_YYY"})
    assert rows == []


def test_replay_excluded_from_record(world):
    db, v, _run = world
    synthetic_graded(db, v.id, [(1, 0.7, 0.5), (0, 0.4, 0.5), (1, 0.6, None)])
    before = live.track_record(db, v.id)
    statements = []

    def spy(conn, cursor, statement, *a):
        statements.append(statement.lstrip().split(None, 1)[0].upper())

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", spy)
    try:
        assert len(nfl_replay.replayed_rows(db, v, 2026, 11)) == 2
    finally:
        event.remove(engine, "before_cursor_execute", spy)
    assert statements and set(statements) == {"SELECT"}                         # read-only
    after = live.track_record(db, v.id)
    assert before["n"] == after["n"] == 3 and before["accuracy"] == after["accuracy"]
    assert db.execute(__import__("sqlalchemy").text("SELECT count(*) FROM live_predictions")).scalar() == 3
