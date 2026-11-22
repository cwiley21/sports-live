"""Role store service: matrix, require_role, atomic last-admin guard."""
import re
import threading
from pathlib import Path

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from src.config import settings
from src.core import roles
from src.core.database import get_db
from src.core.roles import RoleError
from src.models import RoleAudit, User, UserRole
from tests._auth_helpers import make_session_token
from tests._pgdb import file_engine, session_factory


@pytest.fixture
def db(pg_db_engine):
    engine = pg_db_engine
    s = sessionmaker(bind=engine, expire_on_commit=False)()
    yield s
    s.close()


@pytest.fixture(autouse=True)
def no_bypass(monkeypatch):
    monkeypatch.setattr(settings, "auth_dev_bypass", False)


def mk(db, name, active=True, provider="google"):
    u = User(username=name, email=f"{name}@x.com", email_verified=True, oauth_provider=provider,
             oauth_id=name, is_active=active)
    db.add(u)
    db.commit()
    return u


def test_effective_roles_matrix(db):
    u = mk(db, "u")
    assert roles.effective_roles(db, u) == []
    roles.grant_role(db, target_user_id=u.id, role="analyst", actor_user_id=None, source="cli")
    assert roles.effective_roles(db, u) == ["analyst"]
    roles.grant_role(db, target_user_id=u.id, role="admin", actor_user_id=None, source="cli")
    assert roles.effective_roles(db, u) == ["admin", "analyst"]
    assert roles.has_role(db, u, "analyst") and roles.has_role(db, u, "admin")
    roles.revoke_role(db, target_user_id=u.id, role="analyst", actor_user_id=None, source="cli")
    assert roles.effective_roles(db, u) == ["admin", "analyst"]  # implied
    u.is_active = False
    assert roles.effective_roles(db, u) == []


def test_admin_implies_analyst(db):
    u = mk(db, "a")
    roles.grant_role(db, target_user_id=u.id, role="admin", actor_user_id=None, source="cli")
    assert roles.has_role(db, u, "analyst")
    v = mk(db, "b")
    roles.grant_role(db, target_user_id=v.id, role="analyst", actor_user_id=None, source="cli")
    assert not roles.has_role(db, v, "admin")


def test_require_role_status_codes(db):
    app = FastAPI()
    app.dependency_overrides[get_db] = lambda: db

    @app.get("/an")
    def an(user=Depends(roles.require_role("analyst"))):
        return {"id": user.id}

    @app.get("/ad")
    def ad(user=Depends(roles.require_role("admin"))):
        return {"id": user.id}

    client = TestClient(app)
    assert client.get("/an").status_code == 401
    plain = mk(db, "plain")
    h = {"Authorization": "Bearer " + make_session_token(db, plain)}
    r = client.get("/an", headers=h)
    assert r.status_code == 403 and r.json() == {"detail": "forbidden"}
    ana = mk(db, "ana")
    roles.grant_role(db, target_user_id=ana.id, role="analyst", actor_user_id=None, source="cli")
    ha = {"Authorization": "Bearer " + make_session_token(db, ana)}
    assert client.get("/an", headers=ha).status_code == 200
    assert client.get("/ad", headers=ha).status_code == 403
    adm = mk(db, "adm")
    roles.grant_role(db, target_user_id=adm.id, role="admin", actor_user_id=None, source="cli")
    hd = {"Authorization": "Bearer " + make_session_token(db, adm)}
    assert client.get("/an", headers=hd).status_code == 200
    assert client.get("/ad", headers=hd).status_code == 200


def test_no_role_in_token(db):
    import jwt
    u = mk(db, "t")
    roles.grant_role(db, target_user_id=u.id, role="admin", actor_user_id=None, source="cli")
    claims = jwt.decode(make_session_token(db, u), settings.jwt_secret_key,
                        algorithms=[settings.jwt_algorithm])
    assert "roles" not in claims and "role" not in claims


def test_grant_errors_and_regrant(db):
    u = mk(db, "u")
    with pytest.raises(RoleError) as e:
        roles.grant_role(db, target_user_id=u.id, role="root", actor_user_id=None, source="cli")
    assert e.value.code == "invalid_role"
    with pytest.raises(RoleError) as e:
        roles.grant_role(db, target_user_id=999, role="admin", actor_user_id=None, source="cli")
    assert e.value.code == "not_found"
    off = mk(db, "off", active=False)
    with pytest.raises(RoleError) as e:
        roles.grant_role(db, target_user_id=off.id, role="admin", actor_user_id=None, source="cli")
    assert e.value.code == "inactive_user"
    roles.grant_role(db, target_user_id=u.id, role="analyst", actor_user_id=None, source="manual")
    roles.revoke_role(db, target_user_id=u.id, role="analyst", actor_user_id=None, source="manual")
    roles.grant_role(db, target_user_id=u.id, role="analyst", actor_user_id=None, source="manual")
    rows = db.query(UserRole).filter_by(user_id=u.id).all()
    assert len(rows) == 1 and rows[0].revoked_at is None
    assert [a.action for a in roles.list_changes(db)] == ["grant", "revoke", "grant"]


def test_last_admin_and_audit(db):
    a, b = mk(db, "a"), mk(db, "b")
    for u in (a, b):
        roles.grant_role(db, target_user_id=u.id, role="admin", actor_user_id=None, source="cli")
    roles.revoke_role(db, target_user_id=a.id, role="admin", actor_user_id=b.id, source="manual")
    assert roles.active_admin_count(db) == 1
    with pytest.raises(RoleError) as e:
        roles.revoke_role(db, target_user_id=b.id, role="admin", actor_user_id=b.id, source="manual")
    assert e.value.code == "last_admin"
    n = db.query(RoleAudit).count()
    # not held: no-op without audit
    roles.revoke_role(db, target_user_id=a.id, role="admin", actor_user_id=b.id, source="manual")
    roles.revoke_role(db, target_user_id=a.id, role="analyst", actor_user_id=b.id, source="manual")
    assert db.query(RoleAudit).count() == n
    last = roles.list_changes(db, limit=1)[0]
    assert (last.action, last.user_id, last.actor_user_id) == ("revoke", a.id, b.id)


def test_inactive_admin_not_counted(db):
    a, b = mk(db, "a"), mk(db, "b")
    for u in (a, b):
        roles.grant_role(db, target_user_id=u.id, role="admin", actor_user_id=None, source="cli")
    b.is_active = False
    db.commit()
    assert roles.active_admin_count(db) == 1
    with pytest.raises(RoleError):
        roles.revoke_role(db, target_user_id=a.id, role="admin", actor_user_id=None, source="cli")
    # the inactive admin itself may be revoked
    roles.revoke_role(db, target_user_id=b.id, role="admin", actor_user_id=None, source="cli")


def test_dev_user_counts_only_with_bypass(db, monkeypatch):
    d = mk(db, "dev_user", provider="dev")
    assert roles.effective_roles(db, d) == []
    monkeypatch.setattr(settings, "auth_dev_bypass", True)
    monkeypatch.setattr(settings, "environment", "development")
    assert roles.effective_roles(db, d) == ["admin", "analyst"]
    assert db.query(UserRole).count() == 0  # never stored


def test_dev_user_not_in_admin_count(db):
    d = mk(db, "dev_user", provider="dev")
    a = mk(db, "a")
    db.add(UserRole(user_id=d.id, role="admin", source="cli"))
    db.commit()
    roles.grant_role(db, target_user_id=a.id, role="admin", actor_user_id=None, source="cli")
    assert roles.active_admin_count(db) == 1
    with pytest.raises(RoleError):
        roles.revoke_role(db, target_user_id=a.id, role="admin", actor_user_id=None, source="cli")


def test_last_admin_race_two_connections(tmp_path):
    engine = file_engine(tmp_path)
    factory = session_factory(engine)
    with factory() as s:
        ids = [mk(s, "a").id, mk(s, "b").id]
        for i in ids:
            roles.grant_role(s, target_user_id=i, role="admin", actor_user_id=None, source="cli")
    results = []
    barrier = threading.Barrier(2)

    def worker(target, other):
        with factory() as s:
            barrier.wait()
            try:
                roles.revoke_role(s, target_user_id=target, role="admin", actor_user_id=other,
                                  source="manual")
                results.append("ok")
            except RoleError as e:
                results.append(e.code)

    ts = [threading.Thread(target=worker, args=(ids[0], ids[1])),
          threading.Thread(target=worker, args=(ids[1], ids[0]))]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(results) == ["last_admin", "ok"]
    with factory() as s:
        assert roles.active_admin_count(s) == 1


def test_no_fstring_sql_and_no_token_use():
    src = Path(roles.__file__).read_text(encoding="utf-8")
    assert not re.search(r"text\(f", src)
    assert "create_access_token" not in src


def test_revoke_binds_now_as_sqlalchemy_datetime(db, monkeypatch):
    """LO-04: revoked_at is written in SQLAlchemy's format, even with zero microseconds."""
    from datetime import datetime
    from sqlalchemy import text
    monkeypatch.setattr(roles, "_now", lambda now=None: datetime(2026, 11, 10, 12, 0, 0))
    a, b = mk(db, "ra"), mk(db, "rb")
    for u in (a, b):
        roles.grant_role(db, target_user_id=u.id, role="admin", actor_user_id=None, source="cli")
    roles.grant_role(db, target_user_id=a.id, role="analyst", actor_user_id=None, source="cli")
    roles.revoke_role(db, target_user_id=a.id, role="analyst", actor_user_id=None, source="cli")
    roles.revoke_role(db, target_user_id=a.id, role="admin", actor_user_id=b.id, source="manual")
    raw = db.execute(text("SELECT revoked_at FROM user_roles WHERE user_id = :u"), {"u": a.id}).scalars().all()
    assert raw == [datetime(2026, 11, 10, 12, 0)] * 2
