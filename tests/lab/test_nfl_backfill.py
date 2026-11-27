"""Weekly-fit backfill: resumable, interrupt-safe, no transaction held during a fit."""
import pytest
from sqlalchemy import func, select

from src.lab import nfl_backfill
from src.lab.ratings import store
from src.models import RatingFit
from tests.lab._league import seed_league

MIN = 100


def _n_fits(db):
    db.rollback()
    return db.scalar(select(func.count()).select_from(RatingFit))


def test_backfill_resumable(lab_db):
    seed_league(lab_db)
    logs = []
    first = nfl_backfill.backfill_weekly_fits(lab_db, 2023, 2024, log=logs.append, min_plays=MIN)
    assert first["total"] == 6 and first["failed"] == 0
    assert first["fitted"] == _n_fits(lab_db) and first["fitted"] > 0
    assert first["fitted"] + first["skipped_no_plays"] == 6
    assert len(logs) == 6 and all("backfill" in line for line in logs)
    second = nfl_backfill.backfill_weekly_fits(lab_db, 2023, 2024, log=lambda _: None, min_plays=MIN)
    assert second["fitted"] == 0 and second["cached"] == first["fitted"]
    assert _n_fits(lab_db) == first["fitted"]


def test_backfill_interrupted_resume(lab_db, monkeypatch):
    seed_league(lab_db)
    real = nfl_backfill.ensure_fit
    calls = []

    def flaky(*a, **k):
        if len(calls) >= 3:
            raise KeyboardInterrupt
        calls.append(1)
        return real(*a, **k)

    monkeypatch.setattr(nfl_backfill, "ensure_fit", flaky)
    with pytest.raises(KeyboardInterrupt):
        nfl_backfill.backfill_weekly_fits(lab_db, 2023, 2024, log=lambda _: None, min_plays=MIN)
    done = _n_fits(lab_db)
    assert 0 < done <= 3  # finished weeks stay committed
    monkeypatch.setattr(nfl_backfill, "ensure_fit", real)
    rest = nfl_backfill.backfill_weekly_fits(lab_db, 2023, 2024, log=lambda _: None, min_plays=MIN)
    assert rest["cached"] == done and rest["failed"] == 0
    assert _n_fits(lab_db) == done + rest["fitted"]


def test_backfill_no_open_transaction(lab_db, monkeypatch):
    seed_league(lab_db)
    real = store.fit_ratings_from_frame
    seen = []

    def spy(*a, **k):
        seen.append(lab_db.in_transaction())
        return real(*a, **k)

    monkeypatch.setattr(store, "fit_ratings_from_frame", spy)
    out = nfl_backfill.backfill_weekly_fits(lab_db, 2023, 2024, log=lambda _: None, min_plays=MIN)
    assert out["fitted"] > 0 and seen and not any(seen)


def test_failure_is_counted_and_loop_continues(lab_db, monkeypatch):
    seed_league(lab_db)
    real = nfl_backfill.ensure_fit

    def boom(db, season, week, **k):
        if (season, week) == (2023, 2):
            raise RuntimeError("postgres://user:" + "secret" + "@host/db")
        return real(db, season, week, **k)

    logs = []
    monkeypatch.setattr(nfl_backfill, "ensure_fit", boom)
    out = nfl_backfill.backfill_weekly_fits(lab_db, 2023, 2024, log=logs.append, min_plays=MIN)
    assert out["failed"] == 1 and out["fitted"] > 0
    assert not any("secret" in line or "postgres" in line for line in logs)


def test_max_seconds_stops_cleanly(lab_db):
    seed_league(lab_db)
    out = nfl_backfill.backfill_weekly_fits(lab_db, 2023, 2024, log=lambda _: None, max_seconds=0,
                                            min_plays=MIN)
    assert out["remaining"] == out["total"] == 6 and out["fitted"] == 0
