"""Scheduler leader lease: run each interval job on one worker only.

Two layers:
  * a renewable DB lease (scheduler_leases) says which process is the scheduler leader; a
    keep-alive job (register_keep_alive) renews it every ttl/3 s so it is held between ticks;
  * a nonblocking PostgreSQL advisory lock per job id is the execution authority,
    so a suspended old leader whose DB lease expired still cannot overlap a new one.

Fail closed: any DB error means "not leader" for that tick. Never hold a SQL transaction while
the wrapped job runs; leases are taken and renewed in short independent sessions.
"""
from __future__ import annotations

import asyncio
import functools
import hashlib
import logging
import os
import socket
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable, Optional
from uuid import uuid4

from sqlalchemy import DateTime, bindparam, text
from sqlalchemy.engine import Connection

from src.config import settings

logger = logging.getLogger(__name__)

LEADER_OWNER = f"{socket.gethostname()}:{os.getpid()}:{uuid4().hex[:8]}"
DEFAULT_NAME = "scheduler"

_UPSERT = text(
    "INSERT INTO scheduler_leases (name, owner, expires_at) VALUES (:name, :owner, :exp) "
    "ON CONFLICT (name) DO UPDATE SET owner = excluded.owner, expires_at = excluded.expires_at "
    "WHERE scheduler_leases.expires_at < :now OR scheduler_leases.owner = :owner"
).bindparams(bindparam("exp", type_=DateTime), bindparam("now", type_=DateTime))
_RENEW = text(
    "UPDATE scheduler_leases SET expires_at = :exp "
    "WHERE name = :name AND owner = :owner AND expires_at >= :now"
).bindparams(bindparam("exp", type_=DateTime), bindparam("now", type_=DateTime))
_OWNER = text("SELECT owner, expires_at FROM scheduler_leases WHERE name = :name")
_RELEASE = text("DELETE FROM scheduler_leases WHERE name = :name AND owner = :owner")


def _utcnow() -> datetime:
    return datetime.utcnow()


def _default_factory():
    from src.core.database import SessionLocal

    return SessionLocal


def _ttl(ttl_seconds: Optional[int]) -> int:
    return int(ttl_seconds if ttl_seconds is not None else settings.scheduler_lease_ttl_seconds)


def try_acquire(session_factory, *, name: str = DEFAULT_NAME, owner: str = LEADER_OWNER,
                ttl_seconds: Optional[int] = None, now: Optional[datetime] = None) -> bool:
    """Take or renew the lease. Held iff the row's owner is the caller after the statement."""
    now = now or _utcnow()
    exp = now + timedelta(seconds=_ttl(ttl_seconds))
    with session_factory() as db:
        db.execute(_UPSERT, {"name": name, "owner": owner, "exp": exp, "now": now})
        row = db.execute(_OWNER, {"name": name}).first()
        db.commit()
    return bool(row and row[0] == owner)


def renew(session_factory, *, name: str = DEFAULT_NAME, owner: str = LEADER_OWNER,
          ttl_seconds: Optional[int] = None, now: Optional[datetime] = None) -> bool:
    """Extend a lease we still hold and that has not expired. False on loss or any DB error."""
    now = now or _utcnow()
    exp = now + timedelta(seconds=_ttl(ttl_seconds))
    try:
        with session_factory() as db:
            res = db.execute(_RENEW, {"name": name, "owner": owner, "exp": exp, "now": now})
            db.commit()
            return res.rowcount == 1
    except Exception:
        logger.warning("scheduler lease renewal failed; treating as lost", exc_info=True)
        return False


def release(session_factory, *, name: str = DEFAULT_NAME, owner: str = LEADER_OWNER) -> None:
    """Drop the lease for fast hand-off; a no-op unless the caller owns it."""
    with session_factory() as db:
        db.execute(_RELEASE, {"name": name, "owner": owner})
        db.commit()


def is_leader(session_factory, *, name: str = DEFAULT_NAME, owner: str = LEADER_OWNER,
              now: Optional[datetime] = None) -> bool:
    """Read-only check: caller owns an unexpired lease. Does not renew."""
    now = now or _utcnow()
    with session_factory() as db:
        row = db.execute(_OWNER, {"name": name}).first()
    if not row or row[0] != owner:
        return False
    exp = row[1]
    if isinstance(exp, str):
        exp = datetime.fromisoformat(exp)
    return exp >= now


KEEPALIVE_JOB_ID = "scheduler_lease_keepalive"


def keep_alive(session_factory=None, *, name: str = DEFAULT_NAME, owner: str = LEADER_OWNER,
               ttl_seconds: Optional[int] = None, now: Optional[datetime] = None) -> bool:
    """Hold the lease between job ticks (MD-02).

    Runs every ttl/3 seconds, ungated. The live leader renews its lease, so it never lapses
    between ticks of the longer interval jobs; a non-leader only takes over once the lease has
    expired, so a crashed leader is replaced within about ttl + ttl/3 seconds. Fail closed.
    """
    try:
        return try_acquire(session_factory or _default_factory(), name=name, owner=owner,
                           ttl_seconds=ttl_seconds, now=now)
    except Exception:
        logger.warning("scheduler lease keep-alive failed", exc_info=True)
        return False


def register_keep_alive(sched, *, ttl_seconds: Optional[int] = None) -> None:
    """Schedule keep_alive every ttl/3 seconds (a plain, ungated interval job)."""
    sched.add_job(keep_alive, "interval", id=KEEPALIVE_JOB_ID,
                  seconds=_renew_interval(_ttl(ttl_seconds)), max_instances=1, coalesce=True,
                  replace_existing=True)


# --------------------------------------------------------------------------- execution lock

@dataclass(frozen=True)
class JobLock:
    conn: Connection
    key: int


def advisory_key(job_id: str) -> int:
    """Stable across hosts, processes and Python hash randomization."""
    return int.from_bytes(hashlib.sha256(job_id.encode("utf-8")).digest()[:8], "big", signed=True)


def try_job_lock(session_factory, job_id: str) -> Optional[JobLock]:
    """Fail closed; one dedicated server connection per running scheduled job."""
    conn = None
    try:
        bind = getattr(session_factory, "kw", {}).get("bind")
        if bind is None:
            raise ValueError("scheduler lock requires an engine-bound session factory")
        # AUTOCOMMIT avoids an idle transaction (and its server timeout) for
        # the duration of a job. Session locks survive transaction rollback.
        conn = bind.connect().execution_options(isolation_level="AUTOCOMMIT")
        key = advisory_key(job_id)
        if not conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": key}).scalar_one():
            conn.close()
            return None
        # A pooled close normally returns the physical session without ending
        # it. Detach this dedicated lock session so even an unexpected close
        # releases its session lock instead of returning a locked pool entry.
        conn.detach()
        return JobLock(conn, key)
    except Exception:
        if conn is not None:
            conn.close()
        logger.warning("scheduler execution lock unavailable; skipping %s", job_id)
        return None


def release_job_lock(holder: JobLock) -> None:
    """Explicit release normally; a dead physical session already lost its lock."""
    try:
        if not holder.conn.closed and not holder.conn.invalidated:
            holder.conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": holder.key})
    except Exception:
        pass
    finally:
        try:
            holder.conn.close()
        except Exception:
            pass


# --------------------------------------------------------------------------- wrapper

_job_mutexes: dict[str, asyncio.Lock] = {}


async def _acquire_job_lock(factory, job_id: str) -> Optional[JobLock]:
    """try_job_lock off the event loop (it opens a connection and runs a query).

    The lock stays on the dedicated connection the worker thread opened; release_job_lock
    later unlocks that same connection, from whichever thread runs it. A thread cannot be
    interrupted, so if this task is cancelled while the thread is still acquiring, the lock
    is released as soon as the thread finishes instead of leaking a detached session.
    """
    fut = asyncio.ensure_future(asyncio.to_thread(try_job_lock, factory, job_id))
    try:
        return await asyncio.shield(fut)
    except asyncio.CancelledError:
        loop = asyncio.get_running_loop()

        def _release_orphan(done: "asyncio.Future") -> None:
            if done.cancelled() or done.exception() is not None:
                return
            holder = done.result()
            if holder is not None:
                loop.run_in_executor(None, release_job_lock, holder)

        fut.add_done_callback(_release_orphan)
        raise


def _renew_interval(ttl: int) -> float:
    return max(ttl / 3.0, 0.05)


def leader_gated(fn: Callable[..., Any], *, job_id: str, name: str = DEFAULT_NAME,
                 session_factory=None):
    """Wrap a scheduled job (async or sync) so it runs only on the lease holder."""
    if not job_id:
        raise ValueError("leader_gated requires a stable job_id")

    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        factory = session_factory or _default_factory()
        mutex = _job_mutexes.setdefault(job_id, asyncio.Lock())
        if mutex.locked():
            logger.debug("job %s already running in this process; skipping", job_id)
            return None
        async with mutex:
            holder = None
            try:
                holder = await _acquire_job_lock(factory, job_id)
                if holder is None:
                    logger.debug("job %s locked by another process; skipping", job_id)
                    return None
                ttl = _ttl(None)
                try:
                    held = await asyncio.to_thread(try_acquire, factory, name=name, ttl_seconds=ttl)
                except Exception:
                    logger.warning("scheduler lease acquire failed; skipping %s", job_id, exc_info=True)
                    return None
                if not held:
                    return None
                return await _run_with_renewal(fn, args, kwargs, factory, name, ttl, job_id)
            finally:
                if holder is not None:
                    # Off the loop; shielded so the unlock still completes if cancelled.
                    await asyncio.shield(asyncio.to_thread(release_job_lock, holder))

    return wrapper


async def _run_with_renewal(fn, args, kwargs, factory, name, ttl, job_id):
    loop = asyncio.get_running_loop()
    thread_fut = None
    if asyncio.iscoroutinefunction(fn):
        work = asyncio.ensure_future(fn(*args, **kwargs))
    else:
        thread_fut = loop.run_in_executor(None, functools.partial(fn, *args, **kwargs))
        work = asyncio.ensure_future(asyncio.shield(thread_fut))

    async def drain():
        """Wait for the coroutine and any executor thread to finish, even if cancelled again."""
        pending = [f for f in (work, thread_fut) if f is not None and not f.done()]
        while pending:
            try:
                await asyncio.wait(pending)
            except asyncio.CancelledError:
                work.cancel()
            pending = [f for f in pending if not f.done()]

    lost = False
    try:
        while True:
            done, _ = await asyncio.wait({work}, timeout=_renew_interval(ttl))
            if done:
                break
            ok = await asyncio.to_thread(renew, factory, name=name, ttl_seconds=ttl)
            if not ok:
                lost = True
                logger.warning("scheduler lease lost during %s; cancelling", job_id)
                work.cancel()
                break
    except asyncio.CancelledError:
        work.cancel()
        await drain()
        raise
    await drain()
    if lost:
        return None
    if work.cancelled():
        return None
    exc = work.exception()
    if exc is not None:
        raise exc
    return work.result()
