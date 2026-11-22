"""Run a backtest in a child process with a time limit (D-13: training never runs on the API event loop).

Command line (from the repository root)::

    python -m src.lab.worker backtest <model_key> [--run-id N] [--job-id N] [--rating-min-plays N]
                                      [--first-test-season Y] [--min-train-rows N] [--child]

Learner notes
-------------
* Two roles, one file. WITHOUT `--child` this process is the PARENT: it records a 'queued' lab_runs row,
  starts a copy of itself with `--child`, waits (with a time limit) and reports. WITH `--child` it is the
  CHILD: it opens its own database session and runs the backtest.
* Why a separate OS process: it can be killed when it runs too long, and CPU-heavy fitting in it cannot
  freeze the web server's event loop.
* Session rule (X-1). The wait can last up to `lab_train_timeout_seconds` (900 s), far longer than the 60 s
  idle-in-transaction limit Phase 13.1 sets, so the parent never holds a Session while it waits: every
  database touch in the parent is its own short `with SessionLocal()` block.
* Security (T-15-40, T-15-45). The model key is checked against the registry before anything starts, the child
  command is a list (no shell), ids are cast to int, and the database URL is inherited from the environment, so
  no secret ever appears on a command line.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Awaitable, Callable, Optional, Sequence

from sqlalchemy import select, update

from src.config.settings import settings
from src.core.database import SessionLocal
from src.lab.defaults import NoHistoryError, get_model
from src.models import LabRun

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
TICK_SECONDS = 30.0
OPEN_STATES = ("queued", "running")
MSG_TIMEOUT = "backtest exceeded the time limit"
MSG_CRASH = "backtest process ended with an error; see the server log"
MSG_NO_RESULT = "backtest process ended without a result"
MSG_RUN_TIMEOUT = "run exceeded the time limit"

OnTick = Callable[[], Awaitable[None]]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _child_command(model_key: str, run_id: int, job_id: Optional[int], extra_args: Sequence[str]) -> list[str]:
    """The child's argv. A list, never a shell string; only validated or int-cast values appear in it."""
    cmd = [sys.executable, "-m", "src.lab.worker", "backtest", model_key, "--child", "--supervised",
           "--run-id", str(int(run_id))]
    if job_id is not None:
        cmd += ["--job-id", str(int(job_id))]
    return cmd + [str(a) for a in extra_args]


def _spec_child_command(run_id: int, extra_args: Sequence[str] = ()) -> list[str]:
    """Argv for a spec run's child. A list, never a shell string; the only variable element is the int run id."""
    cmd = [sys.executable, "-m", "src.lab.worker", "run", str(int(run_id)), "--child", "--supervised"]
    return cmd + [str(a) for a in extra_args]


# ---------------------------------------------------------------------------
# short database touches (each its own session and transaction)
# ---------------------------------------------------------------------------

def _create_or_reuse_run(model_key: str, run_id: Optional[int], created_by: str, job_id: Optional[int]) -> int:
    with SessionLocal() as db:
        if run_id is not None:
            row = db.get(LabRun, int(run_id), with_for_update=True)
            if row is None or row.model_key != model_key or row.kind != "backtest":
                raise ValueError("run does not match this backtest")
            if row.status != "queued" or row.started_at is not None:
                raise ValueError("run is not available for a new attempt")
            if row.created_by is None:
                row.created_by = created_by
            if row.job_id is None:
                row.job_id = job_id
        else:
            row = LabRun(kind="backtest", model_key=model_key, status="queued", created_by=created_by,
                         job_id=job_id)
            db.add(row)
        # Reserve the queued run before starting a child. A second parent cannot launch it.
        row.started_at = _utcnow()
        db.flush()
        rid = int(row.id)
        db.commit()
    return rid


def _finish_if_open(run_id: int, status: str, error: str) -> None:
    """Mark the run only while it is still queued or running, so a result the child wrote is never overwritten.

    A run closed here (crash, kill, timeout) also loses any predictions the child had already committed.
    """
    from src.lab.backtest import discard_run_predictions  # lazy: the parent never imports the engine eagerly

    with SessionLocal() as db:
        closed = db.execute(update(LabRun).where(LabRun.id == run_id, LabRun.status.in_(OPEN_STATES)).values(
            status=status, error=error, finished_at=_utcnow())).rowcount
        if closed and status != "done":
            discard_run_predictions(db, run_id)
        db.commit()


def _read_status(run_id: int) -> str:
    with SessionLocal() as db:
        status = db.execute(select(LabRun.status).where(LabRun.id == run_id)).scalar()
        db.commit()
    return status or "failed"


# ---------------------------------------------------------------------------
# parent
# ---------------------------------------------------------------------------

async def _terminate(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
    await proc.wait()


async def run_in_child(model_key: str, *, run_id: Optional[int] = None, timeout: Optional[float] = None,
                       on_tick: Optional[OnTick] = None, extra_args: Sequence[str] = (),
                       job_id: Optional[int] = None, created_by: Optional[str] = None,
                       tick_seconds: float = TICK_SECONDS) -> str:
    """Run a backtest in a child process; returns the run's final status ('done', 'failed' or 'timeout').

    See `supervise_child` for the run id as well; the arguments are the same.
    """
    _, status = await supervise_child(model_key, run_id=run_id, timeout=timeout, on_tick=on_tick,
                                      extra_args=extra_args, job_id=job_id, created_by=created_by,
                                      tick_seconds=tick_seconds)
    return status


async def supervise_child(model_key: str, *, run_id: Optional[int] = None, timeout: Optional[float] = None,
                          on_tick: Optional[OnTick] = None, extra_args: Sequence[str] = (),
                          job_id: Optional[int] = None, created_by: Optional[str] = None,
                          tick_seconds: float = TICK_SECONDS) -> tuple[int, str]:
    """Like `run_in_child` but returns (lab_runs id, final status).

    `created_by` defaults to 'job' when a `job_id` is given and 'cli' otherwise. `on_tick` is awaited every
    `tick_seconds` while the child runs (the job handler passes `ctx.heartbeat` to keep its lease alive); if it
    raises (for example LeaseLost) the child is killed and the exception propagates.
    Raises NoHistoryError for the blended model and ValueError for an unknown key, before anything starts.
    """
    model = get_model(model_key)  # T-15-40: the key must be in the registry before it reaches a command line
    if model.live_only:
        raise NoHistoryError(f"{model.key} has no historical opening lines, so it cannot be backtested (R-08)")
    job_id = None if job_id is None else int(job_id)
    created_by = created_by or ("job" if job_id is not None else "cli")
    limit = float(settings.lab_train_timeout_seconds if timeout is None else timeout)

    rid = _create_or_reuse_run(model.key, run_id, created_by, job_id)  # its own session, closed on return
    cmd = _child_command(model.key, rid, job_id, extra_args)
    return rid, await _supervise_process(rid, cmd, limit, on_tick, tick_seconds, MSG_TIMEOUT)


async def _supervise_process(rid: int, cmd: list, limit: float, on_tick: Optional[OnTick], tick_seconds: float,
                             timeout_message: str) -> str:
    """Start the child and wait for it under the time limit; returns the run's final status.

    Shared by the backtest path and the spec-run path so timeout, crash, lost-lease and finish-if-open behave
    identically. The caller has already reserved the run row; no Session is held here while waiting (X-1).
    """
    try:
        proc = await asyncio.create_subprocess_exec(*cmd, cwd=str(PROJECT_ROOT))  # no shell; env inherited
    except BaseException:
        _finish_if_open(rid, "failed", MSG_CRASH)  # e.g. an event loop that cannot spawn processes
        raise
    waiter = asyncio.ensure_future(proc.wait())
    loop = asyncio.get_running_loop()
    deadline = loop.time() + limit
    timed_out = False
    try:
        while not waiter.done():
            remaining = deadline - loop.time()
            if remaining <= 0:
                timed_out = True
                break
            try:
                await asyncio.wait_for(asyncio.shield(waiter), min(float(tick_seconds), remaining))
            except asyncio.TimeoutError:
                if on_tick is not None and loop.time() < deadline:
                    await on_tick()  # no Session is open here (X-1)
    except BaseException:
        await _terminate(proc)
        waiter.cancel()
        _finish_if_open(rid, "failed", MSG_CRASH)
        raise
    if timed_out:
        await _terminate(proc)
        waiter.cancel()
        _finish_if_open(rid, "timeout", timeout_message)
        return "timeout"

    code = proc.returncode
    _finish_if_open(rid, "failed", MSG_CRASH if code else MSG_NO_RESULT)  # no-op when the child recorded a result
    return _read_status(rid)


# ---------------------------------------------------------------------------
# spec runs (plan 15.1-18): the same supervision for a queued lab_runs row that holds an ExperimentSpec
# ---------------------------------------------------------------------------

def _reserve_spec_run(run_id: int, job_id: Optional[int]) -> tuple:
    """Reserve one queued spec run before a child starts; returns (id, time limit in seconds)."""
    with SessionLocal() as db:
        row = db.get(LabRun, int(run_id), with_for_update=True)
        if row is None or row.kind != "backtest" or row.spec_json is None:
            db.rollback()
            raise ValueError("run does not match a spec run")
        if row.status != "queued" or row.started_at is not None:
            db.rollback()
            raise ValueError("run is not available for a new attempt")
        if row.job_id is None:
            row.job_id = job_id
        row.started_at = _utcnow()
        limit = int(row.time_limit_seconds or settings.lab_train_timeout_seconds)
        db.flush()
        rid = int(row.id)
        db.commit()
    return rid, limit


async def run_spec_in_child(run_id, *, on_tick: Optional[OnTick] = None, job_id: Optional[int] = None,
                            timeout: Optional[float] = None, extra_args: Sequence[str] = (),
                            tick_seconds: float = TICK_SECONDS) -> str:
    """Run one queued spec run in a supervised child; returns 'done', 'failed' or 'timeout'.

    The time limit is the run row's time_limit_seconds (fallback: lab_train_timeout_seconds). The run id is
    cast to int first, so nothing but digits can reach the command line (T-15.1-87).
    """
    job_id = None if job_id is None else int(job_id)
    rid, limit = _reserve_spec_run(int(run_id), job_id)
    cmd = _spec_child_command(rid, extra_args)
    return await _supervise_process(rid, cmd, float(limit if timeout is None else timeout), on_tick,
                                    tick_seconds, MSG_RUN_TIMEOUT)


def write_progress(run_id: int, folds_done: int, folds_total: Optional[int] = None, **extra) -> None:
    """One short UPDATE of lab_runs.progress_json in its own session (closed before the next fold)."""
    payload = {"folds_done": int(folds_done), "folds_total": None if folds_total is None else int(folds_total),
               "updated_at": _utcnow().isoformat()}
    for key in ("season", "block"):
        if extra.get(key) is not None:
            payload[key] = int(extra[key])
    with SessionLocal() as db:
        db.execute(update(LabRun).where(LabRun.id == int(run_id)).values(progress_json=payload))
        db.commit()


# ---------------------------------------------------------------------------
# child and command line
# ---------------------------------------------------------------------------

def _run_child(args: argparse.Namespace) -> int:
    from src.lab.backtest import run_backtest

    kwargs = {}
    if args.first_test_season is not None:
        kwargs["first_test_season"] = args.first_test_season
    if args.min_train_rows is not None:
        kwargs["min_train_rows"] = args.min_train_rows
    created_by = "job" if args.job_id is not None else "cli"
    try:
        with SessionLocal() as db:
            run_backtest(db, args.model_key, run_id=args.run_id, created_by=created_by, job_id=args.job_id,
                         rating_min_plays=args.rating_min_plays, supervised=args.supervised, **kwargs)
    except Exception:
        return 1  # run_backtest has already stored the failure and logged the detail
    return 0


def _run_spec_child(args: argparse.Namespace) -> int:
    from src.lab.spec_backtest import run_spec_backtest

    done = [0]

    def tick(info: dict) -> None:
        done[0] += 1  # one progress write per fold, in its own short session
        try:
            write_progress(args.run_id, done[0], info.get("folds_total"), season=info.get("season"),
                           block=info.get("block"))
        except Exception:
            logger.warning("progress write failed for run %s", args.run_id)  # progress is advisory only

    kwargs = {} if args.min_train_rows is None else {"min_train_rows": args.min_train_rows}
    try:
        with SessionLocal() as db:
            run_spec_backtest(db, args.run_id, tick=tick, supervised=args.supervised, **kwargs)
    except Exception:
        return 1  # run_spec_backtest has already stored the failure and logged the detail
    return 0


def _describe(run_id: int) -> str:
    with SessionLocal() as db:
        run = db.get(LabRun, run_id)
        text_ = f"run {run_id}: {run.status}"
        m = run.metrics_json or {}
        if run.status == "done" and m:
            ov = m.get("overall") or {}
            model = ov.get("model") or {}
            text_ += (f" | n={m.get('n_predictions')} seasons {m.get('first_test_season')}-{m.get('last_test_season')}"
                      f" | brier {model.get('brier')} | skill vs market {m.get('skill_vs_market')} "
                      f"CI {m.get('skill_ci')} (n_common {m.get('n_common')}) | {m.get('elapsed_seconds')} s")
        elif run.error:
            text_ += f" | {run.error}"
        db.commit()
    return text_


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m src.lab.worker", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    bt = sub.add_parser("backtest", help="run a walk-forward backtest of one default model")
    bt.add_argument("model_key")
    bt.add_argument("--run-id", type=int, default=None)
    bt.add_argument("--supervised", action="store_true", help=argparse.SUPPRESS)
    bt.add_argument("--job-id", type=int, default=None)
    bt.add_argument("--rating-min-plays", type=int, default=5000)
    bt.add_argument("--first-test-season", type=int, default=None)
    bt.add_argument("--min-train-rows", type=int, default=None)
    bt.add_argument("--child", action="store_true", help="internal: do the work in this process")
    rn = sub.add_parser("run", help="run one queued spec run (an ExperimentSpec stored on a lab_runs row)")
    rn.add_argument("run_id", type=int)
    rn.add_argument("--supervised", action="store_true", help=argparse.SUPPRESS)
    rn.add_argument("--min-train-rows", type=int, default=None)
    rn.add_argument("--child", action="store_true", help="internal: do the work in this process")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    args = build_parser().parse_args(argv)
    if args.command == "run":
        if args.child:
            return _run_spec_child(args)
        extra = [] if args.min_train_rows is None else ["--min-train-rows", str(args.min_train_rows)]
        try:
            status = asyncio.run(run_spec_in_child(args.run_id, extra_args=extra))
        except ValueError as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 2
        print(_describe(args.run_id))
        return 0 if status == "done" else 1
    if args.child:
        return _run_child(args)
    extra = ["--rating-min-plays", str(args.rating_min_plays)]
    for flag, value in (("--first-test-season", args.first_test_season), ("--min-train-rows", args.min_train_rows)):
        if value is not None:
            extra += [flag, str(value)]
    try:
        rid, status = asyncio.run(supervise_child(args.model_key, run_id=args.run_id, job_id=args.job_id,
                                                  extra_args=extra))
    except (ValueError, NoHistoryError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    print(_describe(rid))
    return 0 if status == "done" else 1


if __name__ == "__main__":
    sys.exit(main())
