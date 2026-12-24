"""NFL odds snapshot job runs from nflverse rows alone (Phase 30-10): no ESPN, only a faked odds fetch."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from src.config import settings
from src.lab import snapshots
from src.lab.snapshots import snapshot_nfl_odds
from src.models import GameOdds, NflverseGame
from tests.lab._snapshot_helpers import PAYLOAD, factory_for

NOW = datetime(2026, 9, 10, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def lab_db(pg_session):
    try:
        yield pg_session
    finally:
        pg_session.rollback()


@pytest.fixture(autouse=True)
def _cfg(monkeypatch):
    snapshots.reset_attempts()
    monkeypatch.setattr(settings, "odds_api_key", "test-key")
    monkeypatch.setattr(settings, "lab_odds_snapshot_enabled", True)
    monkeypatch.setattr(settings, "lab_odds_snapshot_interval_minutes", 360)
    monkeypatch.setattr(settings, "lab_odds_snapshot_near_kickoff_marks_minutes", "180,60")
    monkeypatch.setattr(settings, "lab_odds_snapshot_horizon_days", 8)
    monkeypatch.setattr(settings, "lab_odds_snapshot_max_calls_per_run", 16)
    yield
    snapshots.reset_attempts()


class Recorder:
    def __init__(self):
        self.calls = []

    async def __call__(self, home, away, sport, *, start_time=None, force_refresh=False):
        self.calls.append((home, away, sport, start_time, force_refresh))
        return dict(PAYLOAD)


def _game(gid, espn, home, away, kickoff, home_score=None):
    return NflverseGame(game_id=gid, season=2026, season_type="REG", week=1, home_team=home,
                        away_team=away, espn=espn, kickoff_utc=kickoff, home_score=home_score,
                        away_score=None if home_score is None else 10)


async def test_names_and_candidates_come_from_nflverse(lab_db, pg_db_engine):
    soon = NOW + timedelta(days=2)
    lab_db.add_all([
        _game("g1", "E1", "KC", "WAS", soon),                                  # upcoming, WAS -> WSH name
        _game("g2", "E2", "KC", "DEN", NOW - timedelta(days=1)),                # past
        _game("g3", "E3", "KC", "DEN", NOW + timedelta(days=1), home_score=3),  # final
        _game("g4", "E4", "KC", "DEN", None),                                   # no kickoff
        _game("g5", None, "KC", "DEN", soon),                                   # no ESPN id
        _game("g6", "E6", "KC", "DEN", NOW + timedelta(days=30)),               # beyond horizon
    ])
    lab_db.commit()
    rec = Recorder()
    counts = await snapshot_nfl_odds(factory_for(pg_db_engine), rec, NOW)
    assert (counts["due"], counts["fetched"], counts["failed"]) == (1, 1, 0)
    assert rec.calls == [("Kansas City Chiefs", "Washington Commanders", "nfl",
                          "2026-09-12T12:00:00Z", True)]
    lab_db.rollback()
    assert lab_db.execute(select(GameOdds.game_id)).scalars().all() == ["E1"]  # keyed by ESPN id


async def test_unknown_team_code_is_failed_without_raising(lab_db, pg_db_engine):
    lab_db.add(_game("g1", "E1", "ZZZ", "KC", NOW + timedelta(days=1)))
    lab_db.commit()
    rec = Recorder()
    counts = await snapshot_nfl_odds(factory_for(pg_db_engine), rec, NOW)
    assert (counts["attempted"], counts["failed"], counts["fetched"]) == (1, 1, 0)
    assert rec.calls == []


def test_snapshots_module_has_no_espn_reader():
    import inspect
    assert "get_summary" not in inspect.getsource(snapshots)
