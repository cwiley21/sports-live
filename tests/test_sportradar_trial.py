"""Trial clock / purge-state rules (13-13)."""
from datetime import date, datetime, timedelta

import pytest

from src.config import settings
from src.models import AnalyticsValue
from src.sportradar import trial
from src.sportradar.purge import PURGE_COMMAND
from tests._admin_helpers import make_engine_session

TODAY = date(2026, 11, 12)


def _ends(days_to_purge):
    return TODAY + timedelta(days=days_to_purge) - timedelta(days=trial.PURGE_GRACE_DAYS)


@pytest.mark.parametrize("days,state", [(8, "neutral"), (7, "warn"), (0, "warn"), (-1, "overdue")])
def test_boundaries(days, state):
    info = trial.purge_state(_ends(days), 5, TODAY)
    assert info["state"] == state and info["days_to_purge"] == days
    assert info["purge_due_on"] == TODAY + timedelta(days=days)


def test_no_values_wins_over_overdue_date():
    assert trial.purge_state(_ends(-40), 0, TODAY)["state"] == "none"
    assert trial.purge_state(None, 0, TODAY)["state"] == "none"


def test_not_set_when_stored_without_date():
    info = trial.purge_state(None, 3, TODAY)
    assert info == {"state": "not_set", "purge_due_on": None, "days_to_purge": None}


def _av(source, n, fetched):
    return AnalyticsValue(
        metric_key="m", calc_version=1, source_key=source, sport="nba", entity_type="player",
        entity_key=f"e{n}", scope="season", period_key="2026", version=1, value_num=1.0,
        content_hash="h", fetched_at=fetched, available_at=fetched)


def test_summary_seeded(monkeypatch):
    _, Session = make_engine_session()
    db = Session()
    monkeypatch.setattr(settings, "sportradar_trial_ends_on", date(2026, 10, 20))
    empty = trial.trial_summary(db, TODAY)
    assert empty["stored_count"] == 0 and empty["purge_state"] == "none"
    assert empty["oldest_fetched_at"] is None and empty["purge_command"] == PURGE_COMMAND
    db.add_all([_av("sportradar", 1, datetime(2026, 10, 5)), _av("sportradar", 2, datetime(2026, 10, 9)),
                _av("nflverse", 3, datetime(2026, 1, 1))])
    db.commit()
    out = trial.trial_summary(db, TODAY)
    assert out["stored_count"] == 2 and out["oldest_fetched_at"] == "2026-10-05T00:00:00Z"
    assert out["trial_ends_on"] == "2026-10-20" and out["purge_due_on"] == "2026-11-19"
    assert out["days_to_purge"] == 7 and out["purge_state"] == "warn"
    monkeypatch.setattr(settings, "sportradar_trial_ends_on", None)
    assert trial.trial_summary(db, TODAY)["purge_state"] == "not_set"
