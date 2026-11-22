"""Server-side roles on the lab routes (D-23, T-15-46): analyst reads, admin (with the CSRF header) writes."""
import pytest
from sqlalchemy import select

from src.config import settings
from src.models import ModelPublication, ModelVersion
from tests._admin_helpers import HDR, add_user, bearer
from tests.lab._live_helpers import done_backtest, good_rows, published_version, synthetic_graded

MATCHUP = "nfl_gw_matchup_perf"


@pytest.fixture
def env(lab_db, lab_client, monkeypatch):
    monkeypatch.setattr(settings, "auth_dev_bypass", False)   # no implicit dev identity: anonymous means 401
    users = {"plain": add_user(lab_db, "plain_u"), "analyst": add_user(lab_db, "analyst_u", ["analyst"]),
             "admin": add_user(lab_db, "admin_u", ["admin"])}
    auth = {name: bearer(lab_db, user) for name, user in users.items()}
    return lab_db, lab_client, users, auth


def test_list_route_statuses(env):
    db, client, users, auth = env
    assert client.get("/lab/model-versions").status_code == 401
    r = client.get("/lab/model-versions", headers=auth["plain"])
    assert r.status_code == 403 and r.json()["error"] == "forbidden" and r.json()["code"] == "HTTP_403"
    for name in ("analyst", "admin"):
        r = client.get("/lab/model-versions", headers=auth[name])
        assert r.status_code == 200
        assert r.headers["cache-control"] == "private" and "Authorization" in r.headers["vary"]
        assert set(r.json()) == {"versions", "gate_settings", "live_writer", "registry"}
        assert r.json()["gate_settings"] == {"min_predictions": 50, "require_ci": True}


def _write_routes(version_id=1):
    return [f"/lab/models/{MATCHUP}/freeze", f"/lab/model-versions/{version_id}/publish",
            f"/lab/model-versions/{version_id}/retire"]


def test_anonymous_plain_and_analyst_cannot_write(env):
    db, client, users, auth = env
    for path in _write_routes():
        assert client.post(path, headers=HDR).status_code == 401
        for name in ("plain", "analyst"):
            r = client.post(path, headers={**auth[name], **HDR})
            assert r.status_code == 403 and r.json()["error"] == "forbidden" and r.json()["code"] == "HTTP_403", (path, name)
    assert db.execute(select(ModelVersion)).first() is None


def test_admin_without_the_csrf_header_is_refused_and_writes_nothing(env):
    db, client, users, auth = env
    for path in _write_routes():
        r = client.post(path, headers=auth["admin"])
        assert r.status_code == 403 and r.json()["error"] == "csrf_header_required"
        assert client.post(path, headers={**auth["admin"], "X-Requested-With": "other"}).status_code == 403
    assert db.execute(select(ModelVersion)).first() is None


def test_admin_freeze_publish_and_retire_record_the_actor(env, monkeypatch):
    db, client, users, auth = env
    admin = {**auth["admin"], **HDR}
    done_backtest(db, MATCHUP)
    r = client.post(f"/lab/models/{MATCHUP}/freeze", headers=admin)
    assert r.status_code == 200
    body = r.json()
    actor = f"user:{users['admin'].id}"
    assert body["model_key"] == MATCHUP and body["version"] == 1 and body["created_by"] == actor
    vid = body["id"]

    monkeypatch.setattr(settings, "lab_provisional_enabled", False)              # the strict Phase 15 gate first
    r = client.post(f"/lab/model-versions/{vid}/publish", headers=admin)         # no graded rows yet
    assert r.status_code == 409
    detail = r.json()["error"]       # the app wraps every HTTPException as {"error": detail, "code": ...}
    assert detail["error"] == "gate_not_met" and detail["gate"]["ok"] is False and detail["gate"]["n_graded"] == 0
    assert "Traceback" not in r.text

    synthetic_graded(db, vid, good_rows())
    r = client.post(f"/lab/model-versions/{vid}/publish", headers=admin)
    assert r.status_code == 200 and r.json()["published_by"] == actor and r.json()["gate"]["ok"] is True
    assert r.json()["mode"] == "live"
    assert client.post(f"/lab/model-versions/{vid}/publish", headers=admin).status_code == 409   # already published

    listed = client.get("/lab/model-versions", headers=auth["analyst"]).json()["versions"]
    assert listed[0]["id"] == vid and listed[0]["published"]["published_by"] == actor
    assert listed[0]["published"]["mode"] == "live" and listed[0]["published"]["record_mode"] == "live"
    assert listed[0]["track"]["n"] == 50 and listed[0]["gate"]["ok"] is True and listed[0]["gate"]["mode"] == "live"

    r = client.post(f"/lab/model-versions/{vid}/retire", headers=admin)
    assert r.status_code == 200 and r.json()["retired_by"] == actor and r.json()["retired_at"]
    assert r.json()["retire_reason"] == "manual"
    assert client.post(f"/lab/model-versions/{vid}/retire", headers=admin).status_code == 409
    db.expire_all()
    pub = db.execute(select(ModelPublication)).scalar_one()
    assert pub.published_by == actor and pub.retired_by == actor and pub.retired_at is not None


def test_unknown_keys_ids_and_malformed_paths(env):
    db, client, users, auth = env
    admin = {**auth["admin"], **HDR}
    assert client.post("/lab/models/not_a_model/freeze", headers=admin).status_code == 404
    assert client.post("/lab/models/NOT%20VALID;/freeze", headers=admin).status_code in (404, 422)
    assert client.post("/lab/models/x" + "a" * 80 + "/freeze", headers=admin).status_code == 422
    assert client.post("/lab/model-versions/abc/publish", headers=admin).status_code == 422
    assert client.post("/lab/model-versions/0/publish", headers=admin).status_code == 422
    assert client.post("/lab/model-versions/999999/publish", headers=admin).status_code == 404
    assert client.post("/lab/model-versions/999999/retire", headers=admin).status_code == 404
    # the role check still comes first: an anonymous caller learns nothing about which keys exist
    assert client.post("/lab/models/not_a_model/freeze", headers=HDR).status_code == 401


def test_the_roles_are_read_from_the_database_not_the_token(env):
    """Revoking the admin role takes effect on the next request even with the same token."""
    from src.core.roles import revoke_role
    db, client, users, auth = env
    other = add_user(db, "second_admin", ["admin"])                    # revoking the last admin is refused
    admin = {**auth["admin"], **HDR}
    assert client.post(f"/lab/models/{MATCHUP}/freeze", headers=admin).status_code == 200
    revoke_role(db, target_user_id=users["admin"].id, role="admin", actor_user_id=other.id, source="manual")
    assert client.post(f"/lab/models/{MATCHUP}/freeze", headers=admin).status_code == 403


def test_published_version_fixture_is_consistent_with_the_routes(env):
    """A version published by the service shows as published in the analyst list."""
    db, client, users, auth = env
    vid = published_version(db, "nfl_gw_blended")
    row = client.get("/lab/model-versions", headers=auth["analyst"]).json()["versions"][0]
    assert row["id"] == vid and row["published"] is not None and row["variant"] == "blended"


def test_admin_can_publish_provisionally_and_the_response_says_so(env):
    db, client, users, auth = env
    admin = {**auth["admin"], **HDR}
    done_backtest(db, MATCHUP)
    vid = client.post(f"/lab/models/{MATCHUP}/freeze", headers=admin).json()["id"]
    synthetic_graded(db, vid, good_rows(3))
    r = client.post(f"/lab/model-versions/{vid}/publish", headers=admin)
    assert r.status_code == 200 and r.json()["mode"] == "provisional" and r.json()["gate"]["mode"] == "provisional"
    listed = client.get("/lab/model-versions", headers=auth["analyst"]).json()["versions"]
    assert listed[0]["published"]["mode"] == "provisional" and listed[0]["published"]["record_mode"] == "provisional"
    # the refusals are unchanged for the provisional path
    other = client.post(f"/lab/model-versions/{vid}/publish", headers=auth["analyst"])
    assert other.status_code == 403
    assert client.post(f"/lab/model-versions/{vid}/publish", headers=auth["admin"]).status_code == 403   # no CSRF


# ---- plan 15.1-18: the runs routes ---------------------------------------------------------------------

_SPEC = {"sport": "nfl", "target": "home_win", "variant": "performance", "features": ["elo_diff"],
         "first_test_season": 2024, "model_type": "logistic"}


def test_runs_write_route_roles_and_csrf(env):
    from src.models import LabRun
    db, client, users, auth = env
    body = {"spec": _SPEC}
    assert client.post("/lab/runs", json=body, headers=HDR).status_code == 401                      # anonymous
    r = client.post("/lab/runs", json=body, headers={**auth["plain"], **HDR})
    assert r.status_code == 403 and r.json()["error"] == "forbidden"                                # plain user
    for name in ("analyst", "admin"):
        r = client.post("/lab/runs", json=body, headers=auth[name])                                 # no CSRF header
        assert r.status_code == 403 and r.json()["error"] == "csrf_header_required"
        assert client.post("/lab/runs", json=body, headers={**auth[name], "X-Requested-With": "x"}).status_code == 403
    assert db.execute(select(LabRun)).first() is None
    assert client.post("/lab/runs", json=body, headers={**auth["analyst"], **HDR}).status_code == 201
    assert client.post("/lab/runs", json=body, headers={**auth["admin"], **HDR}).status_code == 201


def test_runs_read_routes_roles(env):
    db, client, users, auth = env
    for path in ("/lab/runs", "/lab/runs/1", "/lab/catalog?sport=nfl&target=home_win&variant=performance"):
        assert client.get(path).status_code == 401
        assert client.get(path, headers=auth["plain"]).status_code == 403
