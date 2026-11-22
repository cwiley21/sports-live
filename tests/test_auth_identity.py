"""Identity resolution: 401 without a token, real user with one, explicit dev bypass only."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.responses import RedirectResponse
from fastapi.testclient import TestClient
from fastapi import HTTPException
import jwt
from sqlalchemy.orm import sessionmaker
from starlette.middleware.sessions import SessionMiddleware

import main
from src.config import settings
from src.core.database import get_db
from src.core.token import create_access_token
from tests._auth_helpers import make_session_token
from src.models import Prediction, User, UserIdentity
from tests._pgdb import pg_engine


@pytest.fixture
def env():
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
    yield db, TestClient(main.app)
    main.app.dependency_overrides.pop(get_db, None)


def _token_for(db, user):
    return make_session_token(db, user)


def _user(db, name="alice", active=True):
    u = User(username=name, email=f"{name}@example.com", is_active=active)
    db.add(u)
    db.commit()
    return u


def _pick(db, user, game_id):
    p = Prediction(game_id=game_id, sport="nfl", game_name="A @ B", prediction_type="moneyline",
                   pick="HOM", wager_amount=100.0, payout_multiplier=1.0)
    p.users.append(user)
    db.add(p)
    db.commit()


def _dev_rows(db):
    return db.query(User).filter(User.username == "dev_user").count()


@pytest.mark.parametrize("path", ["/bankroll", "/my-stats", "/my-predictions"])
def test_no_token_is_401_when_bypass_off(env, monkeypatch, path):
    db, client = env
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    assert client.get(path).status_code == 401
    assert _dev_rows(db) == 0


def test_bypass_on_uses_dev_user(env):
    db, client = env
    assert client.get("/my-predictions").status_code == 200
    assert _dev_rows(db) == 1


def test_valid_token_header_and_cookie_read_as_that_user(env, monkeypatch):
    db, client = env
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    alice, bob = _user(db, "alice"), _user(db, "bob")
    _pick(db, alice, "g-alice")
    _pick(db, bob, "g-bob")
    tok = _token_for(db, alice)

    r = client.get("/my-predictions", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 200
    assert [p["game_id"] for p in r.json()["predictions"]] == ["g-alice"]

    client.cookies.set("access_token", tok)
    r = client.get("/my-predictions")
    assert r.status_code == 200
    assert [p["game_id"] for p in r.json()["predictions"]] == ["g-alice"]
    assert _dev_rows(db) == 0


def test_wrong_secret_inactive_and_missing_user_are_401(env, monkeypatch):
    db, client = env
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    alice = _user(db, "alice")
    bad = jwt.encode(
        {"sub": str(alice.id), "email": alice.email, "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
        "some-other-secret", algorithm="HS256")
    assert client.get("/my-predictions", headers={"Authorization": f"Bearer {bad}"}).status_code == 401

    gone = _user(db, "gone", active=False)
    assert client.get("/my-predictions", headers={"Authorization": f"Bearer {_token_for(db, gone)}"}).status_code == 401

    ghost = create_access_token(9999, "ghost@example.com")
    assert client.get("/my-predictions", headers={"Authorization": f"Bearer {ghost}"}).status_code == 401
    assert _dev_rows(db) == 0


def test_validate_auth_config(monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    monkeypatch.setattr(settings, "jwt_secret_key", "your-secret-key-change-in-production")
    with pytest.raises(RuntimeError):
        settings.validate_auth_config()
    monkeypatch.setattr(settings, "session_secret_key", None)
    monkeypatch.setattr(settings, "frontend_url", "https://app.example.com")
    monkeypatch.setattr(settings, "cors_origins", ["https://app.example.com"])
    monkeypatch.setattr(settings, "jwt_secret_key", "a-real-random-secret-of-sufficient-length")
    settings.validate_auth_config()
    monkeypatch.setattr(settings, "auth_dev_bypass", True)
    with pytest.raises(RuntimeError):
        settings.validate_auth_config()
    assert settings.dev_bypass_enabled is False


def test_session_middleware_installed():
    assert any(m.cls is SessionMiddleware for m in main.app.user_middleware)


def test_login_redirect_and_unconfigured_provider(env, monkeypatch):
    _, client = env

    class FakeClient:
        async def authorize_redirect(self, request, redirect_uri):
            request.session["_state"] = "x"
            return RedirectResponse("https://accounts.google.com/o/oauth2/v2/auth?client_id=x", status_code=302)

    monkeypatch.setattr(main, "get_oauth_providers", lambda: ["google"])
    monkeypatch.setattr(main.oauth, "create_client", lambda name: FakeClient())
    r = client.get("/auth/login/google", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"].startswith("https://accounts.google.com/")
    assert client.get("/auth/login/github", follow_redirects=False).status_code == 400


def test_existing_identity_login_email_change_does_not_split(pg_session, monkeypatch):
    """Preserve identity-login behavior formerly coupled to SQLite migrations."""
    from tests.test_auth_callback import _google, _run

    ann = _user(pg_session, "ann")
    _user(pg_session, "bo")
    _user(pg_session, "pat")
    pg_session.add(UserIdentity(user_id=ann.id, provider="google", provider_user_id="g-ann"))
    pg_session.commit()
    result = _run("google", _google(email="ann-new@x.com", sub="g-ann"), pg_session, monkeypatch)
    assert result["user_id"] == ann.id and result["email"] == "ann-new@x.com"
    assert pg_session.query(User).count() == 3
    assert pg_session.query(UserIdentity).filter_by(user_id=ann.id).count() == 1


def test_existing_unverified_email_is_not_auto_linked(pg_session, monkeypatch):
    """An unrelated provider identity cannot claim an unverified user's email."""
    from tests.test_auth_callback import _google, _run

    bo = _user(pg_session, "bo")
    assert bo.email_verified is None
    with pytest.raises(HTTPException) as caught:
        _run("google", _google(email=bo.email, sub="someone-else"), pg_session, monkeypatch)
    assert caught.value.status_code == 409
    assert pg_session.query(User).count() == 1
    assert pg_session.query(UserIdentity).count() == 0
