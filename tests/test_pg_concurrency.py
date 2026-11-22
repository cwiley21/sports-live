"""Queue safety under independent PostgreSQL transactions and real threads."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import threading
import time

import pytest
from sqlalchemy import event, text

from src.config import settings
from src.jobs import health, registry, runner
from src.models import ProviderHealth, ProviderHealthEvent, ProviderJob
from tests._pgdb import session_factory

NOW = datetime(2026, 11, 10, 12)


class Handler:
    job_type = "pg_concurrency"
    provider = None

    async def fetch(self, ctx):
        return None

    def apply(self, ctx, db, unit):
        raise AssertionError("no fetched units")


@pytest.fixture
def factory(pg_db_engine):
    registry.register_handler(Handler())
    return session_factory(pg_db_engine)


def _enqueue(factory, keys, **kwargs):
    with factory() as db:
        ids = []
        for key in keys:
            job, created = runner.enqueue_job(db, "test_pg", Handler.job_type, key,
                                             now=NOW, **kwargs)
            assert created
            ids.append(job.id)
        db.commit()
        return ids


def test_no_false_empty_claim(factory, pg_db_engine):
    # Hold the winner's row lock briefly before commit so the other worker's
    # statement overlaps it. SKIP LOCKED can claim the other available row.
    def overlap(connection, cursor, statement, params, context, many):
        if "RETURNING" in statement and "provider_jobs" in statement:
            time.sleep(0.02)

    event.listen(pg_db_engine, "after_cursor_execute", overlap)
    try:
        for round_number in range(20):
            with pg_db_engine.begin() as conn:
                conn.execute(text("TRUNCATE provider_jobs RESTART IDENTITY CASCADE"))
            _enqueue(factory, [f"{round_number}-a", f"{round_number}-b"])
            barrier = threading.Barrier(2)

            def claim(index):
                with factory() as db:
                    barrier.wait(timeout=5)
                    row = runner.claim_next(db, f"worker-{index}", NOW)
                    return row.id if row else None

            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(claim, range(2)))
            assert None not in results, f"false-empty claim in round {round_number}: {results}"
            assert len(set(results)) == 2
    finally:
        event.remove(pg_db_engine, "after_cursor_execute", overlap)


def test_exactly_once_under_load(factory):
    expected = set(_enqueue(factory, [str(i) for i in range(40)]))
    barrier = threading.Barrier(8)

    def claim_all(index):
        claimed = []
        barrier.wait(timeout=5)
        with factory() as db:
            while (row := runner.claim_next(db, f"worker-{index}", NOW)) is not None:
                claimed.append(row.id)
        return claimed

    with ThreadPoolExecutor(max_workers=8) as pool:
        groups = list(pool.map(claim_all, range(8)))
    claimed = [job_id for group in groups for job_id in group]
    assert len(claimed) == 40 and set(claimed) == expected
    with factory() as db:
        assert all(row.status == "running" and row.attempts == 1 for row in db.query(ProviderJob))


def test_no_lock_errors_with_writers_and_reader(factory):
    until = time.monotonic() + 3
    barrier = threading.Barrier(4)

    def writer(index):
        count = 0
        barrier.wait(timeout=5)
        while time.monotonic() < until:
            _enqueue(factory, [f"{index}-{count}"])
            with factory() as db:
                row = runner.claim_next(db, f"worker-{index}", NOW)
                claim = (row.id, row.lease_owner) if row else None
            if claim:
                assert asyncio.run(runner.run_job(factory, *claim, now_fn=lambda: NOW)) == "succeeded"
            count += 1
        return count

    def reader():
        count = 0
        barrier.wait(timeout=5)
        while time.monotonic() < until:
            with factory() as db:
                db.execute(text("SELECT count(*) FROM provider_jobs")).scalar_one()
            count += 1
        return count

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(writer, i) for i in range(3)] + [pool.submit(reader)]
        results, errors = [], []
        for future in futures:
            try:
                results.append(future.result(timeout=15))
            except Exception as exc:
                errors.append((type(exc).__name__, getattr(getattr(exc, "orig", None), "pgcode", None)))
    assert not errors, f"concurrent SQL errors (40P01 deadlock / 55P03 lock timeout): {errors}"
    assert all(count > 0 for count in results)


def test_reenqueue_after_success(factory):
    old_id = _enqueue(factory, ["same"])[0]
    with factory() as db:
        row = runner.claim_next(db, "worker", NOW)
        claim = (row.id, row.lease_owner)
    assert asyncio.run(runner.run_job(factory, *claim, now_fn=lambda: NOW)) == "succeeded"
    new_id = _enqueue(factory, ["same"])[0]
    assert new_id != old_id
    with factory() as db:
        row, created = runner.enqueue_job(db, "test_pg", Handler.job_type, "same", now=NOW)
        assert not created and row.id == new_id
        db.commit()


def test_lease_fence_survives_reap(factory):
    job_id = _enqueue(factory, ["expired"], max_attempts=1)[0]
    with factory() as db:
        token = runner.claim_next(db, "old-worker", NOW).lease_owner
        later = NOW + timedelta(seconds=settings.provider_job_lease_seconds + 1)
        assert runner.reap_expired(db, later) == 1
    assert not runner._settle(factory, job_id, token, later, {"status": "succeeded"})
    with factory() as db:
        row = db.get(ProviderJob, job_id)
        assert row.status == "failed" and row.lease_owner is None


def test_concurrent_health_creation_preserves_failure_count(factory):
    barrier = threading.Barrier(8)

    def fail(index):
        with factory() as db:
            barrier.wait(timeout=5)
            health.record_failure(db, "test_pg", Handler.job_type, "failed", NOW)
            db.commit()

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(fail, range(8)))
    with factory() as db:
        assert db.get(ProviderHealth, ("test_pg", Handler.job_type)).consecutive_failures == 8
        assert db.query(ProviderHealthEvent).count() == 8
