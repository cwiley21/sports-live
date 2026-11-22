"""CSRF origin check on cookie-authenticated writes, and the local dev setup it must keep working."""
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

import main
from src.config import settings
from src.core.database import get_db
from src.models import AuthSession, User
from tests._auth_helpers import make_session_token
from tests._pgdb import pg_engine

DEV_FRONTEND = "http://localhost:5173"
EVIL = "https://evil.example"
BODY = {"display_name": "Changed"}


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    engine = pg_engine()
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    db = Session()
    user = User(username="alice_1", email="alice@example.com", display_name="Alice")
    db.add(user)
    db.commit()

    def _get_db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    main.app.dependency_overrides[get_db] = _get_db
    client = TestClient(main.app)
    token = make_session_token(db, user)
    client.cookies.set("access_token", token)
    yield db, user, client, token
    main.app.dependency_overrides.pop(get_db, None)
    db.close()


def _name(db, user):
    db.expire_all()
    return db.get(User, user.id).display_name


def test_disallowed_origin_with_cookie_is_blocked(env):
    db, user, client, _ = env
    r = client.patch("/auth/me", json=BODY, headers={"Origin": EVIL})
    assert r.status_code == 403
    assert r.json()["code"] == "CSRF"
    assert _name(db, user) == "Alice"


def test_blocked_for_the_no_content_type_request_that_avoids_preflight(env):
    db, user, client, _ = env
    r = client.patch("/auth/me", content=json.dumps(BODY).encode(), headers={"Origin": "http://localhost:9999"})
    assert r.status_code == 403
    assert _name(db, user) == "Alice"


@pytest.mark.parametrize("site", ["cross-site", "same-site"])
def test_no_origin_but_fetch_metadata_says_not_ours_is_blocked(env, site):
    db, user, client, _ = env
    assert client.patch("/auth/me", json=BODY, headers={"Sec-Fetch-Site": site}).status_code == 403
    assert _name(db, user) == "Alice"


def test_null_origin_is_blocked(env):
    _, _, client, _ = env
    assert client.patch("/auth/me", json=BODY, headers={"Origin": "null"}).status_code == 403


def test_local_dev_frontend_writes_with_cookie_and_gets_cors_headers(env):
    """Frontend on :5173, backend on :8000 sends Sec-Fetch-Site: same-site."""
    db, user, client, _ = env
    r = client.patch("/auth/me", json=BODY, headers={"Origin": DEV_FRONTEND, "Sec-Fetch-Site": "same-site"})
    assert r.status_code == 200, r.text
    assert r.headers["access-control-allow-origin"] == DEV_FRONTEND
    assert r.headers["access-control-allow-credentials"] == "true"
    assert _name(db, user) == "Changed"


def test_local_dev_preflight_still_passes(env):
    _, _, client, _ = env
    r = client.options("/auth/me", headers={
        "Origin": DEV_FRONTEND, "Access-Control-Request-Method": "PATCH",
        "Access-Control-Request-Headers": "content-type",
    })
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == DEV_FRONTEND
    assert r.headers["access-control-allow-credentials"] == "true"


def test_local_dev_logout_revokes(env):
    db, _, client, _ = env
    assert client.post("/auth/logout", headers={"Origin": DEV_FRONTEND}).status_code == 200
    db.expire_all()
    assert db.query(AuthSession).one().revoked_at is not None


def test_logout_from_disallowed_origin_does_not_revoke(env):
    db, _, client, _ = env
    assert client.post("/auth/logout", headers={"Origin": EVIL}).status_code == 403
    db.expire_all()
    assert db.query(AuthSession).one().revoked_at is None


def test_own_origin_is_allowed(env):
    _, _, client, _ = env
    assert client.patch("/auth/me", json=BODY, headers={"Origin": "http://testserver"}).status_code == 200


def test_same_origin_fetch_metadata_is_allowed(env):
    _, _, client, _ = env
    assert client.patch("/auth/me", json=BODY, headers={"Sec-Fetch-Site": "same-origin"}).status_code == 200


def test_non_browser_client_without_either_header_is_allowed(env):
    _, _, client, _ = env
    assert client.patch("/auth/me", json=BODY).status_code == 200


def test_bearer_authenticated_client_passes_through(env):
    _, _, client, token = env
    client.cookies.clear()
    r = client.patch("/auth/me", json=BODY, headers={"Authorization": f"Bearer {token}", "Origin": EVIL})
    assert r.status_code == 200


def test_bearer_alongside_cookie_passes_through(env):
    _, _, client, token = env
    r = client.patch("/auth/me", json=BODY, headers={"Authorization": f"Bearer {token}", "Origin": EVIL})
    assert r.status_code == 200


def test_requests_without_the_auth_cookie_are_not_blocked(env):
    _, _, client, _ = env
    client.cookies.clear()
    assert client.patch("/auth/me", json=BODY, headers={"Origin": EVIL}).status_code == 401


def test_reads_are_not_blocked(env):
    _, _, client, _ = env
    assert client.get("/auth/me", headers={"Origin": EVIL}).status_code == 200


def test_production_allows_only_configured_origins(env, monkeypatch):
    _, _, client, _ = env
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "cors_origins", ["https://app.example.com"])
    assert client.patch("/auth/me", json=BODY, headers={"Origin": "https://app.example.com"}).status_code == 200
    assert client.patch("/auth/me", json=BODY, headers={"Origin": DEV_FRONTEND}).status_code == 403
    assert client.patch("/auth/me", json=BODY, headers={"Origin": "https://sibling.example.com"}).status_code == 403
