import pytest

import main
from src.core import sgp
from src.models import Prediction, PlayerProp, SGPPick

from tests.test_mlb_picks import _mlb_game, _sgp_body, env  # noqa: F401

SPORTS = [("nfl", "", "player_pass_yds"), ("nba", "/nba", "player_points"), ("mlb", "/mlb", "batter_hits")]


def _mk(Session, gid, sport, stat, n=2, line=1.5):
    db = Session()
    ids = []
    for i in range(n):
        pr = PlayerProp(game_id=gid, sport=sport, player_id=str(i), player_name=f"Pl{i}",
                        team="X", stat_type=stat, line=line + i, price=-110)
        db.add(pr)
        db.commit()
        ids.append(pr.id)
    db.close()
    return ids


@pytest.mark.parametrize("sport,prefix,stat", SPORTS)
def test_snapshot_and_version(env, sport, prefix, stat):
    client, Session, games = env
    gid = f"c-{sport}"
    games[(sport, gid)] = _mlb_game(gid)
    ids = _mk(Session, gid, sport, stat, n=3)
    r = client.post(f"{prefix}/games/{gid}/sgp", json=_sgp_body(ids))
    assert r.status_code == 200, r.text
    db = Session()
    pred = db.query(Prediction).filter(Prediction.sport == sport, Prediction.prediction_type == "sgp").one()
    assert pred.scoring_version == 2
    assert pred.payout_multiplier == round(sgp.all_hit_profit_multiplier("power", 3), 4)
    legs = db.query(SGPPick).filter(SGPPick.prediction_id == pred.id).all()
    assert len(legs) == 3
    for leg in legs:
        prop = db.get(PlayerProp, leg.player_prop_id)
        assert leg.stat_type == stat and leg.line == prop.line
        assert leg.player_name == prop.player_name and leg.leg_status == "pending"
    db.close()


@pytest.mark.parametrize("sport,prefix,stat", [("nba", "/nba", "player_first_basket"),
                                              ("mlb", "/mlb", "batter_doubles")])
def test_unsupported_market_blocked(env, sport, prefix, stat):
    client, Session, games = env
    gid = f"u-{sport}"
    games[(sport, gid)] = _mlb_game(gid)
    ids = _mk(Session, gid, sport, stat)
    r = client.post(f"{prefix}/games/{gid}/sgp", json=_sgp_body(ids))
    assert r.status_code == 400 and "not available for SGP" in r.text


def test_validation(env):
    client, Session, games = env
    games[("mlb", "v1")] = _mlb_game("v1")
    ids = _mk(Session, "v1", "mlb", "batter_hits", n=2)
    body = _sgp_body(ids)
    body["picks"][0]["pick"] = "over"
    assert client.post("/mlb/games/v1/sgp", json=body).status_code == 422
    assert client.post("/mlb/games/v1/sgp", json=_sgp_body([ids[0], ids[0]])).status_code == 400
    flex = _sgp_body(ids)
    flex["play_type"] = "flex"
    assert client.post("/mlb/games/v1/sgp", json=flex).status_code == 400
    bad = _sgp_body(ids)
    bad["play_type"] = "other"
    assert client.post("/mlb/games/v1/sgp", json=bad).status_code == 400


def test_payout_tables_route(env):
    client, _, _ = env
    r = client.get("/sgp/payout-tables")
    assert r.status_code == 200 and r.json() == sgp.payout_tables_json()


@pytest.mark.parametrize("sport,prefix,good", [("nfl", "", "player_pass_yds"),
                                              ("nba", "/nba", "player_points"),
                                              ("mlb", "/mlb", "batter_hits")])
def test_sgp_supported_on_every_props_route(env, monkeypatch, sport, prefix, good):
    client, Session, games = env
    gid = f"s-{sport}"
    bad = "player_first_basket"
    _mk(Session, gid, sport, good, n=1)
    _mk(Session, gid, sport, bad, n=1)

    def check(resp):
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data and all(isinstance(i["sgp_supported"], bool) for i in data)
        return {i["stat_type"]: i["sgp_supported"] for i in data}

    by = check(client.get(f"{prefix}/games/{gid}/props"))
    assert by[good] is True and by[bad] is False
    check(client.get(f"{prefix}/props"))

    src = main.SPORT_DATA[sport]

    async def summary(game_id, **kw):
        return {"id": game_id, "homeTeam": {"name": "H"}, "awayTeam": {"name": "A"}, "startTime": None}

    async def board(**kw):
        return {"games": [{"id": gid, "homeTeam": {"name": "H"}, "awayTeam": {"name": "A"}, "startTime": None}]}

    async def one(*a, **kw):
        return [{"player_name": "Zed", "team": "X", "stat_type": good, "line": 2.5, "price": -110},
                {"player_name": "Yan", "team": "X", "stat_type": bad, "line": 3.5, "price": -110}]

    async def allp(*a, **kw):
        return [dict(i, home_team="H", away_team="A") for i in await one()]

    monkeypatch.setattr(src, "get_game_summary", summary)
    monkeypatch.setattr(src, "get_scoreboard", board)
    monkeypatch.setattr(main.odds_data, "fetch_player_props", one)
    monkeypatch.setattr(main.odds_data, "fetch_all_player_props", allp)
    by = check(client.post(f"{prefix}/games/{gid}/props/refresh"))
    assert by[good] is True and by[bad] is False
    by = check(client.post(f"{prefix}/props/refresh"))
    assert by[good] is True and by[bad] is False
    body = [{"player_id": "1", "player_name": "Q", "team": "X", "stat_type": good, "line": 1.5}]
    by = check(client.post(f"{prefix}/games/{gid}/props", json=body))
    assert by[good] is True
