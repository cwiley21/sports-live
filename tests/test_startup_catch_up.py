"""Start-up catch-up: ratings refreshes run shortly after start, and a missed nflverse daily check is queued.

The daily check is a fixed-time cron, so a day the process was down at 18:30 UTC (or restarted across it)
never checks, and NFL analytics turn stale. Interval jobs would otherwise wait a full interval after start.
"""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

import main
from src.config.settings import settings
from src.models import ProviderHealth, ProviderJob
from tests._pgdb import file_engine, session_factory

NOW = datetime(2026, 11, 21, 14, 0, tzinfo=timezone.utc)


class FakeSched:
    def __init__(self):
        self.jobs = {}

    def add_job(self, fn, trigger, id=None, **kw):
        self.jobs[id] = (fn, trigger, kw)


@pytest.fixture
def factory(tmp_path):
    return session_factory(file_engine(tmp_path))


def _registered(monkeypatch, **overrides):
    for name, value in overrides.items():
        monkeypatch.setattr(settings, name, value)
    sched = FakeSched()
    main._register_core_jobs(sched)
    return sched


def _checks(factory):
    with factory() as db:
        return db.execute(select(ProviderJob).where(
            ProviderJob.provider == "nflverse", ProviderJob.job_type == "nflverse_check")).scalars().all()


def _health(factory, last):
    with factory() as db:
        db.add(ProviderHealth(provider="nflverse", job_type="nflverse_check", last_success_at=last))
        db.commit()


@pytest.mark.parametrize("job_id", ["lab_ratings_refresh", "lab_nba_ratings_refresh"])
def test_ratings_refresh_runs_shortly_after_start(monkeypatch, job_id):
    sched = _registered(monkeypatch, lab_ratings_enabled=True, lab_nba_ratings_enabled=True)
    before = datetime.now(timezone.utc)
    fn, trigger, kw = sched.jobs[job_id]
    assert trigger == "interval" and hasattr(fn, "__wrapped__")
    first = kw["next_run_time"]
    assert before + main.STARTUP_RUN_DELAY - timedelta(seconds=5) <= first
    assert first <= datetime.now(timezone.utc) + main.STARTUP_RUN_DELAY + timedelta(seconds=5)


def test_catch_up_is_a_gated_one_off_after_start(monkeypatch):
    sched = _registered(monkeypatch)
    fn, trigger, kw = sched.jobs["nflverse_catch_up"]
    assert trigger == "date" and fn.__wrapped__ is main._nflverse_catch_up
    assert kw["run_date"] > datetime.now(timezone.utc)
    assert "nflverse_check" in sched.jobs  # the daily cron is unchanged


def test_catch_up_queues_a_check_when_never_checked(monkeypatch, factory):
    monkeypatch.setattr(settings, "nflverse_enabled", True)
    assert main._nflverse_catch_up(factory, now=NOW) is True
    assert len(_checks(factory)) == 1


def test_catch_up_queues_a_check_when_last_success_is_old(monkeypatch, factory):
    monkeypatch.setattr(settings, "nflverse_enabled", True)
    _health(factory, (NOW - timedelta(days=10)).replace(tzinfo=None))
    assert main._nflverse_catch_up(factory, now=NOW) is True
    assert len(_checks(factory)) == 1


def test_catch_up_skips_a_recent_check(monkeypatch, factory):
    monkeypatch.setattr(settings, "nflverse_enabled", True)
    _health(factory, (NOW - timedelta(hours=3)).replace(tzinfo=None))
    assert main._nflverse_catch_up(factory, now=NOW) is False
    assert _checks(factory) == []


def test_catch_up_is_a_no_op_when_nflverse_is_off(monkeypatch, factory):
    monkeypatch.setattr(settings, "nflverse_enabled", False)
    assert main._nflverse_catch_up(factory, now=NOW) is False
    assert _checks(factory) == []
