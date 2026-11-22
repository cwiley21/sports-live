"""ADMIN_EMAILS bootstrap in the OAuth callback and the break-glass CLI."""
import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from src.admin import cli
from src.config import settings
from src.core import auth, roles
from src.models import AuthSession, RoleAudit, User, UserRole
from tests._pgdb import file_engine, session_factory
from tests.test_auth_callback import _github, _google, _run


@pytest.fixture
def db(pg_db_engine):
    engine = pg_db_engine
    s = sessionmaker(bind=engine, expire_on_commit=False)()
    yield s
    s.close()


@pytest.fixture(autouse=True)
def admin_list(monkeypatch):
    monkeypatch.setattr(settings, "admin_emails", " Boss@X.com , other@x.com ")


def _admin_rows(db):
    return db.query(UserRole).filter_by(role="admin").all()


def test_bootstrap_requires_verified_claim(db, monkeypatch):
    # unverified Google claim cannot create the account at all; use an existing verified-less row
    u = User(username="boss", email="boss@x.com", email_verified=False, oauth_provider="github",
             oauth_id="77", is_active=True)
    db.add(u)
    db.commit()
    c = _github(uid=77, email="boss@x.com",
                emails=[{"email": "boss@x.com", "primary": False, "verified": False}])
    _run("github", c, db, monkeypatch)
    assert _admin_rows(db) == []
    assert db.query(AuthSession).count() == 1


def test_stored_email_never_counts(db, monkeypatch):
    # Stored email verified and listed, but this login reports a different, unlisted address.
    u = User(username="boss", email="boss@x.com", email_verified=True, oauth_provider="google",
             oauth_id="g9", is_active=True)
    db.add(u)
    db.commit()
    _run("google", _google(email="someone@else.com", sub="g9"), db, monkeypatch)
    assert _admin_rows(db) == []
    # unverified login claim with the listed address on a returning identity: still nothing
    _run("google", _google(email="boss@x.com", sub="g9", verified=False), db, monkeypatch)
    assert _admin_rows(db) == []


def test_bootstrap_returning_and_new_user(db, monkeypatch):
    _run("google", _google(email="Boss@x.com ", sub="n1"), db, monkeypatch)
    new = db.query(User).one()
    rows = _admin_rows(db)
    assert len(rows) == 1 and rows[0].user_id == new.id and rows[0].source == "bootstrap"
    assert db.query(RoleAudit).filter_by(source="bootstrap", action="grant").count() == 1

    old = User(username="o", email="old@x.com", email_verified=True, oauth_provider="google",
               oauth_id="r1", is_active=True)
    db.add(old)
    db.commit()
    _run("google", _google(email="other@x.com", sub="r1"), db, monkeypatch)
    assert {r.user_id for r in _admin_rows(db)} == {new.id, old.id}
    assert roles.active_admin_count(db) == 2


def test_manual_revoke_sticks(db, monkeypatch):
    _run("google", _google(email="boss@x.com", sub="n1"), db, monkeypatch)
    u = db.query(User).one()
    other = User(username="o2", email="o2@x.com", oauth_provider="google", oauth_id="o2", is_active=True)
    db.add(other)
    db.commit()
    roles.grant_role(db, target_user_id=other.id, role="admin", actor_user_id=None, source="cli")
    roles.revoke_role(db, target_user_id=u.id, role="admin", actor_user_id=other.id, source="manual")
    _run("google", _google(email="boss@x.com", sub="n1"), db, monkeypatch)
    assert roles.has_role(db, u, "admin") is False


def _insert_admin_row(db, **kw):
    """Insert the grant unconditionally so a duplicate hits uq_user_role for real."""
    from datetime import datetime
    user = kw["user"]
    db.add(UserRole(user_id=user.id, role="admin", source="bootstrap", granted_at=datetime.utcnow()))
    db.add(RoleAudit(user_id=user.id, role="admin", action="grant", source="bootstrap"))
    db.flush()
    return True


@pytest.mark.parametrize("returning", [False, True])
def test_bootstrap_failure_does_not_break_login(db, monkeypatch, returning):
    if returning:
        u = User(username="o", email="old@x.com", email_verified=True, oauth_provider="google",
                 oauth_id="r1", is_active=True)
        db.add(u)
        db.commit()
        db.add(UserRole(user_id=u.id, role="admin", source="manual", revoked_at=None))
        db.commit()
        email, sub = "boss@x.com", "r1"
    else:
        email, sub = "boss@x.com", "n1"
    def conflicting(db, **kw):
        _insert_admin_row(db, **kw)
        if not returning:
            _insert_admin_row(db, **kw)  # second insert violates uq_user_role
        return True

    monkeypatch.setattr(auth.roles, "bootstrap_admin_for_login", conflicting)
    r = _run("google", _google(email=email, sub=sub), db, monkeypatch)
    assert r["access_token"]
    assert db.query(AuthSession).count() == 1
    assert db.query(User).filter_by(oauth_id=sub).count() == 1  # identity persisted
    assert db.query(RoleAudit).count() == 0
    assert db.query(UserRole).filter_by(source="bootstrap").count() == 0
    assert db.query(UserRole).filter_by(role="admin").count() == (1 if returning else 0)
    assert db.query(User).count() >= 1  # session still usable


def test_bootstrap_connection_error_does_not_break_login(db, monkeypatch):
    def boom(db, **kw):
        raise OperationalError("SELECT 1", {}, Exception("server closed the connection"))

    monkeypatch.setattr(auth.roles, "bootstrap_admin_for_login", boom)
    r = _run("google", _google(email="boss@x.com", sub="n1"), db, monkeypatch)
    assert r["access_token"] and db.query(AuthSession).count() == 1
    assert _admin_rows(db) == []


def test_callback_unchanged_without_admin_list(db, monkeypatch):
    monkeypatch.setattr(settings, "admin_emails", "")
    r = _run("google", _google(email="boss@x.com"), db, monkeypatch)
    assert set(r) >= {"user_id", "access_token", "email"} and _admin_rows(db) == []


# ---- CLI ---------------------------------------------------------------------

def _cli(tmp_path, *args):
    # Keep credentials out of rewritten assertion expressions and failure reprs.
    url = file_engine(tmp_path).url.render_as_string(hide_password=False)
    return cli.main(["--db-url", url, *args])


def _seed(tmp_path, names):
    engine = file_engine(tmp_path)
    with session_factory(engine)() as s:
        for n in names:
            s.add(User(username=n, email=f"{n}@x.com", oauth_provider="google", oauth_id=n, is_active=True))
        s.commit()
    return engine


def test_cli_grant_revoke_list(tmp_path, capsys):
    engine = _seed(tmp_path, ["ann", "bob"])
    assert _cli(tmp_path, "grant-role", "ann@x.com", "admin") == 0
    assert _cli(tmp_path, "grant-role", "bob", "admin") == 0
    capsys.readouterr()
    assert _cli(tmp_path, "list-admins") == 0
    out = capsys.readouterr().out
    assert "ann" in out and "bob" in out
    assert _cli(tmp_path, "revoke-role", "ann", "admin") == 0
    assert _cli(tmp_path, "grant-role", "nobody", "admin") == 2
    assert _cli(tmp_path, "grant-role", "ann", "root") == 2
    with session_factory(engine)() as s:
        audit = s.query(RoleAudit).order_by(RoleAudit.id).all()
        assert [(a.action, a.source, a.actor_user_id) for a in audit] == [
            ("grant", "cli", None), ("grant", "cli", None), ("revoke", "cli", None)]
    engine.dispose()


def test_cli_refuses_last_admin(tmp_path):
    engine = _seed(tmp_path, ["ann"])
    assert _cli(tmp_path, "grant-role", "ann", "admin") == 0
    assert _cli(tmp_path, "revoke-role", "ann", "admin") == 3
    with session_factory(engine)() as s:
        assert roles.active_admin_count(s) == 1
    engine.dispose()
