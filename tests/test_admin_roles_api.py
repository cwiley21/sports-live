"""Admin roles API (11-20 Task 1)."""
import pytest
from fastapi.testclient import TestClient

import main
from src.config import settings
from src.core.roles import grant_role
from src.models import RoleAudit, User, UserRole
from tests._admin_helpers import HDR, add_user, bearer, make_engine_session, override_db


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    _, Session = make_engine_session()
    db = Session()
    users = {"admin": add_user(db, "boss", ["admin"]), "plain": add_user(db, "pat")}
    get_db = override_db(main.app, Session)
    yield db, users, TestClient(main.app), {**HDR, **bearer(db, users["admin"])}
    main.app.dependency_overrides.pop(get_db, None)
    db.close()


def test_finder_exact_match_only(env):
    db, users, client, h = env
    r = client.get("/admin/roles/users", params={"query": " PAT@example.com "}, headers=h)
    got = r.json()["users"]
    assert len(got) == 1 and got[0]["username"] == "pat" and got[0]["roles"] == []
    assert client.get("/admin/roles/users", params={"query": "BOSS"}, headers=h).json()["users"][0]["is_self"]
    assert client.get("/admin/roles/users", params={"query": "pa"}, headers=h).json() == {"users": []}
    for bad in ("", "  ", "x" * 255):
        r = client.get("/admin/roles/users", params={"query": bad}, headers=h)
        assert r.status_code == 422 and r.json()["error"] == "invalid_query"


def test_grant_and_revoke_roundtrip(env):
    db, users, client, h = env
    pid = users["plain"].id
    r = client.post("/admin/roles/grant", json={"user_id": pid, "role": "admin"}, headers=h)
    assert r.status_code == 200
    u = r.json()["user"]
    assert [x["role"] for x in u["roles"]] == ["admin"]
    assert u["roles"][0]["source"] == "manual" and u["roles"][0]["set_by_username"] == "boss"
    again = client.post("/admin/roles/grant", json={"user_id": pid, "role": "admin"}, headers=h)
    assert again.status_code == 200
    assert db.query(UserRole).filter_by(user_id=pid, role="admin").count() == 1
    feed = client.get("/admin/roles", headers=h).json()
    assert feed["active_admin_count"] == 2
    assert feed["changes"][0] == {**feed["changes"][0], "change": "granted_admin",
                                  "user_username": "pat", "actor_username": "boss", "source": "manual"}
    r = client.post("/admin/roles/revoke", json={"user_id": pid, "role": "admin"}, headers=h)
    assert r.status_code == 200 and r.json()["user"]["roles"] == []
    assert client.get("/admin/roles", headers=h).json()["changes"][0]["change"] == "removed_admin"
    noop = client.post("/admin/roles/revoke", json={"user_id": pid, "role": "analyst"}, headers=h)
    assert noop.status_code == 200
    assert client.post("/admin/roles/grant", json={"user_id": pid, "role": "root"}, headers=h).status_code == 422


def test_last_admin_409(env):
    db, users, client, h = env
    r = client.post("/admin/roles/revoke", json={"user_id": users["admin"].id, "role": "admin"}, headers=h)
    assert r.status_code == 409 and r.json()["error"] == "last_admin"
    me = client.get("/admin/roles/users", params={"query": "boss"}, headers=h).json()["users"][0]
    assert me["is_last_active_admin"] is True
    assert client.get("/admin/roles", headers=h).json()["active_admin_count"] == 1


def test_inactive_user_409(env):
    db, users, client, h = env
    gone = add_user(db, "gone", active=False)
    r = client.post("/admin/roles/grant", json={"user_id": gone.id, "role": "admin"}, headers=h)
    assert r.status_code == 409 and r.json()["error"] == "inactive_user"
    r = client.post("/admin/roles/grant", json={"user_id": 9999, "role": "admin"}, headers=h)
    assert r.status_code == 404 and r.json()["error"] == "not_found"


def test_changes_feed_limit_50(env):
    db, users, client, h = env
    for i in range(60):
        db.add(RoleAudit(user_id=users["plain"].id, role="analyst", action="grant", source="cli"))
    db.commit()
    feed = client.get("/admin/roles", headers=h).json()
    assert len(feed["changes"]) == 50
    assert feed["changes"][0]["actor_username"] is None and feed["changes"][0]["source"] == "cli"


def test_non_admin_403(env):
    db, users, client, _ = env
    h = {**HDR, **bearer(db, users["plain"])}
    assert client.get("/admin/roles", headers=h).status_code == 403
    r = client.post("/admin/roles/grant", json={"user_id": users["plain"].id, "role": "admin"}, headers=h)
    assert r.status_code == 403
    assert client.post("/admin/roles/grant", json={}).status_code == 401
