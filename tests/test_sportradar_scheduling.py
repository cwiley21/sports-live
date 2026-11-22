"""Sportradar daily check, gated enqueue, registration, manual entry point and main.py wiring (13-15)."""
import asyncio
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from src.config.settings import settings
from src.jobs import budget
from src.jobs import registry as job_registry
from src.jobs import runner
from src.models import ProviderJob
from src.providers import registry as provider_registry
from src.sportradar import scheduling
from tests._pgdb import file_engine, session_factory
from tests.sportradar_fixture_provider import install_sportradar_fixtures

T0 = datetime(2026, 11, 12, 12, 0, 0)
KEY = "FAKE-SECRET-0123456789abcdef"


@pytest.fixture(autouse=True)
def state(monkeypatch):
    provider_registry.restore_state({"specs": {}, "aliases": {}, "loaded": False})
    provider_registry.ensure_loaded()
    saved = job_registry.snapshot_state()
    scheduling.register()
    monkeypatch.setattr(settings, "sportradar_daily_call_cap", 1000)
    yield
    job_registry.restore_state(saved)


@pytest.fixture
def factory(tmp_path):
    return session_factory(file_engine(tmp_path))


def set_flags(monkeypatch, enabled, key):
    monkeypatch.setattr(settings, "sportradar_enabled", enabled)
    monkeypatch.setattr(settings, "sportradar_api_key", key)


def count(factory):
    with factory() as db:
        return db.execute(select(func.count()).select_from(ProviderJob)).scalar_one()


def jobs(factory):
    with factory() as db:
        return [(j.job_type, j.partition_key, j.max_attempts) for j in
                db.execute(select(ProviderJob).order_by(ProviderJob.id)).scalars()]


def run_check(factory, now=T0):
    assert scheduling.enqueue_sportradar_check(factory, now=now)
    resolver = budget.make_budget_resolver(factory, lambda: now)
    asyncio.run(runner.run_provider_jobs_once(factory, now_fn=lambda: now, max_jobs=1, budget_resolver=resolver))


def add_succeeded(factory, job_type, partition, finished):
    with factory() as db:
        db.add(ProviderJob(provider="sportradar", job_type=job_type, partition_key=partition,
                           status="succeeded", attempts=1, max_attempts=1, run_after=finished,
                           created_at=finished, updated_at=finished, finished_at=finished))
        db.commit()


def test_current_season_year():
    assert scheduling.current_season_year(date(2026, 11, 12)) == 2026
    assert scheduling.current_season_year(date(2026, 10, 1)) == 2026
    assert scheduling.current_season_year(date(2026, 4, 10)) == 2025


@pytest.mark.parametrize("enabled,key", [(False, KEY), (True, None), (True, ""), (False, None)])
def test_disabled_or_keyless_touches_nothing(monkeypatch, enabled, key):
    set_flags(monkeypatch, enabled, key)

    def boom():
        raise AssertionError("session opened")
    assert scheduling.enqueue_sportradar_check(boom) is False


def test_enqueue_once_then_duplicate(monkeypatch, factory):
    set_flags(monkeypatch, False, KEY)
    assert scheduling.enqueue_sportradar_check(factory, now=T0) is False
    assert count(factory) == 0
    set_flags(monkeypatch, True, KEY)
    assert scheduling.enqueue_sportradar_check(factory, now=T0) is True
    assert scheduling.enqueue_sportradar_check(factory, now=T0) is False
    assert jobs(factory) == [("sportradar_check", "check:all", 1)]


def test_check_fetches_yesterday_once_and_enqueues_reference(monkeypatch, factory):
    fx = install_sportradar_fixtures(monkeypatch, key=KEY)
    run_check(factory)
    assert len(fx.calls) == 1
    assert fx.calls[0]["path"].endswith("games/2026/11/11/schedule.json")
    got = jobs(factory)
    assert ("sportradar_reference", "reference:all", 1) in got
    assert not [j for j in got if j[0] == "sportradar_season"]
    with factory() as db:
        job = db.execute(select(ProviderJob).where(ProviderJob.job_type == "sportradar_check")).scalar_one()
        assert job.status == "succeeded"
        assert '"check_report"' in job.cursor_json and '"total_games"' in job.cursor_json


def test_check_enqueues_seasons_after_reference(monkeypatch, factory):
    install_sportradar_fixtures(monkeypatch, key=KEY)
    add_succeeded(factory, "sportradar_reference", "reference:all", T0 - timedelta(days=3))
    run_check(factory)
    got = jobs(factory)
    assert ("sportradar_season", "season:2026:REG", 1) in got
    assert ("sportradar_season", "season:2025:REG", 1) in got
    assert not [j for j in got if j[1].endswith(":PST")]  # November
    assert sum(1 for j in got if j[0] == "sportradar_reference") == 1  # only the seeded one


def test_check_skips_recent_and_ever_succeeded_seasons(monkeypatch, factory):
    install_sportradar_fixtures(monkeypatch, key=KEY)
    add_succeeded(factory, "sportradar_reference", "reference:all", T0 - timedelta(days=3))
    add_succeeded(factory, "sportradar_season", "season:2026:REG", T0 - timedelta(days=2))
    add_succeeded(factory, "sportradar_season", "season:2025:REG", T0 - timedelta(days=200))
    run_check(factory)
    assert count(factory) == 4  # 3 seeded + the check itself


def test_check_postseason_in_summer(monkeypatch, factory):
    install_sportradar_fixtures(monkeypatch, key=KEY)
    now = datetime(2026, 5, 10, 12, 0, 0)
    add_succeeded(factory, "sportradar_reference", "reference:all", now - timedelta(days=3))
    run_check(factory, now)
    assert ("sportradar_season", "season:2025:PST", 1) in jobs(factory)


def test_stale_reference_requeues_reference_only(monkeypatch, factory):
    install_sportradar_fixtures(monkeypatch, key=KEY)
    add_succeeded(factory, "sportradar_reference", "reference:all", T0 - timedelta(days=45))
    run_check(factory)
    got = jobs(factory)
    assert sum(1 for j in got if j[0] == "sportradar_reference") == 2
    assert not [j for j in got if j[0] == "sportradar_season"]


def test_register_idempotent():
    scheduling.register()
    scheduling.register()
    types = {k[1] for k in job_registry.registered_job_types() if k[0] == "sportradar"}
    assert types == {"sportradar_reference", "sportradar_season", "sportradar_check"}


def test_manual_entry_guard_and_args(monkeypatch, factory, capsys):
    import src.core.database as database
    monkeypatch.setattr(database, "SessionLocal", factory)
    set_flags(monkeypatch, False, None)
    assert scheduling.main(["season", "2026", "BOGUS"]) == 2
    assert scheduling.main(["season", "x", "REG"]) == 2
    assert scheduling.main(["bogus"]) == 2
    capsys.readouterr()
    assert scheduling.main(["reference"]) == 0
    assert capsys.readouterr().out.strip() == "disabled: set SPORTRADAR_ENABLED and SPORTRADAR_API_KEY"
    assert count(factory) == 0
    set_flags(monkeypatch, True, KEY)
    assert scheduling.main(["season", "2026", "REG"]) == 0
    assert scheduling.main(["season", "2026", "REG"]) == 0
    out = capsys.readouterr().out
    assert out.split() == ["queued", "already", "queued"]
    assert KEY not in out
    assert jobs(factory) == [("sportradar_season", "season:2026:REG", 1)]


def test_main_wiring(monkeypatch):
    import main
    # conftest turns the dev bypass on (anonymous -> dev user -> 403); production answers 401.
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    opts = main.SPORTRADAR_CHECK_JOB_OPTIONS
    assert opts["id"] == "sportradar_check"
    assert (opts["hour"], opts["minute"], opts["timezone"]) == (18, 30, "UTC")
    saved = job_registry.snapshot_state()
    try:
        job_registry.restore_state({k: v for k, v in saved.items() if k[0] != "sportradar"})
        main._load_provider_layer()
        types = {k[1] for k in job_registry.registered_job_types() if k[0] == "sportradar"}
        assert {"sportradar_check", "sportradar_reference", "sportradar_season"} <= types
    finally:
        job_registry.restore_state(saved)
    # Mounted and role-gated: an anonymous caller is refused (404 would mean it is not mounted).
    client = TestClient(main.app)
    assert client.get("/sportradar/preview").status_code == 401
    assert client.get("/admin/providers").status_code == 401  # same answer as other role-gated routes


def test_cron_callable_noop_when_disabled(monkeypatch, factory):
    import main
    import src.core.database as database
    monkeypatch.setattr(database, "SessionLocal", factory)
    set_flags(monkeypatch, False, KEY)
    assert main._enqueue_sportradar_check() is False
    assert count(factory) == 0


def add_failed(factory, job_type, partition, at, cursor=None, attempts=1, max_attempts=1):
    with factory() as db:
        db.add(ProviderJob(provider="sportradar", job_type=job_type, partition_key=partition,
                           status="failed", attempts=attempts, max_attempts=max_attempts, run_after=at,
                           cursor_json=cursor, last_error="boom", created_at=at, updated_at=at,
                           finished_at=at))
        db.commit()


def test_failed_check_does_not_stop_next_days_check(monkeypatch, factory):
    # CR-01: a single failed check (one attempt) used to block every later daily enqueue.
    install_sportradar_fixtures(monkeypatch, key=KEY, responses={"schedule.json": (500, {"message": "x"})})
    run_check(factory)
    with factory() as db:
        job = db.execute(select(ProviderJob).where(ProviderJob.job_type == "sportradar_check")).scalar_one()
        assert (job.status, job.attempts, job.max_attempts) == ("failed", 1, 1)
    install_sportradar_fixtures(monkeypatch, key=KEY)
    run_check(factory, T0 + timedelta(days=1))  # asserts the enqueue returned True
    with factory() as db:
        checks = db.execute(select(ProviderJob).where(ProviderJob.job_type == "sportradar_check")).scalars().all()
        assert [(c.status, c.attempts, c.max_attempts) for c in checks] == [("succeeded", 1, 1)]
    assert ("sportradar_reference", "reference:all", 1) in jobs(factory)


def test_exhausted_reference_is_requeued_with_cursor_kept(monkeypatch, factory):
    install_sportradar_fixtures(monkeypatch, key=KEY)
    add_failed(factory, "sportradar_reference", "reference:all", T0 - timedelta(days=1),
               cursor='{"teams": ["a", "b"], "team_index": 1}')
    run_check(factory)
    with factory() as db:
        refs = db.execute(select(ProviderJob).where(ProviderJob.job_type == "sportradar_reference")).scalars().all()
        assert len(refs) == 1
        assert (refs[0].status, refs[0].attempts, refs[0].max_attempts) == ("queued", 0, 1)
        assert refs[0].last_error is None and refs[0].finished_at is None
        assert '"team_index": 1' in refs[0].cursor_json


def test_exhausted_season_requeued_after_reference(monkeypatch, factory):
    install_sportradar_fixtures(monkeypatch, key=KEY)
    add_succeeded(factory, "sportradar_reference", "reference:all", T0 - timedelta(days=3))
    add_failed(factory, "sportradar_season", "season:2026:REG", T0 - timedelta(days=1))
    run_check(factory)
    with factory() as db:
        rows = db.execute(select(ProviderJob).where(
            ProviderJob.partition_key == "season:2026:REG")).scalars().all()
        assert [(r.status, r.attempts) for r in rows] == [("queued", 0)]
    assert ("sportradar_season", "season:2025:REG", 1) in jobs(factory)


def test_failed_job_with_attempts_left_is_not_duplicated(monkeypatch, factory):
    set_flags(monkeypatch, True, KEY)
    add_failed(factory, "sportradar_check", "check:all", T0, attempts=0, max_attempts=1)
    assert scheduling.enqueue_sportradar_check(factory, now=T0) is False
    with factory() as db:
        assert db.execute(select(ProviderJob.status)).scalars().all() == ["failed"]


def test_manual_entry_requeues_exhausted_job(monkeypatch, factory, capsys):
    import src.core.database as database
    monkeypatch.setattr(database, "SessionLocal", factory)
    set_flags(monkeypatch, True, KEY)
    add_failed(factory, "sportradar_season", "season:2026:REG", T0)
    assert scheduling.main(["season", "2026", "REG"]) == 0
    assert capsys.readouterr().out.strip() == "queued"
    with factory() as db:
        assert db.execute(select(ProviderJob.status)).scalars().all() == ["queued"]
