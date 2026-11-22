"""Phase 15 scheduled jobs are registered, leader-gated and single-instance (T-15-11).

This is the one home for Phase 15 job-id registration assertions: plans 04, 06 and 10 append their
own job ids here. tests/test_phase11_contract.py is a frozen contract file and is never edited.
Single-run safety itself is 13.1's advisory lock (tests/test_scheduler_lease.py); here we only prove
the lab jobs go through `_gated`, which is what reaches that lock.
"""
import pytest

import main
from src.config import settings

LAB_JOBS = {
    # job id: (wrapped function name, trigger, interval kwargs)
    "lab_odds_snapshot": ("_run_lab_odds_snapshot", "interval", {"minutes": 30}),
    "lab_status_snapshot": ("_run_lab_status_snapshot", "interval", {"minutes": 5}),
    "lab_weather_capture": ("_run_lab_weather_capture", "interval", {"minutes": 15}),
    "lab_ratings_refresh": ("_run_lab_ratings_refresh", "interval", {"hours": 6}),
}


class FakeSched:
    def __init__(self):
        self.jobs = {}

    def add_job(self, fn, trigger, id=None, **kw):
        self.jobs[id] = (fn, trigger, kw)


def registered(monkeypatch, **setting_overrides):
    for name, value in setting_overrides.items():
        monkeypatch.setattr(settings, name, value)
    sched = FakeSched()
    main._register_core_jobs(sched)
    return sched


@pytest.mark.parametrize("job_id", sorted(LAB_JOBS))
def test_lab_jobs_are_registered_gated_and_single_instance(monkeypatch, job_id):
    sched = registered(monkeypatch, lab_odds_snapshot_enabled=True)
    assert job_id in sched.jobs
    fn, trigger, kw = sched.jobs[job_id]
    name, want_trigger, interval = LAB_JOBS[job_id]
    assert trigger == want_trigger
    assert fn.__name__ == name
    assert fn.__wrapped__ is getattr(main, name)  # reached through _gated (leader_gated wraps it)
    assert kw["max_instances"] == 1
    assert kw["coalesce"] is True
    assert kw["replace_existing"] is True
    for key, value in interval.items():
        assert kw[key] == value


def test_odds_job_is_absent_when_disabled_but_status_job_stays(monkeypatch):
    sched = registered(monkeypatch, lab_odds_snapshot_enabled=False)
    assert "lab_odds_snapshot" not in sched.jobs
    assert "lab_status_snapshot" in sched.jobs


def test_existing_jobs_are_untouched(monkeypatch):
    sched = registered(monkeypatch, lab_odds_snapshot_enabled=True)
    for job_id in ("purge_advice_cache", "resolve_predictions", "resolve_sgp_predictions",
                   "resolve_parlay_predictions", "nflverse_check", "sportradar_check"):
        assert job_id in sched.jobs
    assert sched.jobs["purge_advice_cache"][2] == {"hours": 1}
    assert sched.jobs["purge_advice_cache"][0].__name__ == "_purge_expired_advice_cache"


def test_wrappers_call_the_snapshot_functions(monkeypatch):
    """The thin wrappers pass SessionLocal, the real ESPN summary and the real Odds API fetch."""
    import asyncio
    from datetime import datetime
    from src.core import database
    from src.lab import snapshots

    seen = {}

    async def fake_odds(factory, get_summary, fetch_odds, now):
        seen["odds"] = (factory, get_summary, fetch_odds, now)
        return {"due": 0}

    def fake_status(factory, now):
        seen["status"] = (factory, now)
        return 7

    monkeypatch.setattr(snapshots, "snapshot_nfl_odds", fake_odds)
    monkeypatch.setattr(snapshots, "snapshot_player_status", fake_status)
    assert asyncio.run(main._run_lab_odds_snapshot()) == {"due": 0}
    assert main._run_lab_status_snapshot() == 7
    factory, get_summary, fetch_odds, now = seen["odds"]
    assert factory is database.SessionLocal
    assert get_summary == main.data.get_game_summary
    assert fetch_odds == main.odds_data.fetch_game_odds
    assert isinstance(now, datetime) and now.tzinfo is not None
    assert seen["status"][0] is database.SessionLocal


def test_weather_job_is_absent_when_disabled_and_present_by_default(monkeypatch):
    assert settings.lab_weather_enabled is True  # default: on
    assert "lab_weather_capture" in registered(monkeypatch).jobs
    assert "lab_weather_capture" not in registered(monkeypatch, lab_weather_enabled=False).jobs
    # the other lab jobs are not affected by the weather flag
    assert {"lab_odds_snapshot", "lab_status_snapshot"} <= set(
        registered(monkeypatch, lab_weather_enabled=False).jobs)


def test_open_meteo_is_not_a_registered_provider():
    """Frozen Phase 11 contract: weather uses upstream_client(provider='open_meteo') unregistered."""
    from src.providers import registry
    registry.ensure_loaded()
    assert "open_meteo" not in {p.key for p in registry.all_providers()}


def test_weather_wrapper_passes_a_pooled_client_and_the_real_fetch(monkeypatch):
    import asyncio
    from datetime import datetime
    from src.core import database
    from src.lab import weather

    seen = {}

    async def fake_capture(factory, fetch, now):
        seen["args"] = (factory, now)
        seen["fetch"] = fetch
        return {"inserted": 0}

    monkeypatch.setattr(weather, "capture_weather", fake_capture)
    assert asyncio.run(main._run_lab_weather_capture()) == {"inserted": 0}
    factory, now = seen["args"]
    assert factory is database.SessionLocal
    assert isinstance(now, datetime) and now.tzinfo is not None
    assert callable(seen["fetch"])


def test_ratings_refresh_job_is_on_by_default_every_six_hours_and_can_be_disabled(monkeypatch):
    """Plan 06: `lab_ratings_refresh` is leader-gated, single-instance, default every 6 hours."""
    assert settings.lab_ratings_enabled is True and settings.lab_ratings_refresh_hours == 6
    sched = registered(monkeypatch)
    assert "lab_ratings_refresh" in sched.jobs
    assert sched.jobs["lab_ratings_refresh"][2]["hours"] == 6
    assert "lab_ratings_refresh" not in registered(monkeypatch, lab_ratings_enabled=False).jobs
    assert registered(monkeypatch, lab_ratings_enabled=True, lab_ratings_refresh_hours=2).jobs["lab_ratings_refresh"][2]["hours"] == 2
    # the other lab jobs are not affected by the ratings flag
    assert {"lab_odds_snapshot", "lab_status_snapshot", "lab_weather_capture"} <= set(
        registered(monkeypatch, lab_ratings_enabled=False).jobs)


def test_ratings_wrapper_passes_the_session_factory_and_an_aware_now(monkeypatch):
    import asyncio
    from datetime import datetime
    from src.core import database
    from src.lab.ratings import store

    seen = {}

    async def fake_refresh(factory, now):
        seen["args"] = (factory, now)
        return {"targets": 0}

    monkeypatch.setattr(store, "refresh_current_ratings", fake_refresh)
    assert asyncio.run(main._run_lab_ratings_refresh()) == {"targets": 0}
    factory, now = seen["args"]
    assert factory is database.SessionLocal
    assert isinstance(now, datetime) and now.tzinfo is not None


# ---------------------------------------------------------------------------------------------------
# Plan 15-10: the live writer and the live grader
# ---------------------------------------------------------------------------------------------------

LIVE_JOBS = {
    "lab_live_writer": ("_run_lab_live_writer", {"minutes": 10}),
    "lab_live_grader": ("_run_lab_live_grader", {"minutes": 15}),
}


@pytest.mark.parametrize("job_id", sorted(LIVE_JOBS))
def test_live_writer_and_grader_are_registered_gated_and_single_instance(monkeypatch, job_id):
    assert settings.lab_live_enabled is True and settings.lab_live_interval_minutes == 10   # default: on, 10 minutes
    sched = registered(monkeypatch)
    assert job_id in sched.jobs
    fn, trigger, kw = sched.jobs[job_id]
    name, interval = LIVE_JOBS[job_id]
    assert trigger == "interval" and fn.__name__ == name
    assert fn.__wrapped__ is getattr(main, name)           # reached through _gated (leader_gated wraps it)
    assert kw["max_instances"] == 1 and kw["coalesce"] is True and kw["replace_existing"] is True
    for key, value in interval.items():
        assert kw[key] == value


def test_live_jobs_are_absent_when_disabled_and_the_interval_is_a_setting(monkeypatch):
    sched = registered(monkeypatch, lab_live_enabled=False)
    assert "lab_live_writer" not in sched.jobs and "lab_live_grader" not in sched.jobs
    assert {"lab_odds_snapshot", "lab_ratings_refresh"} <= set(sched.jobs)          # others unaffected
    assert registered(monkeypatch, lab_live_enabled=True, lab_live_interval_minutes=5
                      ).jobs["lab_live_writer"][2]["minutes"] == 5


def test_live_wrappers_pass_the_session_factory_and_an_aware_now(monkeypatch):
    import asyncio
    from datetime import datetime
    from src.core import database
    from src.lab import live

    seen = {}

    async def fake_writer(factory, now):
        seen["writer"] = (factory, now)
        return {"written": 0}

    monkeypatch.setattr(live, "run_live_writer", fake_writer)
    assert asyncio.run(main._run_lab_live_writer()) == {"written": 0}
    factory, now = seen["writer"]
    assert factory is database.SessionLocal and isinstance(now, datetime) and now.tzinfo is not None

    closed = []

    class FakeDb:
        def close(self):
            closed.append(True)

    monkeypatch.setattr(database, "SessionLocal", lambda: FakeDb())
    from src.lab import publish as publishing
    monkeypatch.setattr(live, "grade_live_predictions", lambda db, now: {"graded": 3, "aware": now.tzinfo is not None})
    monkeypatch.setattr(publishing, "enforce_interval_rule", lambda db, now: {"checked": 2, "retired": 1})
    assert main._run_lab_live_grader() == {"graded": 3, "aware": True, "retired_provisional": 1}
    assert closed == [True]                                  # the grader's Session is always closed


def test_the_advice_purge_job_is_untouched_by_the_live_jobs(monkeypatch):
    sched = registered(monkeypatch)
    assert sched.jobs["purge_advice_cache"][2] == {"hours": 1}
    assert sched.jobs["purge_advice_cache"][0].__name__ == "_purge_expired_advice_cache"


# ---------------------------------------------------------------------------------------------------
# Plan 15.1-07: the NBA live writer and grader
# ---------------------------------------------------------------------------------------------------

NBA_LIVE_JOBS = {
    "lab_nba_live_writer": ("_run_lab_nba_live_writer", {"minutes": 10}),
    "lab_nba_live_grader": ("_run_lab_nba_live_grader", {"minutes": 15}),
}


@pytest.mark.parametrize("job_id", sorted(NBA_LIVE_JOBS))
def test_nba_live_jobs_are_registered_gated_and_single_instance(monkeypatch, job_id):
    assert settings.lab_nba_live_enabled is True
    sched = registered(monkeypatch)
    assert job_id in sched.jobs
    fn, trigger, kw = sched.jobs[job_id]
    name, interval = NBA_LIVE_JOBS[job_id]
    assert trigger == "interval" and fn.__name__ == name
    assert fn.__wrapped__ is getattr(main, name)
    assert kw["max_instances"] == 1 and kw["coalesce"] is True and kw["replace_existing"] is True
    for key, value in interval.items():
        assert kw[key] == value


def test_nba_live_jobs_follow_both_toggles(monkeypatch):
    for overrides in ({"lab_nba_live_enabled": False}, {"lab_live_enabled": False}):
        sched = registered(monkeypatch, **overrides)
        assert "lab_nba_live_writer" not in sched.jobs and "lab_nba_live_grader" not in sched.jobs
    assert {"lab_live_writer", "lab_live_grader"} <= set(registered(monkeypatch, lab_live_enabled=True, lab_nba_live_enabled=False).jobs)


def test_nba_live_wrappers_pass_the_session_factory_and_an_aware_now(monkeypatch):
    import asyncio
    from datetime import datetime
    from src.core import database
    from src.lab.nba import live as nba_live

    seen = {}

    async def fake_writer(factory, now):
        seen["writer"] = (factory, now)
        return {"written": 0}

    monkeypatch.setattr(nba_live, "run_nba_live_writer", fake_writer)
    assert asyncio.run(main._run_lab_nba_live_writer()) == {"written": 0}
    factory, now = seen["writer"]
    assert factory is database.SessionLocal and isinstance(now, datetime) and now.tzinfo is not None

    closed = []

    class FakeDb:
        def close(self):
            closed.append(True)

    monkeypatch.setattr(database, "SessionLocal", lambda: FakeDb())
    monkeypatch.setattr(nba_live, "grade_nba_live_predictions",
                        lambda db, now: {"graded": 2, "aware": now.tzinfo is not None})
    assert main._run_lab_nba_live_grader() == {"graded": 2, "aware": True}
    assert closed == [True]


# ---------------------------------------------------------------------------------------------------
# Plan 15.1-24: the typed (margin, total, player stat) live writer and grader
# ---------------------------------------------------------------------------------------------------

VALUE_LIVE_JOBS = {
    "lab_value_live_writer": ("_run_lab_value_live_writer", {"minutes": 10}),
    "lab_value_live_grader": ("_run_lab_value_live_grader", {"minutes": 15}),
}


@pytest.mark.parametrize("job_id", sorted(VALUE_LIVE_JOBS))
def test_value_live_jobs_are_registered_gated_and_single_instance(monkeypatch, job_id):
    sched = registered(monkeypatch)
    assert job_id in sched.jobs
    fn, trigger, kw = sched.jobs[job_id]
    name, interval = VALUE_LIVE_JOBS[job_id]
    assert trigger == "interval" and fn.__name__ == name
    assert fn.__wrapped__ is getattr(main, name)
    assert kw["max_instances"] == 1 and kw["coalesce"] is True and kw["replace_existing"] is True
    for key, value in interval.items():
        assert kw[key] == value


def test_value_live_jobs_follow_the_live_toggle(monkeypatch):
    sched = registered(monkeypatch, lab_live_enabled=False)
    assert "lab_value_live_writer" not in sched.jobs and "lab_value_live_grader" not in sched.jobs
    sched = registered(monkeypatch, lab_live_enabled=True)
    assert {"lab_value_live_writer", "lab_value_live_grader"} <= set(sched.jobs)


def test_value_live_wrappers_pass_the_session_factory_and_an_aware_now(monkeypatch):
    import asyncio
    from datetime import datetime
    from src.core import database
    from src.lab import live_values

    seen = {}

    async def fake_writer(factory, now):
        seen["writer"] = (factory, now)
        return {"written": 0}

    async def fake_grader(factory, now):
        seen["grader"] = (factory, now)
        return {"graded": 0}

    monkeypatch.setattr(live_values, "run_live_value_writer", fake_writer)
    monkeypatch.setattr(live_values, "run_live_value_grader", fake_grader)
    assert asyncio.run(main._run_lab_value_live_writer()) == {"written": 0}
    assert asyncio.run(main._run_lab_value_live_grader()) == {"graded": 0}
    for key in ("writer", "grader"):
        factory, now = seen[key]
        assert factory is database.SessionLocal and isinstance(now, datetime) and now.tzinfo is not None


# ---------------------------------------------------------------------------------------------------
# Plan 15.1-15: the NBA ratings refresh
# ---------------------------------------------------------------------------------------------------

def test_nba_ratings_refresh_is_registered_gated_and_toggled(monkeypatch):
    assert settings.lab_nba_ratings_enabled is True
    sched = registered(monkeypatch)
    fn, trigger, kw = sched.jobs["lab_nba_ratings_refresh"]
    assert trigger == "interval" and fn.__name__ == "_run_lab_nba_ratings_refresh"
    assert fn.__wrapped__ is main._run_lab_nba_ratings_refresh
    assert kw["hours"] == 6 and kw["max_instances"] == 1 and kw["coalesce"] is True
    assert "lab_nba_ratings_refresh" not in registered(monkeypatch, lab_nba_ratings_enabled=False).jobs


def test_nba_ratings_wrapper_passes_the_session_factory_and_an_aware_now(monkeypatch):
    import asyncio
    from datetime import datetime
    from src.core import database
    from src.lab.nba import ratings as nba_ratings

    seen = {}

    async def fake(factory, now):
        seen["args"] = (factory, now)
        return {"fitted": 0}

    monkeypatch.setattr(nba_ratings, "refresh_nba_ratings", fake)
    assert asyncio.run(main._run_lab_nba_ratings_refresh()) == {"fitted": 0}
    factory, now = seen["args"]
    assert factory is database.SessionLocal and isinstance(now, datetime) and now.tzinfo is not None


# ---------------------------------------------------------------------------------------------------
# Plan 15.1-10: the Lab job partition and its own tick
# ---------------------------------------------------------------------------------------------------

def test_lab_job_runner_is_registered_gated_and_single_instance(monkeypatch):
    sched = FakeSched()
    monkeypatch.setattr(settings, "provider_runner_enabled", True)
    monkeypatch.setattr(settings, "lab_runner_enabled", True)
    main._register_provider_runner_job(sched)
    main._register_lab_runner_job(sched)
    fn, trigger, kw = sched.jobs["lab_job_runner"]
    assert trigger == "interval" and fn.__name__ == "_run_lab_jobs"
    assert fn.__wrapped__ is not None
    assert kw["max_instances"] == 1 and kw["coalesce"] is True and kw["replace_existing"] is True
    assert kw["seconds"] == settings.provider_job_tick_seconds
    assert "run_provider_jobs" in sched.jobs


def test_lab_job_runner_does_not_depend_on_the_provider_runner(monkeypatch):
    """SRV-WR-06: the Lab tick has its own switch; the provider runner switch no longer removes it."""
    sched = FakeSched()
    monkeypatch.setattr(settings, "provider_runner_enabled", False)
    monkeypatch.setattr(settings, "lab_runner_enabled", True)
    main._register_provider_runner_job(sched)
    main._register_lab_runner_job(sched)
    assert set(sched.jobs) == {"lab_job_runner"}
    off = FakeSched()
    monkeypatch.setattr(settings, "lab_runner_enabled", False)
    main._register_lab_runner_job(off)
    assert off.jobs == {}


def _tick_kwargs(monkeypatch, tick):
    import asyncio
    from src.jobs import budget, runner
    seen = {}

    async def fake(factory, **kw):
        seen.update(kw)
        return 0

    monkeypatch.setattr(runner, "run_provider_jobs_once", fake)
    monkeypatch.setattr(budget, "make_budget_resolver", lambda factory: "resolver")
    assert asyncio.run(tick.__wrapped__()) == 0
    return seen


def test_provider_tick_excludes_and_lab_tick_selects_the_lab_partition(monkeypatch):
    from src.jobs.partitions import LAB_JOB_TYPES
    provider = _tick_kwargs(monkeypatch, main._run_provider_jobs)
    assert provider["exclude_job_types"] == LAB_JOB_TYPES and "job_types" not in provider
    lab = _tick_kwargs(monkeypatch, main._run_lab_jobs)
    assert lab["job_types"] == LAB_JOB_TYPES and lab["max_jobs"] == 1
    assert lab.get("budget_resolver") is None and "exclude_job_types" not in lab


def test_every_lab_handler_is_in_the_lab_partition():
    from src.jobs import registry
    from src.jobs.partitions import LAB_JOB_TYPES
    from src.lab import jobs as lab_jobs
    snap = registry.snapshot_state()
    try:
        lab_jobs.register()
        assert lab_jobs.JOB_TYPE in LAB_JOB_TYPES
        lab_types = {jt for _, jt in registry.registered_job_types() if jt.startswith("lab_")}
        assert lab_types <= set(LAB_JOB_TYPES)
    finally:
        registry.restore_state(snap)


def test_prop_snapshot_job_is_absent_when_the_toggle_is_off(monkeypatch):
    sched = registered(monkeypatch, lab_prop_snapshot_enabled=False)
    assert "lab_prop_snapshot" not in sched.jobs


def test_prop_snapshot_job_is_gated_and_single_instance_when_on(monkeypatch):
    sched = registered(monkeypatch, lab_prop_snapshot_enabled=True)
    fn, trigger, kw = sched.jobs["lab_prop_snapshot"]
    assert trigger == "interval" and kw["minutes"] == 15
    assert fn.__wrapped__ is main._run_lab_prop_snapshot
    assert kw["max_instances"] == 1 and kw["coalesce"] is True


# ---- plan 15.1-18: the lab_run handler ------------------------------------------------------------------

def test_lab_run_handler_is_registered_once_and_lives_in_the_lab_partition():
    from src.jobs import registry
    from src.jobs.partitions import LAB_JOB_TYPES
    from src.lab import jobs as lab_jobs
    lab_jobs.register()
    lab_jobs.register()
    assert [k for k in registry.registered_job_types() if k == (None, "lab_run")] == [(None, "lab_run")]
    assert isinstance(registry.get_handler(None, "lab_run"), lab_jobs.LabRunHandler)
    assert lab_jobs.RUN_JOB_TYPE in LAB_JOB_TYPES


def test_lab_runner_claims_lab_run_and_the_provider_runner_does_not(pg_session):
    from datetime import datetime
    from src.jobs import runner
    from src.jobs.partitions import LAB_JOB_TYPES
    from src.lab import jobs as lab_jobs
    now = datetime(2026, 11, 10, 12, 0, 0)
    lab_jobs.register()
    job, _ = lab_jobs.enqueue_lab_run(pg_session, 5, now=now)
    pg_session.commit()
    assert runner.claim_next(pg_session, "w", now, exclude_job_types=LAB_JOB_TYPES) is None
    claimed = runner.claim_next(pg_session, "w", now, job_types=LAB_JOB_TYPES)
    assert claimed is not None and claimed.id == job.id and claimed.job_type == "lab_run"


# ---- plan 15.1-22: the lab_export handler and the hourly cleanup --------------------------------------------

def test_lab_export_handler_is_registered_once_and_lives_in_the_lab_partition():
    from src.jobs import registry
    from src.jobs.partitions import LAB_JOB_TYPES
    from src.lab import jobs as lab_jobs
    lab_jobs.register()
    lab_jobs.register()
    assert [k for k in registry.registered_job_types() if k == (None, "lab_export")] == [(None, "lab_export")]
    assert isinstance(registry.get_handler(None, "lab_export"), lab_jobs.LabExportHandler)
    assert lab_jobs.EXPORT_JOB_TYPE in LAB_JOB_TYPES


def test_lab_export_cleanup_is_registered_hourly_gated_and_single_instance(monkeypatch):
    sched = registered(monkeypatch)
    fn, trigger, kw = sched.jobs["lab_export_cleanup"]
    assert trigger == "interval" and kw["hours"] == 1
    assert fn.__wrapped__ is main._run_lab_export_cleanup
    assert kw["max_instances"] == 1 and kw["coalesce"] is True and kw["replace_existing"] is True


def test_lab_export_cleanup_wrapper_passes_the_session_factory(monkeypatch):
    from src.core import database
    from src.lab import exports
    seen = {}
    monkeypatch.setattr(exports, "cleanup_expired", lambda factory: seen.setdefault("f", factory) and {"expired": 0})
    assert main._run_lab_export_cleanup() == {"expired": 0}
    assert seen["f"] is database.SessionLocal
