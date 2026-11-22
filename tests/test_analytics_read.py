"""read_metric: preferred-source fallback, status flags, calc_version trap, role filtering."""
import json
from datetime import datetime, timedelta

import pytest
from sqlalchemy import func
from sqlalchemy.orm import sessionmaker

from src.analytics import read, registry, store
from src.analytics.registry import MetricDefinition, SourceBinding
from src.jobs import health
from src.models import AnalyticsValue, ProviderHealth
from tests import providers_fixture
from tests._pgdb import pg_engine

NOW = datetime(2026, 11, 10, 12, 0, 0)
ENTITY = dict(sport="nfl", entity_type="player", entity_key="espn:P1", period_key="2025")
ENVELOPE_KEYS = {"metric_key", "definition_key", "label", "unit", "definition_text", "value", "source",
                 "source_label", "status", "as_of", "fetched_at", "available_at", "calc_version",
                 "registry_calc_version", "sample_size", "alternatives"}


@pytest.fixture
def db():
    engine = pg_engine()
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    restore = providers_fixture.install()
    yield session
    restore()
    session.close()


def metric(key="t_epa", sources=None, calc_version=1, **kw):
    sources = sources or (SourceBinding("fixture_a", 100), SourceBinding("fixture_b", 100))
    return registry.register_metric(MetricDefinition(
        key=key, label="EPA", unit="pts", scope="season", entity_types=("player",), sports=("nfl",),
        sources=tuple(sources), calc_version=calc_version, definition_text="expected points added", **kw))


def put(db, source, value, age=10, key="t_epa", calc_version=None, sample=40, **kw):
    fetched = NOW - timedelta(seconds=age)
    store.write_value(db, store.AnalyticsValueIn(
        metric_key=key, source_key=source, sport="nfl", entity_type="player", entity_key="espn:P1",
        scope="season", period_key="2025", value_num=value, sample_size=sample,
        source_as_of=fetched - timedelta(hours=1), fetched_at=fetched, available_at=fetched, **kw),
        calc_version=calc_version)
    db.commit()


def get(db, key="t_epa", roles=frozenset(), **kw):
    return read.read_metric(db, metric_key=key, roles=roles, now=NOW, **{**ENTITY, **kw})


def test_first_fresh_source_wins(db):
    metric()
    put(db, "fixture_a", 0.1)
    put(db, "fixture_b", 0.2)
    env = get(db)
    assert env["value"] == 0.1 and env["source"] == "fixture_a" and env["status"] == "ok"
    assert env["source_label"] == "Fixture A" and env["sample_size"] == 40
    assert [(a["source"], a["value"], a["status"]) for a in env["alternatives"]] == [("fixture_b", 0.2, "ok")]
    assert env["definition_key"] == "t_epa" and env["calc_version"] == 1 and env["registry_calc_version"] == 1


def test_fallback_to_second_source(db):
    metric()
    put(db, "fixture_a", 0.1, age=500)
    put(db, "fixture_b", 0.2)
    env = get(db)
    assert env["source"] == "fixture_b" and env["status"] == "ok"
    assert [(a["source"], a["status"]) for a in env["alternatives"]] == [("fixture_a", "stale")]


def test_stale_and_missing_flags(db):
    metric()
    assert get(db)["status"] == "missing" and get(db)["value"] is None and get(db)["source"] is None
    put(db, "fixture_a", 0.1, age=500)
    put(db, "fixture_b", 0.2, age=500)
    env = get(db)
    assert env["source"] == "fixture_a" and env["status"] == "stale" and env["value"] == 0.1
    metric("t_epa2", calc_version=1)
    put(db, "fixture_b", 0.3, age=500, key="t_epa2")
    env = get(db, key="t_epa2")
    assert env["source"] == "fixture_b" and env["status"] == "stale"
    assert env["alternatives"] == [{"source": "fixture_a", "source_label": "Fixture A", "value": None,
                                    "status": "missing", "as_of": None, "fetched_at": None}]


def test_failed_flag_from_health(db):
    metric(sources=(SourceBinding("fixture_a", 100, freshness_job_type="imp"),
                    SourceBinding("fixture_b", 100)))
    put(db, "fixture_a", 0.1, age=100000)
    health.record_success(db, "fixture_a", "imp", NOW - timedelta(seconds=30))
    db.commit()
    assert get(db)["status"] == "ok"
    health.record_failure(db, "fixture_a", "imp", "boom", NOW - timedelta(seconds=5))
    db.commit()
    env = get(db)
    assert env["status"] == "failed" and env["value"] == 0.1 and env["source"] == "fixture_a"


def test_failed_source_loses_to_fresh_fallback(db):
    metric(sources=(SourceBinding("fixture_a", 100, freshness_job_type="imp"),
                    SourceBinding("fixture_b", 100)))
    put(db, "fixture_a", 0.1)
    health.record_success(db, "fixture_a", "imp", NOW - timedelta(seconds=30))
    health.record_failure(db, "fixture_a", "imp", "boom", NOW - timedelta(seconds=5))
    put(db, "fixture_b", 0.2)
    db.commit()
    env = get(db)
    assert env["source"] == "fixture_b" and env["alternatives"][0]["status"] == "failed"


def test_reimport_without_new_row_stays_fresh(db):
    metric(sources=(SourceBinding("fixture_a", 100, freshness_job_type="imp"),))
    put(db, "fixture_a", 0.1, age=5000)  # row fetched long ago
    assert get(db)["status"] == "stale"  # no successful job recorded yet
    health.record_success(db, "fixture_a", "imp", NOW - timedelta(seconds=10))
    db.commit()
    before = db.query(func.count(AnalyticsValue.id)).scalar()
    put(db, "fixture_a", 0.1, age=5000)  # identical re-import inserts nothing
    assert db.query(func.count(AnalyticsValue.id)).scalar() == before
    assert get(db)["status"] == "ok"


def test_order_only_bump_keeps_values(db):
    metric(calc_version=1)
    put(db, "fixture_a", 0.1)
    registry._metrics.pop("t_epa")
    metric(sources=(SourceBinding("fixture_b", 100), SourceBinding("fixture_a", 100, min_calc_version=1)),
           calc_version=2)
    env = get(db)
    assert env["value"] == 0.1 and env["calc_version"] == 1 and env["registry_calc_version"] == 2
    assert env["status"] == "ok"


def test_formula_bump_hides_until_reimport(db):
    metric(calc_version=1)
    put(db, "fixture_a", 0.1)
    registry._metrics.pop("t_epa")
    metric(sources=(SourceBinding("fixture_a", 100, min_calc_version=2), SourceBinding("fixture_b", 100)),
           calc_version=2)
    assert get(db)["status"] == "missing"
    put(db, "fixture_a", 0.5)  # written at registry calc_version 2
    env = get(db)
    assert env["status"] == "ok" and env["value"] == 0.5 and env["calc_version"] == 2


def test_value_types_roundtrip(db):
    metric()
    store.write_value(db, store.AnalyticsValueIn(
        metric_key="t_epa", source_key="fixture_a", sport="nfl", entity_type="player", entity_key="espn:P1",
        scope="season", period_key="2025", value_json={"a": [1, 2]}, fetched_at=NOW, available_at=NOW))
    db.commit()
    assert get(db)["value"] == {"a": [1, 2]}


def test_envelope_has_exact_keys(db):
    metric()
    assert set(get(db)) == ENVELOPE_KEYS
    put(db, "fixture_a", 0.1)
    env = get(db)
    assert set(env) == ENVELOPE_KEYS
    assert env["fetched_at"] == (NOW - timedelta(seconds=10)).isoformat()
    json.dumps(env)  # serialisable


def test_restricted_source_hidden_without_role(db):
    # re-register fixture_b as restricted (the autouse registry snapshot restores it)
    from src.providers import registry as preg
    preg._specs["fixture_b"] = providers_fixture.make_spec(providers_fixture.FixtureProviderB(), access_class="restricted")
    metric()
    put(db, "fixture_b", 0.9)
    put(db, "fixture_a", 0.1, age=500)  # stale public source
    env = get(db)
    assert env["source"] == "fixture_a" and env["status"] == "stale"
    assert env["alternatives"] == [{"source": None, "source_label": None, "value": None, "status": "restricted",
                                    "as_of": None, "fetched_at": None}]
    assert "fixture_b" not in json.dumps(env) and "0.9" not in json.dumps(env)
    for role in ("analyst", "admin"):
        seen = get(db, roles=frozenset({role}))
        assert seen["source"] == "fixture_b" and seen["value"] == 0.9 and seen["status"] == "ok"


def test_only_restricted_source_reports_restricted(db):
    from src.providers import registry as preg
    preg._specs["fixture_b"] = providers_fixture.make_spec(providers_fixture.FixtureProviderB(), access_class="restricted")
    metric(sources=(SourceBinding("fixture_b", 100),))
    put(db, "fixture_b", 0.9)
    env = get(db)
    assert env["status"] == "restricted" and env["value"] is None and env["source"] is None
    assert get(db, roles=frozenset({"admin"}))["status"] == "ok"


def test_unknown_metric_and_invalid_entity(db):
    metric()
    with pytest.raises(read.MetricNotFound):
        get(db, key="nope")
    for bad in (dict(entity_type="team"), dict(sport="nba"), dict(entity_key="P1"), dict(entity_key="bad:1"),
                dict(entity_key=""), dict(scope="game")):
        with pytest.raises(read.InvalidEntity):
            get(db, **bad)


def test_source_label_fallbacks(db):
    from src.analytics.access import source_label
    assert source_label("fixture_a") == "Fixture A"
    assert source_label("derived") == registry.DERIVED_SOURCE_LABELS["derived"]
    assert source_label("mystery") == "mystery"


def test_read_makes_no_network_or_writes(db):
    metric()
    put(db, "fixture_a", 0.1)
    counts = lambda: (db.query(func.count(AnalyticsValue.id)).scalar(), db.query(func.count(ProviderHealth.provider)).scalar())
    before = counts()
    get(db)
    get(db, roles=frozenset({"admin"}))
    assert counts() == before  # the autouse network block would raise on any provider call
    assert not db.new and not db.dirty
