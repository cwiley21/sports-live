"""Job registry, enqueue, claim, reaper, retry and display (run-loop cases appended below)."""
import json
import threading
from datetime import datetime, timedelta

import pytest
from sqlalchemy.orm import sessionmaker

from src.config import settings
from src.jobs import registry, runner
from src.models import ProviderHealthEvent, ProviderJob
from tests._pgdb import file_engine, session_factory

NOW = datetime(2026, 11, 10, 12, 0, 0)


class Handler:
    def __init__(self, job_type="t_job", provider=None):
        self.job_type = job_type
        self.provider = provider

    async def fetch(self, ctx):
        return None

    def apply(self, ctx, db, unit):
        pass


@pytest.fixture
def db(pg_db_engine):
    engine = pg_db_engine
    s = sessionmaker(bind=engine, expire_on_commit=False)()
    yield s
    s.close()


@pytest.fixture
def handler():
    h = Handler()
    registry.register_handler(h)
    return h


def _enq(db, key="", **kw):
    job, created = runner.enqueue_job(db, "p1", "t_job", key, now=NOW, **kw)
    db.commit()
    return job, created


def test_registry_register_get_snapshot():
    h = Handler("a")
    registry.register_handler(h)
    with pytest.raises(ValueError):
        registry.register_handler(Handler("a"))
    pinned = Handler("a", provider="px")
    registry.register_handler(pinned)
    assert registry.get_handler("px", "a") is pinned and registry.get_handler("other", "a") is h
    assert registry.get_handler("x", "nope") is None
    assert (None, "a") in registry.registered_job_types()
    snap = registry.snapshot_state()
    registry.register_handler(Handler("b"))
    registry.restore_state(snap)
    assert (None, "b") not in registry.registered_job_types()


def test_enqueue_returns_existing_for_active_states(db):
    job, created = _enq(db)
    assert created and job.status == "queued"
    for status in ("queued", "running", "failed"):
        job.status = status
        db.commit()
        again, created = _enq(db)
        assert again.id == job.id and not created
    assert db.query(ProviderJob).count() == 1


def test_enqueue_after_succeeded_creates_new(db):
    job, _ = _enq(db)
    job.status = "succeeded"
    db.commit()
    new, created = _enq(db)
    assert created and new.id != job.id


def test_enqueue_uniqueness_conflict_does_not_poison_transaction(db):
    job, _ = _enq(db)
    # force the insert path despite an existing active row, as a racing enqueue would
    real = runner._active_row
    calls = {"n": 0}

    def blind(*a, **k):
        calls["n"] += 1
        return None if calls["n"] == 1 else real(*a, **k)

    runner._active_row, saved = blind, runner._active_row
    try:
        got, created = runner.enqueue_job(db, "p1", "t_job", "", now=NOW)
    finally:
        runner._active_row = saved
    assert got.id == job.id and not created
    db.commit()


def test_claim_single_winner(tmp_path, handler):
    engine = file_engine(tmp_path)
    factory = session_factory(engine)
    with factory() as s:
        _enq(s)
    wins = []
    barrier = threading.Barrier(2)

    def worker():
        with factory() as s:
            barrier.wait()
            wins.append(runner.claim_next(s, "w", NOW))

    ts = [threading.Thread(target=worker) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    got = [w for w in wins if w is not None]
    assert len(got) == 1 and got[0].status == "running" and got[0].attempts == 1
    assert got[0].lease_owner.startswith("w:") and len(got[0].lease_owner) > 20
    assert got[0].lease_expires_at == NOW + timedelta(seconds=settings.provider_job_lease_seconds)


def test_claim_requires_handler_and_due(db):
    _enq(db)
    assert runner.claim_next(db, "w", NOW) is None  # no handler registered
    registry.register_handler(Handler())
    assert runner.claim_next(db, "w", NOW - timedelta(seconds=1)) is None  # not yet due
    assert runner.claim_next(db, "w", NOW) is not None


def test_claim_tokens_are_unique_per_claim(db, handler):
    job, _ = _enq(db)
    first = runner.claim_next(db, runner.PROCESS_OWNER, NOW).lease_owner
    later = NOW + timedelta(seconds=settings.provider_job_lease_seconds + 1)
    second = runner.claim_next(db, runner.PROCESS_OWNER, later).lease_owner
    assert first != second


def test_claim_includes_failed_and_expired_running(db, handler):
    job, _ = _enq(db)
    job.status, job.attempts, job.run_after = "failed", 1, NOW + timedelta(minutes=5)
    db.commit()
    assert runner.claim_next(db, "w", NOW) is None  # backoff not elapsed
    got = runner.claim_next(db, "w", NOW + timedelta(minutes=6))
    assert got.id == job.id and got.attempts == 2
    assert runner.claim_next(db, "w", NOW + timedelta(minutes=6)) is None  # lease live
    got = runner.claim_next(db, "w2", NOW + timedelta(hours=1))  # lease expired
    assert got.id == job.id and got.attempts == 3


def test_claim_skips_exhausted(db, handler):
    job, _ = _enq(db, max_attempts=2)
    job.status, job.attempts = "failed", 2
    db.commit()
    assert runner.claim_next(db, "w", NOW + timedelta(days=1)) is None
    job.status, job.lease_expires_at = "running", NOW
    db.commit()
    assert runner.claim_next(db, "w", NOW + timedelta(days=1)) is None


def test_claim_skips_disabled_provider(db, monkeypatch):
    registry.register_handler(Handler("t_job"))
    _enq(db)
    monkeypatch.setattr(runner, "_disabled_providers", lambda: ["p1"])
    assert runner.claim_next(db, "w", NOW) is None
    monkeypatch.setattr(runner, "_disabled_providers", lambda: [])
    assert runner.claim_next(db, "w", NOW) is not None


def test_reaper_exhausts_expired_running(db, handler):
    job, _ = _enq(db, max_attempts=1)
    claimed = runner.claim_next(db, "w", NOW)
    later = NOW + timedelta(hours=1)
    assert runner.claim_next(db, "w", later) is None  # exhausted: not claimable
    assert runner.reap_expired(db, later) == 1
    db.expire_all()
    row = db.get(ProviderJob, job.id)
    assert row.status == "failed" and row.last_error == "lease expired" and row.lease_owner is None
    assert runner.display_status(row) == "exhausted"
    assert db.query(ProviderHealthEvent).filter_by(outcome="failure").count() == 1
    assert runner.reap_expired(db, later) == 0
    assert claimed.id == job.id


def test_reaper_handles_null_provider_job(db, handler):
    """MD-03: a provider-less job must not crash the reaper on the provider_health key."""
    from src.models import ProviderHealth
    job, _ = runner.enqueue_job(db, None, "t_job", "np", now=NOW, max_attempts=1)
    db.commit()
    assert runner.claim_next(db, "w", NOW).id == job.id
    later = NOW + timedelta(hours=1)
    assert runner.reap_expired(db, later) == 1
    db.expire_all()
    assert db.get(ProviderJob, job.id).status == "failed"
    assert [(h.provider, h.job_type) for h in db.query(ProviderHealth).all()] == [("", "t_job")]
    assert runner.reap_expired(db, later) == 0


def test_reaper_ignores_live_lease(db, handler):
    _enq(db, max_attempts=1)
    runner.claim_next(db, "w", NOW)
    assert runner.reap_expired(db, NOW + timedelta(seconds=1)) == 0


def test_retry_idempotent(db):
    job, _ = _enq(db, cursor={"page": 3})
    job.status, job.attempts, job.last_error = "failed", 3, "boom"
    db.commit()
    row = runner.retry_job(db, job.id, NOW)
    assert (row.status, row.attempts, row.last_error) == ("queued", 0, None)
    assert json.loads(row.cursor_json) == {"page": 3}
    with pytest.raises(runner.JobAlreadyQueued):
        runner.retry_job(db, job.id, NOW)
    with pytest.raises(runner.JobNotFound):
        runner.retry_job(db, 9999, NOW)


def test_concurrent_retry_one_wins(tmp_path):
    engine = file_engine(tmp_path)
    factory = session_factory(engine)
    with factory() as s:
        job, _ = _enq(s)
        job.status = "failed"
        s.commit()
        job_id = job.id
    out = []
    barrier = threading.Barrier(2)

    def worker():
        with factory() as s:
            barrier.wait()
            try:
                runner.retry_job(s, job_id, NOW)
                out.append("ok")
            except runner.JobAlreadyQueued:
                out.append("already")

    ts = [threading.Thread(target=worker) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(out) == ["already", "ok"]


def test_display_status_mapping():
    def mk(status, attempts=0, max_attempts=3, cursor=None):
        return ProviderJob(status=status, attempts=attempts, max_attempts=max_attempts,
                           cursor_json=json.dumps(cursor) if cursor is not None else None)

    assert [runner.display_status(mk(s)) for s in ("queued", "running", "succeeded")] == [
        "queued", "running", "succeeded"]
    assert runner.display_status(mk("failed", 3)) == "exhausted"
    assert runner.display_status(mk("failed", 1, cursor={"p": 1})) == "resumable"
    assert runner.display_status(mk("failed", 1, cursor={})) == "failed"
    assert runner.display_status(mk("failed", 1)) == "failed"


# ---- run loop ---------------------------------------------------------------

import asyncio  # noqa: E402

from sqlalchemy import text  # noqa: E402

from src.jobs.registry import BudgetRefused, FetchedUnit, JobContext  # noqa: E402

LEASE = timedelta(seconds=settings.provider_job_lease_seconds)


class Clock:
    def __init__(self, t=NOW):
        self.t = t

    def __call__(self):
        return self.t


class UnitsHandler:
    """Three units; each apply writes two rows to a throwaway table."""
    job_type = "units_job"
    provider = None

    def __init__(self, fail_on=None, hook=None):
        self.fail_on = fail_on
        self.hook = hook

    async def fetch(self, ctx):
        if self.hook is not None:
            return await self.hook(ctx)
        i = ctx.cursor.get("i", 0)
        if i >= 3:
            return None
        return FetchedUnit(payload=i, next_cursor={"i": i + 1}, done=False)

    def apply(self, ctx, db, unit):
        i = unit.payload
        db.execute(text("INSERT INTO units (unit, part) VALUES (:u, 1)"), {"u": i})
        if self.fail_on == i:
            raise RuntimeError("boom apikey=hunter2")
        db.execute(text("INSERT INTO units (unit, part) VALUES (:u, 2)"), {"u": i})


def _setup(tmp_path, handler, clock=None, max_attempts=3):
    engine = file_engine(tmp_path)
    with engine.begin() as c:
        c.execute(text("DROP TABLE IF EXISTS units"))
        c.execute(text("CREATE TABLE units (unit INTEGER, part INTEGER)"))
    factory = session_factory(engine)
    registry.register_handler(handler)
    clock = clock or Clock()
    with factory() as s:
        job, _ = runner.enqueue_job(s, "p1", handler.job_type, "k", max_attempts=max_attempts, now=NOW)
        s.commit()
        job_id = job.id
        token = runner.claim_next(s, "w", clock()).lease_owner
    return engine, factory, clock, job_id, token


def _rows(factory):
    with factory() as s:
        return [tuple(r) for r in s.execute(text("SELECT unit, part FROM units ORDER BY unit, part")).fetchall()]


def _job(factory, job_id):
    with factory() as s:
        j = s.get(ProviderJob, job_id)
        return {c: getattr(j, c) for c in ("status", "attempts", "cursor_json", "last_error", "run_after",
                                           "lease_owner", "lease_expires_at")}


def _run(factory, job_id, token, clock, **kw):
    return asyncio.run(runner.run_job(factory, job_id, token, now_fn=clock, **kw))


def test_run_job_success_all_units(tmp_path):
    engine, factory, clock, job_id, token = _setup(tmp_path, UnitsHandler())
    assert _run(factory, job_id, token, clock) == "succeeded"
    assert _rows(factory) == [(i, p) for i in range(3) for p in (1, 2)]
    j = _job(factory, job_id)
    assert j["status"] == "succeeded" and j["lease_owner"] is None
    assert json.loads(j["cursor_json"]) == {"i": 3}
    with factory() as s:
        from src.jobs import health
        assert health.last_success(s, "p1", "units_job") == NOW
    engine.dispose()


def test_crash_resumes_without_duplicates(tmp_path):
    h = UnitsHandler(fail_on=1)
    engine, factory, clock, job_id, token = _setup(tmp_path, h)
    assert _run(factory, job_id, token, clock) == "failed"
    assert _rows(factory) == [(0, 1), (0, 2)]  # unit 1 rolled back entirely
    assert json.loads(_job(factory, job_id)["cursor_json"]) == {"i": 1}
    h.fail_on = None
    with factory() as s:
        runner.retry_job(s, job_id, clock())
        token2 = runner.claim_next(s, "w", clock()).lease_owner
    assert _run(factory, job_id, token2, clock) == "succeeded"
    assert _rows(factory) == [(i, p) for i in range(3) for p in (1, 2)]
    engine.dispose()


def test_retry_after_failure_resumes_cursor(tmp_path):
    h = UnitsHandler(fail_on=2)
    engine, factory, clock, job_id, token = _setup(tmp_path, h)
    assert _run(factory, job_id, token, clock) == "failed"
    with factory() as s:
        assert runner.display_status(s.get(ProviderJob, job_id)) == "resumable"
        runner.retry_job(s, job_id, clock())
    j = _job(factory, job_id)
    assert j["status"] == "queued" and j["attempts"] == 0 and json.loads(j["cursor_json"]) == {"i": 2}
    engine.dispose()


def test_failure_backoff_and_health(tmp_path):
    engine, factory, clock, job_id, token = _setup(tmp_path, UnitsHandler(fail_on=0))
    assert _run(factory, job_id, token, clock) == "failed"
    j = _job(factory, job_id)
    base = settings.provider_job_backoff_base_seconds
    assert j["status"] == "failed" and j["attempts"] == 1 and j["lease_owner"] is None
    assert j["run_after"] == NOW + timedelta(seconds=base)
    assert "hunter2" not in j["last_error"] and "RuntimeError" in j["last_error"]
    with factory() as s:
        from src.jobs import health
        assert health.consecutive_failures(s, "p1", "units_job") == 1
        assert health.provider_summary(s, "p1", NOW)["failures_24h"] == 1
    later = NOW + timedelta(hours=1)
    with factory() as s:
        t2 = runner.claim_next(s, "w", later).lease_owner
    assert _run(factory, job_id, t2, Clock(later)) == "failed"
    assert _job(factory, job_id)["run_after"] == later + timedelta(seconds=2 * base)
    engine.dispose()


def test_budget_refusal_defers_without_attempt(tmp_path):
    async def hook(ctx):
        await ctx.reserve_budget(1)
        return None

    async def refuse(provider, cost):
        raise BudgetRefused(retry_after_seconds=900)

    engine, factory, clock, job_id, token = _setup(tmp_path, UnitsHandler(hook=hook))
    assert _run(factory, job_id, token, clock, budget_resolver=refuse) == "deferred"
    j = _job(factory, job_id)
    assert j["status"] == "queued" and j["attempts"] == 0
    assert j["run_after"] == NOW + timedelta(seconds=900) and j["last_error"] is None
    with factory() as s:
        assert s.query(ProviderHealthEvent).count() == 0
    engine.dispose()


def test_no_handler_releases_claim(tmp_path):
    engine, factory, clock, job_id, token = _setup(tmp_path, UnitsHandler())
    registry._HANDLERS.clear()
    assert _run(factory, job_id, token, clock) == "no_handler"
    j = _job(factory, job_id)
    assert j["status"] == "queued" and j["attempts"] == 0 and j["lease_owner"] is None
    engine.dispose()


@pytest.mark.parametrize("variant", ["none", "done", "error", "budget", "no_handler"])
def test_lease_lost_aborts_quietly(tmp_path, variant):
    clock = Clock()
    box = {}

    async def hook(ctx):
        # the lease expires while fetch is in flight and another claim (same process owner) takes over
        clock.t = NOW + LEASE + timedelta(seconds=5)
        with box["factory"]() as s:
            box["new"] = runner.claim_next(s, runner.PROCESS_OWNER, clock()).lease_owner
        box["before"] = _job(box["factory"], box["job_id"])
        if variant == "none":
            return None
        if variant == "done":
            return FetchedUnit(payload=0, next_cursor={"i": 9}, done=True)
        if variant == "error":
            raise RuntimeError("late failure")
        if variant == "budget":
            raise BudgetRefused(5)
        registry._HANDLERS.clear()
        return None

    engine, factory, _, job_id, token = _setup(tmp_path, UnitsHandler(hook=hook), clock)
    box.update(factory=factory, job_id=job_id)
    assert _run(factory, job_id, token, clock) == "lease_lost"
    assert _job(factory, job_id) == box["before"]
    assert box["before"]["lease_owner"] == box["new"] and box["new"] != token
    assert _rows(factory) == []
    with factory() as s:
        assert s.query(ProviderHealthEvent).count() == 0
    engine.dispose()


def test_stale_heartbeat_refused_and_owner_heartbeat_extends(tmp_path):
    clock = Clock()
    seen = {}

    async def hook(ctx):
        clock.t = NOW + timedelta(seconds=10)
        await ctx.heartbeat()
        seen["after"] = _job(seen["factory"], seen["job_id"])["lease_expires_at"]
        clock.t = NOW + LEASE + timedelta(seconds=60)  # past even the extended lease
        await ctx.heartbeat()
        raise AssertionError("heartbeat must raise LeaseLost")

    engine, factory, _, job_id, token = _setup(tmp_path, UnitsHandler(hook=hook), clock)
    seen.update(factory=factory, job_id=job_id)
    assert _run(factory, job_id, token, clock) == "lease_lost"
    assert seen["after"] == NOW + timedelta(seconds=10) + LEASE
    engine.dispose()


def test_no_session_held_across_fetch(tmp_path):
    written = {}

    async def hook(ctx):
        # a second connection writing would block (until busy_timeout) if the runner held a lock
        with written["factory"]() as s:
            s.execute(text("INSERT INTO units (unit, part) VALUES (99, 99)"))
            s.commit()
        written["ok"] = True
        return None

    engine, factory, clock, job_id, token = _setup(tmp_path, UnitsHandler(hook=hook))
    written["factory"] = factory
    assert _run(factory, job_id, token, clock) == "succeeded" and written["ok"]
    assert _rows(factory) == [(99, 99)]
    engine.dispose()


def test_run_once_noop_without_handlers(tmp_path):
    engine = file_engine(tmp_path)
    factory = session_factory(engine)
    with factory() as s:
        runner.enqueue_job(s, "p1", "units_job", "k", now=NOW)
        s.commit()
    assert asyncio.run(runner.run_provider_jobs_once(factory, now_fn=Clock())) == 0
    j = _job(factory, 1)
    assert j["status"] == "queued" and j["attempts"] == 0
    engine.dispose()


def test_run_once_runs_due_jobs(tmp_path):
    engine = file_engine(tmp_path)
    with engine.begin() as c:
        c.execute(text("DROP TABLE IF EXISTS units"))
        c.execute(text("CREATE TABLE units (unit INTEGER, part INTEGER)"))
    factory = session_factory(engine)
    registry.register_handler(UnitsHandler())
    with factory() as s:
        for k in ("a", "b", "c"):
            runner.enqueue_job(s, "p1", "units_job", k, now=NOW)
        s.commit()
    assert asyncio.run(runner.run_provider_jobs_once(factory, max_jobs=2, now_fn=Clock())) == 2
    with factory() as s:
        assert sorted(j.status for j in s.query(ProviderJob).all()) == ["queued", "succeeded", "succeeded"]
    engine.dispose()


def test_reserve_budget_resolver_and_fail_closed():
    calls = []

    async def resolver(provider, cost):
        calls.append((provider, cost))

    def mk(provider, res=None):
        return JobContext(job_id=1, provider=provider, job_type="t", partition_key="", cursor={},
                          attempts=1, now=Clock(), owner="x", resolver=res)

    asyncio.run(mk("odds_api", resolver).reserve_budget(3))
    assert calls == [("odds_api", 3)]
    with pytest.raises(RuntimeError):
        asyncio.run(mk("odds_api").reserve_budget(1))  # budgeted, no resolver: fails closed
    asyncio.run(mk("espn").reserve_budget(1))  # unbudgeted: explicit no-op


def test_registry_never_commits():
    from pathlib import Path
    assert "commit()" not in Path(registry.__file__).read_text(encoding="utf-8")


class SlowApplyHandler(UnitsHandler):
    """One unit whose apply blocks for a while, like a season rebuild over a networked DB."""
    job_type = "slow_apply_job"

    async def fetch(self, ctx):
        if ctx.cursor.get("i", 0) >= 1:
            return None
        return FetchedUnit(payload=0, next_cursor={"i": 1}, done=False)

    def apply(self, ctx, db, unit):
        import time
        time.sleep(0.5)
        super().apply(ctx, db, unit)


def test_slow_apply_does_not_block_event_loop(tmp_path):
    """The scheduler lease keep-alive runs on the loop; a long apply must not starve it."""
    engine, factory, clock, job_id, token = _setup(tmp_path, SlowApplyHandler())

    async def main():
        ticks = 0

        async def ticker():
            nonlocal ticks
            while True:
                await asyncio.sleep(0.05)
                ticks += 1

        t = asyncio.ensure_future(ticker())
        try:
            return await runner.run_job(factory, job_id, token, now_fn=clock), ticks
        finally:
            t.cancel()

    result, ticks = asyncio.run(main())
    assert result == "succeeded"
    assert _rows(factory) == [(0, 1), (0, 2)]
    assert ticks >= 5  # the loop kept turning during the 0.5 s apply
    engine.dispose()
