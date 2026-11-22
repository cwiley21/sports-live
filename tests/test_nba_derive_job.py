"""Provider-less derive and bio jobs through the real job runner. Throwaway Postgres database, no network."""
import asyncio
import json
from datetime import date, datetime

import pytest
from sqlalchemy import func, select

from src.config.settings import settings
from src.jobs import registry as job_registry
from src.jobs import runner
from src.jobs.registry import FetchedUnit, JobContext
from src.models import AnalyticsValue, Player, ProviderJob
from src.nba_analytics import bio, derive_jobs
from src.nba_analytics import stats_jobs as sj
from src.nba_analytics.models import NbaPlayerGame, NbaTeamGame
from src.providers import registry as provider_registry
from tests._pgdb import pg_engine, session_factory
from tests.test_nba_rollup import SEASON, seed_game

T0 = datetime(2026, 11, 17, 12, 0, 0)  # the current ESPN label is 2027, so 2026 is a valid past season
DERIVE = "season:2026"


@pytest.fixture(autouse=True)
def state(monkeypatch):
    provider_registry.restore_state({"specs": {}, "aliases": {}, "loaded": False})
    provider_registry.ensure_loaded()
    saved = job_registry.snapshot_state()
    derive_jobs.register_derive_handlers()
    # the shipped default: stats.nba.com off. The derive and bio jobs must still run.
    monkeypatch.setattr(settings, "nba_stats_enabled", False)
    yield
    job_registry.restore_state(saved)


@pytest.fixture
def factory():
    return session_factory(pg_engine())


def ctx(partition, job_type=derive_jobs.JOB_DERIVE, now=T0):
    class NoProvider(JobContext):
        async def fetch_provider(self, operation, **inputs):
            raise AssertionError("a provider-less job must never call fetch_provider")

    return NoProvider(job_id=1, provider=None, job_type=job_type, partition_key=partition,
                      cursor={}, attempts=1, now=lambda: now, owner="test")


def enqueue(factory, job_type, partition, provider=None, now=T0):
    with factory() as db:
        job, _ = runner.enqueue_job(db, provider, job_type, partition, now=now, max_attempts=1)
        db.commit()
        return job.id


def run(factory, now=T0, max_jobs=5):
    return asyncio.run(runner.run_provider_jobs_once(factory, now_fn=lambda: now, max_jobs=max_jobs))


def job(factory, jid):
    with factory() as db:
        return db.get(ProviderJob, jid)


def count(factory, model, *where):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(model).where(*where))


def seed_committed(factory):
    with factory() as db:
        seed_game(db, "reg-1")
        seed_game(db, "playoff-1", home="3", away="4", season_type=3)
        db.commit()


# ---------------------------------------------------------------- registration

def test_handlers_register_without_a_provider_and_registration_is_idempotent():
    for job_type in (derive_jobs.JOB_DERIVE, derive_jobs.JOB_BIO):
        handler = job_registry.get_handler(None, job_type)
        assert handler is not None and handler.provider is None and handler.job_type == job_type
        # an nba_stats-pinned lookup reaches it through the (None, job_type) fallback
        assert job_registry.get_handler("nba_stats", job_type) is handler
    before = job_registry.snapshot_state()
    derive_jobs.register_derive_handlers()  # a second call must not raise or replace anything
    assert job_registry.snapshot_state() == before


# ---------------------------------------------------------------- fetch and partition checks

def test_fetch_is_a_local_done_unit_and_never_calls_a_provider():
    handler = job_registry.get_handler(None, derive_jobs.JOB_DERIVE)
    unit = asyncio.run(handler.fetch(ctx(DERIVE)))
    assert isinstance(unit, FetchedUnit) and unit.done is True and unit.next_cursor == {}


@pytest.mark.parametrize("bad", [
    "", "season:", "season:26", "season:20266", "season:2026x", "season:2026\n", "SEASON:2026",
    "season:-2026", "season:2026:REG", "bio:nba", "season:2016", "season:2029", "season:0000",
])
def test_invalid_or_out_of_range_partitions_are_rejected_before_any_query(bad):
    handler = job_registry.get_handler(None, derive_jobs.JOB_DERIVE)
    with pytest.raises(ValueError):
        asyncio.run(handler.fetch(ctx(bad)))

    class Boom:  # a db that fails if it is touched at all
        def __getattr__(self, name):
            raise AssertionError("the database was used before the partition was validated")

    with pytest.raises(ValueError):
        handler.apply(ctx(bad), Boom(), FetchedUnit(payload={}, next_cursor={}, done=True))


def test_season_range_runs_from_first_season_to_one_past_current():
    assert derive_jobs.parse_season_partition("season:2017", T0) == 2017
    assert derive_jobs.parse_season_partition("season:2028", T0) == 2028  # current label 2027 + 1
    with pytest.raises(ValueError):
        derive_jobs.parse_season_partition("season:2029", T0)


def test_bio_partition_is_strict():
    handler = job_registry.get_handler(None, derive_jobs.JOB_BIO)
    with pytest.raises(ValueError):
        asyncio.run(handler.fetch(ctx("bio:nfl", derive_jobs.JOB_BIO)))
    with pytest.raises(ValueError):
        asyncio.run(handler.fetch(ctx("", derive_jobs.JOB_BIO)))


def test_no_provider_pin_in_the_module_source():
    import inspect
    source = "\n".join(line for line in inspect.getsource(derive_jobs).splitlines()
                       if not line.lstrip().startswith("#"))
    assert 'provider = "nba_stats"' not in source and 'provider="nba_stats"' not in source
    assert source.count("provider = None") >= 2


# ---------------------------------------------------------------- derive job through the runner

def test_derive_job_runs_with_nba_stats_disabled_through_the_claim_path(factory):
    seed_committed(factory)
    assert settings.nba_stats_enabled is False
    # control: a queued nba_stats job is NOT claimed while that provider is disabled
    sj.register_stats_handlers()
    stats_id = enqueue(factory, sj.JOB_CHECK, sj.CHECK_PARTITION, provider="nba_stats")
    derive_id = enqueue(factory, derive_jobs.JOB_DERIVE, DERIVE)

    assert run(factory) == 1  # exactly the provider-less job ran
    assert job(factory, stats_id).status == "queued"
    done = job(factory, derive_id)
    assert done.status == "succeeded" and done.provider is None and done.last_error is None

    # rollups were rebuilt (2 games x 2 teams) and derived values mirrored for both season types
    assert count(factory, NbaTeamGame) == 4 and count(factory, NbaPlayerGame) == 20
    with factory() as db:
        rows = db.execute(select(AnalyticsValue).where(AnalyticsValue.source_key == "derived")).scalars().all()
    assert {r.period_key for r in rows} == {"2026", "2026:PST"}
    assert {r.calc_version for r in rows} == {2}  # calc v2
    assert len([r for r in rows if r.entity_type == "team" and r.metric_key == "team_net_rating"]) == 4

    report = json.loads(done.cursor_json)["derive_report"]
    assert report["rebuild"]["team_games"] == 4 and report["rebuild"]["player_games"] == 20
    per_type = 8 * 2 + 5 * 10
    assert report["REG"]["written"] == per_type and report["PST"]["written"] == per_type
    assert report["REG"]["unchanged"] == 0


def test_derive_job_rerun_is_idempotent(factory):
    seed_committed(factory)
    enqueue(factory, derive_jobs.JOB_DERIVE, DERIVE)
    assert run(factory) == 1
    total = count(factory, AnalyticsValue)
    second = enqueue(factory, derive_jobs.JOB_DERIVE, DERIVE)  # the first row succeeded, so this is allowed
    assert run(factory, now=datetime(2026, 11, 18)) == 1
    done = job(factory, second)
    assert done.status == "succeeded"
    assert count(factory, AnalyticsValue) == total  # append-only store: nothing new for the same data
    report = json.loads(done.cursor_json)["derive_report"]
    assert report["REG"]["written"] == 0 and report["REG"]["unchanged"] == 8 * 2 + 5 * 10


def test_a_bad_partition_fails_the_job_visibly_and_writes_nothing(factory):
    seed_committed(factory)
    jid = enqueue(factory, derive_jobs.JOB_DERIVE, "season:2029")
    assert run(factory) == 1
    failed = job(factory, jid)
    assert failed.status == "failed" and "out of range" in failed.last_error
    assert count(factory, NbaTeamGame) == 0 and count(factory, AnalyticsValue) == 0


def test_apply_failure_rolls_back_rollups_and_values_together(factory, monkeypatch):
    seed_committed(factory)

    def boom(*args, **kwargs):
        raise RuntimeError("mirror broke")

    monkeypatch.setattr(derive_jobs.mirror, "mirror_season", boom)
    jid = enqueue(factory, derive_jobs.JOB_DERIVE, DERIVE)
    assert run(factory) == 1
    assert job(factory, jid).status == "failed"
    assert count(factory, NbaTeamGame) == 0  # the rollup write was in the same transaction


# ---------------------------------------------------------------- bio job through the runner

class RecordingFetch:
    def __init__(self, table=None):
        self.table, self.calls, self.checked_out = table or {}, [], []

    def __call__(self, espn_id):
        self.calls.append(espn_id)
        self.checked_out.append(pg_engine().pool.checkedout())  # connections in use during the network call
        return self.table.get(espn_id)


def seed_players(factory, n):
    with factory() as db:
        for i in range(n):
            db.add(Player(espn_id=f"bio{i:03d}", sport="nba", name=f"Bio Person {i}", current_team_id="14"))
        db.commit()


def test_bio_job_runs_provider_less_in_batches_of_25_without_holding_a_transaction(factory, monkeypatch):
    seed_players(factory, 30)
    fetch = RecordingFetch({f"bio{i:03d}": {"birth_date": date(1990, 1, 1 + i % 20)} for i in range(30)})
    monkeypatch.setattr(derive_jobs.NbaBioBackfillHandler, "session_factory", factory)
    monkeypatch.setattr(derive_jobs.NbaBioBackfillHandler, "fetch_bio_factory", staticmethod(lambda: fetch))

    jid = enqueue(factory, derive_jobs.JOB_BIO, derive_jobs.BIO_PARTITION)
    assert settings.nba_stats_enabled is False and run(factory) == 1
    done = job(factory, jid)
    assert done.status == "succeeded"
    assert len(fetch.calls) == 25 and len(set(fetch.calls)) == 25
    assert fetch.checked_out and max(fetch.checked_out) == 0  # no database connection held during fetches
    assert count(factory, Player, Player.birth_date.is_not(None)) == 25
    assert json.loads(done.cursor_json)["bio_report"] == {
        "selected": 25, "filled": 25, "not_found": 0, "errors": 0, "runs": 1}

    # the next run takes the remaining five (the 25 filled ones are no longer selected)
    again = enqueue(factory, derive_jobs.JOB_BIO, derive_jobs.BIO_PARTITION, now=datetime(2026, 11, 17, 13))
    assert run(factory, now=datetime(2026, 11, 17, 13)) == 1
    assert job(factory, again).status == "succeeded" and len(fetch.calls) == 30
    assert count(factory, Player, Player.birth_date.is_not(None)) == 30


def test_bio_job_stamps_misses_and_survives_fetch_errors(factory, monkeypatch):
    seed_players(factory, 3)

    def fetch(espn_id):
        if espn_id == "bio001":
            raise RuntimeError("espn down")
        return {"birth_date": date(1995, 5, 5)} if espn_id == "bio000" else None

    monkeypatch.setattr(derive_jobs.NbaBioBackfillHandler, "session_factory", factory)
    monkeypatch.setattr(derive_jobs.NbaBioBackfillHandler, "fetch_bio_factory", staticmethod(lambda: fetch))
    jid = enqueue(factory, derive_jobs.JOB_BIO, derive_jobs.BIO_PARTITION)
    assert run(factory) == 1
    done = job(factory, jid)
    assert done.status == "succeeded"
    assert json.loads(done.cursor_json)["bio_report"] == {
        "selected": 3, "filled": 1, "not_found": 1, "errors": 1, "runs": 1}
    assert count(factory, Player, Player.bio_fetched_at.is_not(None)) == 3  # no retry loop next run


def test_bio_job_with_nothing_to_do_succeeds_without_calling_the_fetcher(factory, monkeypatch):
    def fetch(espn_id):
        raise AssertionError("no targets, so no fetch")

    monkeypatch.setattr(derive_jobs.NbaBioBackfillHandler, "session_factory", factory)
    monkeypatch.setattr(derive_jobs.NbaBioBackfillHandler, "fetch_bio_factory", staticmethod(lambda: fetch))
    jid = enqueue(factory, derive_jobs.JOB_BIO, derive_jobs.BIO_PARTITION)
    assert run(factory) == 1
    done = job(factory, jid)
    assert done.status == "succeeded"
    assert json.loads(done.cursor_json)["bio_report"]["selected"] == 0
    assert bio.DEFAULT_LIMIT == derive_jobs.BIO_BATCH == 25
