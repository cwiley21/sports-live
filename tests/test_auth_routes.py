"""Auth routes: providers, PATCH /auth/me, cookie callback, public names."""
import asyncio
from datetime import timedelta

import pytest
from authlib.integrations.starlette_client import OAuthError
from fastapi import HTTPException
from fastapi.testclient import TestClient
import jwt
from sqlalchemy.orm import sessionmaker

import main
from src.config import settings
from src.core import auth as auth_mod
from src.core.database import get_db
from src.models import LeaderboardEntry, Prediction, User
from tests._auth_helpers import aged_token, make_session, make_session_token
from tests._pgdb import pg_engine


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    engine = pg_engine()
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    db = Session()
    user = User(username="alice_deadbeef", email="alice@example.com", display_name="Alice")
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


def _h(t):
    return {"Authorization": f"Bearer {t}"}


def test_providers_include_github_not_apple(env):
    _, _, client = env
    names = [p["name"] for p in client.get("/auth/providers").json()["providers"]]
    assert names == ["google", "github", "discord"]


def test_patch_display_name(env):
    db, user, client = env
    tok = make_session_token(db, user)
    r = client.patch("/auth/me", json={"display_name": "  New Name  "}, headers=_h(tok))
    assert r.status_code == 200 and r.json()["display_name"] == "New Name"
    db.expire_all()
    assert db.get(User, user.id).display_name == "New Name"
    for bad in ("a", " ", "x" * 33, "bad\nname"):
        assert client.patch("/auth/me", json={"display_name": bad}, headers=_h(tok)).status_code in (400, 422)
    assert client.patch("/auth/me", json={"display_name": "Valid"}).status_code == 401


def test_display_name_survives_relogin(env, monkeypatch):
    db, user, client = env
    tok = make_session_token(db, user)
    client.patch("/auth/me", json={"display_name": "Chosen"}, headers=_h(tok))
    user.oauth_provider, user.oauth_id = "google", "g1"
    db.commit()

    class C:
        async def authorize_access_token(self, request):
            return {"userinfo": {"sub": "g1", "email": "alice@example.com", "email_verified": True, "name": "Provider"}}

    monkeypatch.setattr(auth_mod.oauth, "create_client", lambda n: C())

    class R:
        headers = {}

    asyncio.run(auth_mod.handle_oauth_callback("google", R(), db))
    db.expire_all()
    assert db.get(User, user.id).display_name == "Chosen"


def test_logout_sets_expiring_cookie_and_me_401(env):
    db, user, client = env
    tok = make_session_token(db, user)
    client.cookies.set("access_token", tok)
    assert client.get("/auth/me").status_code == 200
    r = client.post("/auth/logout")
    cookie = next(h for h in r.headers.get_list("set-cookie") if h.startswith("access_token="))
    assert "Max-Age=0" in cookie or "expires=" in cookie.lower()
    client.cookies.clear()
    assert client.get("/auth/me").status_code == 401


def _second_user(db):
    other = User(username="mallory_1", email="mallory@example.com", display_name="Mallory")
    db.add(other)
    db.commit()
    return other


def test_garbage_token_cookie_does_not_lock_out_the_real_session(env):
    db, user, client = env
    client.cookies.set("access_token", make_session_token(db, user))
    client.cookies.set("token", "garbage")
    r = client.get("/auth/me")
    assert r.status_code == 200 and r.json()["user_id"] == user.id


def test_planted_token_cookie_cannot_switch_identity(env):
    db, user, client = env
    client.cookies.set("access_token", make_session_token(db, user))
    client.cookies.set("token", make_session_token(db, _second_user(db)))
    assert client.get("/auth/me").json()["user_id"] == user.id
    assert client.get("/bankroll").status_code == 200


def test_token_cookie_alone_authenticates_nobody(env):
    db, user, client = env
    client.cookies.set("token", make_session_token(db, user))
    assert client.get("/auth/me").status_code == 401
    assert client.get("/bankroll").status_code == 401


def test_logout_revokes_the_real_session_when_a_token_cookie_is_present(env):
    db, user, client = env
    real = make_session_token(db, user)
    planted = make_session_token(db, user)
    client.cookies.set("access_token", real)
    client.cookies.set("token", planted)
    r = client.post("/auth/logout")
    assert r.status_code == 200
    # The leftover cookie is still cleaned up.
    assert any(h.startswith("token=") for h in r.headers.get_list("set-cookie"))
    client.cookies.clear()
    assert client.get("/auth/me", headers=_h(real)).status_code == 401
    assert client.get("/auth/me", headers=_h(planted)).status_code == 200


def test_blank_bearer_does_not_fall_back_to_the_cookie(env):
    db, user, client = env
    client.cookies.set("access_token", make_session_token(db, user))
    assert client.get("/auth/me", headers={"Authorization": "Bearer "}).status_code == 401


def test_custom_cookie_name_is_used_for_login_read_and_logout(env, monkeypatch):
    db, user, client = env
    monkeypatch.setattr(settings, "auth_cookie_name", "nfl_session")
    token = make_session_token(db, user)

    async def fake(provider, request, db):
        return {"access_token": token}

    monkeypatch.setattr(main, "handle_oauth_callback", fake)
    r = client.get("/auth/callback/google", follow_redirects=False)
    assert r.headers["set-cookie"].startswith("nfl_session=")

    client.cookies.set("nfl_session", token)
    assert client.get("/auth/me").json()["user_id"] == user.id

    assert client.patch("/auth/me", json={"display_name": "Nope"},
                        headers={"Origin": "https://evil.example"}).status_code == 403

    client.post("/auth/logout")
    client.cookies.clear()
    assert client.get("/auth/me", headers=_h(token)).status_code == 401


def test_default_cookie_name_is_ignored_when_another_is_configured(env, monkeypatch):
    db, user, client = env
    monkeypatch.setattr(settings, "auth_cookie_name", "nfl_session")
    client.cookies.set("access_token", make_session_token(db, user))
    assert client.get("/auth/me").status_code == 401


def test_callback_redirect_sets_cookie_without_token_in_url(env, monkeypatch):
    _, _, client = env

    async def fake(provider, request, db):
        return {"access_token": "abc.def.ghi"}

    monkeypatch.setattr(main, "handle_oauth_callback", fake)
    r = client.get("/auth/callback/google", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == f"{settings.frontend_url}/auth/callback"
    assert "token=" not in r.headers["location"]
    c = r.headers["set-cookie"]
    assert "HttpOnly" in c and "SameSite=lax" in c and "Max-Age=2592000" in c


@pytest.mark.parametrize("code", ["email_conflict", "email_unverified", "email_missing", "account_disabled"])
def test_callback_refusal_redirects_with_its_fixed_code(env, monkeypatch, code):
    _, _, client = env

    async def fake(provider, request, db):
        raise auth_mod.AuthCallbackError(409, code, "human text that stays out of the URL")

    monkeypatch.setattr(main, "handle_oauth_callback", fake)
    r = client.get("/auth/callback/github", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == f"{settings.frontend_url}/login?error={code}"
    assert "set-cookie" not in r.headers


@pytest.mark.parametrize("exc", [HTTPException(status_code=401, detail="Account suspended, call 1-800"),
                                 RuntimeError("Account suspended, call 1-800")])
def test_callback_other_failures_never_forward_their_text(env, monkeypatch, exc):
    _, _, client = env

    async def fake(provider, request, db):
        raise exc

    monkeypatch.setattr(main, "handle_oauth_callback", fake)
    r = client.get("/auth/callback/github", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == f"{settings.frontend_url}/login?error=oauth_failed"


def test_provider_error_text_from_the_callback_url_is_not_reflected(env, monkeypatch):
    _, _, client = env
    attacker_text = "Account suspended, call 1-800"

    class C:
        async def authorize_access_token(self, request):
            raise OAuthError(error="access_denied", description=attacker_text)

    monkeypatch.setattr(auth_mod.oauth, "create_client", lambda n: C())
    r = client.get("/auth/callback/google", params={"error": "access_denied", "error_description": attacker_text},
                   follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == f"{settings.frontend_url}/login?error=oauth_failed"


def test_sliding_refresh(env):
    db, user, client = env
    s = make_session(db, user)
    r = client.get("/auth/me", headers=_h(aged_token(user, s.id, timedelta(days=8))))
    cookie = next(h for h in r.headers.get_list("set-cookie") if h.startswith("access_token="))
    assert "Max-Age=2592000" in cookie
    new = cookie.split(";")[0].split("=", 1)[1]
    claims = jwt.decode(new, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])
    from datetime import datetime, timezone
    assert datetime.now(timezone.utc).timestamp() - claims["iat"] < 60
    r = client.get("/auth/me", headers=_h(aged_token(user, s.id, timedelta(minutes=1))))
    assert r.status_code == 200 and not r.headers.get_list("set-cookie")


def test_public_leaderboard_hides_email_username(env):
    db, user, client = env
    anon = User(username="secretlocal_abcd1234", email="secretlocal@example.com", display_name=None)
    db.add(anon)
    db.commit()
    for u in (user, anon):
        db.add(LeaderboardEntry(user_id=u.id, week=1, season=2026, sport="nfl", total_points=5,
                                predictions_made=1, predictions_correct=1))
    db.commit()
    r = client.get("/leaderboard?week=1&season=2026")
    assert r.status_code == 200, r.text
    body = r.text
    assert "secretlocal" not in body and "alice_deadbeef" not in body
    assert "Alice" in body and f"Player #{anon.id}" in body


def test_auth_me_returns_roles(env, monkeypatch):
    """11-19 ruling 15: roles are an additive effective list on GET and PATCH /auth/me."""
    from tests._admin_helpers import add_user

    db, user, client = env
    tok = make_session_token(db, user)
    r = client.get("/auth/me", headers=_h(tok))
    assert r.status_code == 200 and r.json()["roles"] == []
    assert r.json()["username"] == "alice_deadbeef"  # existing keys unchanged
    analyst = add_user(db, "ana_lyst", ["analyst"])
    admin = add_user(db, "ad_min", ["admin"])
    assert client.get("/auth/me", headers=_h(make_session_token(db, analyst))).json()["roles"] == ["analyst"]
    got = client.patch("/auth/me", json={"display_name": "Adm In"}, headers=_h(make_session_token(db, admin)))
    assert got.status_code == 200 and got.json()["roles"] == ["admin", "analyst"]
    # dev bypass in development: dev_user counts as admin (Q4), computed at read time
    from src.core.identity import get_or_create_dev_user

    monkeypatch.setattr(settings, "auth_dev_bypass", True)
    dev = get_or_create_dev_user(db)
    r = client.get("/auth/me", headers=_h(make_session_token(db, dev)))
    assert r.json()["roles"] == ["admin", "analyst"]
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    r = client.get("/auth/me", headers=_h(make_session_token(db, dev)))
    assert r.json()["roles"] == []


def test_token_has_no_roles(env):
    from tests._admin_helpers import add_user

    db, _, client = env
    admin = add_user(db, "ad_min2", ["admin"])
    tok = make_session_token(db, admin)
    claims = jwt.decode(tok, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])
    assert "roles" not in claims and "role" not in claims
