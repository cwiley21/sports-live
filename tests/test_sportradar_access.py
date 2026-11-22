"""Restricted-source visibility for Sportradar values through read_metric (13-16, D-06)."""
import json
from datetime import datetime, timedelta

import pytest

from src.analytics import access, registry
from src.analytics.metrics import nba_sportradar
from src.analytics.read import read_metric
from src.analytics.store import AnalyticsValueIn, write_value
from src.models import ProviderHealth
from src.providers import registry as provider_registry
from tests._admin_helpers import make_engine_session

SECRET = 7.77
PUBLIC = 0.61
PLAYER = "espn:A00"
TEAM = "espn:1"


@pytest.fixture
def db():
    provider_registry.restore_state({"specs": {}, "aliases": {}, "loaded": False})
    provider_registry.ensure_loaded()
    state = registry.snapshot_state()
    registry._metrics.clear()
    registry._loaded = True
    nba_sportradar.register()
    _, Session = make_engine_session()
    session = Session()
    when = datetime.utcnow() - timedelta(hours=1)

    def put(metric, source, entity_type, key, value):
        write_value(session, AnalyticsValueIn(
            metric_key=metric, source_key=source, sport="nba", entity_type=entity_type, entity_key=key,
            scope="season", period_key="2026", value_num=value, sample_size=40,
            fetched_at=when, available_at=when))

    put("ts_pct", "sportradar", "player", PLAYER, SECRET)
    put("ts_pct", "derived", "player", PLAYER, PUBLIC)
    put("team_net_rating", "sportradar", "team", TEAM, SECRET)
    session.add(ProviderHealth(provider="sportradar", job_type="sportradar_check", last_success_at=when))
    session.commit()
    yield session
    session.close()
    registry.restore_state(state)


def read(db, metric, entity_type, key, roles):
    return read_metric(db, metric_key=metric, sport="nba", entity_type=entity_type, entity_key=key,
                       period_key="2026", roles=frozenset(roles))


def test_sportradar_is_restricted():
    provider_registry.ensure_loaded()
    assert access.source_access_class("sportradar") == "restricted"


@pytest.mark.parametrize("roles", [(), ("user",)])
def test_regular_and_anonymous_get_derived_binding(db, roles):
    env = read(db, "ts_pct", "player", PLAYER, roles)
    assert env["source"] == "derived" and env["value"] == PUBLIC
    text = json.dumps(env).lower()
    assert "sportradar" not in text and str(SECRET) not in text
    # Phase 14 adds an nba_stats binding to ts_pct; until that provider is registered it fails closed
    # (restricted), afterwards it shows as a missing public alternative. Either way no value leaks.
    statuses = [a["status"] for a in env["alternatives"]]
    assert "restricted" in statuses and len(statuses) <= 2
    assert all(a["value"] is None for a in env["alternatives"])
    assert all(a["source"] in (None, "nba_stats") for a in env["alternatives"])


@pytest.mark.parametrize("roles", [(), ("user",)])
def test_regular_and_anonymous_get_placeholder_without_derived(db, roles):
    env = read(db, "team_net_rating", "team", TEAM, roles)
    assert env["status"] == "restricted" and env["value"] is None and env["source"] is None
    text = json.dumps(env).lower()
    assert "sportradar" not in text and str(SECRET) not in text


@pytest.mark.parametrize("role", ["analyst", "admin"])
def test_privileged_roles_get_sportradar_first(db, role):
    env = read(db, "ts_pct", "player", PLAYER, (role,))
    assert env["source"] == "sportradar" and env["value"] == SECRET
    sources = [a["source"] for a in env["alternatives"]]
    assert sources[-1] == "derived" and set(sources) <= {"nba_stats", "derived"}
    team = read(db, "team_net_rating", "team", TEAM, (role,))
    assert team["source"] == "sportradar" and team["value"] == SECRET
