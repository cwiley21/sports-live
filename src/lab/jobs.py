"""provider_jobs handler for lab backtests (D-13): the queue path to the same child process the CLI uses.

How it fits. An admin or script enqueues a `lab_backtest` job whose partition key is the model key
(`enqueue_lab_backtest`). The provider runner claims it and calls `fetch`, which runs the backtest in a
child process and returns the final status. The child owns every database write (the run row and the
predictions), so `apply` writes nothing; it only turns a failed or timed-out run into a failed job.

Session rule (X-1). `fetch` runs with no session open (the runner's contract) and uses the runner's Session
only through `ctx.heartbeat`. `run_in_child` opens and closes its own short sessions and never holds one
while it waits for the child.

Lab jobs run on their own partition and tick: `LAB_JOB_TYPES` (src/jobs/partitions.py) are excluded from the
provider tick and claimed only by the leader-gated `lab_job_runner` tick, so a long backtest cannot delay
provider delivery. The job heartbeats every 30 seconds and has a time limit (`lab_train_timeout_seconds`).
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import text

from src.jobs.registry import FetchedUnit, JobContext, get_handler, register_handler
from src.jobs.runner import enqueue_job
from src.lab.defaults import get_model
from src.lab.worker import run_in_child, run_spec_in_child

JOB_TYPE = "lab_backtest"
RUN_JOB_TYPE = "lab_run"
EXPORT_JOB_TYPE = "lab_export"


class LabBacktestHandler:
    provider = None  # generic by job_type, like compare_finals
    job_type = JOB_TYPE

    async def fetch(self, ctx: JobContext) -> Optional[FetchedUnit]:
        # partition_key is the model key; run_in_child validates it against the registry (T-15-40).
        # job_id lets the child's lab_runs row record which job started it (E14).
        status = await run_in_child(ctx.partition_key, on_tick=ctx.heartbeat, job_id=ctx.job_id,
                                    created_by="job")
        return FetchedUnit(payload={"status": status}, next_cursor={}, done=True)

    def apply(self, ctx: JobContext, db, unit: FetchedUnit) -> None:
        status = (unit.payload or {}).get("status")
        if status != "done":
            # a deterministic failure must not look like success; max_attempts=1 stops retries
            raise ValueError(f"lab backtest ended with status {status}")


def enqueue_lab_backtest(db, model_key: str):
    """Queue one backtest job (a single attempt: a deterministic failure is not retried). Caller commits."""
    model = get_model(model_key)  # unknown keys are refused here, never queued
    return enqueue_job(db, None, JOB_TYPE, model.key, max_attempts=1)


class LabRunHandler:
    """A spec run (plan 15.1-18): partition_key is the lab_runs id, run by the supervised child path."""

    provider = None
    job_type = RUN_JOB_TYPE

    async def fetch(self, ctx: JobContext) -> Optional[FetchedUnit]:
        key = ctx.partition_key
        if not isinstance(key, str) or not key.isascii() or not key.isdigit():
            raise ValueError("lab_run partition key must be a run id")  # T-15.1-87: digits only
        status = await run_spec_in_child(int(key), on_tick=ctx.heartbeat, job_id=ctx.job_id)
        return FetchedUnit(payload={"status": status}, next_cursor={}, done=True)

    def apply(self, ctx: JobContext, db, unit: FetchedUnit) -> None:
        status = (unit.payload or {}).get("status")
        if status != "done":
            raise ValueError(f"lab run ended with status {status}")


def enqueue_lab_run(db, run_id: int, *, now=None):
    """Queue one spec-run job (single attempt, no retry). Caller commits."""
    return enqueue_job(db, None, RUN_JOB_TYPE, str(int(run_id)), max_attempts=1, now=now)


class LabExportHandler:
    """A CSV export (plan 15.1-22): partition_key is the lab_exports id; the file is written in a worker thread."""

    provider = None
    job_type = EXPORT_JOB_TYPE

    async def fetch(self, ctx: JobContext) -> Optional[FetchedUnit]:
        key = ctx.partition_key
        if not isinstance(key, str) or not key.isascii() or not key.isdigit():
            raise ValueError("lab_export partition key must be an export id")
        from src.core.database import SessionLocal
        from src.lab.exports import run_export_job
        task = asyncio.ensure_future(asyncio.to_thread(run_export_job, SessionLocal, int(key)))
        while True:  # keep the job lease alive while the thread writes the file
            done, _pending = await asyncio.wait({task}, timeout=30)
            if done:
                break
            await ctx.heartbeat()
        return FetchedUnit(payload={"status": task.result()}, next_cursor={}, done=True)

    def apply(self, ctx: JobContext, db, unit: FetchedUnit) -> None:
        status = (unit.payload or {}).get("status")
        if status != "done":
            raise ValueError(f"lab export ended with status {status}")


# ---- orphaned Lab rows (SRV-CR-03) ----------------------------------------------------------------------------
# A Lab job interrupted by a restart, crash or OOM loses its lease; `reap_expired` then marks only the provider_jobs
# row failed. The lab_runs / lab_exports row it was working on would stay queued or running forever and keep using
# one of the owner's open-run or open-export slots. This closes those rows with a fixed message.

MSG_RUN_INTERRUPTED = "run interrupted"
MSG_EXPORT_INTERRUPTED = "export interrupted"
INLINE_STALE_SECONDS = 3600   # an inline export is written inside one request; an hour-old running one is dead

_CLOSE_EXPORTS_SQL = text(
    "UPDATE lab_exports AS e SET status = 'failed', error = :msg, finished_at = :now "
    "FROM provider_jobs AS j WHERE e.job_id = j.id AND e.status IN ('queued', 'running') AND j.status = 'failed'")
_CLOSE_INLINE_SQL = text(
    "UPDATE lab_exports SET status = 'failed', error = :msg, finished_at = :now "
    "WHERE mode = 'inline' AND status IN ('queued', 'running') AND job_id IS NULL "
    "AND COALESCE(started_at, created_at) < :stale")
_CLOSE_RUNS_SQL = text(
    "UPDATE lab_runs AS r SET status = 'failed', error = :msg, finished_at = :now "
    "FROM provider_jobs AS j WHERE r.job_id = j.id AND r.status IN ('queued', 'running') AND j.status = 'failed' "
    "RETURNING r.id")


def close_orphaned_lab_rows(db, now: Optional[datetime] = None) -> dict:
    """Mark open lab_exports / lab_runs rows failed when their job has failed (or an inline export went stale).

    Idempotent: a closed row is no longer open, so a second call changes nothing. Commits.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    exports = db.execute(_CLOSE_EXPORTS_SQL, {"msg": MSG_EXPORT_INTERRUPTED, "now": now}).rowcount
    inline = db.execute(_CLOSE_INLINE_SQL, {"msg": MSG_EXPORT_INTERRUPTED, "now": now,
                                            "stale": now - timedelta(seconds=INLINE_STALE_SECONDS)}).rowcount
    from src.lab.backtest import discard_run_predictions  # lazy, like the worker

    closed_runs = [int(r[0]) for r in db.execute(_CLOSE_RUNS_SQL, {"msg": MSG_RUN_INTERRUPTED, "now": now})]
    for rid in closed_runs:
        discard_run_predictions(db, rid)   # a killed child may have committed some seasons already
    runs = len(closed_runs)
    db.commit()
    return {"exports": int(exports or 0) + int(inline or 0), "runs": int(runs or 0)}


def register() -> None:
    if get_handler(None, JOB_TYPE) is None:
        register_handler(LabBacktestHandler())
    if get_handler(None, RUN_JOB_TYPE) is None:
        register_handler(LabRunHandler())
    if get_handler(None, EXPORT_JOB_TYPE) is None:
        register_handler(LabExportHandler())
