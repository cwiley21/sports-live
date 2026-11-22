"""handle_oauth_callback with fake provider clients."""
import asyncio
from types import SimpleNamespace

import pytest
from authlib.integrations.base_client import MissingTokenError
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker

from src.core import auth
from src.core.auth import handle_oauth_callback, public_display_name
from src.core.token import verify_token
from src.models import AuthSession, User, UserIdentity
from tests._pgdb import pg_engine


@pytest.fixture
def db():
    engine = pg_engine()
    s = sessionmaker(bind=engine, expire_on_commit=False)()
    yield s
    s.close()


class Resp:
    def __init__(self, data):
        self._d = data

    def json(self):
        return self._d


class FakeClient:
    def __init__(self, token=None, routes=None):
        self.token = token or {}
        self.routes = routes or {}

    async def authorize_access_token(self, request):
        return self.token

    async def get(self, path, token=None):
        # Real Authlib clients raise this unless the token is passed on every call.
        if token is None:
            raise MissingTokenError()
        val = self.routes[path]
        if isinstance(val, Exception):
            raise val
        return Resp(val)


def _req():
    return SimpleNamespace(headers={"user-agent": "pytest-agent"})


def _run(provider, client, db, monkeypatch):
    monkeypatch.setattr(auth.oauth, "create_client", lambda name: client)
    return asyncio.run(handle_oauth_callback(provider, _req(), db))


def _google(email="a@x.com", sub="g1", verified=True, name="Ann"):
    return FakeClient(token={"userinfo": {"sub": sub, "email": email, "email_verified": verified,
                                          "name": name, "picture": "http://p/a.png"}})


def _github(uid=12345, email=None, emails=None, name="Gabe"):
    routes = {"user": {"id": uid, "email": email, "name": name, "login": "gabe", "avatar_url": "http://a"}}
    routes["user/emails"] = emails if emails is not None else []
    return FakeClient(routes=routes)


def test_google_new_user_and_session(db, monkeypatch):
    r = _run("google", _google(), db, monkeypatch)
    u = db.query(User).one()
    assert r["user_id"] == u.id and u.display_name == "Ann"
    data = verify_token(r["access_token"])
    sess = db.query(AuthSession).one()
    assert data.sid == sess.id and sess.user_id == u.id and sess.user_agent == "pytest-agent"


def test_github_int_id_and_private_email(db, monkeypatch):
    c = _github(uid=987654321, email=None,
                emails=[{"email": "Priv@X.com", "primary": True, "verified": True}])
    r = _run("github", c, db, monkeypatch)
    u = db.query(User).one()
    assert u.oauth_id == "987654321" and u.email == "priv@x.com" and r["oauth_provider"] == "github"


def test_second_provider_same_verified_email_links(db, monkeypatch):
    r1 = _run("google", _google(email="same@x.com"), db, monkeypatch)
    c = _github(email="same@x.com", emails=[{"email": "same@x.com", "primary": True, "verified": True}])
    r2 = _run("github", c, db, monkeypatch)
    assert r1["user_id"] == r2["user_id"]
    assert db.query(User).count() == 1


def test_same_email_unverified_is_409(db, monkeypatch):
    _run("google", _google(email="same@x.com"), db, monkeypatch)
    c = _github(email="same@x.com", emails=[{"email": "same@x.com", "primary": True, "verified": False}])
    with pytest.raises(HTTPException) as e:
        _run("github", c, db, monkeypatch)
    assert e.value.status_code == 409


def test_github_emails_failure_is_unverified(db, monkeypatch):
    _run("google", _google(email="same@x.com"), db, monkeypatch)
    c = _github(email="same@x.com")
    c.routes["user/emails"] = RuntimeError("boom")
    with pytest.raises(HTTPException) as e:
        _run("github", c, db, monkeypatch)
    assert e.value.status_code == 409


VICTIM = "victim@gmail.com"


def _discord(uid="attacker-1", email=VICTIM, verified=False):
    return FakeClient(routes={"users/@me": {"id": uid, "email": email, "verified": verified,
                                            "username": "mallory", "avatar": None}})


def _assert_refused(provider, client, db, monkeypatch, code):
    """The login raises `code` and leaves no account or session behind for it."""
    users, sessions = db.query(User).count(), db.query(AuthSession).count()
    with pytest.raises(HTTPException) as e:
        _run(provider, client, db, monkeypatch)
    assert e.value.status_code == code
    assert db.query(User).count() == users
    assert db.query(AuthSession).count() == sessions


def test_discord_unverified_signup_refused(db, monkeypatch):
    _assert_refused("discord", _discord(), db, monkeypatch, 403)
    assert db.query(User).count() == 0


def test_github_no_verified_email_signup_refused(db, monkeypatch):
    # Reaches the email_list[0] fallback: no primary+verified address, no public profile email.
    c = _github(email=None, emails=[{"email": VICTIM, "primary": True, "verified": False}])
    _assert_refused("github", c, db, monkeypatch, 403)
    assert db.query(User).count() == 0


def test_github_emails_call_failure_signup_refused(db, monkeypatch):
    c = _github(email=VICTIM)
    c.routes["user/emails"] = RuntimeError("boom")
    _assert_refused("github", c, db, monkeypatch, 403)
    assert db.query(User).count() == 0


@pytest.mark.parametrize("attacker", [
    ("discord", lambda: _discord()),
    ("github", lambda: _github(uid=666, email=None,
                               emails=[{"email": VICTIM, "primary": True, "verified": False}])),
], ids=["discord", "github"])
def test_prehijack_attacker_then_victim_sequence(db, monkeypatch, attacker):
    """CR-01: attacker signs up first with the victim's unverified address, victim signs in later."""
    provider, make_client = attacker

    # 1-2. The attacker's sign-up creates nothing.
    _assert_refused(provider, make_client(), db, monkeypatch, 403)
    assert db.query(User).count() == 0

    # 3. The victim gets a fresh account of their own.
    r = _run("google", _google(email=VICTIM, sub="victim-sub"), db, monkeypatch)
    victim = db.query(User).one()
    assert r["user_id"] == victim.id
    assert victim.oauth_provider == "google" and victim.email_verified is True

    # 4. The attacker's retry cannot reach that account and gets no session on it.
    _assert_refused(provider, make_client(), db, monkeypatch, 409)
    assert [s.user_id for s in db.query(AuthSession).all()] == [victim.id]


def _legacy_attacker_row(db):
    """A row the old code could have created: unverified email, verification status unknown."""
    row = User(username="mallory_attacker", email=VICTIM, oauth_provider="discord",
               oauth_id="attacker-1", display_name="Mallory")
    db.add(row)
    db.commit()
    return row


def test_verified_login_does_not_link_to_unproven_legacy_row(db, monkeypatch):
    row = _legacy_attacker_row(db)
    assert row.email_verified is None
    _assert_refused("google", _google(email=VICTIM, sub="victim-sub"), db, monkeypatch, 409)

    # The row's owner keeps their own login, but an unverified login proves nothing.
    r = _run("discord", _discord(), db, monkeypatch)
    assert r["user_id"] == row.id
    db.refresh(row)
    assert row.email_verified is None
    _assert_refused("google", _google(email=VICTIM, sub="victim-sub"), db, monkeypatch, 409)
    assert {s.user_id for s in db.query(AuthSession).all()} == {row.id}


def test_legacy_row_is_proven_by_its_own_verified_login_then_links(db, monkeypatch):
    row = User(username="ann_legacy", email="ann@x.com", oauth_provider="google", oauth_id="g-ann")
    db.add(row)
    db.commit()
    github = lambda: _github(uid=77, email="ann@x.com",  # noqa: E731
                             emails=[{"email": "ann@x.com", "primary": True, "verified": True}])
    _assert_refused("github", github(), db, monkeypatch, 409)

    assert _run("google", _google(email="ann@x.com", sub="g-ann"), db, monkeypatch)["user_id"] == row.id
    db.refresh(row)
    assert row.email_verified is True
    assert _run("github", github(), db, monkeypatch)["user_id"] == row.id
    assert db.query(User).count() == 1


def test_github_verified_primary_signup_and_relogin(db, monkeypatch):
    """The normal GitHub account: FakeClient raises unless token= is passed on every call."""
    emails = [{"email": "backup@x.com", "primary": False, "verified": False},
              {"email": "Dev@X.com", "primary": True, "verified": True}]
    first = _run("github", _github(uid=5150, email=None, emails=emails), db, monkeypatch)
    user = db.query(User).one()
    assert first["user_id"] == user.id
    assert user.email == "dev@x.com" and user.email_verified is True
    again = _run("github", _github(uid=5150, email=None, emails=emails), db, monkeypatch)
    assert again["user_id"] == user.id
    assert db.query(User).count() == 1


def _github_verified(uid, email):
    return _github(uid=uid, email=email, emails=[{"email": email, "primary": True, "verified": True}])


def _identities(db, user_id):
    rows = db.query(UserIdentity).filter(UserIdentity.user_id == user_id).all()
    return {(i.provider, i.provider_user_id) for i in rows}


def test_identity_rows_recorded_on_signup_and_link(db, monkeypatch):
    r = _run("google", _google(email="same@x.com", sub="g1"), db, monkeypatch)
    assert _identities(db, r["user_id"]) == {("google", "g1")}
    _run("github", _github_verified(88, "same@x.com"), db, monkeypatch)
    assert _identities(db, r["user_id"]) == {("google", "g1"), ("github", "88")}
    _run("github", _github_verified(88, "same@x.com"), db, monkeypatch)
    assert db.query(UserIdentity).count() == 2


def test_refused_or_disabled_logins_record_no_identity(db, monkeypatch):
    _assert_refused("discord", _discord(), db, monkeypatch, 403)
    assert db.query(UserIdentity).count() == 0
    r = _run("google", _google(email="same@x.com", sub="g1"), db, monkeypatch)
    u = db.get(User, r["user_id"])
    u.is_active = False
    db.commit()
    _assert_refused("github", _github_verified(88, "same@x.com"), db, monkeypatch, 403)
    assert _identities(db, u.id) == {("google", "g1")}


def test_email_change_at_primary_provider_keeps_the_account(db, monkeypatch):
    r = _run("google", _google(email="old@x.com", sub="g1"), db, monkeypatch)
    again = _run("google", _google(email="new@x.com", sub="g1"), db, monkeypatch)
    assert again["user_id"] == r["user_id"] and again["email"] == "new@x.com"
    u = db.query(User).one()
    assert u.email == "new@x.com" and u.email_verified is True


def test_email_change_at_linked_provider_keeps_the_account(db, monkeypatch):
    """Split-account bug: this used to create a second account."""
    r = _run("google", _google(email="same@x.com", sub="g1"), db, monkeypatch)
    _run("github", _github_verified(88, "same@x.com"), db, monkeypatch)
    moved = _run("github", _github_verified(88, "moved@x.com"), db, monkeypatch)
    assert moved["user_id"] == r["user_id"]
    assert db.query(User).count() == 1


def test_address_left_behind_no_longer_reaches_the_account(db, monkeypatch):
    """Stale-email takeover: a later holder of the old address gets their own account."""
    r = _run("google", _google(email="old@x.com", sub="g1"), db, monkeypatch)
    _run("google", _google(email="new@x.com", sub="g1"), db, monkeypatch)
    other = _run("github", _github_verified(99, "old@x.com"), db, monkeypatch)
    assert other["user_id"] != r["user_id"]
    assert db.query(User).count() == 2


def test_unverified_email_change_is_ignored_for_known_identity(db, monkeypatch):
    r = _run("discord", _discord(uid="d1", email="mine@x.com", verified=True), db, monkeypatch)
    # Claiming someone else's address without verifying it changes nothing on the account.
    again = _run("discord", _discord(uid="d1", email=VICTIM, verified=False), db, monkeypatch)
    assert again["user_id"] == r["user_id"] and again["email"] == "mine@x.com"
    u = db.query(User).one()
    assert u.email == "mine@x.com" and u.email_verified is True
    # So the real owner of that address still gets their own account.
    victim = _run("google", _google(email=VICTIM, sub="victim-sub"), db, monkeypatch)
    assert victim["user_id"] != r["user_id"]


def test_new_address_held_by_another_account_stops_trusting_the_old_one(db, monkeypatch):
    a = _run("google", _google(email="a@x.com", sub="ga"), db, monkeypatch)
    b = _run("google", _google(email="b@x.com", sub="gb"), db, monkeypatch)
    moved = _run("google", _google(email="b@x.com", sub="ga"), db, monkeypatch)
    assert moved["user_id"] == a["user_id"] and moved["email"] == "a@x.com"
    assert db.get(User, a["user_id"]).email_verified is False
    assert db.get(User, b["user_id"]).email == "b@x.com"
    # The address the owner left cannot be used to link into the account.
    _assert_refused("github", _github_verified(99, "a@x.com"), db, monkeypatch, 409)


def test_relogin_keeps_custom_display_name(db, monkeypatch):
    _run("google", _google(), db, monkeypatch)
    u = db.query(User).one()
    u.display_name = "Custom"
    db.commit()
    _run("google", _google(name="Provider Name"), db, monkeypatch)
    db.refresh(u)
    assert u.display_name == "Custom"
    assert db.query(AuthSession).count() == 2


def test_discord_avatar_url(db, monkeypatch):
    c = FakeClient(routes={"users/@me": {"id": "42", "email": "d@x.com", "verified": True,
                                         "username": "dee", "avatar": "abc123"}})
    r = _run("discord", c, db, monkeypatch)
    assert r["avatar_url"] == "https://cdn.discordapp.com/avatars/42/abc123.png"
    c2 = FakeClient(routes={"users/@me": {"id": "43", "email": "e@x.com", "verified": True,
                                          "username": "eee", "avatar": None}})
    assert _run("discord", c2, db, monkeypatch)["avatar_url"] is None


def test_inactive_user_403(db, monkeypatch):
    _run("google", _google(), db, monkeypatch)
    u = db.query(User).one()
    u.is_active = False
    db.commit()
    with pytest.raises(HTTPException) as e:
        _run("google", _google(), db, monkeypatch)
    assert e.value.status_code == 403


def test_apple_not_offered(monkeypatch):
    monkeypatch.setattr(auth.settings, "oauth_apple_client_id", "x", raising=False)
    assert "apple" not in auth.get_oauth_providers()


def test_public_display_name_fallbacks():
    assert public_display_name(None) == "Anonymous"
    assert public_display_name(SimpleNamespace(id=7, display_name=None)) == "Player #7"
    assert public_display_name(SimpleNamespace(id=7, display_name="  ")) == "Player #7"
    assert public_display_name(SimpleNamespace(id=7, display_name=" Bo ")) == "Bo"
