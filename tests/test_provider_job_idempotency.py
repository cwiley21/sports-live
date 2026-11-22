"""Success criterion 3: a failed provider job retries without duplicates (11-22)."""
import asyncio
import json
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select

from src.analytics import registry as analytics_registry
from src.analytics import store
from src.analytics.registry import MetricDefinition, SourceBinding
from src.ingest.parse_util import fold_name
from src.jobs import registry as job_registry
from src.jobs import runner
from src.jobs.registry import FetchedUnit
from src.linking.keys import resolve_internal
from src.linking.records import ProviderRecord
from src.linking.service import link_record
from src.models import AnalyticsValue, Game, Player, ProviderIdLink, ProviderJob, ProviderLinkEvent
from tests import provider_conformance, providers_fixture
from tests._pgdb import file_engine, session_factory
from tests.providers_fixture import FixtureProviderB
from tests.test_link_matchers import B, SEED, case, rec

T0 = datetime(2026, 1, 1, 12, 0, 0)
METRIC = "epa_per_play"
JOB_TYPE = "fixture_import"


@pytest.fixture(autouse=True)
def _providers():
    restore = providers_fixture.install()
    analytics_registry.register_metric(MetricDefinition(
        key=METRIC, label="EPA", unit="pts", scope="season", entity_types=("player",), sports=("nfl",),
        sources=(SourceBinding("fixture_a", 10 ** 9), SourceBinding("fixture_b", 10 ** 9)),
        calc_version=1, definition_text="epa"))
    yield
    restore()


def seed_espn(s):
    for p in SEED["players"]:
        bd = date.fromisoformat(p["birth_date"]) if p["birth_date"] else None
        s.add(Player(espn_id=p["espn_id"], sport=p["sport"], name=p["name"], search_name=fold_name(p["name"]),
                     position_abbr=p["position_abbr"], birth_date=bd, current_team_abbr=p["current_team_abbr"],
                     current_team_id=p["current_team_id"]))
    for g in SEED["games"]:
        s.add(Game(espn_id=g["espn_id"], sport=g["sport"], season=g["season"],
                   game_date=datetime.fromisoformat(g["game_date"]), home_team_id=g["home_team_id"],
                   home_team_abbr=g["home_team_abbr"], away_team_id=g["away_team_id"],
                   away_team_abbr=g["away_team_abbr"], home_score=g["home_score"],
                   away_score=g["away_score"], state=g["state"], completed=g["completed"]))
    s.commit()


class ImportHandler:
    """Three units: players, games, metrics. Applies through link_record / write_value."""
    job_type = JOB_TYPE
    provider = "fixture_b"

    def __init__(self):
        self.fail_unit = None
        self.crash_after_apply = None

    async def fetch(self, ctx):
        n = int(ctx.cursor.get("unit", 0)) + 1
        if n > 3:
            return None
        return FetchedUnit(payload={"unit": n}, next_cursor={"unit": n}, done=(n == 3))

    def apply(self, ctx, db, unit):
        n = unit.payload["unit"]
        if n == 1:
            for r in B["players"]:
                if r["case"] in ("a", "b", "c", "d"):
                    link_record(db, rec(r, "nba" if r["case"] == "b" else "nfl"), now=T0)
        elif n == 2:
            for r in B["games"]:
                link_record(db, rec(r, r["sport"], "game"), now=T0)
        else:
            for m in FixtureProviderB().metric_rows():
                ref = resolve_internal(db, "fixture_b", "nfl", "player", m["player_key"])
                store.write_value(db, store.AnalyticsValueIn(
                    metric_key=METRIC, source_key="fixture_b", sport="nfl", entity_type="player",
                    entity_key=ref.key, scope="season", period_key=str(m["season"]), value_num=m["value"],
                    sample_size=m["n"], fetched_at=datetime.fromisoformat(m["fetched_at"]),
                    available_at=datetime.fromisoformat(m["fetched_at"])))
        if self.fail_unit == n:
            raise RuntimeError(f"boom in unit {n} token=SECRET")
        if self.crash_after_apply == n:
            raise SystemError("crash before commit")


@pytest.fixture
def env(tmp_path):
    engine = file_engine(tmp_path)
    factory = session_factory(engine)
    with factory() as s:
        seed_espn(s)
    handler = ImportHandler()
    job_registry.register_handler(handler)
    return factory, handler


def snapshot(factory):
    with factory() as db:
        links = sorted((l.provider_key, l.entity_type, l.status, l.internal_key, l.match_rule)
                       for l in db.scalars(select(ProviderIdLink)))
        by_id = {l.id: l.provider_key for l in db.scalars(select(ProviderIdLink))}
        events = sorted((by_id[e.link_id], e.event) for e in db.scalars(select(ProviderLinkEvent)))
        values = sorted((v.source_key, v.entity_key, v.version, v.value_num)
                        for v in db.scalars(select(AnalyticsValue)))
        return links, events, values


def enqueue(factory, key="all"):
    with factory() as db:
        job, created = runner.enqueue_job(db, "fixture_b", JOB_TYPE, key, now=T0)
        db.commit()
        return job.id, created


def run(factory, now):
    return asyncio.run(runner.run_provider_jobs_once(factory, now_fn=lambda: now))


def status(factory, job_id):
    with factory() as db:
        job = db.get(ProviderJob, job_id)
        return job.status, job.attempts, json.loads(job.cursor_json or "{}")


def test_retry_after_failure_has_no_duplicates(env, tmp_path_factory):
    factory, handler = env
    jid, _ = enqueue(factory)
    assert run(factory, T0) == 1
    assert status(factory, jid)[0] == "succeeded"
    clean = snapshot(factory)
    assert clean[0] and clean[1] and clean[2]

    from tests._pgdb import truncate_all, pg_engine
    truncate_all(pg_engine())
    other = session_factory(file_engine(tmp_path_factory.mktemp("second")))
    with other() as s:
        seed_espn(s)
    handler.fail_unit = 2
    jid2, _ = enqueue(other)
    assert run(other, T0) == 1
    state, attempts, cursor = status(other, jid2)
    assert state == "failed" and cursor == {"unit": 1}
    with other() as db:
        assert "SECRET" not in (db.get(ProviderJob, jid2).last_error or "")
    partial_links = snapshot(other)[0]
    assert partial_links and len(partial_links) < len(clean[0])  # unit 2 rolled back
    handler.fail_unit = None
    with other() as db:
        retried = runner.retry_job(db, jid2, now=T0 + timedelta(hours=1))
        assert (retried.status, retried.attempts) == ("queued", 0)
        assert json.loads(retried.cursor_json) == {"unit": 1}
    assert run(other, T0 + timedelta(hours=1)) == 1
    assert status(other, jid2)[0] == "succeeded"
    assert snapshot(other) == clean


def test_second_retry_is_noop(env):
    factory, handler = env
    handler.fail_unit = 1
    jid, _ = enqueue(factory)
    run(factory, T0)
    assert status(factory, jid)[0] == "failed"
    with factory() as db:
        runner.retry_job(db, jid, now=T0)
    with factory() as db:
        with pytest.raises(runner.JobAlreadyQueued):
            runner.retry_job(db, jid, now=T0)
    handler.fail_unit = None
    assert run(factory, T0 + timedelta(minutes=1)) == 1
    assert status(factory, jid)[0] == "succeeded"
    with factory() as db:
        with pytest.raises(runner.JobAlreadyQueued):
            runner.retry_job(db, jid, now=T0)


def test_enqueue_same_key_returns_existing(env):
    factory, handler = env
    jid, created = enqueue(factory)
    again, created_again = enqueue(factory)
    assert created and not created_again and again == jid  # queued
    handler.fail_unit = 3
    run(factory, T0)
    assert status(factory, jid)[0] == "failed"
    assert enqueue(factory) == (jid, False)  # failed is still active
    handler.fail_unit = None
    with factory() as db:
        runner.retry_job(db, jid, now=T0)
    assert enqueue(factory) == (jid, False)  # re-queued
    run(factory, T0 + timedelta(minutes=1))
    assert status(factory, jid)[0] == "succeeded"
    new_id, created_new = enqueue(factory)
    assert created_new and new_id != jid


def test_crash_before_commit_leaves_no_partial_unit(env):
    factory, handler = env
    handler.crash_after_apply = 2
    jid, _ = enqueue(factory)
    run(factory, T0)
    assert status(factory, jid)[0] == "failed"
    with factory() as db:
        providers_games = db.scalars(select(ProviderIdLink).where(ProviderIdLink.entity_type == "game")).all()
        assert providers_games == []  # unit 2 (games) was applied then rolled back
        assert db.scalars(select(AnalyticsValue)).all() == []
    handler.crash_after_apply = None
    with factory() as db:
        runner.retry_job(db, jid, now=T0)
    run(factory, T0 + timedelta(minutes=1))
    assert status(factory, jid)[0] == "succeeded"


class NoopHandler:
    provider = None

    def __init__(self, job_type):
        self.job_type = job_type

    async def fetch(self, ctx):
        return FetchedUnit(payload=1, next_cursor={}, done=True)

    def apply(self, ctx, db, unit):
        pass


@pytest.mark.parametrize("key", ["fixture_a", "fixture_b"])
def test_fixture_providers_pass_end_to_end_conformance(tmp_path, key):
    from src.providers import registry
    factory = session_factory(file_engine(tmp_path))
    with factory() as s:
        seed_espn(s)
    if key == "fixture_b":
        sample = rec(case("players", "a"), "nfl")
    else:
        sample = ProviderRecord(provider="fixture_a", sport="nfl", entity_type="player", provider_key="P1",
                                name="Alex Fixture", team_abbr="AAA", position="QB",
                                birth_date=date(1995, 3, 4), crosswalk={"espn": "P1"})
    value = store.AnalyticsValueIn(
        metric_key=METRIC, source_key=key, sport="nfl", entity_type="player", entity_key="espn:P1",
        scope="season", period_key="2025", value_num=0.1, sample_size=10, fetched_at=T0, available_at=T0)
    provider_conformance.assert_provider_end_to_end(
        registry.get_provider(key), sample_record=sample, metric=analytics_registry.get_metric(METRIC),
        handler=NoopHandler(f"e2e_{key}"), value_in=value, session_factory=factory)
