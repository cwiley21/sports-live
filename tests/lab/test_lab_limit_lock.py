"""SRV-WR-05: the open-run and open-export limits count and insert under a per-actor advisory lock."""
import inspect

from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from src.lab import exports, runs

TRY = text("SELECT pg_try_advisory_xact_lock(:ns, hashtext(:actor))")


def test_the_actor_lock_blocks_a_second_session_until_commit(pg_db_engine):
    factory = sessionmaker(bind=pg_db_engine)
    a, b = factory(), factory()
    try:
        runs.lock_actor(a, runs.RUN_LIMIT_LOCK_NS, "user:1")
        assert b.execute(TRY, {"ns": runs.RUN_LIMIT_LOCK_NS, "actor": "user:1"}).scalar() is False
        assert b.execute(TRY, {"ns": runs.RUN_LIMIT_LOCK_NS, "actor": "user:2"}).scalar() is True   # per actor
        assert b.execute(TRY, {"ns": exports.EXPORT_LIMIT_LOCK_NS, "actor": "user:1"}).scalar() is True  # per limit
        b.rollback()
        a.commit()
        assert b.execute(TRY, {"ns": runs.RUN_LIMIT_LOCK_NS, "actor": "user:1"}).scalar() is True
        b.rollback()
    finally:
        a.close()
        b.close()


def test_both_limit_checks_take_the_lock_before_counting():
    run_src = inspect.getsource(runs.create_run)
    assert run_src.index("lock_actor(") < run_src.index("open_run_count(")
    exp_src = inspect.getsource(exports.enqueue_queued_export)
    assert exp_src.index("lock_actor(") < exp_src.index("open_export_count(")
