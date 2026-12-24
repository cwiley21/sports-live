"""Plan 30-14: NFL props refresh, snapshot fetcher and SGP leg age come from our data, no ESPN."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

import main
import src.core.database as core_db
from src.models import NflverseGame, PlayerProp, Prediction

from tests.test_mlb_picks import _mlb_game, _sgp_body, env  # noqa: F401


@pytest.fixture
def pe(env, monkeypatch):
    client, Session, games = env
    calls = []

    async def poison_summary(game_id, **kw):
        calls.append(("summary", game_id))
        return games.get(("nfl", game_id))

    async def poison_espn_odds(*a, **k):
        calls.append(("espn_odds",))
        return None

    monkeypatch.setattr(main.data, "get_game_summary", poison_summary)
    monkeypatch.setattr(main.odds_data, "fetch_espn_game_odds", poison_espn_odds)
    monkeypatch.setattr(core_db, "SessionLocal", Session)
    monkeypatch.setattr(main.settings, "odds_api_key", "test-key", raising=False)
    return client, Session, games, calls


def _seed(Session, espn, kickoff=True):
    db = Session()
    db.add(NflverseGame(
        game_id=f"nflv-{espn}", season=2026, season_type="REG", week=1,
        gameday=datetime(2026, 9, 12), home_team="KC", away_team="BAL", espn=espn,
        kickoff_utc=(datetime.now(timezone.utc) + timedelta(hours=3)) if kickoff else None))
    db.commit()
    db.close()


def _props_recorder(monkeypatch, payload):
    seen = []

    async def fake(home, away, sport, **kw):
        seen.append((home, away, sport, kw))
        return payload

    monkeypatch.setattr(main.odds_data, "fetch_player_props", fake)
    return seen


ITEMS = [{"player_name": "Pat M", "team": "KC", "stat_type": "player_pass_yds", "line": 275.5, "price": -110}]


def test_props_refresh_nfl_names_from_nflverse(pe, monkeypatch):
    client, Session, games, calls = pe
    _seed(Session, "9601")
    seen = _props_recorder(monkeypatch, ITEMS)
    r = client.post("/games/9601/props/refresh")
    assert r.status_code == 200, r.text
    assert len(r.json()) == 1
    home, away, sport, kw = seen[0]
    assert (home, away, sport) == ("Kansas City Chiefs", "Baltimore Ravens", "nfl")
    assert isinstance(kw["start_time"], str) and "T" in kw["start_time"]
    assert calls == []


def test_props_snapshot_fetcher_nfl_no_espn(pe, monkeypatch):
    client, Session, games, calls = pe
    _seed(Session, "9602")
    seen = _props_recorder(monkeypatch, ITEMS)
    rows = asyncio.run(main._fetch_game_props_for_snapshot("nfl", "9602"))
    assert len(rows) == 1 and seen[0][0] == "Kansas City Chiefs"
    assert calls == []


def test_snapshot_fetcher_no_key_raises_first(pe, monkeypatch):
    client, Session, games, calls = pe
    monkeypatch.setattr(main.settings, "odds_api_key", "", raising=False)
    with pytest.raises(RuntimeError):
        asyncio.run(main._fetch_game_props_for_snapshot("nfl", "9603"))
    assert calls == []


def test_props_refresh_unknown_game_uses_espn(pe, monkeypatch):
    client, Session, games, calls = pe
    games[("nfl", "9604")] = {"id": "9604", "name": "x", "startTime": None,
                              "homeTeam": {"name": "H"}, "awayTeam": {"name": "A"}}
    _props_recorder(monkeypatch, ITEMS)
    assert client.post("/games/9604/props/refresh").status_code == 200
    assert len(calls) == 1


def test_props_refresh_no_kickoff_uses_espn(pe, monkeypatch):
    client, Session, games, calls = pe
    _seed(Session, "9605", kickoff=False)
    games[("nfl", "9605")] = {"id": "9605", "name": "x", "startTime": None,
                              "homeTeam": {"name": "H"}, "awayTeam": {"name": "A"}}
    _props_recorder(monkeypatch, ITEMS)
    assert client.post("/games/9605/props/refresh").status_code == 200
    assert len(calls) == 1


def test_props_refresh_no_payload_404(pe, monkeypatch):
    client, Session, games, calls = pe
    _seed(Session, "9606")
    _props_recorder(monkeypatch, [])
    r = client.post("/games/9606/props/refresh")
    assert r.status_code == 404 and "Player props not available" in r.text
    assert calls == []


@pytest.mark.parametrize("sport,prefix", [("nba", "/nba"), ("mlb", "/mlb")])
def test_other_sport_props_refresh_unchanged(env, monkeypatch, sport, prefix):
    client, Session, games = env
    calls = []

    async def summary(game_id, **kw):
        calls.append(game_id)
        return {"id": game_id, "homeTeam": {"name": "H"}, "awayTeam": {"name": "A"}, "startTime": None}

    monkeypatch.setattr(main.SPORT_DATA[sport], "get_game_summary", summary)
    _props_recorder(monkeypatch, [{"player_name": "P", "team": "X", "stat_type": "x", "line": 1.5, "price": -110}])
    r = client.post(f"{prefix}/games/g9/props/refresh")
    assert r.status_code == 200, r.text
    assert calls == ["g9"]


# --- SGP leg age (NFL only) ---

def _mk(Session, gid, sport, stat, age, n=2):
    db = Session()
    ids = []
    for i in range(n):
        pr = PlayerProp(game_id=gid, sport=sport, player_id=str(i), player_name=f"Pl{i}",
                        team="X", stat_type=stat, line=1.5 + i, price=-110)
        if age == "null":
            pr.fetched_at = None
        else:
            pr.fetched_at = datetime.utcnow() - age
        db.add(pr)
        db.commit()
        ids.append(pr.id)
    db.close()
    return ids


def _post(client, sport, gid, ids):
    prefix = {"nfl": "", "nba": "/nba", "mlb": "/mlb"}[sport]
    return client.post(f"{prefix}/games/{gid}/sgp", json=_sgp_body(ids))


def test_sgp_nfl_fresh_prop_accepted(env):
    client, Session, games = env
    games[("nfl", "s1")] = _mlb_game("s1")
    ids = _mk(Session, "s1", "nfl", "player_pass_yds", timedelta(hours=7, minutes=59))
    assert _post(client, "nfl", "s1", ids).status_code == 200


def test_sgp_nfl_old_prop_refused(env):
    client, Session, games = env
    games[("nfl", "s2")] = _mlb_game("s2")
    ids = _mk(Session, "s2", "nfl", "player_pass_yds", timedelta(hours=8, minutes=1))
    r = _post(client, "nfl", "s2", ids)
    assert r.status_code == 400
    detail = r.json()["error"]
    assert detail["code"] == "odds_stale" and detail["message"].startswith("Odds are out of date")
    db = Session()
    assert db.query(Prediction).filter(Prediction.game_id == "s2").count() == 0
    db.close()


def test_sgp_nfl_null_fetched_at_not_refused(env):
    client, Session, games = env
    games[("nfl", "s3")] = _mlb_game("s3")
    ids = _mk(Session, "s3", "nfl", "player_pass_yds", "null")
    assert _post(client, "nfl", "s3", ids).status_code == 200


@pytest.mark.parametrize("sport,stat", [("nba", "player_points"), ("mlb", "batter_hits")])
def test_sgp_other_sport_old_prop_not_refused(env, sport, stat):
    client, Session, games = env
    gid = f"s4-{sport}"
    games[(sport, gid)] = _mlb_game(gid)
    ids = _mk(Session, gid, sport, stat, timedelta(hours=30))
    assert _post(client, sport, gid, ids).status_code == 200
