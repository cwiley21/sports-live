"""The WHEN rules of the snapshot jobs (15-03): pure odds rule and the player-status mark-crossed rule."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from src.config import settings
from src.lab import snapshots
from src.lab.snapshots import due_odds_snapshots, parse_marks, snapshot_player_status, status_label
from src.models import PlayerStatusSnapshot
from tests.lab._league import seed_league
from tests.lab._snapshot_helpers import KICKOFF, add_players, factory_for

NOW = datetime(2024, 9, 18, 12, 0, tzinfo=timezone.utc)
RULE = dict(interval_minutes=360, marks_minutes=(180, 60), horizon_days=8)


def game(espn_id, kickoff, state="pre"):
    return SimpleNamespace(espn_id=espn_id, state=state, game_date=kickoff.replace(tzinfo=None))


def due_ids(games, last=None, now=NOW, **overrides):
    rule = {**RULE, **overrides}
    return [g.espn_id for g in due_odds_snapshots(games, last or {}, now, **rule)]


# --- pure odds rule ----------------------------------------------------------------------------

def test_game_with_no_snapshot_is_due():
    assert due_ids([game("g1", NOW + timedelta(days=3))]) == ["g1"]


def test_fresh_snapshot_is_not_due():
    kickoff = NOW + timedelta(days=3)
    assert due_ids([game("g1", kickoff)], {"g1": NOW - timedelta(hours=1)}) == []


def test_stale_snapshot_is_due():
    kickoff = NOW + timedelta(days=3)
    assert due_ids([game("g1", kickoff)], {"g1": NOW - timedelta(hours=7)}) == ["g1"]
    # exactly one interval old counts as due
    assert due_ids([game("g1", kickoff)], {"g1": NOW - timedelta(minutes=360)}) == ["g1"]


def test_mark_crossed_since_last_snapshot_is_due():
    kickoff = NOW + timedelta(minutes=120)  # the T-180 mark passed 60 minutes ago
    assert due_ids([game("g1", kickoff)], {"g1": NOW - timedelta(minutes=200)}) == ["g1"]
    # a snapshot taken after that mark has it covered
    assert due_ids([game("g1", kickoff)], {"g1": NOW - timedelta(minutes=30)}) == []


def test_t60_mark_is_independent_of_t180():
    kickoff = NOW + timedelta(minutes=30)  # T-60 passed 30 minutes ago, T-180 long ago
    assert due_ids([game("g1", kickoff)], {"g1": NOW - timedelta(minutes=90)}) == ["g1"]
    assert due_ids([game("g1", kickoff)], {"g1": NOW - timedelta(minutes=10)}) == []


def test_a_late_tick_still_captures_a_crossed_mark():
    """No tick fell inside the mark: the instant rule still fires on the next run."""
    kickoff = NOW + timedelta(minutes=50)  # T-60 was 10 minutes ago and nobody ran in between
    assert due_ids([game("g1", kickoff)], {"g1": NOW - timedelta(minutes=100)}) == ["g1"]


def test_past_kickoff_and_non_pre_states_are_never_due():
    assert due_ids([game("past", NOW - timedelta(minutes=1))]) == []
    assert due_ids([game("at", NOW)]) == []
    assert due_ids([game("live", NOW + timedelta(hours=2), state="in")]) == []
    assert due_ids([game("done", NOW + timedelta(hours=2), state="post")]) == []
    assert due_ids([SimpleNamespace(espn_id="nodate", state="pre", game_date=None)]) == []


def test_beyond_the_horizon_is_not_due():
    assert due_ids([game("far", NOW + timedelta(days=9))]) == []
    assert due_ids([game("edge", NOW + timedelta(days=8))]) == ["edge"]


def test_stable_line_with_old_history_but_recent_fetch_is_not_due():
    """last_snapshot_at is the later of GameOdds.fetched_at and history; the caller passes the max."""
    kickoff = NOW + timedelta(days=3)
    old_history = NOW - timedelta(days=2)
    recent_current = NOW - timedelta(minutes=45)
    last = {"g1": max(old_history, recent_current)}
    assert due_ids([game("g1", kickoff)], last) == []
    assert due_ids([game("g1", kickoff)], {"g1": old_history}) == ["g1"]  # the history-only trap


def test_due_games_come_back_ordered_by_kickoff():
    games = [game("late", NOW + timedelta(days=5)), game("soon", NOW + timedelta(hours=5)),
             game("mid", NOW + timedelta(days=2))]
    assert due_ids(games) == ["soon", "mid", "late"]


def test_naive_and_aware_inputs_compare_as_utc():
    kickoff = NOW + timedelta(days=3)
    naive_now = NOW.replace(tzinfo=None)
    last = {"g1": (NOW - timedelta(hours=1)).replace(tzinfo=None)}
    assert due_ids([game("g1", kickoff)], last, now=naive_now) == []


def test_parse_marks_and_labels():
    assert parse_marks("180, 60,60,x,-5,0") == (180, 60)
    assert parse_marks("") == ()
    assert status_label(1440) == "T-24h"
    assert status_label(180) == "T-3h"
    assert status_label(90) == "T-90m"


# --- player-status mark-crossed rule (needs Postgres) -------------------------------------------

@pytest.fixture
def league(lab_db, pg_db_engine, monkeypatch):
    monkeypatch.setattr(settings, "lab_status_snapshot_marks_minutes", "1440,180")
    seed_league(lab_db)
    add_players(lab_db)
    return factory_for(pg_db_engine)


def rows_by_label(db):
    db.rollback()
    return dict(db.execute(
        select(PlayerStatusSnapshot.label, func.count()).group_by(PlayerStatusSnapshot.label)).all())


def test_skipped_tick_then_late_capture_writes_the_24h_row_once(league, lab_db):
    assert snapshot_player_status(league, KICKOFF - timedelta(minutes=1500)) == 0  # 25h out: too early
    assert rows_by_label(lab_db) == {}
    # the tick at ~24h never ran; the next one is 1000 minutes out (late, but above the 3h mark)
    written = snapshot_player_status(league, KICKOFF - timedelta(minutes=1000))
    assert written == 3 + 1  # game 1: AAA x2 + DDD x1, game 2: BBB x1 (CCC has no players)
    assert rows_by_label(lab_db) == {"T-24h": 4}
    assert snapshot_player_status(league, KICKOFF - timedelta(minutes=900)) == 0  # exactly once
    assert rows_by_label(lab_db) == {"T-24h": 4}


def test_3h_mark_writes_after_the_24h_mark(league, lab_db):
    snapshot_player_status(league, KICKOFF - timedelta(minutes=1000))
    snapshot_player_status(league, KICKOFF - timedelta(minutes=170))
    assert rows_by_label(lab_db) == {"T-24h": 4, "T-3h": 4}


def test_a_24h_capture_is_not_made_after_the_3h_mark_started(league, lab_db):
    """150 minutes out only the T-3h row is due; the missed T-24h is never back-filled."""
    snapshot_player_status(league, KICKOFF - timedelta(minutes=150))
    assert rows_by_label(lab_db) == {"T-3h": 4}


def test_capture_below_the_lower_bound_writes_nothing(league, lab_db):
    """70 minutes out is below the 75 minute floor of the smallest mark: it would follow as_of."""
    assert snapshot_player_status(league, KICKOFF - timedelta(minutes=70)) == 0
    assert snapshot_player_status(league, KICKOFF - timedelta(minutes=75)) == 0  # bound is exclusive
    assert rows_by_label(lab_db) == {}
    assert snapshot_player_status(league, KICKOFF - timedelta(minutes=76)) == 4
    assert rows_by_label(lab_db) == {"T-3h": 4}


def test_past_kickoff_and_played_games_never_snapshot(league, lab_db):
    assert snapshot_player_status(league, KICKOFF + timedelta(minutes=5)) == 0
    assert rows_by_label(lab_db) == {}


def test_module_constants_match_the_documented_windows():
    assert snapshots._status_windows((1440, 180)) == [("T-24h", 1440, 180), ("T-3h", 180, 75)]
    assert snapshots._status_windows((60,)) == [("T-1h", 60, 0)]
