"""Public coverage-pass-rush endpoints: contract, cache headers, 404/422 matrix, aggregate-only keys."""
import pytest

from src.api import nfl_players, nfl_spatial, nfl_teams
from src.models import ProviderIdLink
from tests._nfl_api_helpers import all_keys, make_env
from tests.test_nfl_spatial_coverage import seed_coverage
from tests.test_nflverse_team_queries import ESPN

A, B = "DAL", "PHI"
TOP_KEYS = {"subject", "season", "requested_season", "fell_back", "scope", "season_range", "season_type",
            "seasons", "coverage_seasons", "last_coverage_season", "last_completed_season", "labels_charted",
            "available", "coverages", "unlabelled_dropbacks", "total", "league_total", "source_note",
            "charting", "attribution"}
COV_KEYS = {"key", "label", "not_charted", "charted_dropbacks", "man_zone", "man_dropbacks", "zone_dropbacks",
            "dropbacks", "usage_share", "buckets", "league_buckets"}
BUCKET_KEYS = {"key", "label", "dropbacks", "attempts", "completions", "sacks", "interceptions", "epa_sum",
               "epa_per_dropback"}
BANNED = {"play_id", "game_id", "nflverse_game_id", "route", "was_pressure", "n_pass_rushers", "n_blitzers",
          "gsis_id"}
TEAM = f"/analytics/nfl/teams/{ESPN[B]}/coverage-pass-rush"
QB = "/analytics/nfl/players/1001/coverage-pass-rush"


@pytest.fixture
def env(monkeypatch):
    db, client, _ = make_env(monkeypatch, nfl_teams.router, nfl_players.router, nfl_spatial.router)
    seed_coverage(db, A, B)
    for gsis, espn in (("Q1", "1001"), ("Q3", "1003")):
        db.add(ProviderIdLink(provider="nflverse", sport="nfl", entity_type="player", provider_key=gsis,
                              internal_key=f"espn:{espn}", status="auto", match_rule="crosswalk_id"))
    db.commit()
    yield db, client
    db.close()


def test_team_defense_contract_and_headers(env):
    _, client = env
    r = client.get(TEAM, params={"season": 2022})
    assert r.status_code == 200
    assert r.headers["Cache-Control"] == "public, max-age=300" and "set-cookie" not in r.headers
    body = r.json()
    assert set(body) == TOP_KEYS and body["subject"] == {"kind": "defense", "key": B}
    assert body["coverages"]
    for c in body["coverages"]:
        assert set(c) == COV_KEYS
        assert all(set(b) == BUCKET_KEYS for b in c["buckets"] + c["league_buckets"])


def test_offense_and_qb(env):
    _, client = env
    assert client.get(TEAM, params={"side": "offense", "season": 2022}).json()["subject"]["kind"] == "offense"
    body = client.get(QB, params={"season": 2022}).json()
    assert body["subject"] == {"kind": "qb", "key": "1001"}
    assert body["total"]["dropbacks"] == 11 and "dropbacks" in body["league_total"]


def test_scope_and_validation(env):
    _, client = env
    body = client.get(TEAM, params={"scope": "total", "season": 2017}).json()
    assert body["scope"] == "total" and body["season_range"] == {"from": 2018, "to": 2025}
    for params in ({"scope": "bogus"}, {"season": 2015}, {"season": 2101}):
        assert client.get(TEAM, params=params).status_code == 422
    assert client.get("/analytics/nfl/teams/abc/coverage-pass-rush").status_code == 422
    r = client.get("/analytics/nfl/teams/99999/coverage-pass-rush")
    assert r.status_code == 404 and r.json() == {"detail": "not_found"}
    assert client.get("/analytics/nfl/players/9999/coverage-pass-rush").status_code == 404
    assert client.get("/analytics/nfl/players/1002/coverage-pass-rush").status_code == 404


def test_fallback_and_uncharted(env):
    _, client = env
    body = client.get(TEAM, params={"season": 2026}).json()
    assert body["fell_back"] is True and body["season"] == body["last_coverage_season"] == 2025
    body = client.get(TEAM, params={"season": 2017}).json()
    assert body["labels_charted"] is False and body["available"] is False and body["coverages"] == []


def test_no_raw_keys(env):
    _, client = env
    for url, params in ((TEAM, {"season": 2022}), (TEAM, {"scope": "total"}), (QB, {"season": 2022})):
        assert not all_keys(client.get(url, params=params).json()) & BANNED
