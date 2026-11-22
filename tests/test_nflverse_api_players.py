"""Player Advanced API (12-14 Task 1): enums, headers, safe shape, pins, DB-only."""
import pytest

from src.api import nfl_players
from src.models import ProviderIdLink, ProviderJob, UserPinnedMetric
from tests._admin_helpers import add_user, bearer
from tests._nfl_api_helpers import all_keys, make_env
from tests.test_nflverse_player_queries import league

URL = "/analytics/nfl/players/5003/advanced"
TOP = {"espn_id", "player", "seasons", "season", "season_type", "window", "windows", "games_completed",
       "groups", "tile_keys", "pinned_keys", "form", "takeaways", "season_only_note",
       "has_usable_group", "attribution", "volume_takeaway"}


@pytest.fixture
def env(monkeypatch):
    db, client, _ = make_env(monkeypatch, nfl_players.router, clock_modules=(nfl_players,))
    league(db)
    db.add(ProviderIdLink(provider="nflverse", sport="nfl", entity_type="player", provider_key="Q3",
                          internal_key="espn:5003", status="auto", match_rule="crosswalk_id"))
    db.commit()
    yield db, client
    db.close()


def test_contract_shape(env):
    _, client = env
    r = client.get(URL, params={"season": 2025})
    assert r.status_code == 200
    body = r.json()
    assert set(body) == TOP and body["season_type"] == "REG" and body["window"] == "season"
    assert body["espn_id"] == "5003" and body["has_usable_group"] is True
    row = next(x for g in body["groups"] for x in g["rows"] if x["key"] == "epa_per_dropback")
    assert {"status", "definition", "cohort_text", "source_text", "coverage_text", "rank", "rank_of",
            "peer_avg_pct", "league_avg_pct", "below_floor", "source_as_of"} <= set(row)
    assert {"id", "title", "rows"} == set(body["groups"][0])
    assert {"id", "text", "accessible"} <= set(body["windows"][0])
    assert body["form"]["points"] and {"date", "opp_abbr", "value", "n"} <= set(body["form"]["points"][0])


def test_enums_and_bounds(env):
    _, client = env
    for st in ("BOTH", "post", "Reg"):
        assert client.get(URL, params={"season_type": st}).status_code == 200
    assert client.get(URL, params={"season_type": "XYZ"}).status_code == 422
    assert client.get(URL, params={"window": "l7"}).status_code == 422
    assert client.get(URL, params={"season": "abc"}).status_code == 422
    assert client.get(URL, params={"season": 2015}).status_code == 422
    assert client.get(URL, params={"season": 2200}).status_code == 422
    assert client.get(URL, params={"season": 2099}).status_code == 422
    assert client.get("/analytics/nfl/players/abc/advanced").status_code == 422
    assert client.get(URL, params={"window": "L5", "season": 2025}).json()["window"] == "l5"


def test_headers(env):
    db, client = env
    r = client.get(URL)
    assert r.headers["vary"] == "Authorization, Cookie" and "cache-control" not in r.headers
    analyst = add_user(db, "ana", ["analyst"])
    r = client.get(URL, headers=bearer(db, analyst))
    assert r.headers["cache-control"] == "private" and r.headers["vary"] == "Authorization, Cookie"


def test_unlinked_and_unknown_ids_are_empty_not_errors(env):
    _, client = env
    for pid in ("7777", "123456789012"):
        r = client.get(f"/analytics/nfl/players/{pid}/advanced")
        assert r.status_code == 200
        body = r.json()
        assert body["has_usable_group"] is False and body["groups"] == [] and body["tile_keys"] == []


def test_no_raw_fields_anywhere(env):
    _, client = env
    keys = all_keys(client.get(URL, params={"season": 2025}).json())
    assert not keys & {"n_blitzers", "ftn_play_id", "play_id", "n_pass_rushers", "gsis_id", "last_error"}
    assert not any("ftn" in k.lower() and k != "ftn" for k in keys)


def test_pinned_keys_lead_tiles_for_user_only(env):
    db, client = env
    guest = client.get(URL, params={"season": 2025}).json()
    assert guest["pinned_keys"] == []
    user = add_user(db, "ann")
    db.add(UserPinnedMetric(user_id=user.id, sport="nfl", scope="player", metric_key="adot", position=0))
    db.add(UserPinnedMetric(user_id=user.id, sport="nfl", scope="player", metric_key="cpoe", position=1))
    db.commit()
    mine = client.get(URL, params={"season": 2025}, headers=bearer(db, user)).json()
    assert mine["pinned_keys"] == ["adot", "cpoe"] and mine["tile_keys"][:2] == ["adot", "cpoe"]
    other = add_user(db, "bob")
    assert client.get(URL, headers=bearer(db, other)).json()["pinned_keys"] == []


def test_db_only_no_job_rows(env):
    db, client = env
    before = db.query(ProviderJob).count()
    assert client.get(URL, params={"season": 2025}).status_code == 200
    assert db.query(ProviderJob).count() == before == 0


def test_usable_rows_carry_source_as_of(env):
    _, client = env
    body = client.get(URL, params={"season": 2025}).json()
    usable = [r for g in body["groups"] for r in g["rows"] if r["status"] == "usable" and r["value"] is not None]
    assert usable
    for r in usable:
        assert r["source_as_of"] and r["source_as_of"][:4] == "2026"
        if r["peer_avg"] is not None:
            assert r["peer_avg_pct"] is not None
    assert body["attribution"]["source_as_of"] and body["attribution"]["ftn"] is False
