"""Per-session revocation, sliding re-issue and the 90-day cap."""
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
import jwt
from sqlalchemy.orm import sessionmaker

import main
from src.config import settings
from src.core.database import get_db
from src.models import AuthSession, User
from tests._auth_helpers import aged_token, make_session
from tests._pgdb import pg_engine


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    engine = pg_engine()
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    db = Session()
    user = User(username="alice_x", email="alice@example.com", display_name="Alice")
    db.add(user)
    db.commit()

    def _get_db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    main.app.dependency_overrides[get_db] = _get_db
    yield db, user, TestClient(main.app)
    main.app.dependency_overrides.pop(get_db, None)


def _bearer(t):
    return {"Authorization": f"Bearer {t}"}


def _new_cookie_token(resp):
    for h in resp.headers.get_list("set-cookie"):
        if h.startswith("access_token=") and "Max-Age=2592000" in h:
            return h.split(";")[0].split("=", 1)[1]
    return None


def test_per_session_logout(env):
    db, user, client = env
    s1, s2 = make_session(db, user), make_session(db, user)
    t1 = aged_token(user, s1.id, timedelta(minutes=1))
    t2 = aged_token(user, s2.id, timedelta(minutes=1))
    assert client.post("/auth/logout", headers=_bearer(t1)).status_code == 200
    assert client.get("/auth/me", headers=_bearer(t1)).status_code == 401
    assert client.get("/auth/me", headers=_bearer(t2)).status_code == 200
    db.expire_all()
    assert db.get(AuthSession, s1.id).revoked_at is not None
    assert db.get(AuthSession, s2.id).revoked_at is None


def test_racing_reissue_dies_with_logout(env):
    db, user, client = env
    s = make_session(db, user)
    t1 = aged_token(user, s.id, timedelta(days=8))
    r = client.get("/auth/me", headers=_bearer(t1))
    assert r.status_code == 200
    t1b = _new_cookie_token(r)
    assert t1b is not None
    assert jwt.decode(t1b, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])["sid"] == s.id
    db.expire_all()
    assert db.get(AuthSession, s.id).last_reissued_at > datetime.utcnow() - timedelta(minutes=1)
    assert client.post("/auth/logout", headers=_bearer(t1)).status_code == 200
    assert client.get("/auth/me", headers=_bearer(t1b)).status_code == 401


def test_invalid_session_claims(env):
    db, user, client = env
    s = make_session(db, user)
    assert client.get("/auth/me", headers=_bearer(aged_token(user, s.id, timedelta(0), include_sid=False))).status_code == 401
    assert client.get("/auth/me", headers=_bearer(aged_token(user, "nonexistent", timedelta(0)))).status_code == 401
    other = User(username="bob_x", email="bob@example.com")
    db.add(other)
    db.commit()
    bs = make_session(db, other)
    assert client.get("/auth/me", headers=_bearer(aged_token(user, bs.id, timedelta(0)))).status_code == 401


def test_absolute_cap(env):
    db, user, client = env
    old = make_session(db, user, created_at=datetime.utcnow() - timedelta(days=91))
    r = client.get("/auth/me", headers=_bearer(aged_token(user, old.id, timedelta(days=8))))
    assert r.status_code == 200
    assert not r.headers.get_list("set-cookie")

    mid = make_session(db, user, created_at=datetime.utcnow() - timedelta(days=60))
    r = client.get("/auth/me", headers=_bearer(aged_token(user, mid.id, timedelta(days=8))))
    assert r.status_code == 200
    new = _new_cookie_token(r)
    assert new and jwt.decode(new, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])["sid"] == mid.id


def test_logout_without_valid_token_is_noop(env):
    db, user, client = env
    s = make_session(db, user)
    for headers in ({}, _bearer("garbage")):
        r = client.post("/auth/logout", headers=headers)
        assert r.status_code == 200
        assert any(h.startswith("access_token=") for h in r.headers.get_list("set-cookie"))
    db.expire_all()
    assert db.get(AuthSession, s.id).revoked_at is None
