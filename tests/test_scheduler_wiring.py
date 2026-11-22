"""Scheduler wiring (11-18): leader-gated jobs, provider runner tick, ESPN ingest health."""
import asyncio
import re
from pathlib import Path

import pytest
from sqlalchemy import select

import main
from src.config import settings
from src.jobs import health, leader
from src.jobs import registry as job_registry
from src.models import ProviderHealth, ProviderJob, SchedulerLease
from tests._pgdb import file_engine, session_factory

ROOT = Path(__file__).resolve().parent.parent


class FakeSched:
    def __init__(self):
        self.jobs = {}
        self.order = []

    def add_job(self, fn, trigger, id=None, **kw):
        self.jobs[id] = (fn, trigger, kw)
        self.order.append(id)


@pytest.fixture
def factory(tmp_path):
    return session_factory(file_engine(tmp_path))


def _register_all(sched, monkeypatch=None):
    main._register_core_jobs(sched)
    return sched


def test_existing_job_ids_and_options_unchanged():
    s = _register_all(FakeSched())
    for jid in ("purge_advice_cache", "resolve_predictions", "resolve_sgp_predictions",
                "resolve_parlay_predictions"):
        assert jid in s.jobs
    assert s.jobs["purge_advice_cache"][2] == {"hours": 1}
    assert s.jobs["resolve_predictions"][2] == {"minutes": 15}
    assert s.jobs["resolve_sgp_predictions"][2] == {k: v for k, v in main.SGP_JOB_OPTIONS.items() if k != "id"}
    assert s.jobs["resolve_parlay_predictions"][2] == {k: v for k, v in main.PARLAY_JOB_OPTIONS.items() if k != "id"}
    assert s.jobs["purge_advice_cache"][1] == "interval"


def test_jobs_are_leader_gated():
    s = _register_all(FakeSched())
    for jid, name in (("purge_advice_cache", "_purge_expired_advice_cache"),
                      ("resolve_predictions", "_resolve_predictions"),
                      ("resolve_sgp_predictions", "_run_sgp_resolution"),
                      ("resolve_parlay_predictions", "_run_parlay_resolution")):
        fn = s.jobs[jid][0]
        assert fn.__name__ == name
        assert hasattr(fn, "__wrapped__")
    assert "leader_gated" in (ROOT / "main.py").read_text().replace("\r", "")


def test_single_worker_always_runs(factory):
    calls = []

    async def job():
        calls.append(1)
        return 7

    gated = leader.leader_gated(job, job_id="t18_single", session_factory=factory)
    assert asyncio.run(gated()) == 7
    assert asyncio.run(gated()) == 7
    assert len(calls) == 2


def test_non_leader_skips(factory):
    calls = []

    async def job():
        calls.append(1)

    assert leader.try_acquire(factory, owner="someone-else", ttl_seconds=300)
    gated = leader.leader_gated(job, job_id="t18_skip", session_factory=factory)
    assert asyncio.run(gated()) is None
    assert calls == []


def test_runner_job_registered_with_options(monkeypatch):
    monkeypatch.setattr(settings, "provider_runner_enabled", True)
    monkeypatch.setattr(settings, "provider_job_tick_seconds", 123)
    s = FakeSched()
    main._register_provider_runner_job(s)
    fn, trigger, kw = s.jobs["run_provider_jobs"]
    assert trigger == "interval"
    assert kw["seconds"] == 123
    assert kw["max_instances"] == 1 and kw["coalesce"] is True and kw["replace_existing"] is True
    assert fn.__name__ == "_run_provider_jobs" and hasattr(fn, "__wrapped__")
    assert main.PROVIDER_RUNNER_JOB_OPTIONS["id"] == "run_provider_jobs"


def test_runner_disabled_flag(monkeypatch):
    monkeypatch.setattr(settings, "provider_runner_enabled", False)
    s = FakeSched()
    main._register_provider_runner_job(s)
    assert "run_provider_jobs" not in s.jobs


def test_runner_tick_runs_fixture_job(factory, monkeypatch):
    from src.jobs import runner
    from src.jobs.registry import FetchedUnit

    ran = []

    class H:
        job_type = "t18_fixture"
        provider = None

        async def fetch(self, ctx):
            return FetchedUnit(payload={"x": 1}, next_cursor={}, done=True)

        def apply(self, ctx, db, unit):
            ran.append(unit.payload)

    job_registry.register_handler(H())
    with factory() as db:
        runner.enqueue_job(db, None, "t18_fixture", "k")
        db.commit()
    import src.core.database as database
    monkeypatch.setattr(database, "SessionLocal", factory)
    assert asyncio.run(main._run_provider_jobs.__wrapped__()) == 1
    assert ran == [{"x": 1}]
    assert asyncio.run(main._run_provider_jobs.__wrapped__()) == 0
    with factory() as db:
        assert db.scalars(select(ProviderJob)).one().status == "succeeded"


def test_runner_tick_noop_without_handlers(factory, monkeypatch):
    import src.core.database as database
    monkeypatch.setattr(database, "SessionLocal", factory)
    monkeypatch.setattr(job_registry, "registered_job_types", lambda: [])
    from src.jobs import runner
    monkeypatch.setattr(runner, "registered_job_types", lambda: [])
    assert asyncio.run(main._run_provider_jobs.__wrapped__()) == 0
    with factory() as db:
        assert db.scalars(select(ProviderJob)).all() == []


def test_load_provider_layer_failure_nonfatal(monkeypatch):
    from src.analytics import registry as arch
    from src.providers import registry as preg
    from src.settlement import mismatch
    calls = []
    monkeypatch.setattr(preg, "ensure_loaded", lambda: calls.append("p"))
    monkeypatch.setattr(arch, "ensure_loaded", lambda: calls.append("a"))
    monkeypatch.setattr(mismatch, "register", lambda: calls.append("m"))
    main._load_provider_layer()
    assert calls == ["p", "a", "m"]

    def boom():
        raise RuntimeError("nope")

    monkeypatch.setattr(preg, "ensure_loaded", boom)
    main._load_provider_layer()  # must not raise


def test_lease_released_on_shutdown(factory):
    assert leader.try_acquire(factory, ttl_seconds=300)
    main._release_scheduler_lease(factory)
    with factory() as db:
        assert db.scalars(select(SchedulerLease)).all() == []


def test_keep_alive_registered_ungated(monkeypatch):
    monkeypatch.setattr(settings, "scheduler_lease_ttl_seconds", 60)
    s = FakeSched()
    main._register_lease_keep_alive(s)
    fn, trigger, kw = s.jobs[leader.KEEPALIVE_JOB_ID]
    assert fn is leader.keep_alive and not hasattr(fn, "__wrapped__")
    assert trigger == "interval" and kw["seconds"] == 20
    assert kw["max_instances"] == 1 and kw["coalesce"] is True


def test_keep_alive_holds_lease_between_ticks_and_allows_takeover(factory):
    """MD-02: a live leader keeps the lease across a 300 s job gap; a dead one is replaced."""
    from datetime import datetime, timedelta
    t0 = datetime(2026, 11, 10, 12, 0, 0)
    assert leader.try_acquire(factory, owner="A", ttl_seconds=60, now=t0)  # A ticks a job
    for k in range(1, 16):  # A's keep-alive every 20 s up to t0 + 300
        assert leader.keep_alive(factory, owner="A", ttl_seconds=60, now=t0 + timedelta(seconds=20 * k))
        assert not leader.try_acquire(factory, owner="B", ttl_seconds=60,
                                      now=t0 + timedelta(seconds=20 * k + 10))
    # A dies after its last renewal at t0 + 300; B takes over once the lease lapses.
    assert not leader.keep_alive(factory, owner="B", ttl_seconds=60, now=t0 + timedelta(seconds=350))
    assert leader.keep_alive(factory, owner="B", ttl_seconds=60, now=t0 + timedelta(seconds=361))


def test_keep_alive_fails_closed():
    def broken():
        raise RuntimeError("db down")

    assert leader.keep_alive(broken, owner="A") is False


def test_manual_resolve_route_ungated(monkeypatch):
    seen = []

    async def fake(session_factory=None, now=None):
        seen.append(1)
        return 0

    monkeypatch.setattr(main, "_resolve_predictions", fake)
    assert asyncio.run(main._resolve_predictions()) == 0
    assert seen == [1]
    # the manual route unwraps the gated sgp/parlay wrappers
    assert main._ungated(main._run_sgp_resolution) is main._run_sgp_resolution.__wrapped__

    async def plain():
        return 3

    assert main._ungated(plain) is plain


def test_health_written_only_by_jobs():
    pat = re.compile(r"\brecord_(success|failure)\b")
    offenders = []
    for path in [ROOT / "main.py", *sorted((ROOT / "src" / "api").rglob("*.py"))]:
        if pat.search(path.read_text(encoding="utf-8")):
            offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []
    allowed = ("src/jobs", "src/ingest/live.py")
    callers = set()
    for path in (ROOT / "src").rglob("*.py"):
        rel = path.relative_to(ROOT).as_posix()
        text = path.read_text(encoding="utf-8")
        uses_health = "src.jobs.health" in text or "src.jobs import health" in text
        if uses_health and pat.search(text) and not rel.startswith(allowed):
            callers.add(rel)
    assert callers == set(), callers


# ---- Task 2: ESPN ingest wrapper --------------------------------------------------------------

def _wrapper(name, fn, factory, monkeypatch):
    import src.core.database as database
    monkeypatch.setattr(database, "SessionLocal", factory)
    from src.ingest import live
    return live._safe(name, fn)


def _health_rows(factory):
    with factory() as db:
        return db.scalars(select(ProviderHealth)).all()


def test_ingest_wrapper_records_success(factory, monkeypatch):
    async def fn():
        return None

    w = _wrapper("t18_ok", fn, factory, monkeypatch)
    assert w.__name__ == "t18_ok"
    asyncio.run(w())
    rows = _health_rows(factory)
    assert [(r.provider, r.job_type, r.consecutive_failures) for r in rows] == [("espn", "t18_ok", 0)]
    assert rows[0].last_success_at is not None


def test_ingest_wrapper_records_redacted_failure(factory, monkeypatch):
    async def fn():
        raise RuntimeError("boom apikey=SECRET12345678")

    w = _wrapper("t18_bad", fn, factory, monkeypatch)
    asyncio.run(w())  # swallowed as before
    rows = _health_rows(factory)
    assert rows[0].consecutive_failures == 1
    assert "SECRET12345678" not in (rows[0].last_error or "")


def test_ingest_wrapper_gated(factory, monkeypatch):
    calls = []

    async def fn():
        calls.append(1)

    assert leader.try_acquire(factory, owner="other", ttl_seconds=300)
    w = _wrapper("t18_gate", fn, factory, monkeypatch)
    asyncio.run(w())
    assert calls == [] and _health_rows(factory) == []


def test_health_error_does_not_break_job(factory, monkeypatch):
    calls = []

    async def fn():
        calls.append(1)

    def bad(*a, **k):
        raise RuntimeError("db down")

    w = _wrapper("t18_herr", fn, factory, monkeypatch)
    monkeypatch.setattr(health, "record_success", bad)
    monkeypatch.setattr(health, "record_failure", bad)
    asyncio.run(w())
    assert calls == [1]


def test_ingest_registration_unchanged():
    from src.ingest.live import register_ingest_jobs
    s = FakeSched()
    register_ingest_jobs(s, last_success_fn=lambda _id: None)
    assert s.order == ["ingest_final_games", "discover_games", "refresh_rosters_all",
                       "refresh_player_bios", "refresh_rosters_upcoming"]
    for fn, trigger, kw in s.jobs.values():
        assert trigger == "interval"
        assert kw["max_instances"] == 1 and kw["coalesce"] is True and kw["replace_existing"] is True
