"""TestClient tests for the MLB read routes and the sport data-source registry."""
from tests._pgdb import pg_engine

import asyncio
import copy
import json
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

import main
import src.data.mlb as mlb
from src.core.database import get_db
from src.core.resilience import CircuitBreaker, FreshOrStaleCache
from src.models import GameOdds, Player, PlayerProp

FIX = Path(__file__).parent / "fixtures" / "mlb"


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


class _Resp:
    def __init__(self, data):
        self._d = data

    def raise_for_status(self):
        return None

    def json(self):
        return self._d


class _Client:
    def __init__(self, payload):
        self._p = payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, *a, **k):
        return _Resp(copy.deepcopy(self._p))


def parse(monkeypatch, fn_name, fixture, *args, **kwargs):
    """Run a real src.data.mlb parser against a fixture, offline."""
    with monkeypatch.context() as m:
        m.setattr(mlb, "espn_circuit_breaker", CircuitBreaker("espn_routes", 50, 60))
        for name in ("_scoreboard_cache", "_live_summary_cache", "_pregame_summary_cache"):
            m.setattr(mlb, name, FreshOrStaleCache(ttl_seconds=60))
        payload = load(fixture)
        m.setattr(mlb.httpx, "AsyncClient", lambda **kw: _Client(payload))
        return asyncio.run(getattr(mlb, fn_name)(*args, **kwargs))


@pytest.fixture(autouse=True)
def clear_caches():
    for c in (main.mlb_scoreboard_cache, main.mlb_game_cache, main.mlb_news_cache):
        c.clear()
    yield
    for c in (main.mlb_scoreboard_cache, main.mlb_game_cache, main.mlb_news_cache):
        c.clear()


@pytest.fixture
def session_factory():
    engine = pg_engine()

    return sessionmaker(bind=engine)


@pytest.fixture
def client(session_factory):
    def override_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    main.app.dependency_overrides[get_db] = override_db
    try:
        yield TestClient(main.app)
    finally:
        main.app.dependency_overrides.pop(get_db, None)


def _patch_scoreboard(monkeypatch, fixture):
    sb = parse(monkeypatch, "get_scoreboard", fixture)

    async def fake():
        return copy.deepcopy(sb)

    monkeypatch.setattr(main.mlb_data, "get_scoreboard", fake)
    return sb


def _patch_summary(monkeypatch, fixture):
    s = parse(monkeypatch, "get_game_summary", fixture, "401694912")

    async def fake(game_id, **kw):
        return copy.deepcopy(s)

    monkeypatch.setattr(main.mlb_data, "get_game_summary", fake)
    return s


# ---------- read routes ----------

def test_games_includes_season_type_and_club_flag(client, monkeypatch):
    _patch_scoreboard(monkeypatch, "scoreboard_day.json")
    r = client.get("/mlb/games")
    assert r.status_code == 200
    games = r.json()["games"]
    assert games
    for g in games:
        assert "seasonType" in g and g["seasonType"] is not None
        assert "isClubGame" in g


def test_games_all_star_not_club(client, monkeypatch):
    sb = parse(monkeypatch, "get_scoreboard", "scoreboard_day.json")
    sb["games"][0]["isClubGame"] = False

    async def fake():
        return sb

    monkeypatch.setattr(main.mlb_data, "get_scoreboard", fake)
    games = client.get("/mlb/games").json()["games"]
    assert games[0]["isClubGame"] is False
    assert games[1]["isClubGame"] is True


def test_games_doubleheader(client, monkeypatch):
    _patch_scoreboard(monkeypatch, "scoreboard_doubleheader.json")
    games = client.get("/mlb/games").json()["games"]
    assert len(games) == 2
    assert games[0]["id"] != games[1]["id"]


def test_live_filters_is_live(client, monkeypatch):
    sb = parse(monkeypatch, "get_scoreboard", "scoreboard_day.json")
    sb["games"][0]["isLive"] = True
    for g in sb["games"][1:]:
        g["isLive"] = False

    async def fake():
        return sb

    monkeypatch.setattr(main.mlb_data, "get_scoreboard", fake)
    r = client.get("/mlb/games/live")
    assert r.status_code == 200
    assert [g["id"] for g in r.json()["games"]] == [sb["games"][0]["id"]]


def test_game_detail_extras(client, monkeypatch):
    _patch_summary(monkeypatch, "summary_final_extras.json")
    r = client.get("/mlb/games/401694912")
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["homeTeam"]["linescores"]) > 9 or len(body["awayTeam"]["linescores"]) > 9
    assert "seasonType" in body


def test_game_detail_spring_season_type(client, monkeypatch):
    _patch_summary(monkeypatch, "summary_final_spring.json")
    r = client.get("/mlb/games/401694912")
    assert r.status_code == 200, r.text
    assert r.json()["seasonType"] == 1


def test_plays_and_boxscore(client, monkeypatch):
    plays = parse(monkeypatch, "get_plays", "summary_final_regular.json", "g", limit=5, offset=2)
    box = parse(monkeypatch, "get_boxscore", "summary_final_regular.json", "g")

    async def fake_plays(game_id, limit=50, offset=0):
        return plays

    async def fake_box(game_id):
        return box

    monkeypatch.setattr(main.mlb_data, "get_plays", fake_plays)
    monkeypatch.setattr(main.mlb_data, "get_boxscore", fake_box)
    r = client.get("/mlb/games/401694912/plays?limit=5&offset=2")
    assert r.status_code == 200, r.text
    assert len(r.json()["plays"]) == 5
    r = client.get("/mlb/games/401694912/boxscore")
    assert r.status_code == 200, r.text
    assert r.json()["homeTeam"]["categories"]


def test_news_routes(client, monkeypatch):
    news = {"articles": [{"headline": "Cubs win", "description": "x", "published": "t", "link": "http://x", "image": None}], "lastUpdated": "t"}

    async def fake_news(team_filter=None):
        return news

    monkeypatch.setattr(main.mlb_data, "get_news", fake_news)
    r = client.get("/mlb/news")
    assert r.status_code == 200
    assert "max-age" in r.headers["cache-control"]


def test_bad_game_id_rejected(client):
    assert client.get("/mlb/games/not-an-id!").status_code in (400, 404, 422)


def test_scoreboard_stream_sport_validation(client):
    assert client.get("/stream/scoreboard?sport=xyz").status_code == 422
    route = [r for r in main.app.routes if getattr(r, "path", "") == "/stream/scoreboard"][0]
    pattern = route.dependant.query_params[0].field_info.metadata[0].pattern
    assert "mlb" in pattern


def test_odds_cache_header_no_cache(client, monkeypatch):
    async def fake(game_id, sport, **kw):
        return {"home_ml_odds": -120}

    monkeypatch.setattr(main.odds_data, "fetch_espn_game_odds", fake)
    r = client.get("/mlb/games/123/odds")
    assert r.status_code == 200
    assert r.headers["cache-control"].startswith("no-cache")


# ---------- odds / props refresh ----------

def test_odds_refresh_uses_start_time_and_stores_as_returned(client, monkeypatch, session_factory):
    sb = _patch_scoreboard(monkeypatch, "scoreboard_doubleheader.json")
    game = sb["games"][1]
    summary = {
        "id": game["id"],
        "homeTeam": game["homeTeam"],
        "awayTeam": game["awayTeam"],
        "startTime": game["startTime"],
    }

    async def fake_summary(game_id, **kw):
        return summary

    monkeypatch.setattr(main.mlb_data, "get_game_summary", fake_summary)
    calls = []
    payloads = [{"spread": 1.5, "total": 8.5, "home_ml_odds": -110}, {"spread": 2.5, "total": 9.0}]

    async def fake_odds(home, away, sport, **kw):
        calls.append(kw)
        return payloads[len(calls) - 1]

    monkeypatch.setattr(main.odds_data, "fetch_game_odds", fake_odds)
    r = client.post(f"/mlb/games/{game['id']}/odds/refresh")
    assert r.status_code == 200, r.text
    assert calls[0]["start_time"] == game["startTime"]
    assert r.json()["spread"] == 1.5
    r = client.post(f"/mlb/games/{game['id']}/odds/refresh")
    assert r.json()["spread"] == 2.5
    assert r.json()["total"] == 9.0
    db = session_factory()
    assert db.query(GameOdds).filter(GameOdds.game_id == game["id"]).count() == 1


def test_bulk_props_refresh_doubleheader_not_collapsed(client, monkeypatch, session_factory):
    sb = _patch_scoreboard(monkeypatch, "scoreboard_doubleheader.json")
    g1, g2 = sb["games"]
    home, away = g1["homeTeam"]["name"], g1["awayTeam"]["name"]
    assert g1["startTime"] != g2["startTime"]

    def item(event_id, commence, player):
        return {
            "event_id": event_id, "home_team": home, "away_team": away,
            "commence_time": commence, "player_name": player, "player_id": player,
            # Stored prop teams are abbreviations, not matchup display names.
            "team": g1["homeTeam"]["abbreviation"], "stat_type": "batter_hits", "line": 0.5, "source": "x",
        }

    async def fake_all(sport):
        return [item("e1", g1["startTime"], "Player One"), item("e2", g2["startTime"], "Player Two")]

    monkeypatch.setattr(main.odds_data, "fetch_all_player_props", fake_all)

    db = session_factory()
    db.add(Player(espn_id="777", sport="mlb", name="Player One", search_name="player one"))
    db.commit()
    db.close()

    r = client.post("/mlb/props/refresh")
    assert r.status_code == 200, r.text
    db = session_factory()
    rows = {p.player_name: p for p in db.query(PlayerProp).all()}
    assert rows["Player One"].game_id == g1["id"]
    assert rows["Player Two"].game_id == g2["id"]
    assert all(p.sport == "mlb" for p in rows.values())

    r = client.get(f"/mlb/games/{g1['id']}/props")
    assert r.status_code == 200
    body = r.json()
    assert len(body) == 1 and body[0]["player_espn_id"] == "777"
    assert client.get(f"/mlb/games/{g2['id']}/props").json()[0]["player_espn_id"] is None
    assert len(client.get("/mlb/props").json()) == 2


# ---------- registry ----------

def test_registry():
    assert main._source_for("nba") is main.nba_data
    assert main._source_for("mlb") is main.mlb_data
    assert main._source_for("nfl") is main.data
    with pytest.raises(HTTPException) as exc:
        main._source_for("hockey")
    assert exc.value.status_code == 400
