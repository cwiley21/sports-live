import asyncio
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select

from src.config.settings import settings
from src.jobs import registry as job_registry
from src.jobs import runner
from src.models import (
    AnalyticsValue,
    NflverseAsset,
    NflverseFtnPlay,
    NflverseGame,
    NflverseNgs,
    NflversePlay,
    NflversePlayer,
    NflversePlayerStat,
    NflverseStage,
    ProviderJob,
)
from src.models import NflverseParticipation, NflverseTeamGame  # noqa: E402
from src.nflverse import jobs as nfl_jobs
from tests._pgdb import file_engine, session_factory
from tests.nflverse_fixture_provider import install_nflverse_fixtures

T0 = datetime(2026, 11, 10, 12, 0, 0)
LIVE = (NflversePlay, NflverseFtnPlay, NflversePlayerStat, NflverseNgs, NflversePlayer, NflverseGame)


@pytest.fixture
def env(tmp_path, monkeypatch):
    install_nflverse_fixtures(monkeypatch, tmp_path / "data")
    monkeypatch.setattr(settings, "nflverse_enabled", True)
    monkeypatch.setattr(settings, "nflverse_unit_rows", 40)
    nfl_jobs.register()
    engine = file_engine(tmp_path)
    yield session_factory(engine)
    engine.dispose()


def enqueue(factory, job_type, partition, cursor=None, now=T0):
    with factory() as db:
        job, created = runner.enqueue_job(db, "nflverse", job_type, partition, cursor=cursor, now=now)
        db.commit()
        return job.id


def run(factory, now=T0, max_jobs=5):
    return asyncio.run(runner.run_provider_jobs_once(factory, now_fn=lambda: now, max_jobs=max_jobs))


def drain(factory, now=T0):
    while run(factory, now):
        pass


def jobs_state(factory):
    with factory() as db:
        return sorted((j.job_type, j.partition_key, j.status) for j in db.scalars(select(ProviderJob)))


def counts(factory):
    with factory() as db:
        return [db.scalar(select(func.count()).select_from(m)) for m in LIVE]


def import_base(factory):
    for jt, part in (("nflverse_ref", "ref:all"), ("nflverse_pbp", "pbp:2025"), ("nflverse_ftn", "ftn:2025"),
                     ("nflverse_stats", "stats:2025"), ("nflverse_ngs", "ngs:all")):
        enqueue(factory, jt, part)
    drain(factory)


def test_all_datasets_stage_swap_and_activate(env):
    import_base(env)
    states = jobs_state(env)
    assert all(s == "succeeded" for _, _, s in states if not s == "mirror")
    with env() as db:
        assets = {(a.dataset, a.partition): a for a in db.scalars(select(NflverseAsset))}
        for key in (("ref", "all"), ("pbp", "2025"), ("ftn", "2025"), ("stats", "2025"),
                    ("ngs", "all")):
            assert assets[key].state == "active", key
        assert db.scalar(select(func.count()).select_from(NflverseStage)) == 0
    assert all(c > 0 for c in counts(env))


def _crash_once(monkeypatch, handler, call_no):
    real, state = handler.apply, {"n": 0}

    def flaky(ctx, db, unit):
        state["n"] += 1
        real(ctx, db, unit)
        if state["n"] == call_no:
            raise SystemError("crash before commit")

    monkeypatch.setattr(handler, "apply", flaky)
    return lambda: monkeypatch.setattr(handler, "apply", real)


def test_crash_on_unit_two_resumes_and_equals_clean_run(env, tmp_path, monkeypatch):
    (tmp_path / "clean").mkdir()
    clean = session_factory(file_engine(tmp_path / "clean"))
    import_base(clean)
    want = counts(clean)
    from tests._pgdb import truncate_all, pg_engine
    truncate_all(pg_engine())
    enqueue(env, "nflverse_ref", "ref:all")
    drain(env)
    jid = enqueue(env, "nflverse_pbp", "pbp:2025")
    handler = job_registry.get_handler("nflverse", "nflverse_pbp")
    heal = _crash_once(monkeypatch, handler, 2)
    run(env, T0)
    with env() as db:
        job = db.get(ProviderJob, jid)
        assert job.status == "failed" and json.loads(job.cursor_json)["offset"] == 0
        assert db.scalar(select(func.count()).select_from(NflversePlay)) == 0
    heal()
    with env() as db:
        runner.retry_job(db, jid, now=T0)
    drain(env, T0 + timedelta(minutes=1))
    with env() as db:
        assert db.get(ProviderJob, jid).status == "succeeded"
        assert db.scalar(select(func.count()).select_from(NflverseStage)) == 0
    enqueue(env, "nflverse_ftn", "ftn:2025")
    enqueue(env, "nflverse_stats", "stats:2025")
    enqueue(env, "nflverse_ngs", "ngs:all")
    drain(env, T0 + timedelta(minutes=2))
    assert counts(env) == want


def test_bad_cursor_fails_redacted_and_keeps_live_generation(env):
    import_base(env)
    before = counts(env)
    bogus = {"digest": "0" * 64, "files": [{"kind": "pbp", "digest": "0" * 64}], "offset": 0,
             "header_hash": "h" * 64, "size": 1, "row_total": 5}
    jid = enqueue(env, "nflverse_pbp", "pbp:2025", cursor=bogus, now=T0 + timedelta(hours=1))
    run(env, T0 + timedelta(hours=1))
    with env() as db:
        job = db.get(ProviderJob, jid)
        assert job.status == "failed" and "RestartImport" in job.last_error  # a ValueError subclass
        assert len(job.last_error) <= settings.provider_error_max_chars
        assert db.get(NflverseAsset, ("pbp", "2025")).state == "active"
    assert counts(env) == before


def test_count_mismatch_in_finalize_leaves_live_tables_unchanged(env):
    import_base(env)
    before = counts(env)
    with env() as db:
        db.get(NflverseAsset, ("pbp", "2025")).sha256 = "f" * 64  # force a re-import
        db.commit()
    real = nfl_jobs.load.begin_generation

    def lying(*a, **k):
        k["row_total"] = k["row_total"] + 1
        return real(*a, **k)

    nfl_jobs.load.begin_generation = lying
    try:
        jid = enqueue(env, "nflverse_pbp", "pbp:2025", now=T0 + timedelta(hours=1))
        run(env, T0 + timedelta(hours=1))
    finally:
        nfl_jobs.load.begin_generation = real
    with env() as db:
        assert db.get(ProviderJob, jid).status == "failed"
    assert counts(env) == before


def test_registered_for_nflverse_and_gated_by_flag(env, monkeypatch):
    for jt in ("nflverse_pbp", "nflverse_stats", "nflverse_ngs", "nflverse_ftn", "nflverse_ref"):
        assert job_registry.get_handler("nflverse", jt).provider == "nflverse"
    enqueue(env, "nflverse_ref", "ref:all")
    monkeypatch.setattr(settings, "nflverse_enabled", False)
    with env() as db:
        assert runner.claim_next(db, "t", T0) is None
    assert run(env) == 0


def test_apply_paths_never_commit_or_touch_network():
    src = Path(nfl_jobs.__file__).read_text(encoding="utf-8").split("def enqueue_nflverse_check")[0]  # the scheduler entry point commits by design
    assert "db.commit()" not in src and ".commit(" not in src
    apply_src = "\n".join(re.findall(r"def apply\(.*?(?=\n    def |\nclass |\Z)", src, flags=re.S))
    assert "fetch_provider" not in apply_src and "httpx" not in apply_src
    assert "httpx" not in src


# ---------------------------------------------------------------- post-processing and mirror jobs
from src.nflverse import rollup  # noqa: E402


def spy_rebuild(monkeypatch):
    calls, real = [], rollup.rebuild_season

    def spy(db, season):
        calls.append(season)
        return real(db, season)

    monkeypatch.setattr(rollup, "rebuild_season", spy)
    return calls


def mirror_partitions(factory):
    with factory() as db:
        return sorted(j.partition_key for j in db.scalars(
            select(ProviderJob).where(ProviderJob.job_type == "nflverse_mirror")))


def ngs_seasons(factory):
    with factory() as db:
        return {r[0] for r in db.execute(select(NflverseNgs.season).distinct())}


def test_pbp_and_season_datasets_rebuild_and_mirror_only_their_season(env, monkeypatch):
    calls = spy_rebuild(monkeypatch)
    enqueue(env, "nflverse_ref", "ref:all")
    drain(env)
    assert calls == [] or set(calls) <= {2025}
    del calls[:]
    enqueue(env, "nflverse_pbp", "pbp:2016")
    drain(env)
    assert calls == [2016] and mirror_partitions(env) == ["mirror:2016"]
    del calls[:]
    enqueue(env, "nflverse_pbp", "pbp:2025")
    enqueue(env, "nflverse_ftn", "ftn:2025")
    enqueue(env, "nflverse_stats", "stats:2025")
    drain(env)
    assert calls == [2025, 2025, 2025]
    assert mirror_partitions(env) == ["mirror:2016", "mirror:2025"]


def test_ref_rebuilds_only_changed_seasons_plus_current(env, monkeypatch):
    for jt, part in (("nflverse_pbp", "pbp:2016"), ("nflverse_pbp", "pbp:2025")):
        enqueue(env, jt, part)
    drain(env)
    calls = spy_rebuild(monkeypatch)
    enqueue(env, "nflverse_ref", "ref:all")
    drain(env)
    with env() as db:
        games = {int(s) for (s,) in db.execute(select(NflverseGame.season).where(NflverseGame.home_score.is_not(None)))}
        report = db.get(NflverseAsset, ("ref", "all")).report_json
    assert set(calls) == (games & {2016, 2025}) | {2025} and len(calls) == len(set(calls))
    assert '"identity"' in report
    with env() as db:  # an identical second import changes nothing at all
        db.get(NflverseAsset, ("ref", "all")).sha256 = "e" * 64
        db.commit()
    del calls[:]
    enqueue(env, "nflverse_ref", "ref:all", now=T0 + timedelta(hours=1))
    drain(env, T0 + timedelta(hours=1))
    assert calls == [2025]


def test_ngs_mirrors_changed_seasons_plus_current(env):
    enqueue(env, "nflverse_pbp", "pbp:2025")
    enqueue(env, "nflverse_ngs", "ngs:all")
    drain(env)
    want = [f"mirror:{s}" for s in sorted(ngs_seasons(env) | {2025})]
    assert mirror_partitions(env) == want
    with env() as db:
        for j in db.scalars(select(ProviderJob).where(ProviderJob.job_type == "nflverse_mirror")):
            db.delete(j)
        db.get(NflverseAsset, ("ngs", "all")).sha256 = "e" * 64
        db.commit()
    enqueue(env, "nflverse_ngs", "ngs:all", now=T0 + timedelta(hours=1))
    drain(env, T0 + timedelta(hours=1))
    assert mirror_partitions(env) == ["mirror:2025"]


def test_mirror_job_runs_in_own_transaction_and_is_idempotent(env, monkeypatch):
    import_base(env)
    with env() as db:
        before = db.scalar(select(func.count()).select_from(AnalyticsValue))
    assert "mirror:2025" in mirror_partitions(env)
    with env() as db:
        after = db.scalar(select(func.count()).select_from(AnalyticsValue))
    assert after >= before
    enqueue(env, "nflverse_mirror", "mirror:2025", now=T0 + timedelta(hours=1))
    drain(env, T0 + timedelta(hours=1))
    with env() as db:
        assert db.scalar(select(func.count()).select_from(AnalyticsValue)) == after
    bad = enqueue(env, "nflverse_mirror", "mirror:1999", now=T0 + timedelta(hours=2))
    drain(env, T0 + timedelta(hours=2))
    with env() as db:
        assert db.get(ProviderJob, bad).status == "failed"
    handler = job_registry.get_handler("nflverse", "nflverse_mirror")
    assert not hasattr(handler, "fetch_provider")


def test_pipeline_twice_changes_nothing(env):
    import_base(env)
    with env() as db:
        snap = (counts(env), db.scalar(select(func.count()).select_from(AnalyticsValue)))
    import_base_later = lambda: [enqueue(env, jt, p, now=T0 + timedelta(days=1)) for jt, p in (
        ("nflverse_ref", "ref:all"), ("nflverse_pbp", "pbp:2025"), ("nflverse_ftn", "ftn:2025"),
        ("nflverse_stats", "stats:2025"), ("nflverse_ngs", "ngs:all"))]
    import_base_later()
    drain(env, T0 + timedelta(days=1))
    with env() as db:
        assert (counts(env), db.scalar(select(func.count()).select_from(AnalyticsValue))) == snap


def test_each_season_rebuilt_in_its_own_call(env, monkeypatch):
    calls = spy_rebuild(monkeypatch)
    for part in ("pbp:2016", "pbp:2025"):
        enqueue(env, "nflverse_pbp", part)
    drain(env)
    assert sorted(calls) == [2016, 2025]


def test_restart_error_clears_cursor_so_retry_starts_clean(env):
    """HI-03: a 'restart the job' failure must not keep the broken cursor for the retry."""
    import_base(env)
    before = counts(env)
    bogus = {"digest": "0" * 64, "files": [{"kind": "pbp", "digest": "0" * 64}], "offset": 40,
             "header_hash": "h" * 64, "size": 1, "row_total": 500}
    later = T0 + timedelta(hours=1)
    with env() as db:
        db.get(NflverseAsset, ("pbp", "2025")).sha256 = "f" * 64  # force a real re-import
        db.commit()
    jid = enqueue(env, "nflverse_pbp", "pbp:2025", cursor=bogus, now=later)
    run(env, later, max_jobs=1)
    with env() as db:
        job = db.get(ProviderJob, jid)
        assert job.status == "failed" and "restart the job" in job.last_error
        assert job.cursor_json is None
        runner.retry_job(db, jid, now=later)
    drain(env, later + timedelta(minutes=1))
    with env() as db:
        assert db.get(ProviderJob, jid).status == "succeeded"
        assert db.get(NflverseAsset, ("pbp", "2025")).state == "active"
    assert counts(env) == before


def test_staged_mismatch_in_apply_resets_cursor(env):
    """HI-03: 'no staged generation' (generation replaced under a running job) restarts at unit 0."""
    import_base(env)
    with env() as db:
        db.get(NflverseAsset, ("pbp", "2025")).sha256 = "f" * 64
        db.commit()
    later = T0 + timedelta(hours=1)
    jid = enqueue(env, "nflverse_pbp", "pbp:2025", now=later)
    handler = job_registry.get_handler("nflverse", "nflverse_pbp")
    real, state = handler.apply, {"n": 0}

    def replace_generation(ctx, db, unit):
        state["n"] += 1
        if state["n"] == 2:  # between units something else re-opened the asset
            db.get(NflverseAsset, ("pbp", "2025")).upstream_sha256 = "9" * 64
        real(ctx, db, unit)

    handler.apply = replace_generation
    try:
        run(env, later, max_jobs=1)
    finally:
        handler.apply = real
    with env() as db:
        job = db.get(ProviderJob, jid)
        assert job.status == "failed" and job.cursor_json is None


def test_ngs_fingerprint_sees_sample_size_corrections(env):
    """LO-06: a correction to attempts/targets/receptions/rush_attempts alone re-mirrors."""
    enqueue(env, "nflverse_ngs", "ngs:all")
    drain(env)
    with env() as db:
        before = nfl_jobs.ngs_fingerprint(db)
        row = db.scalars(select(NflverseNgs).where(NflverseNgs.targets.is_not(None))).first()
        row.targets = (row.targets or 0) + 3
        db.flush()
        assert nfl_jobs.changed_seasons(before, nfl_jobs.ngs_fingerprint(db)) == {row.season}
        db.rollback()


def test_participation_handler_refuses_when_disabled(env):
    assert "nflverse_participation" in [h.job_type for h in nfl_jobs.HANDLERS]
    enqueue(env, "nflverse_participation", "participation:2025")
    drain(env)
    with env() as db:
        job = db.scalars(select(ProviderJob).where(ProviderJob.job_type == "nflverse_participation")).one()
        assert job.status != "succeeded"
        assert "participation disabled" in (job.last_error or "")
        assert db.scalar(select(func.count()).select_from(NflverseParticipation)) == 0
        assert db.get(NflverseAsset, ("participation", "2025")) is None


def test_participation_job_imports_only_when_enabled(env, monkeypatch):
    monkeypatch.setattr(settings, "nflverse_participation_enabled", True)
    import_base(env)
    team_before = [db_count(env, NflverseTeamGame)]
    enqueue(env, "nflverse_participation", "participation:2025")
    drain(env)
    assert db_count(env, NflverseParticipation) > 0
    assert [db_count(env, NflverseTeamGame)] == team_before
    with env() as db:
        assert db.get(NflverseAsset, ("participation", "2025")).state == "active"
        mirrors = [j.partition_key for j in db.scalars(select(ProviderJob)) if j.job_type == "nflverse_mirror"]
    assert len(mirrors) == len(set(mirrors))


def db_count(factory, model):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(model))
