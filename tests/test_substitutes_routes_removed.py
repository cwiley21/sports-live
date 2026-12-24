"""SUB-06: the seven ESPN-backed routes with no consumer are gone; shared routes survive."""
import pytest
from fastapi.testclient import TestClient

import main
from src.data import mlb, nba, nfl

REMOVED_TEMPLATES = [
    "/players/{player_id}/gamelog",
    "/nba/players/{player_id}/gamelog",
    "/games/{game_id}/players",
    "/nba/games/{game_id}/players",
    "/games/{game_id}/news",
    "/nba/games/{game_id}/news",
    "/mlb/games/{game_id}/news",
]


@pytest.fixture()
def client():
    return TestClient(main.app, raise_server_exceptions=False)


@pytest.mark.parametrize("path", [
    "/games/1/news", "/games/1/players", "/nba/games/1/news",
    "/nba/games/1/players", "/mlb/games/1/news",
])
def test_removed_paths_not_served(client, path):
    assert client.get(path).status_code in (404, 405)


@pytest.mark.parametrize("path", ["/players/123/gamelog", "/nba/players/123/gamelog"])
def test_legacy_gamelog_not_shadowed(client, path):
    r = client.get(path)
    assert r.status_code != 200
    body = r.text
    assert not ('"labels"' in body and '"games"' in body)


def _paths():
    main.app.openapi_schema = None
    return set(main.app.openapi()["paths"])


def test_openapi_paths_gone():
    paths = _paths()
    for template in REMOVED_TEMPLATES:
        assert template not in paths, template


def test_kept_routes_registered():
    paths = _paths()
    for kept in ("/news", "/nba/news", "/mlb/news", "/players/{sport}/{espn_id}/gamelog"):
        assert kept in paths, kept


def test_readers_removed_roster_kept():
    for mod in (nfl, nba, mlb):
        assert hasattr(mod, "get_team_roster")
        assert hasattr(mod, "get_news")
        assert not hasattr(mod, "get_player_gamelog")
        assert not hasattr(mod, "_normalize_gamelog")
