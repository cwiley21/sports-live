"""Team page, outlook and admin import report API (12-15)."""
from datetime import datetime

import pytest

from src.api import nfl_players, nfl_teams
from src.models import Game, NflverseAsset, ProviderJob, UserPinnedMetric
from src.nflverse import identity
from src.nflverse.teams import TEAM_INFO
from tests._admin_helpers import HDR, add_user, bearer
from tests._nfl_api_helpers import all_keys, make_env
from tests.test_nflverse_team_queries import (
    CODES, ESPN, assets as team_assets, person, pgames, seed as team_seed,
)

TEAM = CODES[10]
TEAM_URL = f"/analytics/nfl/teams/{ESPN[TEAM]}"
INFO_KEYS = {"id", "abbr", "name", "color", "alternate_color", "logo", "logo_dark"}
RAW = {"n_blitzers", "ftn_play_id", "n_pass_rushers", "play_id", "is_play_action", "last_error"}


@pytest.fixture
def env(monkeypatch):
    db, client, _ = make_env(monkeypatch, nfl_teams.router, clock_modules=(nfl_players, nfl_teams))
    team_seed(db)
    team_assets(db)
    for gsis, espn, pos in (("QA", "1001", "QB"), ("QB2", "1002", "QB")):
        person(db, gsis, pos, espn)
        pgames(db, gsis, "dropback", 8, 10 if gsis == "QA" else 20, 0.1)
    db.add(Game(espn_id="9001", sport="nfl", season=2025, state="pre", completed=False,
                away_team_id=ESPN[CODES[20]], away_team_abbr=CODES[20],
                home_team_id=ESPN[CODES[17]], home_team_abbr=CODES[17]))
    db.commit()
    yield db, client
    db.close()


def test_team_page_contract_and_404(env):
    _, client = env
    r = client.get(TEAM_URL, params={"season": 2025})
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"team", "season", "seasons", "season_type", "window", "windows", "games_completed",
                         "tile_keys", "pinned_keys", "rows", "teams", "roster", "takeaways",
                         "season_only_note", "has_usable_data", "attribution", "tendencies"}
    assert set(body["rows"]) == {"offense", "defense", "charting"} and len(body["teams"]) == 32
    assert body["season_type"] == "REG" and body["window"] == "season" and set(body["takeaways"]) == {"t4", "t5"}
    assert [g["key"] for g in body["roster"]] == ["QB", "RB", "REC"]
    assert [x["name"] for x in body["roster"][0]["rows"]] == ["Name QB2", "Name QA"]
    miss = client.get("/analytics/nfl/teams/99999")
    assert miss.status_code == 404 and miss.json() == {"detail": "not_found"}


def test_param_validation(env):
    _, client = env
    for params in ({"season_type": "XYZ"}, {"window": "l7"}, {"season": "abc"}, {"season": 2015},
                   {"season": 2200}):
        assert client.get(TEAM_URL, params=params).status_code == 422
    assert client.get("/analytics/nfl/teams/abc").status_code == 422
    assert client.get("/analytics/nfl/teams/1234567").status_code == 422
    for st in ("both", "POST", "reg"):
        assert client.get(TEAM_URL, params={"season_type": st}).status_code == 200
    assert client.get("/analytics/nfl/games/9001/outlook", params={"window": "l7"}).status_code == 422


def test_blitz_row_attribution_and_no_raw_fields(env):
    db, client = env
    body = client.get(TEAM_URL, params={"season": 2025}).json()
    blitz = next(r for r in body["rows"]["charting"] if r["key"] == "team_def_blitz_rate")
    assert "FTN Data via nflverse" in blitz["source_text"] and body["attribution"]["ftn"] is True
    assert not all_keys(body) & RAW
    team_seed(db, season=2021, blitz=False)
    team_assets(db, season=2021, ftn=False)
    db.commit()
    old = client.get(TEAM_URL, params={"season": 2021}).json()
    assert old["rows"]["charting"] == [] and old["attribution"]["ftn"] is False


def test_outlook_visible_and_hidden_cases(env):
    db, client = env
    o = client.get("/analytics/nfl/games/9001/outlook").json()["outlook"]
    assert {"tiles", "tape", "verdict", "t6", "away", "home", "game_id"} <= set(o)
    assert len(o["tiles"]) == 4 and len(o["tape"]) == 2 and o["t6"]
    assert set(o["away"]) == INFO_KEYS and set(o["home"]) == INFO_KEYS
    assert o["away"]["abbr"] == CODES[20] and o["home"]["abbr"] == CODES[17]
    assert all(set(t["team"]) == INFO_KEYS for t in o["tiles"])
    db.add(Game(espn_id="9002", sport="nfl", season=2025, state="post", completed=True,
                away_team_id=ESPN[CODES[1]], home_team_id=ESPN[CODES[2]]))
    db.add(Game(espn_id="9003", sport="nfl", season=2025, state="in", completed=False,
                away_team_id=ESPN[CODES[1]], home_team_id=ESPN[CODES[2]]))
    db.add(Game(espn_id="9004", sport="nfl", season=2026, state="pre", completed=False,  # Week 1: no games
                away_team_id=ESPN[CODES[1]], home_team_id=ESPN[CODES[2]]))
    db.commit()
    for gid in ("9002", "9003", "9004", "424242"):
        r = client.get(f"/analytics/nfl/games/{gid}/outlook")
        assert r.status_code == 200 and r.json() == {"outlook": None}


def test_headers_and_db_only(env):
    db, client = env
    for url in (TEAM_URL, "/analytics/nfl/games/9001/outlook"):
        assert client.get(url).headers["vary"] == "Authorization, Cookie"
    analyst = add_user(db, "ana", ["analyst"])
    assert client.get(TEAM_URL, headers=bearer(db, analyst)).headers["cache-control"] == "private"
    assert db.query(ProviderJob).count() == 0


def test_team_and_player_objects_have_exact_fields(env):
    _, client = env
    body = client.get(TEAM_URL, params={"season": 2025}).json()
    assert set(body["team"]) == INFO_KEYS and body["team"] == TEAM_INFO[ESPN[TEAM]]
    assert all(set(t["team"]) == INFO_KEYS for t in body["teams"])
    row = body["roster"][0]["rows"][0]
    assert {"espn_id", "name", "position", "headshot", "n"} <= set(row)


def test_pinned_team_metrics_lead_pages_for_users_only(env):
    db, client = env
    user = add_user(db, "ann")
    db.add(UserPinnedMetric(user_id=user.id, sport="nfl", scope="team",
                            metric_key="team_def_epa_per_play_allowed", position=0))
    db.commit()
    h = bearer(db, user)
    mine = client.get(TEAM_URL, params={"season": 2025}, headers=h).json()
    assert mine["pinned_keys"] == ["team_def_epa_per_play_allowed"]
    assert mine["tile_keys"][0] == "team_def_epa_per_play_allowed"
    assert client.get(TEAM_URL, params={"season": 2025}).json()["pinned_keys"] == []
    o = client.get("/analytics/nfl/games/9001/outlook", headers=h).json()["outlook"]
    assert o["tiles"][0]["key"] == "team_def_epa_per_play_allowed" and o["pinned_keys"] == mine["pinned_keys"]
    guest = client.get("/analytics/nfl/games/9001/outlook").json()["outlook"]
    assert guest["tiles"][0]["key"] == "team_off_epa_per_play"


# ------------------------------------------------------------------ admin report
REPORT = "/analytics/nfl/admin/import-report"


def test_report_requires_admin(env, monkeypatch):
    db, client = env
    assert client.get(REPORT).status_code == 401
    plain = bearer(db, add_user(db, "plain"))
    analyst = bearer(db, add_user(db, "ana2", ["analyst"]))
    assert client.get(REPORT, headers=plain).status_code == 403
    assert client.get(REPORT, headers=analyst).status_code == 403


def test_report_content_has_no_error_text_or_urls(env):
    db, client = env
    ref = db.get(NflverseAsset, ("ref", "all"))
    ref.upstream_seen_at = datetime(2026, 1, 9)
    ref.report_json = '{"note": "secret https://x.example/a.csv Traceback"}'
    rep = identity.IdentityReport()
    rep.bump("player", "linked")
    rep.bump("player", "quarantined")
    rep.bump("player", "outside_app_history")
    identity.persist_report(db, rep)
    db.commit()
    admin = add_user(db, "boss", ["admin"])
    r = client.get(REPORT, headers={**HDR, **bearer(db, admin)})
    assert r.status_code == 200
    body = r.json()
    names = {(a["dataset"], a["partition"]) for a in body["assets"]}
    assert ("pbp", "2025") in names and ("ref", "all") in names
    one = next(a for a in body["assets"] if a["dataset"] == "ref")
    assert set(one) == {"dataset", "partition", "state", "row_count", "generation", "activated_at",
                        "upstream_seen_at"} and one["upstream_seen_at"].startswith("2026-01-09")
    assert body["identity"]["player"] == {"linked": 1, "quarantined": 1, "outside_app_history": 1,
                                          **{k: 0 for k in body["identity"]["player"]
                                             if k not in ("linked", "quarantined", "outside_app_history")}}
    text = r.text.lower()
    assert "http" not in text and "traceback" not in text and "secret" not in text


def test_team_list_for_search(env):
    _, client = env
    r = client.get("/analytics/nfl/teams")
    assert r.status_code == 200
    body = r.json()
    assert len(body) == 32 and all(set(t) == INFO_KEYS for t in body)
    assert [t["name"] for t in body] == sorted(t["name"] for t in body)
    assert {t["id"] for t in body} == set(TEAM_INFO)
    assert "max-age" in r.headers["cache-control"]
    # the list route must not shadow the team page route
    assert client.get(TEAM_URL, params={"season": 2025}).status_code == 200
