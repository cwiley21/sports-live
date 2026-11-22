"""GET /analytics/metrics/{metric_key}: role filtering, errors, cache headers (local app; 11-19 mounts it)."""
import json
from datetime import datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from src.analytics import registry, store
from src.analytics.registry import MetricDefinition, SourceBinding
from src.api import analytics as analytics_api
from src.config import settings
from src.core import roles as roles_service
from src.core.database import get_db
from src.models import User
from src.providers import registry as provider_registry
from tests import providers_fixture
from tests._auth_helpers import make_session_token
from tests._pgdb import pg_engine

PATH = "/analytics/metrics/t_epa"
PARAMS = {"sport": "nfl", "entity_type": "player", "entity_key": "espn:P1", "period_key": "2025"}
SECRET = "fixture_b"


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    engine = pg_engine()
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    db = factory()
    restore = providers_fixture.install()
    provider_registry._specs["fixture_b"] = providers_fixture.make_spec(
        providers_fixture.FixtureProviderB(), access_class="restricted")
    registry.register_metric(MetricDefinition(
        key="t_epa", label="EPA", unit="pts", scope="season", entity_types=("player",), sports=("nfl",),
        sources=(SourceBinding("fixture_b", 10 ** 9), SourceBinding("fixture_a", 10 ** 9)),
        calc_version=1, definition_text="expected points added"))
    now = datetime.utcnow()
    for source, value in (("fixture_b", 0.9), ("fixture_a", 0.1)):
        store.write_value(db, store.AnalyticsValueIn(
            metric_key="t_epa", source_key=source, sport="nfl", entity_type="player", entity_key="espn:P1",
            scope="season", period_key="2025", value_num=value, fetched_at=now, available_at=now))
    db.commit()

    users = {}
    for name in ("plain", "analyst", "admin"):
        user = User(username=name, email=f"{name}@example.com")
        db.add(user)
        db.commit()
        users[name] = make_session_token(db, user)
        if name != "plain":
            roles_service.grant_role(db, target_user_id=user.id, role=name, actor_user_id=None, source="manual")

    def _get_db():
        s = factory()
        try:
            yield s
        finally:
            s.close()

    app = FastAPI()
    app.include_router(analytics_api.router)
    app.dependency_overrides[get_db] = _get_db
    yield TestClient(app), users
    restore()
    db.close()


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_anonymous_gets_public_only(env):
    client, _ = env
    r = client.get(PATH, params=PARAMS)
    assert r.status_code == 200
    body = r.json()
    assert body["source"] == "fixture_a" and body["value"] == 0.1 and body["status"] == "ok"
    assert "private" not in r.headers.get("cache-control", "")


def test_restricted_hidden_from_regular_users(env):
    client, users = env
    for headers in ({}, auth(users["plain"])):
        r = client.get(PATH, params=PARAMS, headers=headers)
        assert r.status_code == 200
        assert SECRET not in r.text and "0.9" not in r.text
        assert r.json()["alternatives"][0]["status"] == "restricted"
    # a metric whose only source is restricted reports status restricted with no value
    registry.register_metric(MetricDefinition(
        key="t_only", label="Only", unit="pts", scope="season", entity_types=("player",), sports=("nfl",),
        sources=(SourceBinding("fixture_b", 10 ** 9),), calc_version=1, definition_text="x"))
    body = client.get("/analytics/metrics/t_only", params=PARAMS).json()
    assert body["status"] == "restricted" and body["value"] is None and SECRET not in json.dumps(body)


def test_restricted_visible_to_analyst_and_admin(env):
    client, users = env
    for name in ("analyst", "admin"):
        r = client.get(PATH, params=PARAMS, headers=auth(users[name]))
        body = r.json()
        assert body["source"] == "fixture_b" and body["value"] == 0.9
        assert r.headers["cache-control"] == "private"


def test_unknown_metric_404(env):
    client, _ = env
    r = client.get("/analytics/metrics/nope", params=PARAMS)
    assert r.status_code == 404 and r.json() == {"detail": "not_found"}


@pytest.mark.parametrize("bad", [{"entity_type": "team"}, {"entity_key": "garbage"}, {"sport": "nba"},
                                 {"entity_key": "espn:"}])
def test_invalid_entity_422(env, bad):
    client, _ = env
    r = client.get(PATH, params={**PARAMS, **bad})
    assert r.status_code == 422 and r.json() == {"detail": "invalid_entity"}


def test_missing_required_params_422(env):
    client, _ = env
    assert client.get(PATH).status_code == 422


def test_route_is_get_only(env):
    client, _ = env
    for method in ("post", "put", "delete", "patch"):
        assert getattr(client, method)(PATH, params=PARAMS).status_code == 405
    paths = [(r.path, sorted(r.methods)) for r in analytics_api.router.routes]
    assert paths == [("/analytics/metrics/{metric_key}", ["GET"])]


def test_unknown_source_is_restricted_but_derived_is_public():
    """LO-05: a provider key that is not registered (missing package) fails closed."""
    from src.analytics import access
    assert access.source_access_class("derived") == "public"
    assert access.source_access_class("zz_not_loaded") == "restricted"
