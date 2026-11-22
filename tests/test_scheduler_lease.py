"""Scheduler leader lease and PostgreSQL execution locks across processes."""
import asyncio
import os
import queue
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta

import pytest
from sqlalchemy import text

from src.config import settings
from src.jobs import leader
from tests._pgdb import file_engine, session_factory

NOW = datetime(2026, 11, 10, 12, 0, 0)


@pytest.fixture
def factory(tmp_path):
    return session_factory(file_engine(tmp_path))


def test_single_winner_two_connections(factory):
    barrier = threading.Barrier(2)
    results = {}

    def go(owner):
        barrier.wait()
        results[owner] = leader.try_acquire(factory, owner=owner, ttl_seconds=60, now=NOW)

    threads = [threading.Thread(target=go, args=(o,)) for o in ("a", "b")]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results.values()) == [False, True]


def test_second_owner_blocked_inside_ttl(factory):
    assert leader.try_acquire(factory, owner="a", ttl_seconds=60, now=NOW)
    assert not leader.try_acquire(factory, owner="b", ttl_seconds=60, now=NOW + timedelta(seconds=30))


def test_takeover_after_expiry(factory):
    assert leader.try_acquire(factory, owner="a", ttl_seconds=60, now=NOW)
    assert leader.try_acquire(factory, owner="b", ttl_seconds=60, now=NOW + timedelta(seconds=61))
    assert not leader.try_acquire(factory, owner="a", ttl_seconds=60, now=NOW + timedelta(seconds=62))


def test_renewal_by_holder(factory):
    leader.try_acquire(factory, owner="a", ttl_seconds=60, now=NOW)
    assert leader.try_acquire(factory, owner="a", ttl_seconds=60, now=NOW + timedelta(seconds=40))
    # still held past the original expiry because it was renewed
    assert not leader.try_acquire(factory, owner="b", ttl_seconds=60, now=NOW + timedelta(seconds=70))
    assert leader.renew(factory, owner="a", ttl_seconds=60, now=NOW + timedelta(seconds=80))
    assert not leader.renew(factory, owner="b", ttl_seconds=60, now=NOW + timedelta(seconds=80))
    # an expired lease cannot be renewed
    assert not leader.renew(factory, owner="a", ttl_seconds=60, now=NOW + timedelta(seconds=500))


def test_release_handoff(factory):
    leader.try_acquire(factory, owner="a", ttl_seconds=60, now=NOW)
    leader.release(factory, owner="b")  # non-holder: no change
    assert not leader.try_acquire(factory, owner="b", ttl_seconds=60, now=NOW)
    leader.release(factory, owner="a")
    assert leader.try_acquire(factory, owner="b", ttl_seconds=60, now=NOW)


def test_is_leader_is_read_only(factory):
    assert not leader.is_leader(factory, owner="a", now=NOW)
    leader.try_acquire(factory, owner="a", ttl_seconds=60, now=NOW)
    assert leader.is_leader(factory, owner="a", now=NOW + timedelta(seconds=10))
    assert not leader.is_leader(factory, owner="b", now=NOW)
    assert not leader.is_leader(factory, owner="a", now=NOW + timedelta(seconds=61))
    with factory() as db:
        assert db.execute(text("SELECT count(*) FROM scheduler_leases")).scalar() == 1


def test_ttl_default_from_settings(factory, monkeypatch):
    monkeypatch.setattr(settings, "scheduler_lease_ttl_seconds", 10)
    leader.try_acquire(factory, owner="a", now=NOW)
    assert not leader.try_acquire(factory, owner="b", now=NOW + timedelta(seconds=9))
    assert leader.try_acquire(factory, owner="b", now=NOW + timedelta(seconds=11))


def test_single_worker_always_leader(factory):
    for i in range(5):
        assert leader.try_acquire(factory, owner="solo", ttl_seconds=60, now=NOW + timedelta(seconds=i))


async def test_gated_runs_once_for_leader_and_returns_value(factory):
    calls = []

    async def job():
        calls.append(1)
        return 42

    gated = leader.leader_gated(job, job_id="j1", session_factory=factory)
    assert gated.__name__ == "job"
    assert await gated() == 42
    assert await gated() == 42  # repeated ticks as the same owner
    assert calls == [1, 1]


async def test_gated_wrapper_skips_when_not_leader(factory):
    leader.try_acquire(factory, owner="someone-else", ttl_seconds=600)
    calls = []

    async def job():
        calls.append(1)

    assert await leader.leader_gated(job, job_id="j2", session_factory=factory)() is None
    assert calls == []


async def test_gated_fail_closed_on_db_error(factory, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(leader, "try_acquire", boom)
    calls = []

    async def job():
        calls.append(1)

    assert await leader.leader_gated(job, job_id="j3", session_factory=factory)() is None
    assert calls == []


async def test_gated_supports_sync_functions(factory):
    gated = leader.leader_gated(lambda x: x + 1, job_id="j4", session_factory=factory)
    assert await gated(1) == 2


async def test_same_process_reentry_skipped(factory):
    started, release_evt = asyncio.Event(), asyncio.Event()
    calls = []

    async def job():
        calls.append(1)
        started.set()
        await release_evt.wait()

    gated = leader.leader_gated(job, job_id="j5", session_factory=factory)
    first = asyncio.create_task(gated())
    await started.wait()
    assert await gated() is None
    release_evt.set()
    await first
    assert calls == [1]


async def test_lease_loss_cancels_and_drains_sync_work(factory, monkeypatch):
    """Renewal failure drains a sync thread before giving up its execution lock."""
    monkeypatch.setattr(settings, "scheduler_lease_ttl_seconds", 1)
    monkeypatch.setattr(leader, "_renew_interval", lambda ttl: 0.05)
    monkeypatch.setattr(leader, "renew", lambda *a, **k: False)
    gate = threading.Event()
    finished = []

    def slow():
        gate.wait(2)
        finished.append(True)

    gated = leader.leader_gated(slow, job_id="j6", session_factory=factory)
    task = asyncio.create_task(gated())
    await asyncio.sleep(0.3)
    assert not task.done()  # still draining the thread
    assert leader.try_job_lock(factory, "j6") is None
    gate.set()
    assert await task is None
    assert finished == [True]
    holder = leader.try_job_lock(factory, "j6")
    assert holder is not None
    leader.release_job_lock(holder)


async def test_cancellation_releases_after_drain(factory):
    started = asyncio.Event()

    async def job():
        started.set()
        await asyncio.sleep(30)

    task = asyncio.create_task(leader.leader_gated(job, job_id="j7", session_factory=factory)())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    holder = leader.try_job_lock(factory, "j7")
    assert holder is not None
    leader.release_job_lock(holder)


def test_advisory_lock_excludes_other_process(factory):
    code = (
        "import os, sys\n"
        "from src.jobs import leader\n"
        "from src.core.db_engine import create_db_engine\n"
        "from sqlalchemy.orm import sessionmaker\n"
        "engine = create_db_engine(os.environ['DATABASE_URL'])\n"
        "holder = leader.try_job_lock(sessionmaker(bind=engine), 'job-x')\n"
        "print('locked' if holder is not None else 'busy', flush=True)\n"
        "sys.stdin.readline()\n"
    )
    # Secrets travel in the environment, never in process arguments or output.
    proc = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env=os.environ.copy(), text=True)
    try:
        ready = queue.Queue()
        threading.Thread(target=lambda: ready.put(proc.stdout.readline()), daemon=True).start()
        assert ready.get(timeout=15).strip() == "locked"
        assert leader.try_job_lock(factory, "job-x") is None
    finally:
        proc.kill()
        proc.wait(timeout=5)
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            stream.close()
    deadline = time.monotonic() + 5
    holder = None
    while holder is None and time.monotonic() < deadline:
        holder = leader.try_job_lock(factory, "job-x")
        time.sleep(0.05)
    assert holder is not None  # process death releases the lock
    leader.release_job_lock(holder)


def test_advisory_lock_released_when_connection_closes(factory):
    holder = leader.try_job_lock(factory, "closed")
    assert holder is not None
    assert holder.conn.get_execution_options()["isolation_level"] == "AUTOCOMMIT"
    holder.conn.close()
    replacement = leader.try_job_lock(factory, "closed")
    assert replacement is not None
    leader.release_job_lock(replacement)
    leader.release_job_lock(holder)  # idempotent cleanup after unexpected close


def test_advisory_lock_release_after_connection_loss(factory):
    holder = leader.try_job_lock(factory, "lost")
    holder.conn.invalidate()
    leader.release_job_lock(holder)
    replacement = leader.try_job_lock(factory, "lost")
    assert replacement is not None
    leader.release_job_lock(replacement)


async def test_leader_gated_skips_when_locked(factory):
    holder = leader.try_job_lock(factory, "locked")
    assert holder is not None
    calls = []

    async def job():
        calls.append(1)

    try:
        assert await leader.leader_gated(job, job_id="locked", session_factory=factory)() is None
        assert calls == []
    finally:
        leader.release_job_lock(holder)


def test_advisory_key_is_signed_stable_64_bit():
    import hashlib
    expected = int.from_bytes(hashlib.sha256(b"stable-job").digest()[:8], "big", signed=True)
    assert leader.advisory_key("stable-job") == expected
    assert -(2 ** 63) <= expected < 2 ** 63


async def test_advisory_lock_acquisition_error_fails_closed(factory, monkeypatch):
    def boom():
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(factory.kw["bind"], "connect", boom)
    calls = []

    async def job():
        calls.append(1)

    assert await leader.leader_gated(job, job_id="unavailable", session_factory=factory)() is None
    assert calls == []


async def test_job_lock_calls_run_off_the_event_loop(factory, monkeypatch):
    """try_job_lock/release_job_lock block on the pool and the server, so leader_gated must
    run them in worker threads while the job still holds the lock (WR-06)."""
    loop_thread = threading.get_ident()
    seen = {}
    real_try, real_release = leader.try_job_lock, leader.release_job_lock

    def try_(f, job_id):
        seen["acquire"] = threading.get_ident()
        return real_try(f, job_id)

    def release(holder):
        seen["release"] = threading.get_ident()
        return real_release(holder)

    monkeypatch.setattr(leader, "try_job_lock", try_)
    monkeypatch.setattr(leader, "release_job_lock", release)
    key = leader.advisory_key("offloop")

    async def job():
        # a different connection cannot take the lock while the job is running
        with factory.kw["bind"].connect() as c:
            got = c.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": key}).scalar_one()
            if got:
                c.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
        seen["second_connection_got_lock"] = got
        return "ran"

    assert await leader.leader_gated(job, job_id="offloop", session_factory=factory)() == "ran"
    assert seen["second_connection_got_lock"] is False
    assert seen["acquire"] != loop_thread and seen["release"] != loop_thread
    # released on the connection that took it, so it can be acquired again
    again = real_try(factory, "offloop")
    assert again is not None
    real_release(again)


async def test_cancelled_acquire_does_not_leak_the_lock(factory, monkeypatch):
    real_try = leader.try_job_lock
    started, proceed = threading.Event(), threading.Event()

    def slow_try(f, job_id):
        started.set()
        proceed.wait(5)
        return real_try(f, job_id)

    monkeypatch.setattr(leader, "try_job_lock", slow_try)

    async def job():
        return 1

    task = asyncio.ensure_future(
        leader.leader_gated(job, job_id="cancelled", session_factory=factory)())
    while not started.is_set():
        await asyncio.sleep(0.01)
    task.cancel()
    proceed.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    monkeypatch.setattr(leader, "try_job_lock", real_try)
    deadline = time.monotonic() + 5
    replacement = None
    while replacement is None and time.monotonic() < deadline:
        await asyncio.sleep(0.05)
        replacement = real_try(factory, "cancelled")
    assert replacement is not None, "advisory lock leaked after cancellation"
    leader.release_job_lock(replacement)
