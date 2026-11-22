"""SRV-CR-03: a reaped Lab job closes the lab_runs / lab_exports row it left open, freeing the owner's slots."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from src.jobs import runner
from src.jobs.partitions import LAB_JOB_TYPES
from src.lab import exports, runs
from src.lab.jobs import (EXPORT_JOB_TYPE, MSG_EXPORT_INTERRUPTED, MSG_RUN_INTERRUPTED, RUN_JOB_TYPE,
                          close_orphaned_lab_rows, register)
from src.models import LabExport, LabRun

NOW = datetime(2026, 11, 10, 12, 0, 0)
ACTOR = "user:4242"


def _job(db, job_type, key):
    job, _ = runner.enqueue_job(db, None, job_type, key, max_attempts=1, now=NOW - timedelta(hours=2))
    db.flush()
    return job


def _claimed_then_lost(db, job_id, *, lease_expires_at):
    """What a claim followed by a process restart leaves behind: running, attempts spent, lease in the past."""
    db.execute(text("UPDATE provider_jobs SET status = 'running', attempts = 1, lease_owner = 'gone:1', "
                    "lease_expires_at = :e WHERE id = :i"), {"e": lease_expires_at, "i": job_id})


def _export(db, status, *, mode="queued", job=None, started_at=None):
    e = LabExport(requested_by=ACTOR, dataset="games", format="csv", filters_json={}, mode=mode, status=status,
                  job_id=None if job is None else job.id, started_at=started_at)
    db.add(e)
    db.flush()
    return e


def _run(db, status, job):
    r = LabRun(kind="backtest", model_key="m1", spec_json={}, spec_hash="h" * 64, status=status, created_by=ACTOR,
               visibility="private", job_id=job.id)
    db.add(r)
    db.flush()
    return r


def test_a_reaped_lab_job_closes_its_export_and_run_rows(lab_db):
    register()
    db = lab_db
    dead_export_job = _job(db, EXPORT_JOB_TYPE, "1")
    dead_run_job = _job(db, RUN_JOB_TYPE, "1")
    live_export_job = _job(db, EXPORT_JOB_TYPE, "2")
    e_dead = _export(db, "running", job=dead_export_job)
    r_dead = _run(db, "running", dead_run_job)
    e_live = _export(db, "running", job=live_export_job)
    _claimed_then_lost(db, dead_export_job.id, lease_expires_at=NOW - timedelta(minutes=5))
    _claimed_then_lost(db, dead_run_job.id, lease_expires_at=NOW - timedelta(minutes=5))
    _claimed_then_lost(db, live_export_job.id, lease_expires_at=NOW + timedelta(minutes=5))   # still owned
    db.commit()
    assert exports.open_export_count(db, ACTOR) == 2 and runs.open_run_count(db, ACTOR) == 1

    from sqlalchemy import func, select

    from src.models import LabRunPrediction
    db.add(LabRunPrediction(run_id=r_dead.id, game_id="G1", season=2024, block=1, y=1.0, p=0.6))  # a killed child's
    db.commit()                                                                                  # committed season
    assert runner.reap_expired(db, NOW, job_types=LAB_JOB_TYPES) == 2
    closed = close_orphaned_lab_rows(db, NOW.replace(tzinfo=timezone.utc))
    assert db.execute(select(func.count()).select_from(LabRunPrediction)
                      .where(LabRunPrediction.run_id == r_dead.id)).scalar() == 0
    assert closed == {"exports": 1, "runs": 1}
    db.expire_all()
    assert (e_dead.status, e_dead.error) == ("failed", MSG_EXPORT_INTERRUPTED) and e_dead.finished_at is not None
    assert (r_dead.status, r_dead.error) == ("failed", MSG_RUN_INTERRUPTED) and r_dead.finished_at is not None
    assert e_live.status == "running"                                  # a job that still holds its lease is untouched
    assert exports.open_export_count(db, ACTOR) == 1 and runs.open_run_count(db, ACTOR) == 0
    assert exports.export_view(e_dead)["status"] == "failed"
    assert close_orphaned_lab_rows(db, NOW.replace(tzinfo=timezone.utc)) == {"exports": 0, "runs": 0}


def test_a_stale_inline_export_is_closed_and_a_fresh_one_is_not(lab_db):
    db = lab_db
    now = NOW.replace(tzinfo=timezone.utc)
    stale = _export(db, "running", mode="inline", started_at=now - timedelta(hours=2))
    fresh = _export(db, "running", mode="inline", started_at=now - timedelta(minutes=1))
    db.commit()
    assert close_orphaned_lab_rows(db, now) == {"exports": 1, "runs": 0}
    db.expire_all()
    assert stale.status == "failed" and fresh.status == "running"
