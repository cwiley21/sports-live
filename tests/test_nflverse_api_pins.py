"""Pinned NFL metrics API (12-14 Task 2): per-user, ordered, validated, CSRF-guarded."""
import pytest

from src.api import nfl_pins
from src.config import settings
from src.models import UserPinnedMetric
from tests._admin_helpers import add_user, bearer
from tests._nfl_api_helpers import make_env

HDR = {"X-Requested-With": "nfl-live"}


@pytest.fixture
def env(monkeypatch):
    db, client, app = make_env(monkeypatch, nfl_pins.router)
    yield db, client
    db.close()


def put(client, keys, headers=None, sport="nfl", scope="player"):
    return client.put("/analytics/nfl/pins", headers=headers or {},
                      json={"sport": sport, "scope": scope, "metric_keys": keys})


def test_guest_get_empty_and_put_401(env):
    _, client = env
    r = client.get("/analytics/nfl/pins", params={"sport": "nfl", "scope": "player"})
    assert r.status_code == 200 and r.json() == {"metric_keys": []}
    assert put(client, ["cpoe"]).status_code == 401


def test_put_replaces_and_get_keeps_order(env):
    db, client = env
    h = bearer(db, add_user(db, "ann"))
    assert put(client, ["cpoe", "adot", "epa_per_dropback"], h).json() == {
        "metric_keys": ["cpoe", "adot", "epa_per_dropback"]}
    assert put(client, ["adot", "cpoe"], h).json() == {"metric_keys": ["adot", "cpoe"]}
    got = client.get("/analytics/nfl/pins", params={"sport": "nfl", "scope": "player"}, headers=h)
    assert got.json() == {"metric_keys": ["adot", "cpoe"]}
    assert put(client, [], h).json() == {"metric_keys": []}


def test_validation_limits_and_scope(env):
    db, client = env
    h = bearer(db, add_user(db, "ann"))
    many = ["epa_per_dropback", "success_rate_dropback", "cpoe", "adot", "epa_per_rush",
            "success_rate_rush", "epa_per_target", "success_rate_target", "target_share"]
    assert nfl_pins.MAX_PINS == 8
    assert put(client, many, h).status_code == 422
    assert put(client, many[:8], h).status_code == 200
    assert put(client, ["cpoe", "cpoe"], h).status_code == 422
    assert put(client, ["no_such_metric"], h).status_code == 422
    assert put(client, ["team_off_epa_per_play"], h).status_code == 422  # team metric, player scope
    assert put(client, ["cpoe"], h, scope="team").status_code == 422
    assert put(client, ["team_off_epa_per_play"], h, scope="team").status_code == 200
    assert put(client, ["cpoe"], h, scope="league").status_code == 422


def test_users_are_isolated(env):
    db, client = env
    ha, hb = bearer(db, add_user(db, "ann")), bearer(db, add_user(db, "bob"))
    put(client, ["cpoe", "adot"], ha)
    put(client, ["epa_per_rush"], hb)
    params = {"sport": "nfl", "scope": "player"}
    assert client.get("/analytics/nfl/pins", params=params, headers=ha).json()["metric_keys"] == ["cpoe", "adot"]
    assert client.get("/analytics/nfl/pins", params=params, headers=hb).json()["metric_keys"] == ["epa_per_rush"]
    # a body user id is ignored (no such field)
    r = client.put("/analytics/nfl/pins", headers=hb,
                   json={"sport": "nfl", "scope": "player", "metric_keys": ["cpoe"], "user_id": 1})
    assert r.status_code == 200
    assert client.get("/analytics/nfl/pins", params=params, headers=ha).json()["metric_keys"] == ["cpoe", "adot"]


def test_sport_other_than_nfl_is_422(env):
    db, client = env
    h = bearer(db, add_user(db, "ann"))
    assert put(client, ["cpoe"], h, sport="nba").status_code == 422
    assert client.get("/analytics/nfl/pins", params={"sport": "nba", "scope": "player"}).status_code == 422


def test_put_is_idempotent(env):
    db, client = env
    user = add_user(db, "ann")
    h = bearer(db, user)
    first = put(client, ["cpoe", "adot"], h)
    second = put(client, ["cpoe", "adot"], h)
    assert first.status_code == second.status_code == 200 and first.json() == second.json()
    rows = db.query(UserPinnedMetric).filter_by(user_id=user.id).order_by(UserPinnedMetric.position).all()
    assert [(r.metric_key, r.position) for r in rows] == [("cpoe", 0), ("adot", 1)]


def test_cookie_write_from_foreign_origin_is_blocked(env):
    db, client = env
    user = add_user(db, "ann")
    token = bearer(db, user)["Authorization"].split()[1]
    client.cookies.set(settings.auth_cookie_name, token)
    body = {"sport": "nfl", "scope": "player", "metric_keys": ["cpoe"]}
    bad = client.put("/analytics/nfl/pins", json=body, headers={"Origin": "https://evil.example"})
    assert bad.status_code == 403 and bad.json()["code"] == "CSRF"
    good = client.put("/analytics/nfl/pins", json=body, headers={"Origin": settings.get_cors_origins()[0]})
    assert good.status_code == 200
