"""Operational routes: /refresh needs a signed-in user, manual settlement is development-only."""

from tests._pgdb import pg_engine
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

import main
from src.config import settings
from src.core.database import get_db
from src.models import User
from tests._auth_helpers import make_session_token

GAME = "401547417"
REFRESH_ROUTES = [
    f"/games/{GAME}/odds/refresh",
    f"/nba/games/{GAME}/odds/refresh",
    f"/mlb/games/{GAME}/odds/refresh",
    f"/games/{GAME}/props/refresh",
    f"/nba/games/{GAME}/props/refresh",
    f"/mlb/games/{GAME}/props/refresh",
    "/props/refresh",
    "/nba/props/refresh",
    "/mlb/props/refresh",
]


@pytest.fixture
def env(monkeypatch):
    engine = pg_engine()

    Session = sessionmaker(bind=engine, expire_on_commit=False)
    db = Session()

    def _get_db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    main.app.dependency_overrides[get_db] = _get_db
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    yield db, TestClient(main.app)
    main.app.dependency_overrides.pop(get_db, None)


def test_every_refresh_route_is_covered():
    routes = {
        r.path for r in main.app.routes
        if getattr(r, "path", "").endswith("/refresh") and "POST" in getattr(r, "methods", set())
    }
    assert routes == {p.replace(GAME, "{game_id}") for p in REFRESH_ROUTES}


@pytest.mark.parametrize("path", REFRESH_ROUTES)
def test_refresh_without_sign_in_is_401_and_does_not_fetch(env, monkeypatch, path):
    _, client = env

    async def _must_not_run(*args, **kwargs):
        raise AssertionError("refresh ran without a signed-in user")

    monkeypatch.setattr(main, "_refresh_game_odds", _must_not_run)
    monkeypatch.setattr(main, "_refresh_game_props", _must_not_run)
    monkeypatch.setattr(main, "_refresh_all_props", _must_not_run)
    monkeypatch.setattr(main, "_get_espn_odds_response", _must_not_run)
    assert client.post(path).status_code == 401


@pytest.mark.parametrize("path", [f"/games/{GAME}/props/refresh", "/props/refresh"])
def test_refresh_when_signed_in_runs(env, monkeypatch, path):
    db, client = env
    user = User(username="alice", email="alice@example.com", is_active=True)
    db.add(user)
    db.commit()
    db.refresh(user)

    async def _no_props(*args, **kwargs):
        return []

    monkeypatch.setattr(main, "_refresh_game_props", _no_props)
    monkeypatch.setattr(main, "_refresh_all_props", _no_props)
    token = make_session_token(db, user)
    r = client.post(path, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text


def test_manual_settlement_requires_admin_in_every_environment(env, monkeypatch):
    """11-19: no longer development-only; anonymous callers are refused (401) everywhere."""
    _, client = env
    monkeypatch.setattr(settings, "environment", "production")
    assert client.post("/admin/resolve-predictions").status_code == 401
