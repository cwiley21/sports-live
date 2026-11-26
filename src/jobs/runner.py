"""DB-backed job engine: enqueue, atomic claim, lease reaper, admin retry.

RULE: never hold a write transaction across a network call. fetch() runs with no session
open; each unit's apply(), cursor advance, lease heartbeat and status update commit together
in one short transaction guarded by the claim token (lease fencing).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
from datetime import datetime, timedelta
from typing import Optional, Sequence
from uuid import uuid4

from sqlalchemy import DateTime, bindparam, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.config import settings
from src.jobs import health
from src.core.resilience import redact_secrets
from src.core.text_limits import COLUMN_LIMITS, clip
from src.jobs.registry import BudgetRefused, JobContext, LeaseLost, get_handler, registered_job_types
from src.models import ProviderJob

logger = logging.getLogger(__name__)

PROCESS_OWNER = f"{socket.gethostname()}:{os.getpid()}:{uuid4().hex[:8]}"
ACTIVE_STATUSES = ("queued", "running", "failed")


class JobAlreadyQueued(Exception):
    pass


class JobNotFound(Exception):
    pass


def _utcnow() -> datetime:
    return datetime.utcnow()


def _sql(sql: str, *datetime_params: str):
    """text() with datetime parameters bound as DateTime so they match the ORM's stored format
    (typed parameters keep full timestamp precision for comparisons)."""
    return text(sql).bindparams(*[bindparam(n, type_=DateTime) for n in datetime_params])


def _active_row(db: Session, provider, job_type, partition_key) -> Optional[ProviderJob]:
    return (
        db.query(ProviderJob)
        .filter(ProviderJob.provider == provider, ProviderJob.job_type == job_type,
                ProviderJob.partition_key == partition_key,
                ProviderJob.status.in_(ACTIVE_STATUSES))
        .first()
    )


def enqueue_job(db: Session, provider: Optional[str], job_type: str, partition_key: str = "", *,
                max_attempts: Optional[int] = None, cursor: Optional[dict] = None,
                run_after: Optional[datetime] = None, now: Optional[datetime] = None):
    """Insert a queued job, or return (existing_active_row, False). Flushes; caller commits."""
    now = now or _utcnow()
    existing = _active_row(db, provider, job_type, partition_key)
    if existing is not None:
        return existing, False
    job = ProviderJob(
        provider=provider, job_type=job_type, partition_key=partition_key, status="queued",
        attempts=0, max_attempts=max_attempts or settings.provider_job_default_max_attempts,
        run_after=run_after or now, cursor_json=json.dumps(cursor) if cursor else None,
        created_at=now, updated_at=now,
    )
    try:
        with db.begin_nested():
            db.add(job)
            db.flush()
    except IntegrityError:
        existing = _active_row(db, provider, job_type, partition_key)
        if existing is None:
            raise
        return existing, False
    return job, True


# ---- claim ------------------------------------------------------------------

_STATUS_PREDICATE = (
    "((status = 'queued' AND run_after <= :now)"
    " OR (status = 'failed' AND attempts < max_attempts AND run_after <= :now)"
    " OR (status = 'running' AND lease_expires_at < :now AND attempts < max_attempts))"
)


def _disabled_providers() -> list:
    try:
        from src.providers import registry as provider_registry
        return [s.key for s in provider_registry.all_providers()
                if not provider_registry.provider_state(s).enabled]
    except Exception:
        return []  # provider layer unavailable: treat everything as enabled


def _handler_clause(handlers: list, params: dict) -> str:
    parts = []
    for i, (provider, job_type) in enumerate(handlers):
        params[f"jt{i}"] = job_type
        if provider is None:
            parts.append(f"job_type = :jt{i}")
        else:
            params[f"hp{i}"] = provider
            parts.append(f"(job_type = :jt{i} AND provider = :hp{i})")
    clause = "(" + " OR ".join(parts) + ")"
    disabled = _disabled_providers()
    if disabled:
        names = []
        for j, key in enumerate(disabled):
            params[f"dp{j}"] = key
            names.append(f":dp{j}")
        clause += " AND (provider IS NULL OR provider NOT IN (" + ", ".join(names) + "))"
    return clause


def _partition_clause(job_types: Optional[Sequence[str]], exclude_job_types: Optional[Sequence[str]],
                      params: dict) -> str:
    """Extra AND-able predicate (with leading ' AND ') for a job-type partition; values are bound."""
    clause = ""
    if job_types is not None:
        names = []
        for i, name in enumerate(job_types):
            params[f"jt_in{i}"] = name
            names.append(f":jt_in{i}")
        clause += " AND job_type IN (" + ", ".join(names) + ")"
    if exclude_job_types:
        names = []
        for i, name in enumerate(exclude_job_types):
            params[f"jt_out{i}"] = name
            names.append(f":jt_out{i}")
        clause += " AND job_type NOT IN (" + ", ".join(names) + ")"
    return clause


def claim_next(db: Session, owner: str, now: Optional[datetime] = None, *,
               job_types: Optional[Sequence[str]] = None,
               exclude_job_types: Optional[Sequence[str]] = None) -> Optional[ProviderJob]:
    """Atomically claim one due job. The returned row's lease_owner is a fresh per-claim token.

    job_types restricts the claim to an allowlist (an empty allowlist claims nothing; None is no
    filter); exclude_job_types removes types. Both filters sit in the CTE WHERE, before the row lock.
    """
    now = now or _utcnow()
    handlers = registered_job_types()
    if not handlers:
        return None
    if job_types is not None and len(job_types) == 0:
        return None
    params = {"now": now, "exp": now + timedelta(seconds=settings.provider_job_lease_seconds),
              "tok": f"{owner}:{uuid4().hex}"}
    where = (_STATUS_PREDICATE + " AND " + _handler_clause(handlers, params)
             + _partition_clause(job_types, exclude_job_types, params))
    # READ COMMITTED rechecks a row after waiting for its updater. Selecting an
    # id in an unlocked subquery can therefore report no work while other rows
    # are queued. Lock the chosen row in the CTE and skip rows another worker
    # already owns. Commit immediately: no row lock spans a network fetch, and
    # SERIALIZABLE/retry machinery is unnecessary for this short transaction.
    sql = (
        "WITH next_job AS (SELECT id FROM provider_jobs WHERE " + where +
        " ORDER BY run_after, id LIMIT 1 FOR UPDATE SKIP LOCKED) "
        "UPDATE provider_jobs AS j SET status = 'running', lease_owner = :tok, lease_expires_at = :exp, "
        "attempts = j.attempts + 1, updated_at = :now "
        "FROM next_job WHERE j.id = next_job.id RETURNING j.id"
    )
    row = db.execute(_sql(sql, "now", "exp"), params).fetchone()
    db.commit()
    if row is None:
        return None
    db.expire_all()
    return db.get(ProviderJob, row[0])


def reap_expired(db: Session, now: Optional[datetime] = None, *,
                 job_types: Optional[Sequence[str]] = None,
                 exclude_job_types: Optional[Sequence[str]] = None) -> int:
    """Expired running jobs already at max_attempts become failed (exhausted), within the partition."""
    now = now or _utcnow()
    if job_types is not None and len(job_types) == 0:
        return 0
    params = {"now": now}
    rows = db.execute(_sql(
        "SELECT id, provider, job_type, lease_owner FROM provider_jobs "
        "WHERE status = 'running' AND lease_expires_at < :now AND attempts >= max_attempts"
        + _partition_clause(job_types, exclude_job_types, params),
        "now"), params).fetchall()
    reaped = 0
    for job_id, provider, job_type, token in rows:
        result = db.execute(_sql(
            "UPDATE provider_jobs SET status = 'failed', last_error = 'lease expired', "
            "lease_owner = NULL, lease_expires_at = NULL, updated_at = :now "
            "WHERE id = :id AND status = 'running' AND lease_owner = :tok "
            "AND lease_expires_at < :now AND attempts >= max_attempts", "now"), {"now": now, "id": job_id, "tok": token})
        if result.rowcount == 1:
            # provider_health.provider is a key column: provider-less jobs use "" as run_job does.
            health.record_failure(db, provider or "", job_type, "lease expired", now)
            reaped += 1
    db.commit()
    return reaped


def retry_job(db: Session, job_id: int, now: Optional[datetime] = None) -> ProviderJob:
    """Conditional failed -> queued; keeps the cursor, resets attempts."""
    now = now or _utcnow()
    result = db.execute(_sql(
        "UPDATE provider_jobs SET status = 'queued', attempts = 0, run_after = :now, "
        "last_error = NULL, lease_owner = NULL, lease_expires_at = NULL, finished_at = NULL, "
        "updated_at = :now WHERE id = :id AND status = 'failed'", "now"), {"now": now, "id": job_id})
    if result.rowcount == 1:
        db.commit()
        db.expire_all()
        return db.get(ProviderJob, job_id)
    db.rollback()
    if db.get(ProviderJob, job_id) is None:
        raise JobNotFound(job_id)
    raise JobAlreadyQueued(job_id)


def display_status(job: ProviderJob) -> str:
    if job.status != "failed":
        return job.status
    if (job.attempts or 0) >= (job.max_attempts or 0):
        return "exhausted"
    try:
        cursor = json.loads(job.cursor_json) if job.cursor_json else None
    except ValueError:
        cursor = None
    return "resumable" if isinstance(cursor, dict) and cursor else "failed"


# ---- run loop ---------------------------------------------------------------

_CLEAR_LEASE = {"lease_owner": None, "lease_expires_at": None}


def _transition(db: Session, job_id: int, token: str, now: datetime, **values) -> bool:
    """The ONLY write path for a running job: succeeds only while this claim token still owns an
    unexpired lease. rowcount 0 means the lease was lost; the caller rolls back and aborts."""
    values.setdefault("updated_at", now)
    result = db.execute(
        update(ProviderJob)
        .where(ProviderJob.id == job_id, ProviderJob.status == "running",
               ProviderJob.lease_owner == token, ProviderJob.lease_expires_at > now)
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount == 1


def _settle(session_factory, job_id, token, now, values, health_call=None) -> bool:
    """One short transaction: guarded transition plus its health write."""
    with session_factory() as db:
        if not _transition(db, job_id, token, now, **values):
            db.rollback()
            return False
        if health_call is not None:
            health_call(db)
        db.commit()
        return True


def _backoff_seconds(attempts: int) -> int:
    base = int(settings.provider_job_backoff_base_seconds)
    return min(base * (2 ** max(attempts - 1, 0)), 86400)


async def run_job(session_factory, job_id: int, owner: str, *, budget_resolver=None,
                  now_fn=_utcnow) -> str:
    """Run one claimed job. `owner` is the exact claim token returned by claim_next."""
    with session_factory() as db:
        job = db.get(ProviderJob, job_id)
        if (job is None or job.status != "running" or job.lease_owner != owner
                or job.lease_expires_at is None or job.lease_expires_at <= now_fn()):
            return "lease_lost"
        provider, job_type, partition = job.provider, job.job_type, job.partition_key or ""
        attempts = job.attempts or 0
        try:
            cursor = json.loads(job.cursor_json) if job.cursor_json else {}
        except ValueError:
            cursor = {}
        if not isinstance(cursor, dict):
            cursor = {}

    lease = timedelta(seconds=int(settings.provider_job_lease_seconds))
    handler = get_handler(provider, job_type)
    if handler is None:
        ok = _settle(session_factory, job_id, owner, now_fn(),
                     {"status": "queued", "attempts": max(attempts - 1, 0), **_CLEAR_LEASE})
        return "no_handler" if ok else "lease_lost"

    async def heartbeat() -> None:
        now = now_fn()
        if not _settle(session_factory, job_id, owner, now, {"lease_expires_at": now + lease}):
            raise LeaseLost()

    ctx = JobContext(job_id=job_id, provider=provider, job_type=job_type, partition_key=partition,
                     cursor=cursor, attempts=attempts, now=now_fn, owner=owner,
                     resolver=budget_resolver, heartbeat_fn=heartbeat)

    def defer(exc: BudgetRefused) -> str:
        now = now_fn()
        ok = _settle(session_factory, job_id, owner, now, {
            "status": "queued", "attempts": max(attempts - 1, 0),
            "run_after": now + timedelta(seconds=exc.retry_after_seconds), **_CLEAR_LEASE})
        return "deferred" if ok else "lease_lost"

    def fail(exc: BaseException) -> str:
        now = now_fn()
        message = clip(redact_secrets(f"{type(exc).__name__}: {exc}"),
                       min(int(settings.provider_error_max_chars), COLUMN_LIMITS["provider_jobs.last_error"]))
        logger.warning("job %s (%s/%s) failed: %s", job_id, provider, job_type, message)
        values = {"status": "failed", "last_error": message,
                  "run_after": now + timedelta(seconds=_backoff_seconds(attempts)), **_CLEAR_LEASE}
        if getattr(exc, "reset_cursor", False):
            # The handler says this cursor can never succeed: the next attempt (and an admin
            # retry, which keeps the cursor) must start again from unit 0.
            values["cursor_json"] = None
        ok = _settle(
            session_factory, job_id, owner, now, values,
            lambda db: health.record_failure(db, provider or "", job_type, message, now))
        return "failed" if ok else "lease_lost"

    while True:
        try:
            unit = await handler.fetch(ctx)  # no session is open here
        except LeaseLost:
            return "lease_lost"
        except BudgetRefused as exc:
            return defer(exc)
        except Exception as exc:
            return fail(exc)

        if unit is None:
            now = now_fn()
            ok = _settle(session_factory, job_id, owner, now,
                         {"status": "succeeded", "finished_at": now, "last_error": None, **_CLEAR_LEASE},
                         lambda db: health.record_success(db, provider or "", job_type, now))
            return "succeeded" if ok else "lease_lost"

        def write_unit(unit=unit) -> bool:
            with session_factory() as db:
                now = now_fn()
                values = {"cursor_json": json.dumps(unit.next_cursor), "lease_expires_at": now + lease}
                if unit.done:
                    values.update(status="succeeded", finished_at=now, last_error=None, **_CLEAR_LEASE)
                if not _transition(db, job_id, owner, now, **values):
                    db.rollback()
                    return False
                handler.apply(ctx, db, unit)
                if unit.done:
                    health.record_success(db, provider or "", job_type, now)
                db.commit()
                return True

        try:
            # apply is synchronous DB work (a unit can be a whole season's rebuild). Run it in a
            # worker thread so the event loop, and with it the scheduler lease keep-alive, keeps
            # running; over a networked database a long apply on the loop let the lease lapse.
            if not await asyncio.to_thread(write_unit):
                return "lease_lost"
        except LeaseLost:
            return "lease_lost"
        except BudgetRefused as exc:
            return defer(exc)
        except Exception as exc:
            return fail(exc)
        ctx.cursor = unit.next_cursor
        if unit.done:
            return "succeeded"


async def run_provider_jobs_once(session_factory, *, owner: Optional[str] = None, max_jobs: int = 5,
                                 budget_resolver=None, now_fn=_utcnow,
                                 job_types: Optional[Sequence[str]] = None,
                                 exclude_job_types: Optional[Sequence[str]] = None) -> int:
    """Reap expired leases, then claim and run up to max_jobs (within the job-type partition)."""
    if not registered_job_types():
        return 0
    owner = owner or PROCESS_OWNER
    with session_factory() as db:
        reap_expired(db, now_fn(), job_types=job_types, exclude_job_types=exclude_job_types)
    ran = 0
    for _ in range(max_jobs):
        with session_factory() as db:
            job = claim_next(db, owner, now_fn(), job_types=job_types,
                             exclude_job_types=exclude_job_types)
            token = job.lease_owner if job is not None else None
            job_id = job.id if job is not None else None
        if job_id is None:
            break
        ran += 1
        await run_job(session_factory, job_id, token, budget_resolver=budget_resolver, now_fn=now_fn)
    return ran
