from tests._pgdb import pg_engine
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

import main
from src.core.database import get_db
from src.data import espn_parse as ep
from src.models import PlayerProp
from tests.test_player_queries import seed

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture()
def client():
    eng = pg_engine()

    Session = sessionmaker(bind=eng)
    s = Session()
    seed(s)
    for name, pid in (("Luka Dončić", "x1"), ("Nobody Known", "x2")):
        s.add(PlayerProp(game_id="G1", sport="nba", player_id=pid, player_name=name,
                         team="T1", stat_type="points", line=20.5))
    s.commit()
    s.close()

    def override():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    main.app.dependency_overrides[get_db] = override
    yield TestClient(main.app)
    main.app.dependency_overrides.pop(get_db, None)


def test_search_accent_insensitive_and_not_shadowed(client):
    r = client.get("/players/search", params={"q": "doncic"})
    assert r.status_code == 200
    hits = r.json()
    assert hits and hits[0]["espn_id"] == "1" and hits[0]["name"] == "Luka Dončić"
    assert set(hits[0]) == {"espn_id", "sport", "name", "position_abbr", "current_team_abbr", "headshot_url"}
    assert client.get("/players/search", params={"q": "d"}).json() == []
    assert client.get("/players/search").json() == []


def test_profile_ok_and_404(client):
    r = client.get("/players/nba/1")
    assert r.status_code == 200
    body = r.json()
    assert body["name"] == "Luka Dončić" and body["status"]["injury_status"] == "Questionable"
    assert body["default_season"] == 2025 or body["default_season"] is not None
    assert body["stat_strip"]["games"] > 0
    assert client.get("/players/nba/doesnotexist").status_code == 404


def test_invalid_sport_rejected(client):
    assert client.get("/players/xyz/1").status_code in (404, 422)
    assert client.get("/players/xyz/1/seasons").status_code in (404, 422)
    assert client.get("/players/search", params={"q": "luka", "sport": "xyz"}).status_code == 422


def test_gamelog_newest_first(client):
    r = client.get("/players/nba/1/gamelog", params={"season": 2025})
    assert r.status_code == 200
    rows = r.json()
    dates = [x["date"] for x in rows]
    assert dates == sorted(dates, reverse=True) and len(rows) >= 8
    assert client.get("/players/nba/zzz/gamelog", params={"season": 2025}).status_code == 404


def test_seasons_rounded(client):
    r = client.get("/players/nba/1/seasons")
    assert r.status_code == 200
    rows = r.json()
    assert rows[0]["season"] > rows[-1]["season"]
    for row in rows:
        for v in row["averages"].values():
            assert v is None or round(v, 1) == v


def test_splits(client):
    r = client.get("/players/nba/1/splits", params={"season": 2025})
    assert r.status_code == 200
    body = r.json()
    for k in ("overall", "last_5", "last_10", "home", "away", "preseason", "regular", "playoffs"):
        assert k in body
    assert body["last_5"]["games"] == 5
    assert body["scope"] == "season"
    assert client.get("/players/nba/1/splits").json()["scope"] == "career"


def test_vs_opponent(client):
    r = client.get("/players/nba/1/vs/2", params={"season": 2025})
    assert r.status_code == 200
    body = r.json()
    assert body["opponent_team_id"] == "2" and body["games"] > 0 and body["game_log"]
    assert any(o["team_id"] == "2" for o in body["available_opponents"])


def test_team_vs_team(client):
    r = client.get("/teams/nba/1/vs/2", params={"season": 2025, "limit": 5})
    assert r.status_code == 200
    body = r.json()
    assert body["games"] and len(body["games"]) <= 5
    assert set(body["averages"]) == {"team", "opponent"}
    assert client.get("/teams/xyz/1/vs/2").status_code in (404, 422)


def test_legacy_gamelog_route_not_shadowed(client, monkeypatch):
    called = {}

    async def fake(player_id, limit=5):
        called["id"] = player_id
        return {"playerId": player_id, "player": "Legacy", "labels": [], "games": [], "lastUpdated": "x"}

    monkeypatch.setattr(main.data, "get_player_gamelog", fake)
    r = client.get("/players/123/gamelog")
    assert called.get("id") == "123", r.text
    assert r.status_code == 200 and r.json()["player"] == "Legacy"


def test_boxscore_athletes_have_id():
    for fx in ("espn_nfl_summary_final.json", "espn_nba_summary_final.json"):
        data = json.loads((FIX / fx).read_text(encoding="utf-8"))
        teams = ep.parse_boxscore_categories(data)
        ath = teams[0]["categories"][0]["athletes"][0]
        assert ath["id"] and isinstance(ath["id"], str)
        assert main.BoxAthlete(**ath).id == ath["id"]


def test_props_player_espn_id(client):
    r = client.get("/nba/games/G1/props")
    assert r.status_code == 200
    by = {p["player_name"]: p["player_espn_id"] for p in r.json()}
    assert by["Luka Dončić"] == "1"
    assert by["Nobody Known"] is None
    r2 = client.get("/nba/props")
    assert {p["player_name"]: p["player_espn_id"] for p in r2.json()}["Luka Dončić"] == "1"


# ---- player news (ESPN fantasy feed) ----
NEWS_PAYLOAD = {
    "feed": [
        {"headline": "Older", "description": "d1", "published": "2026-11-08T10:00:00Z",
         "images": [], "links": {"mobile": {"href": "http://m.espn.go.com/s?id=1"}}},
        {"headline": "Newer", "story": "story text", "published": "2026-11-09T10:00:00Z",
         "images": [{"url": "http://img/x.png"}], "links": {"web": {"href": "http://espn.com/a"}}},
    ]
}


def test_parse_player_news_shape_and_order():
    from src.data.player_news import parse_player_news

    arts = parse_player_news(NEWS_PAYLOAD)
    assert [a["headline"] for a in arts] == ["Newer", "Older"]
    assert arts[0]["link"] == "http://espn.com/a" and arts[0]["image"] == "http://img/x.png"
    assert arts[0]["description"] == "story text"
    assert arts[1]["link"].startswith("http://m.espn") and arts[1]["image"] is None
    assert parse_player_news({}) == []


def test_player_news_route(client, monkeypatch):
    async def fake(sport, espn_id):
        from src.data.player_news import parse_player_news
        return {"articles": parse_player_news(NEWS_PAYLOAD), "lastUpdated": "now"}

    monkeypatch.setattr("src.data.player_news.get_player_news", fake)
    r = client.get("/players/nba/1/news")
    assert r.status_code == 200
    assert r.json()["articles"][0]["headline"] == "Newer"
    assert client.get("/players/nba/doesnotexist/news").status_code == 404


def test_player_news_upstream_failure_returns_empty(monkeypatch):
    import asyncio
    from src.data import player_news as pn

    pn._cache = pn.FreshOrStaleCache(ttl_seconds=60, maxsize=8)

    async def boom(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(pn, "retry_with_backoff", boom)
    res = asyncio.run(pn.get_player_news("nba", "999"))
    assert res["articles"] == []
