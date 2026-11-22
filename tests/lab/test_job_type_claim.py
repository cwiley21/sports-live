"""Job-type partitioned claim_next (plan 15.1-10): Lab and provider runners never claim each other's rows."""
import inspect
from datetime import datetime, timedelta

import pytest
from sqlalchemy.orm import sessionmaker

from src.jobs import registry, runner
from src.jobs.partitions import LAB_JOB_TYPES
from src.models import ProviderJob

NOW = datetime(2026, 11, 10, 12, 0, 0)


class Handler:
    def __init__(self, job_type, provider=None):
        self.job_type = job_type
        self.provider = provider

    async def fetch(self, ctx):
        return None

    def apply(self, ctx, db, unit):
        pass


@pytest.fixture
def factory(pg_db_engine):
    return sessionmaker(bind=pg_db_engine, expire_on_commit=False)


@pytest.fixture
def db(factory):
    s = factory()
    yield s
    s.close()


@pytest.fixture
def handlers():
    registry.register_handler(Handler("lab_backtest"))
    registry.register_handler(Handler("prov_job"))


def _enq(db, job_type, key="", at=NOW, **kw):
    provider = None if job_type == "lab_backtest" else "p1"
    job, _ = runner.enqueue_job(db, provider, job_type, key, now=at, **kw)
    db.commit()
    return job


def test_claim_next_signature_has_keyword_only_partition_filters():
    params = inspect.signature(runner.claim_next).parameters
    for name in ("job_types", "exclude_job_types"):
        assert params[name].kind is inspect.Parameter.KEYWORD_ONLY
        assert params[name].default is None


def test_lab_claimer_skips_older_provider_job(db, handlers):
    older = _enq(db, "prov_job", at=NOW - timedelta(hours=1))
    lab = _enq(db, "lab_backtest", "m1")
    got = runner.claim_next(db, "w", NOW, job_types=LAB_JOB_TYPES)
    assert got.id == lab.id
    assert runner.claim_next(db, "w", NOW, job_types=LAB_JOB_TYPES) is None
    assert db.get(ProviderJob, older.id).status == "queued"


def test_provider_claimer_skips_older_lab_job(db, handlers):
    lab = _enq(db, "lab_backtest", "m1", at=NOW - timedelta(hours=1))
    prov = _enq(db, "prov_job")
    got = runner.claim_next(db, "w", NOW, exclude_job_types=LAB_JOB_TYPES)
    assert got.id == prov.id
    assert runner.claim_next(db, "w", NOW, exclude_job_types=LAB_JOB_TYPES) is None
    assert db.get(ProviderJob, lab.id).status == "queued"


def test_empty_allowlist_claims_nothing_and_none_means_no_filter(db, handlers):
    _enq(db, "prov_job")
    assert runner.claim_next(db, "w", NOW, job_types=()) is None
    assert db.query(ProviderJob).filter(ProviderJob.status == "queued").count() == 1
    assert runner.claim_next(db, "w", NOW, job_types=None, exclude_job_types=None) is not None


def _expire(db, job, now=NOW):
    row = db.get(ProviderJob, job.id)
    row.status = "running"
    row.attempts = row.max_attempts
    row.lease_owner = "tok"
    row.lease_expires_at = now - timedelta(minutes=5)
    db.commit()


def test_reaper_only_touches_its_own_partition(db, handlers):
    lab = _enq(db, "lab_backtest", "m1", max_attempts=1)
    _expire(db, lab)
    assert runner.reap_expired(db, NOW, exclude_job_types=LAB_JOB_TYPES) == 0
    assert db.get(ProviderJob, lab.id).status == "running"
    assert runner.reap_expired(db, NOW, job_types=()) == 0
    assert runner.reap_expired(db, NOW, job_types=LAB_JOB_TYPES) == 1
    db.expire_all()
    assert db.get(ProviderJob, lab.id).status == "failed"


def test_provider_tick_leaves_lab_job_queued(factory, handlers):
    import asyncio
    with factory() as s:
        lab = _enq(s, "lab_backtest", "m1")
        lab_id = lab.id
    ran = asyncio.run(runner.run_provider_jobs_once(
        factory, now_fn=lambda: NOW, exclude_job_types=LAB_JOB_TYPES))
    assert ran == 0
    with factory() as s:
        assert s.get(ProviderJob, lab_id).status == "queued"


def test_running_lab_job_does_not_block_provider_claim(db, handlers):
    lab = _enq(db, "lab_backtest", "m1")
    assert runner.claim_next(db, "w", NOW, job_types=LAB_JOB_TYPES).id == lab.id
    prov = _enq(db, "prov_job")
    got = runner.claim_next(db, "w2", NOW, exclude_job_types=LAB_JOB_TYPES)
    assert got is not None and got.id == prov.id


def test_concurrent_lab_claims_are_distinct(factory, handlers):
    import threading
    for rep in range(20):
        with factory() as s:
            s.query(ProviderJob).delete()
            s.commit()
            _enq(s, "lab_backtest", "a")
            _enq(s, "lab_backtest", "b")
        results = []
        barrier = threading.Barrier(2)

        def worker():
            with factory() as s:
                barrier.wait()
                job = runner.claim_next(s, "w", NOW, job_types=LAB_JOB_TYPES)
                results.append(job.id if job else None)

        ts = [threading.Thread(target=worker) for _ in range(2)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        assert None not in results and len(set(results)) == 2, (rep, results)


def test_filter_precedes_for_update_skip_locked(pg_db_engine, factory, handlers):
    from sqlalchemy import event
    captured = []

    def grab(conn, cursor, statement, params, context, executemany):
        if "FOR UPDATE SKIP LOCKED" in statement:
            captured.append(statement)

    event.listen(pg_db_engine, "before_cursor_execute", grab)
    try:
        with factory() as s:
            runner.claim_next(s, "w", NOW, job_types=LAB_JOB_TYPES)
            runner.claim_next(s, "w", NOW, exclude_job_types=LAB_JOB_TYPES)
    finally:
        event.remove(pg_db_engine, "before_cursor_execute", grab)
    assert len(captured) == 2
    lock = "FOR UPDATE SKIP LOCKED"
    assert captured[0].index("job_type IN") < captured[0].index(lock)
    assert captured[1].index("job_type NOT IN") < captured[1].index(lock)
    assert "lab_backtest" not in captured[0]  # values are bound, never formatted into SQL
