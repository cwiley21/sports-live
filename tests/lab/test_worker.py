"""Child-process backtests: time limit, kill on timeout, generic failures, job handler, X-1 session discipline."""
import asyncio
import sys
from datetime import datetime, timezone

import pytest
from sqlalchemy import func, select

from src.jobs import registry
from src.jobs.registry import FetchedUnit, JobContext, LeaseLost
from src.lab import jobs as lab_jobs
from src.lab import worker
from src.lab.defaults import NoHistoryError
from src.models import BacktestPrediction, LabRun, ProviderJob
from tests.lab._league import seed_league

MODEL = "nfl_gw_matchup_perf"
SLEEP = [sys.executable, "-c", "import time; time.sleep(60)"]
SLOW = [sys.executable, "-c", "import time; time.sleep(2)"]
EXIT_3 = [sys.executable, "-c", "import sys; sys.exit(3)"]
EXIT_0 = [sys.executable, "-c", "pass"]


@pytest.fixture
def league(lab_db):
    return seed_league(lab_db)


@pytest.fixture
def child(monkeypatch):
    """Patch the child command and record every process the parent spawns."""
    spawned = []
    real = asyncio.create_subprocess_exec

    async def recording(*cmd, **kw):
        proc = await real(*cmd, **kw)
        spawned.append(proc)
        return proc

    monkeypatch.setattr(asyncio, "create_subprocess_exec", recording)

    def use(argv):
        monkeypatch.setattr(worker, "_child_command", lambda *a, **k: list(argv))
        return spawned

    use.spawned = spawned
    return use


def _only_run(db):
    db.expire_all()
    return db.execute(select(LabRun)).scalar_one()


def test_timeout_kills_the_child_and_marks_the_run_timeout(lab_db, child):
    spawned = child(SLEEP)
    assert asyncio.run(worker.run_in_child(MODEL, timeout=1)) == "timeout"
    run = _only_run(lab_db)
    assert run.status == "timeout" and run.error == worker.MSG_TIMEOUT and run.finished_at is not None
    assert spawned and all(p.returncode is not None for p in spawned)  # the child is no longer running


def test_failing_child_marks_failed_with_a_generic_message(lab_db, child):
    child(EXIT_3)
    assert asyncio.run(worker.run_in_child(MODEL, timeout=30)) == "failed"
    run = _only_run(lab_db)
    assert run.status == "failed" and run.error == worker.MSG_CRASH
    assert "Traceback" not in run.error and "exit" not in run.error.lower()


def test_child_that_exits_cleanly_without_a_result_is_a_failure(lab_db, child):
    child(EXIT_0)
    assert asyncio.run(worker.run_in_child(MODEL, timeout=30)) == "failed"
    assert _only_run(lab_db).error == worker.MSG_NO_RESULT


def test_a_failed_attempt_cannot_be_reused(lab_db, child):
    spawned = child(EXIT_0)
    run_id, status = asyncio.run(worker.supervise_child(MODEL, timeout=30))
    assert status == "failed"
    with pytest.raises(ValueError, match="not available"):
        asyncio.run(worker.supervise_child(MODEL, run_id=run_id, timeout=30))
    assert len(spawned) == 1
    assert _only_run(lab_db).status == "failed"


def test_child_entry_in_process_marks_the_run_done(lab_db, league):
    run = LabRun(kind="backtest", model_key=MODEL, status="queued", created_by="cli")
    lab_db.add(run)
    lab_db.commit()
    code = worker.main(["backtest", MODEL, "--child", "--run-id", str(run.id), "--rating-min-plays", "100",
                        "--first-test-season", "2024"])
    assert code == 0
    lab_db.expire_all()
    done = lab_db.get(LabRun, run.id)
    assert done.status == "done" and done.created_by == "cli" and done.job_id is None
    assert done.metrics_json["n_common"] > 0


def test_a_real_child_process_runs_the_backtest_end_to_end(lab_db, league):
    status = asyncio.run(worker.run_in_child(MODEL, timeout=240, extra_args=[
        "--rating-min-plays", "100", "--first-test-season", "2024"]))
    assert status == "done"
    run = _only_run(lab_db)
    assert run.created_by == "cli" and run.job_id is None and run.metrics_json["skill_ci"] is not None
    assert lab_db.execute(select(func.count()).select_from(BacktestPrediction)
                          .where(BacktestPrediction.run_id == run.id)).scalar() == 4


def test_a_cli_created_run_has_no_job_and_a_handler_created_run_carries_the_job_id(lab_db, child):
    child(EXIT_0)
    asyncio.run(worker.run_in_child(MODEL, timeout=30))
    job, _ = lab_jobs.enqueue_lab_backtest(lab_db, MODEL)
    lab_db.commit()
    asyncio.run(worker.run_in_child(MODEL, timeout=30, job_id=job.id))
    lab_db.expire_all()
    cli, queued = lab_db.execute(select(LabRun).order_by(LabRun.id)).scalars().all()
    assert (cli.created_by, cli.job_id) == ("cli", None)
    assert (queued.created_by, queued.job_id) == ("job", job.id)


def test_child_argv_is_a_list_with_validated_values_and_no_connection_string(monkeypatch):
    cmd = worker._child_command(MODEL, 7, 9, ["--rating-min-plays", "100"])
    assert cmd[:3] == [sys.executable, "-m", "src.lab.worker"]
    assert cmd[3:5] == ["backtest", MODEL] and "--child" in cmd
    assert cmd[cmd.index("--run-id") + 1] == "7" and cmd[cmd.index("--job-id") + 1] == "9"
    assert not any("postgres" in part.lower() or "://" in part for part in cmd)


def test_unknown_or_live_only_models_are_refused_before_a_process_or_a_row_exists(lab_db, child):
    spawned = child(SLEEP)
    with pytest.raises(ValueError):
        asyncio.run(worker.run_in_child("x; rm -rf / #"))
    with pytest.raises(NoHistoryError):
        asyncio.run(worker.run_in_child("nfl_gw_blended"))
    assert spawned == []
    assert lab_db.execute(select(func.count()).select_from(LabRun)).scalar() == 0


def test_on_tick_runs_during_a_slow_child_and_the_parent_holds_no_session_while_waiting(lab_db, child, monkeypatch):
    child(SLOW)
    sessions = []
    real_factory = worker.SessionLocal

    def spying_factory():
        s = real_factory()
        sessions.append(s)
        return s

    monkeypatch.setattr(worker, "SessionLocal", spying_factory)
    ticks = []

    async def on_tick():
        # X-1: during the wait, every Session the parent opened is closed or at least idle outside a transaction
        assert sessions, "the parent created its run row before waiting"
        ticks.append([s.in_transaction() for s in sessions])

    asyncio.run(worker.run_in_child(MODEL, timeout=30, on_tick=on_tick, tick_seconds=0.3))
    assert ticks, "on_tick must be called at least once for a child that runs for 2 seconds"
    assert all(not any(flags) for flags in ticks)


def test_a_lost_lease_during_the_wait_kills_the_child_and_marks_the_run_failed(lab_db, child):
    spawned = child(SLEEP)

    async def lost():
        raise LeaseLost()

    with pytest.raises(LeaseLost):
        asyncio.run(worker.run_in_child(MODEL, timeout=30, on_tick=lost, tick_seconds=0.2))
    assert all(p.returncode is not None for p in spawned)
    run = _only_run(lab_db)
    assert run.status == "failed" and run.error == worker.MSG_CRASH


# ---- the provider_jobs handler -------------------------------------------------------------------------

def _ctx(partition=MODEL, job_id=41, beat=None):
    async def heartbeat():
        if beat is not None:
            beat.append(1)
    return JobContext(job_id=job_id, provider=None, job_type="lab_backtest", partition_key=partition, cursor={},
                      attempts=1, now=lambda: datetime.now(timezone.utc), owner="t", heartbeat_fn=heartbeat)


def test_handler_registration_is_idempotent():
    lab_jobs.register()
    lab_jobs.register()
    keys = [k for k in registry.registered_job_types() if k == (None, "lab_backtest")]
    assert keys == [(None, "lab_backtest")]
    assert isinstance(registry.get_handler(None, "lab_backtest"), lab_jobs.LabBacktestHandler)


def test_handler_fetch_runs_the_child_with_the_model_key_heartbeat_and_job_id(monkeypatch):
    calls = []

    async def fake(model_key, **kw):
        calls.append((model_key, kw))
        return "done"

    monkeypatch.setattr(lab_jobs, "run_in_child", fake)
    beats = []
    ctx = _ctx(job_id=55, beat=beats)
    unit = asyncio.run(lab_jobs.LabBacktestHandler().fetch(ctx))
    assert unit.done and unit.payload == {"status": "done"} and unit.next_cursor == {}
    (model_key, kw), = calls
    assert model_key == MODEL
    assert kw["job_id"] == 55 and kw["created_by"] == "job"
    asyncio.run(kw["on_tick"]())
    assert beats == [1]  # the heartbeat is what keeps the job lease alive


@pytest.mark.parametrize("status", ["failed", "timeout"])
def test_handler_apply_raises_for_a_run_that_did_not_finish(status):
    unit = FetchedUnit(payload={"status": status}, next_cursor={}, done=True)
    with pytest.raises(ValueError):
        lab_jobs.LabBacktestHandler().apply(_ctx(), None, unit)
    lab_jobs.LabBacktestHandler().apply(_ctx(), None, FetchedUnit(payload={"status": "done"}, next_cursor={}, done=True))


def test_enqueue_is_single_attempt_idempotent_and_rejects_unknown_keys(lab_db):
    job, created = lab_jobs.enqueue_lab_backtest(lab_db, MODEL)
    lab_db.commit()
    assert created and job.max_attempts == 1 and job.job_type == "lab_backtest" and job.provider is None
    again, created_again = lab_jobs.enqueue_lab_backtest(lab_db, MODEL)
    assert not created_again and again.id == job.id
    with pytest.raises(ValueError):
        lab_jobs.enqueue_lab_backtest(lab_db, "nope")
    assert lab_db.execute(select(func.count()).select_from(ProviderJob)).scalar() == 1


def test_main_registers_the_handler_through_the_provider_layer():
    import main
    main._load_provider_layer()
    assert registry.get_handler(None, "lab_backtest") is not None


def test_nba_child_argv_comes_from_the_registry_key_only():
    cmd = worker._child_command("nba_gw_logit_perf", 7, 9, [])
    assert isinstance(cmd, list) and cmd[3:5] == ["backtest", "nba_gw_logit_perf"]
    assert cmd[5:] == ["--child", "--supervised", "--run-id", "7", "--job-id", "9"]  # nothing from request text
    with pytest.raises(ValueError):
        asyncio.run(worker.run_in_child("nba_gw_logit_perf; echo x"))  # unknown key never reaches a command


def test_nba_child_entry_in_process_marks_the_run_done(lab_db):
    from tests.lab._nba_helpers import seed_nba_seasons
    seed_nba_seasons(lab_db, [2019, 2020, 2021])
    run = LabRun(kind="backtest", model_key="nba_gw_logit_perf", status="queued", created_by="cli")
    lab_db.add(run)
    lab_db.commit()
    code = worker.main(["backtest", "nba_gw_logit_perf", "--child", "--run-id", str(run.id),
                        "--first-test-season", "2020", "--min-train-rows", "100"])
    assert code == 0
    lab_db.expire_all()
    done = lab_db.get(LabRun, run.id)
    assert done.status == "done" and done.metrics_json["n_predictions"] > 0


# ---- spec runs (plan 15.1-18) ---------------------------------------------------------------------------

SPEC_RAW = {"sport": "nfl", "target": "home_win", "variant": "performance", "features": ["elo_diff", "rest_diff"],
            "first_test_season": 2024, "model_type": "logistic"}


def _spec_run(db, raw=None, **kw):
    from src.lab.spec import validate_spec
    spec = validate_spec(raw or SPEC_RAW)
    row = LabRun(kind="backtest", model_key=spec.model_key, spec_json=spec.canonical_dict(), spec_hash=spec.spec_hash,
                 status="queued", created_by="user:1", time_limit_seconds=kw.pop("time_limit_seconds", 900), **kw)
    db.add(row)
    db.commit()
    return int(row.id)


@pytest.fixture
def spec_child(monkeypatch):
    spawned = []
    real = asyncio.create_subprocess_exec

    async def recording(*cmd, **kw):
        proc = await real(*cmd, **kw)
        spawned.append(proc)
        return proc

    monkeypatch.setattr(asyncio, "create_subprocess_exec", recording)

    def use(argv):
        monkeypatch.setattr(worker, "_spec_child_command", lambda *a, **k: list(argv))
        return spawned
    return use


def test_spec_run_timeout_marks_timeout_and_kills_child(lab_db, spec_child):
    spawned = spec_child(SLEEP)
    rid = _spec_run(lab_db, time_limit_seconds=1)  # the limit comes from the run row
    assert asyncio.run(worker.run_spec_in_child(rid)) == "timeout"
    run = _only_run(lab_db)
    assert run.status == "timeout" and run.error == "run exceeded the time limit" and run.finished_at is not None
    assert spawned and all(p.returncode is not None for p in spawned)


def test_spec_run_timeout_falls_back_to_the_setting(lab_db, spec_child, monkeypatch):
    spec_child(SLEEP)
    monkeypatch.setattr(worker.settings, "lab_train_timeout_seconds", 1)
    rid = _spec_run(lab_db, time_limit_seconds=None)
    assert asyncio.run(worker.run_spec_in_child(rid)) == "timeout"


def test_spec_run_timeout_job_fails_without_retry(lab_db, spec_child):
    spec_child(SLEEP)
    rid = _spec_run(lab_db, time_limit_seconds=1)
    job, _ = lab_jobs.enqueue_lab_run(lab_db, rid)
    lab_db.commit()
    assert job.max_attempts == 1
    status = asyncio.run(worker.run_spec_in_child(rid, job_id=job.id))
    with pytest.raises(ValueError):
        lab_jobs.LabRunHandler().apply(_ctx(str(rid)), None,
                                       FetchedUnit(payload={"status": status}, next_cursor={}, done=True))


def test_spec_child_crash_ends_failed_with_the_fixed_message(lab_db, spec_child):
    spec_child(EXIT_3)
    rid = _spec_run(lab_db)
    assert asyncio.run(worker.run_spec_in_child(rid, timeout=30)) == "failed"
    run = _only_run(lab_db)
    assert run.status == "failed" and run.error == worker.MSG_CRASH and "Traceback" not in run.error


def test_spec_child_result_is_never_overwritten_by_the_parent(lab_db, spec_child):
    done_cmd = [sys.executable, "-c",
                "from src.core.database import SessionLocal\n"
                "from src.models import LabRun\n"
                "from sqlalchemy import update\n"
                "with SessionLocal() as db:\n"
                "    db.execute(update(LabRun).values(status='done'))\n"
                "    db.commit()\n"
                "import sys; sys.exit(5)\n"]
    spec_child(done_cmd)
    rid = _spec_run(lab_db)
    assert asyncio.run(worker.run_spec_in_child(rid, timeout=60)) == "done"
    assert _only_run(lab_db).status == "done"


def test_spec_run_lost_lease_kills_the_child_and_fails_the_run(lab_db, spec_child):
    spawned = spec_child(SLEEP)
    rid = _spec_run(lab_db)

    async def lost():
        raise LeaseLost()

    with pytest.raises(LeaseLost):
        asyncio.run(worker.run_spec_in_child(rid, on_tick=lost, tick_seconds=0.2, timeout=30))
    assert all(p.returncode is not None for p in spawned)
    run = _only_run(lab_db)
    assert run.status == "failed" and run.error == worker.MSG_CRASH


def test_spec_run_heartbeat_ticks_while_the_child_works_with_no_open_session(lab_db, spec_child, monkeypatch):
    spec_child(SLOW)
    rid = _spec_run(lab_db)
    sessions = []
    real_factory = worker.SessionLocal

    def spying():
        s = real_factory()
        sessions.append(s)
        return s

    monkeypatch.setattr(worker, "SessionLocal", spying)
    ticks = []

    async def on_tick():
        ticks.append([s.in_transaction() for s in sessions])

    asyncio.run(worker.run_spec_in_child(rid, on_tick=on_tick, tick_seconds=0.3, timeout=30))
    assert ticks and sessions and all(not any(flags) for flags in ticks)


def test_a_run_that_is_not_queued_or_has_no_spec_is_refused_before_a_child_starts(lab_db, spec_child):
    spawned = spec_child(SLEEP)
    rid = _spec_run(lab_db, started_at=datetime.now(timezone.utc))
    with pytest.raises(ValueError):
        asyncio.run(worker.run_spec_in_child(rid, timeout=5))
    other = LabRun(kind="backtest", model_key=MODEL, status="queued", created_by="cli")
    lab_db.add(other)
    lab_db.commit()
    with pytest.raises(ValueError):
        asyncio.run(worker.run_spec_in_child(other.id, timeout=5))
    assert spawned == []


def test_progress_json_is_written_per_fold(lab_db, league, monkeypatch):
    rid = _spec_run(lab_db)
    worker._reserve_spec_run(rid, None)
    sessions = []
    real_factory = worker.SessionLocal

    def spying():
        s = real_factory()
        sessions.append(s)
        return s

    writes = []
    real_write = worker.write_progress

    def spying_write(run_id, done, total=None, **kw):
        n_before = len(sessions)
        real_write(run_id, done, total, **kw)
        # the write opened exactly one session of its own and left no transaction open on it
        writes.append((done, len(sessions) - n_before, [s.in_transaction() for s in sessions[n_before:]]))

    monkeypatch.setattr(worker, "SessionLocal", spying)
    monkeypatch.setattr(worker, "write_progress", spying_write)
    assert worker.main(["run", str(rid), "--child", "--supervised", "--min-train-rows", "4"]) == 0
    lab_db.expire_all()
    run = lab_db.get(LabRun, rid)
    assert run.status == "done"
    assert writes and [w[0] for w in writes] == list(range(1, len(writes) + 1))
    assert all(w[1] == 1 and w[2] == [False] for w in writes)
    assert run.progress_json["folds_done"] == len(writes)
    assert set(run.progress_json) >= {"folds_done", "folds_total", "updated_at"}
    assert run.progress_json["folds_total"] == len(writes)   # a determinate total, not null (ENG-WR-01)


@pytest.mark.parametrize("status", ["failed", "timeout"])
def test_a_run_the_supervisor_closes_loses_its_partial_predictions(lab_db, status):
    from src.models import LabRunPrediction

    def count(rid):
        lab_db.rollback()
        return lab_db.execute(select(func.count()).select_from(LabRunPrediction)
                              .where(LabRunPrediction.run_id == rid)).scalar()

    open_run = LabRun(kind="backtest", model_key="lab_x", status="running", created_by="user:1")
    done_run = LabRun(kind="backtest", model_key="lab_x", status="done", created_by="user:1")
    lab_db.add_all([open_run, done_run])
    lab_db.flush()
    for r in (open_run, done_run):
        lab_db.add(LabRunPrediction(run_id=r.id, game_id="G1", season=2024, block=1, y=1.0, p=0.6))
    lab_db.commit()
    open_id, done_id = int(open_run.id), int(done_run.id)
    worker._finish_if_open(open_id, status, "killed")       # the child was killed after committing a season
    worker._finish_if_open(done_id, status, "killed")       # the child had already recorded its result
    assert count(open_id) == 0
    assert count(done_id) == 1


def test_a_spec_that_no_longer_validates_fails_with_the_fixed_message_and_no_predictions(lab_db, league):
    from src.models import LabRunPrediction
    row = LabRun(kind="backtest", model_key="lab_x", spec_json=dict(SPEC_RAW, features=["not_a_feature"]),
                 spec_hash="0" * 64, status="queued", created_by="user:1", time_limit_seconds=900)
    lab_db.add(row)
    lab_db.commit()
    rid = int(row.id)
    worker._reserve_spec_run(rid, None)
    assert worker.main(["run", str(rid), "--child", "--supervised"]) == 1
    lab_db.expire_all()
    run = lab_db.get(LabRun, rid)
    assert run.status == "failed" and run.error == "the experiment is no longer valid"
    assert lab_db.execute(select(func.count()).select_from(LabRunPrediction)
                          .where(LabRunPrediction.run_id == rid)).scalar() == 0
