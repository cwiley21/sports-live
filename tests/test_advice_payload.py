import datetime as dt

import main


def test_build_data_status_marks_missing_fields():
    now = dt.datetime(2026, 3, 4, 12, 0, 0)

    data_status = main._build_data_status(
        now=now,
        odds_fetched_at=None,
        form_updated_at=None,
        availability_updated_at=None,
        has_form=False,
        has_availability=False,
        has_odds=False,
    )

    assert data_status["missing_fields"] == ["form", "availability", "odds"]
    assert data_status["stale"] is True


def test_build_data_status_stale_when_old():
    now = dt.datetime(2026, 3, 4, 12, 0, 0)
    old = now - dt.timedelta(hours=2)

    data_status = main._build_data_status(
        now=now,
        odds_fetched_at=old,
        form_updated_at=old,
        availability_updated_at=old,
        has_form=True,
        has_availability=True,
        has_odds=True,
    )

    assert data_status["stale"] is True
    assert data_status["last_updated"] == old.isoformat()
