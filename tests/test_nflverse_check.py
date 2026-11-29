import asyncio
import hashlib
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from src.config.settings import settings
from src.jobs import runner
from src.models import NflverseAsset, ProviderJob
from src.nflverse import jobs as nfl_jobs
from src.providers.nflverse import adapter as ad
from src.providers.nflverse.adapter import combined_digest
from tests._pgdb import file_engine, session_factory
from tests.nflverse_fixture_provider import install_nflverse_fixtures

T0 = datetime(2026, 11, 10, 12, 0, 0)
STATE = {"version": {}, "p2026": False}


def _dig(name):
    v = STATE["version"].get(name, 0)
    return "sha256:" + hashlib.sha256(f"{name}:{v}".encode()).hexdigest()


def _listing(tag):
    names = []
    if tag == "pbp":
        names = [f"play_by_play_{y}.csv.gz" for y in range(2016, 2026)]
    elif tag == "stats_player":
        names = [f"stats_player_{k}_{y}.csv.gz" for y in range(2016, 2026) for k in ("week", "reg", "post")]
    elif tag == "ftn_charting":
        names = [f"ftn_charting_{y}.csv" for y in range(2019, 2026)]
    elif tag == "pbp_participation":
        names = [f"pbp_participation_{y}.csv" for y in range(2016, 2026)] + (
            [f"pbp_participation_2026.csv"] if STATE.get("p2026") else [])
    elif tag == "nextgen_stats":
        names = [f"ngs_{k}.csv.gz" for k in ("passing", "receiving", "rushing")]
    elif tag == "players":
        names = ["players.csv.gz"]
    elif tag == "schedules":
        names = ["games.csv.gz"]
    return {n: (_dig(n), 100, "2026-01-01T00:00:00Z") for n in names}


@pytest.fixture
def env(tmp_path, monkeypatch):
    STATE["version"] = {}
    STATE["p2026"] = False
    install_nflverse_fixtures(monkeypatch, tmp_path / "data")

    async def fake_list(client, tag, request_context):
        return _listing(tag)

    monkeypatch.setattr(ad, "_list_release", fake_list)
    monkeypatch.setattr(settings, "nflverse_enabled", True)
    nfl_jobs.register()
    engine = file_engine(tmp_path)
    yield session_factory(engine)
    engine.dispose()


def run_check(factory, now=T0):
    nfl_jobs.enqueue_nflverse_check(factory, now=now)
    asyncio.run(runner.run_provider_jobs_once(factory, now_fn=lambda: now, max_jobs=1))


def queued(factory):
    with factory() as db:
        rows = db.scalars(select(ProviderJob).where(ProviderJob.job_type != "nflverse_check")
                          .order_by(ProviderJob.run_after, ProviderJob.id)).all()
        return [(j.partition_key, j.run_after) for j in rows]


def test_empty_db_enqueues_in_backfill_order(env):
    run_check(env)
    parts = [p for p, _ in queued(env)]
    assert parts[:5] == ["ref:all", "pbp:2025", "ftn:2025", "stats:2025", "ngs:all"]
    assert parts.index("pbp:2025") < parts.index("pbp:2024") < parts.index("pbp:2016")
    assert parts[5:8] == ["pbp:2024", "ftn:2024", "stats:2024"]
    assert "ftn:2021" not in parts and "ftn:2019" not in parts and "ftn:2022" in parts
    assert len(parts) == len(set(parts)) == 1 + 1 + 10 + 10 + 4
    runs = [r for _, r in queued(env)]
    assert runs == sorted(runs) and runs[0] == T0


def test_unchanged_digests_enqueue_nothing_but_record_seen(env):
    run_check(env)
    with env() as db:
        for a in db.scalars(select(NflverseAsset)):
            a.state, a.sha256 = "active", a.upstream_sha256
        for j in db.scalars(select(ProviderJob)):
            db.delete(j)
        db.commit()
    later = T0 + timedelta(days=1)
    run_check(env, later)
    assert queued(env) == []
    with env() as db:
        a = db.get(NflverseAsset, ("pbp", "2025"))
        assert a.upstream_seen_at == T0 and a.upstream_sha256 == a.sha256  # first seen (ME-02)


def test_one_changed_digest_enqueues_only_that_season_once(env):
    run_check(env)
    with env() as db:
        for a in db.scalars(select(NflverseAsset)):
            a.state, a.sha256 = "active", a.upstream_sha256
        for j in db.scalars(select(ProviderJob)):
            db.delete(j)
        db.commit()
    STATE["version"]["play_by_play_2024.csv.gz"] = 1
    run_check(env, T0 + timedelta(days=1))
    assert [p for p, _ in queued(env)] == ["pbp:2024"]
    run_check(env, T0 + timedelta(days=2))
    assert [p for p, _ in queued(env)] == ["pbp:2024"]  # still active: no second job


def test_stats_digest_is_combined_and_any_asset_change_triggers(env):
    run_check(env)
    expect = combined_digest(_dig(f"stats_player_{k}_2025.csv.gz")[7:] for k in ("week", "reg", "post"))
    with env() as db:
        assert db.get(NflverseAsset, ("stats", "2025")).upstream_sha256 == expect
        for a in db.scalars(select(NflverseAsset)):
            a.state, a.sha256 = "active", a.upstream_sha256
        for j in db.scalars(select(ProviderJob)):
            db.delete(j)
        db.commit()
    STATE["version"]["stats_player_post_2025.csv.gz"] = 3
    run_check(env, T0 + timedelta(days=1))
    assert [p for p, _ in queued(env)] == ["stats:2025"]


def test_enqueue_check_job_and_disabled_noop(env, monkeypatch):
    assert nfl_jobs.enqueue_nflverse_check(env) is True
    with env() as db:
        j = db.scalars(select(ProviderJob)).one()
        assert (j.provider, j.job_type, j.partition_key) == ("nflverse", "nflverse_check", "all")
    assert nfl_jobs.enqueue_nflverse_check(env) is False  # already active
    monkeypatch.setattr(settings, "nflverse_enabled", False)
    with env() as db:
        for row in db.scalars(select(ProviderJob)):
            db.delete(row)
        db.commit()
    assert nfl_jobs.enqueue_nflverse_check(env) is False
    with env() as db:
        assert db.scalars(select(ProviderJob)).all() == []


def test_current_season_comes_from_listing_not_clock(env, monkeypatch):
    def old_listing(tag):
        full = _listing(tag)
        return {n: v for n, v in full.items() if not any(f"_{y}." in n for y in (2024, 2025))}

    async def fake_list(client, tag, request_context):
        return old_listing(tag)

    monkeypatch.setattr(ad, "_list_release", fake_list)
    run_check(env)
    parts = [p for p, _ in queued(env)]
    assert parts[:5] == ["ref:all", "pbp:2023", "ftn:2023", "stats:2023", "ngs:all"]
    assert "pbp:2025" not in parts and "pbp:2024" not in parts


def test_stats_without_postseason_file_imports_and_post_triggers_reimport(env, monkeypatch):
    """HI-01: the post file only appears in the playoffs; the season must import without it."""
    async def no_post(client, tag, request_context):
        return {n: v for n, v in _listing(tag).items() if n != "stats_player_post_2025.csv.gz"}

    monkeypatch.setattr(ad, "_list_release", no_post)
    run_check(env)
    assert "stats:2025" in [p for p, _ in queued(env)]
    partial = combined_digest(_dig(f"stats_player_{k}_2025.csv.gz")[7:] for k in ("week", "reg"))
    with env() as db:
        assert db.get(NflverseAsset, ("stats", "2025")).upstream_sha256 == partial
        for a in db.scalars(select(NflverseAsset)):
            a.state, a.sha256 = "active", a.upstream_sha256
        for j in db.scalars(select(ProviderJob)):
            db.delete(j)
        db.commit()
    run_check(env, T0 + timedelta(days=1))
    assert queued(env) == []  # stable digest while the post file is still absent
    monkeypatch.setattr(ad, "_list_release", lambda client, tag, request_context: _async(_listing(tag)))
    run_check(env, T0 + timedelta(days=2))
    assert [p for p, _ in queued(env)] == ["stats:2025"]


async def _async(value):
    return value


def test_assets_without_digest_are_queued_and_gaps_are_reported(env, monkeypatch):
    """HI-02: digest-less assets import on a size/updated_at key; unimportable ones are visible."""
    def listing(tag):
        out = _listing(tag)
        for name in list(out):
            if name.startswith(("play_by_play_2016", "ftn_charting_2022")):
                out[name] = (None, 100, "2026-01-01T00:00:00Z")
            if name.startswith("play_by_play_2017"):
                out[name] = (None, 0, None)  # nothing to verify against
        return out

    monkeypatch.setattr(ad, "_list_release", lambda c, tag, r: _async(listing(tag)))
    run_check(env)
    parts = [p for p, _ in queued(env)]
    assert "pbp:2016" in parts and "ftn:2022" in parts and "pbp:2017" not in parts
    with env() as db:
        key = ad.change_key("play_by_play_2016.csv.gz", None, 100, "2026-01-01T00:00:00Z")
        assert db.get(NflverseAsset, ("pbp", "2016")).upstream_sha256 == key
        gap = db.get(NflverseAsset, ("pbp", "2017"))
        assert gap.state == "failed" and "play_by_play_2017" in gap.report_json
        assert db.get(NflverseAsset, ("ftn", "2022")).state == "pending"  # importable: queued
        assert db.get(NflverseAsset, ("ftn", "2019")) is None  # before FTN coverage: not wanted


def _settle_all_active(factory):
    with factory() as db:
        for a in db.scalars(select(NflverseAsset)):
            a.state, a.sha256 = "active", a.upstream_sha256
        for j in db.scalars(select(ProviderJob)):
            db.delete(j)
        db.commit()


def _exhaust(factory, partition, when, cursor_digest=None):
    import json as _json
    with factory() as db:
        job = db.scalars(select(ProviderJob).where(ProviderJob.partition_key == partition)).one()
        job.status, job.attempts, job.max_attempts = "failed", 3, 3
        job.last_error, job.updated_at = "RestartImport: restart the job", when
        job.cursor_json = _json.dumps({"digest": cursor_digest, "offset": 80}) if cursor_digest else None
        db.commit()
        return job.id


def test_exhausted_job_is_revived_after_cool_off_with_clean_cursor(env):
    """HI-03: an exhausted failed job no longer blocks the partition forever."""
    run_check(env)
    _settle_all_active(env)
    STATE["version"]["play_by_play_2024.csv.gz"] = 1
    t1 = T0 + timedelta(days=1)
    run_check(env, t1)
    with env() as db:
        tried = db.get(NflverseAsset, ("pbp", "2024")).upstream_sha256
    jid = _exhaust(env, "pbp:2024", t1, cursor_digest=tried)
    run_check(env, t1 + timedelta(hours=1))  # too soon and the same digest: left alone
    with env() as db:
        assert db.get(ProviderJob, jid).status == "failed"
    run_check(env, t1 + nfl_jobs.EXHAUSTED_RETRY_AFTER + timedelta(minutes=1))
    with env() as db:
        job = db.get(ProviderJob, jid)
        assert (job.status, job.attempts, job.cursor_json, job.last_error) == ("queued", 0, None, None)
        assert runner.display_status(job) == "queued"


def test_exhausted_job_is_revived_at_once_when_upstream_digest_changes(env):
    run_check(env)
    _settle_all_active(env)
    STATE["version"]["play_by_play_2024.csv.gz"] = 1
    t1 = T0 + timedelta(days=1)
    run_check(env, t1)
    with env() as db:
        tried = db.get(NflverseAsset, ("pbp", "2024")).upstream_sha256
    jid = _exhaust(env, "pbp:2024", t1, cursor_digest=tried)
    STATE["version"]["play_by_play_2024.csv.gz"] = 2
    run_check(env, t1 + timedelta(hours=1))
    with env() as db:
        assert db.get(ProviderJob, jid).status == "queued"


def test_check_never_rewrites_digest_of_a_staged_import(env):
    """HI-03: the running job compares its cursor with upstream_sha256; the check leaves it."""
    run_check(env)
    _settle_all_active(env)
    with env() as db:
        a = db.get(NflverseAsset, ("pbp", "2024"))
        a.state, staged = "staged", a.upstream_sha256
        db.commit()
    STATE["version"]["play_by_play_2024.csv.gz"] = 1
    run_check(env, T0 + timedelta(days=1))
    with env() as db:
        assert db.get(NflverseAsset, ("pbp", "2024")).upstream_sha256 == staged


def test_unapplied_digest_keeps_first_seen_time_and_turns_stale(env):
    """ME-02: daily checks must not refresh upstream_seen_at, or the 48h stale rule never fires."""
    from src.analytics.nfl.status import dataset_status

    run_check(env)
    _settle_all_active(env)
    with env() as db:
        db.get(NflverseAsset, ("pbp", "2024")).activated_at = T0
        db.commit()
    STATE["version"]["play_by_play_2024.csv.gz"] = 1
    t1 = T0 + timedelta(days=1)
    run_check(env, t1)
    for day in (2, 3, 4):  # the import job sits queued; the check keeps running daily
        run_check(env, T0 + timedelta(days=day))
    with env() as db:
        a = db.get(NflverseAsset, ("pbp", "2024"))
        assert a.upstream_seen_at == t1 and a.upstream_sha256 != a.sha256
        assert dataset_status(db, "pbp", "2024", T0 + timedelta(days=4)) == "stale"


def _participation_rows(factory):
    with factory() as db:
        return db.scalars(select(NflverseAsset).where(NflverseAsset.dataset == "participation")).all()


def test_default_settings_check_enqueues_zero_participation_jobs(env, monkeypatch):
    assert settings.nflverse_participation_enabled is False
    # even a listing that carries participation rows is ignored by the job layer
    rows = [{"partition": f"participation:{y}", "asset": f"pbp_participation_{y}.csv",
             "digest": _dig(str(y)), "size": 1, "updated_at": "2026-01-01T00:00:00Z"} for y in (2024, 2025)]
    assert nfl_jobs.upstream_digests(rows) == {} and nfl_jobs.import_gaps(rows) == {}
    run_check(env)
    assert not [p for p, _ in queued(env) if p.startswith("participation:")]
    with env() as db:
        assert not [j for j in db.scalars(select(ProviderJob)) if j.job_type == "nflverse_participation"]
    assert _participation_rows(env) == []


def test_wanted_partitions_order_with_flag(env, monkeypatch):
    monkeypatch.setattr(settings, "nflverse_participation_enabled", True)
    run_check(env)
    parts = [p for p, _ in queued(env)]
    assert parts[:6] == ["ref:all", "pbp:2025", "ftn:2025", "stats:2025", "participation:2025", "ngs:all"]
    assert parts.index("stats:2024") + 1 == parts.index("participation:2024")
    assert "participation:2016" in parts and "participation:2022" in parts


def test_unpublished_2026_silent(env, monkeypatch):
    monkeypatch.setattr(settings, "nflverse_participation_enabled", True)
    run_check(env)
    assert "participation:2026" not in [p for p, _ in queued(env)]
    assert all(a.partition != "2026" for a in _participation_rows(env))
    rows = [{"partition": "pbp:2026", "asset": "play_by_play_2026.csv.gz", "digest": _dig("x"), "size": 1,
             "updated_at": "2026-01-01T00:00:00Z"}]
    assert not any(p.startswith("participation:") for p in nfl_jobs.import_gaps(rows))
    STATE["p2026"] = True
    with_listing = rows + [{"partition": "participation:2026", "asset": "pbp_participation_2026.csv",
                            "digest": _dig("y"), "size": 1, "updated_at": "2026-01-01T00:00:00Z"}]
    wanted = nfl_jobs.wanted_partitions(nfl_jobs.upstream_digests(with_listing))
    assert wanted == ["pbp:2026", "participation:2026"]
