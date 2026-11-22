"""NBA analytics API (14-13): player Advanced, team page, shots, teams list and pins.

A private FastAPI app includes the router (it is not mounted in main.py by this plan). Data is
seeded with the plan 10/11/12 helpers on the throwaway Postgres database; no network.
"""
import json
from datetime import date

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from src.analytics import registry
from src.api import nba_schemas
from src.models import Player, UserPinnedMetric
from src.nba_analytics import derive
from src.nba_analytics.teams import TEAM_INFO
from tests._nba_api_helpers import (
    BASE, BOS_ESPN, BOS_NBA, HDR, MIA_NBA, NOW, SEASON, SUBJECT, TATUM_NBA, add_league, add_lineup, add_shots,
    all_keys, all_sources, analyst_headers, guest, link_player, make_env, put_value, schema_keys,
    seed_league, seed_player_with_nba_stats, seed_team_games, user_headers,
)

PLAYER = f"{BASE}/players/{SUBJECT}/advanced"
SHOTS = f"{BASE}/players/{SUBJECT}/shots"
TEAM = f"{BASE}/teams/2"  # Celtics


@pytest.fixture
def env(monkeypatch, pg_session):
    client, _ = make_env(monkeypatch, pg_session)
    return pg_session, client


def rows_of(body, group=None):
    return {r["key"]: r for g in body["groups"] if group in (None, g["key"]) for r in g["rows"]}


# ------------------------------------------------------------------ source guard (T-14-52)

def test_source_guard(env):
    db, client = env
    seed_league(db)
    seed_team_games(db)
    for espn in ("205", "204", "206"):
        put_value(db, "ts_pct", "nba_stats", espn, 0.55, 600)
        put_value(db, "ts_pct", "sportradar", espn, 0.9876, 600)
    for team in range(1, 31):
        put_value(db, "team_off_rating", "sportradar", str(team), 987.654, 6800, entity_type="team")
    for headers in (guest(), analyst_headers(db)):
        for url in (PLAYER, TEAM):
            r = client.get(url, headers=headers)
            assert r.status_code == 200, r.text
            assert all_sources(r.json()) <= {"nba_stats", "derived"} and all_sources(r.json())
            assert "sportradar" not in r.text and "0.9876" not in r.text and "987.654" not in r.text
    # the response schema itself cannot carry a Sportradar row
    row = {"key": "k", "label": "l", "group": "g", "unit": "u", "format": "rate", "direction": "d",
           "periods": [], "definition": "d", "source_text": "s", "status": "usable"}
    assert nba_schemas.MetricRow(**row, source="derived").source == "derived"
    with pytest.raises(ValidationError):
        nba_schemas.MetricRow(**row, source="sportradar")


# ------------------------------------------------------------------ season-only blocks

def test_season_only(env):
    db, client = env
    seed_player_with_nba_stats(db)
    season = client.get(PLAYER).json()
    assert [g["key"] for g in season["groups"]] == ["efficiency", "onoff"]
    assert season["season_only_groups"] == []
    assert season["lineups"] and season["shots"]["zones"]
    for window in ("l5", "L10"):
        body = client.get(PLAYER, params={"window": window}).json()
        assert body["window"] == window.lower()
        assert body["season_only_groups"] == ["onoff", "lineups", "shots"]
        assert body["shots"] is None and body["lineups"] == []
        assert [g["key"] for g in body["groups"]] == ["efficiency"]
        assert body["takeaways"]["ts1"] is None
    both = client.get(PLAYER, params={"season_type": "BOTH"}).json()
    assert [g["key"] for g in both["groups"]] == ["efficiency"]  # stored on/off cannot be pooled across types


def test_team_season_only(env):
    db, client = env
    seed_team_games(db)
    add_lineup(db, "T1", 100.0, team=BOS_NBA)
    add_shots(db, "999", "Mid-Range", 5, 5, team=BOS_NBA)
    add_league(db, "Mid-Range", 100, 40)
    body = client.get(TEAM).json()
    assert body["season_only_groups"] == [] and body["lineups"] and body["shots"]["zones"]
    l5 = client.get(TEAM, params={"window": "l5"}).json()
    assert l5["season_only_groups"] == ["lineups", "shots"]
    assert l5["lineups"] == [] and l5["shots"] is None and l5["takeaways"]["ts1"] is None
    assert l5["window"] == "l5" and l5["window_games"] == 5


# ------------------------------------------------------------------ lineups

def test_lineups(env):
    db, client = env
    seed_player_with_nba_stats(db)
    seed_team_games(db)
    for i, minutes in enumerate((200.0, 190.0, 180.0, 170.0, 160.0, 150.0)):
        add_lineup(db, f"B{i}", minutes, team=BOS_NBA, net=float(i))
    add_lineup(db, "SHORT", 19.0, team=BOS_NBA)
    add_lineup(db, "MIA", 500.0, team=MIA_NBA)
    put_value(db, "team_net_rating", "nba_stats", BOS_ESPN, 7.5, None, entity_type="team")
    team = client.get(TEAM).json()["lineups"]
    assert [x["group_id"] for x in team] == ["B0", "B1", "B2", "B3", "B4"]
    assert all(x["minutes"] >= 20 and x["team_net"] == 7.5 for x in team)
    assert set(team[0]) >= {"players", "minutes", "net", "off", "def", "team_net"} and len(team[0]["players"]) == 5
    player = client.get(PLAYER).json()["lineups"]
    assert [x["group_id"] for x in player] == ["P1", "P2"] and len(player) <= 5
    assert all(x["minutes"] >= 20 for x in player)
    # nothing qualifying hides the block
    other = client.get(f"{BASE}/teams/5").json()
    assert other["lineups"] == []


def test_no_qualifying_lineups_gives_empty_list(env):
    db, client = env
    seed_league(db)
    link_player(db, TATUM_NBA, SUBJECT)
    add_lineup(db, "SHORT", 19.9, ids=[TATUM_NBA, "a", "b", "c", "d"])
    assert client.get(PLAYER).json()["lineups"] == []


# ------------------------------------------------------------------ shots

def test_shots_cap(env):
    db, client = env
    seed_league(db)
    link_player(db, TATUM_NBA, SUBJECT)
    add_shots(db, TATUM_NBA, "Mid-Range", 1200, 1300)  # exactly 2,500 attempts
    add_league(db, "Mid-Range", 1000, 400)
    r = client.get(SHOTS)
    assert r.status_code == 200
    body = r.json()
    assert body["espn_id"] == SUBJECT and body["season"] == SEASON and body["count"] == len(body["points"]) == 2500
    assert set(body["points"][0]) == {"x", "y", "made"}
    assert client.get(PLAYER).json()["shots"]["points_available"] is True
    add_shots(db, TATUM_NBA, "Mid-Range", 0, 1, start=5000)  # 2,501st attempt
    over = client.get(SHOTS)
    assert over.status_code == 422 and over.json()["detail"] == "too_many_attempts"
    adv = client.get(PLAYER).json()
    assert adv["shots"]["points_available"] is False and adv["shots"]["zones"]  # zones are still served


def test_shots_endpoint_edges(env):
    db, client = env
    seed_league(db)
    assert client.get(SHOTS).json()["points"] == []  # no link, no points
    assert client.get(f"{BASE}/players/9999/shots").status_code == 404
    assert client.get(SHOTS, params={"season": 2016}).json()["detail"] == "season_out_of_range"
    assert client.get(SHOTS, params={"season_type": "x"}).status_code == 422


# ------------------------------------------------------------------ derived-only mode and takeaways

def test_derived_only(env):
    db, client = env
    seed_league(db)
    body = client.get(PLAYER).json()
    assert [g["key"] for g in body["groups"]] == ["efficiency"]
    assert body["shots"] is None and body["lineups"] == []
    assert body["has_usable_group"] is True and body["attribution"]["nba_stats"] is False
    assert {r["source"] for r in rows_of(body).values()} == {"derived"}
    assert all(r["calc_version"] == derive.CALC_VERSION for r in rows_of(body).values())
    assert body["season_label"] == "2025-26" and body["games_completed"] == 20
    assert body["player"]["position_group"] == "guards" and body["player"]["team"]["abbr"] == "ATL"


def test_player_takeaways(env):
    db, client = env
    seed_player_with_nba_stats(db)
    body = client.get(PLAYER).json()
    t = body["takeaways"]
    assert t["t1"] and "true shooting" in t["t1"] and "guard" in t["t1"]
    assert t["t3"] and t["t3"].startswith("Last 5 games:") and "for the season" in t["t3"]
    assert t["ts1"] == "Best shooting zone: Above the Break 3, 40.0% (+5.0% vs league)."
    assert body["shots"]["status"] == "usable"
    # a non-Season window names its own game count in T1 and T3
    l5 = client.get(PLAYER, params={"window": "l5"}).json()["takeaways"]
    assert l5["t3"].startswith("Last 5 games:") and l5["ts1"] is None
    assert l5["t1"] is None or l5["t1"].endswith("over the last 5 games.")


def test_team_takeaways(env):
    db, client = env
    seed_team_games(db)
    add_shots(db, "999", "Above the Break 3", 40, 60, team=BOS_NBA)
    add_league(db, "Above the Break 3", 1000, 350)
    body = client.get(f"{BASE}/teams/1").json()  # best defense, worst offense in the seeded league
    t = body["takeaways"]
    assert t["t4"] and t["t4"].startswith("Hawks ") and "of 30" in t["t4"]
    assert t["t5"] == "Hawks sit in the strong defense, weak offense corner: 30th on offense, 1st on defense."
    assert body["shots"] is None and t["ts1"] is None  # the shots belong to the Celtics
    celtics = client.get(TEAM).json()
    assert celtics["takeaways"]["ts1"] == "Celtics shoot 40.0% from above the break, +5.0% vs league."
    assert {r["rank_order"] for r in rows_of(celtics).values()} == {"best_first", "highest_first"}
    assert len(celtics["teams"]) == 30 and all(t["source"] == "derived" for t in celtics["teams"])
    assert [g["key"] for g in celtics["roster"]] == ["guards", "forwards", "centers"]


# ------------------------------------------------------------------ validation and 404s

def test_validators_and_ranges(env):
    db, client = env
    seed_league(db)
    seed_team_games(db)
    for url in (PLAYER, TEAM):
        assert client.get(url, params={"season": 2016}).json()["detail"] == "season_out_of_range"
        assert client.get(url, params={"season": date.today().year + 2}).json()["detail"] == "season_out_of_range"
        assert client.get(url, params={"season": 2017}).status_code == 200
        assert client.get(url, params={"season": date.today().year + 1}).status_code == 200
        assert client.get(url, params={"season_type": "reg"}).json()["season_type"] == "REG"
        assert client.get(url, params={"season_type": "post"}).json()["season_type"] == "POST"
        assert client.get(url, params={"season_type": "both"}).json()["season_type"] == "BOTH"
        assert client.get(url, params={"window": "L10"}).json()["window"] == "l10"
        assert client.get(url, params={"season_type": "PLAYOFFS"}).status_code == 422
        assert client.get(url, params={"window": "l7"}).status_code == 422
        assert client.get(url, params={"season": "abc"}).status_code == 422


def test_not_found_cases(env):
    db, client = env
    seed_league(db)
    seed_team_games(db)
    db.add(Player(espn_id="777", sport="nfl", name="NFL Guy"))
    db.flush()
    assert client.get(f"{BASE}/players/777/advanced").json() == {"detail": "not_found"}  # NFL id
    assert client.get(f"{BASE}/players/424242/advanced").status_code == 404
    assert client.get(f"{BASE}/players/abc/advanced").status_code == 422
    assert client.get(f"{BASE}/teams/99").json() == {"detail": "not_found"}  # not one of the 30
    assert client.get(f"{BASE}/teams/31").status_code == 404
    assert client.get(f"{BASE}/teams/1234567").status_code == 422  # path pattern


def test_teams_list(env):
    _, client = env
    r = client.get(f"{BASE}/teams")
    assert r.status_code == 200 and r.headers["cache-control"] == "public, max-age=86400"
    body = r.json()
    assert len(body) == 30 and [t["name"] for t in body] == sorted(t["name"] for t in body)
    assert {t["id"] for t in body} == set(TEAM_INFO)
    assert set(body[0]) == {"id", "abbr", "name", "color", "alternate_color", "logo", "logo_dark"}


# ------------------------------------------------------------------ headers and leaks

def test_headers_vary_and_private_for_analysts(env):
    db, client = env
    seed_league(db)
    seed_team_games(db)
    for url in (PLAYER, TEAM):
        g = client.get(url)
        assert g.headers["vary"] == "Authorization, Cookie" and "cache-control" not in g.headers
        u = client.get(url, headers=user_headers(db))
        assert u.headers["vary"] == "Authorization, Cookie" and "cache-control" not in u.headers
        a = client.get(url, headers=analyst_headers(db))
        assert a.headers["vary"] == "Authorization, Cookie" and a.headers["cache-control"] == "private"


def test_no_internal_fields_leak(env):
    db, client = env
    seed_player_with_nba_stats(db)
    seed_team_games(db)
    add_lineup(db, "T1", 100.0, team=BOS_NBA)  # the helper already seeded Celtics shots and league zones
    allowed = schema_keys() | {"t1", "t3", "t4", "t5", "ts1"}  # the takeaways dict keys are data, not fields
    assert "def" in allowed and "def_" not in allowed
    for url in (PLAYER, TEAM, SHOTS, f"{BASE}/teams"):
        body = client.get(url).json()
        assert all_keys(body) <= allowed, sorted(all_keys(body) - allowed)
        assert not all_keys(body) & {"player_id", "id_internal", "entity_key", "gsis_id", "version",
                                     "available_at", "fetched_at", "provider_key", "nba_player_id"}


# ------------------------------------------------------------------ pins

def put(client, keys, headers=None, scope="player", **extra):
    return client.put(f"{BASE}/pins", headers=headers or {}, json={"scope": scope, "metric_keys": keys, **extra})


def test_guest_pins(env):
    _, client = env
    r = client.get(f"{BASE}/pins", params={"scope": "player"})
    assert r.status_code == 200 and r.json() == {"metric_keys": []}
    assert client.get(f"{BASE}/pins", params={"scope": "team"}).json() == {"metric_keys": []}
    assert put(client, ["ts_pct"]).status_code == 401


def test_put_replaces_and_get_keeps_order(env):
    db, client = env
    h = user_headers(db)
    assert put(client, ["usage_pct", "ts_pct"], h).json() == {"metric_keys": ["usage_pct", "ts_pct"]}
    assert put(client, ["efg_pct", "ts_pct", "tov_rate"], h).json() == {"metric_keys": ["efg_pct", "ts_pct", "tov_rate"]}
    got = client.get(f"{BASE}/pins", params={"scope": "player"}, headers=h)
    assert got.json() == {"metric_keys": ["efg_pct", "ts_pct", "tov_rate"]}
    assert client.get(f"{BASE}/pins", params={"scope": "team"}, headers=h).json() == {"metric_keys": []}
    assert put(client, ["team_net_rating", "pace"], h, scope="team").json() == {"metric_keys": ["team_net_rating", "pace"]}
    assert client.get(f"{BASE}/pins", params={"scope": "player"}, headers=h).json()["metric_keys"][0] == "efg_pct"
    assert put(client, [], h).json() == {"metric_keys": []}


def test_pin_validation_codes(env):
    db, client = env
    h = user_headers(db)

    def detail(keys, scope="player"):
        r = put(client, keys, h, scope=scope)
        assert r.status_code == 422, r.text
        return r.json()["detail"]

    assert detail(["ts_pct", "ts_pct"]) == "duplicate_metric_key"
    assert detail(["no_such_metric"]) == "unknown_metric_key"
    assert detail(["team_net_rating"]) == "metric_scope_mismatch"
    assert detail(["ts_pct"], scope="team") == "metric_scope_mismatch"
    assert detail(["onoff_diff"]) == "unknown_metric_key"  # a real key the page cannot pin
    nba_keys = sorted(m.key for m in registry.all_metrics() if "nba" in m.sports)
    assert detail(["ts_pct", "efg_pct", "usage_pct", "ast_rate", "tov_rate", "a", "b", "c", "d"]) == "too_many_pins"
    assert nba_keys  # the registry the service validates against is not empty
    assert put(client, ["ts_pct"], h, scope="league").status_code == 422
    assert put(client, ["ts_pct"], h, sport="nfl").status_code == 422
    assert client.get(f"{BASE}/pins", params={"scope": "league"}).status_code == 422
    assert client.get(f"{BASE}/pins", params={"sport": "nfl"}).status_code == 422


def test_pins_are_isolated_from_nfl_and_other_users(env):
    db, client = env
    ha, hb = user_headers(db, "ann"), user_headers(db, "bob")
    ann = db.execute(select(UserPinnedMetric.user_id)).first()
    assert ann is None
    put(client, ["ts_pct"], ha)
    put(client, ["efg_pct"], hb)
    assert client.get(f"{BASE}/pins", params={"scope": "player"}, headers=ha).json()["metric_keys"] == ["ts_pct"]
    assert client.get(f"{BASE}/pins", params={"scope": "player"}, headers=hb).json()["metric_keys"] == ["efg_pct"]
    # an NFL pin of the same user is neither returned nor deleted by a NBA replace
    user_id = db.execute(select(UserPinnedMetric.user_id).where(UserPinnedMetric.metric_key == "ts_pct")).scalar_one()
    db.add(UserPinnedMetric(user_id=user_id, sport="nfl", scope="player", metric_key="cpoe", position=0))
    db.commit()
    assert put(client, ["usage_pct"], ha).json() == {"metric_keys": ["usage_pct"]}
    assert db.execute(select(UserPinnedMetric.metric_key).where(
        UserPinnedMetric.user_id == user_id, UserPinnedMetric.sport == "nfl")).scalars().all() == ["cpoe"]
    # a body user id is ignored
    assert put(client, ["ts_pct"], hb, user_id=user_id).status_code == 200
    assert client.get(f"{BASE}/pins", params={"scope": "player"}, headers=ha).json()["metric_keys"] == ["usage_pct"]


def test_pinned_keys_lead_the_tiles(env):
    db, client = env
    seed_league(db)
    h = user_headers(db)
    base = client.get(PLAYER, headers=h).json()
    assert base["pinned_keys"] == [] and base["tile_keys"][0] == "ts_pct"
    put(client, ["tov_rate", "usage_pct"], h)
    body = client.get(PLAYER, headers=h).json()
    assert body["pinned_keys"] == ["tov_rate", "usage_pct"] and body["tile_keys"][:2] == ["tov_rate", "usage_pct"]
    assert client.get(PLAYER).json()["pinned_keys"] == []  # a guest sees no pins


def test_router_is_mounted_in_main():
    """Plan 14-14 mounts the router in main.py (this replaces the 14-13 'not mounted yet' check)."""
    import main
    assert any(p.startswith("/analytics/nba") for p in main.app.openapi()["paths"])


def test_responses_are_plain_json(env):
    db, client = env
    seed_player_with_nba_stats(db)
    json.loads(client.get(PLAYER).text)
