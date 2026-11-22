from datetime import datetime

import main
from src.models import PlayerProp, SGPPick, Prediction

from tests.test_mlb_picks import _mlb_game, _sgp_body, env  # noqa: F401


def _refresh_payload(monkeypatch, items):
    src = main.SPORT_DATA["mlb"]

    async def summary(game_id, **kw):
        return {"id": game_id, "homeTeam": {"name": "H"}, "awayTeam": {"name": "A"}, "startTime": None}

    async def one(*a, **kw):
        return items

    monkeypatch.setattr(src, "get_game_summary", summary)
    monkeypatch.setattr(main.odds_data, "fetch_player_props", one)


def _item(name, line, price=-110, stat="batter_hits"):
    return {"player_name": name, "team": "X", "stat_type": stat, "line": line, "price": price}


def _seed(Session, specs):
    db = Session()
    ids = []
    for name, line in specs:
        pr = PlayerProp(game_id="g1", sport="mlb", player_id=name, player_name=name, team="X",
                        stat_type="batter_hits", line=line, price=-110)
        db.add(pr)
        db.commit()
        ids.append(pr.id)
    db.close()
    return ids


def test_refresh_with_referenced_props(env, monkeypatch):
    client, Session, games = env
    games[("mlb", "g1")] = _mlb_game("g1")
    a, b, _stale = _seed(Session, [("A", 1.5), ("B", 2.5), ("Stale", 0.5)])
    r = client.post("/mlb/games/g1/sgp", json=_sgp_body([a, b]))
    assert r.status_code == 200, r.text
    _refresh_payload(monkeypatch, [_item("A", 1.5, price=-150), _item("B", 4.5), _item("New", 0.5)])
    r = client.post("/mlb/games/g1/props/refresh")
    assert r.status_code == 200, r.text
    db = Session()
    rows = {p.id: p for p in db.query(PlayerProp).all()}
    assert a in rows and b in rows
    assert "Stale" not in {p.player_name for p in rows.values()}
    assert rows[a].price == -150
    assert rows[b].line == 2.5  # referenced row frozen when the line moved
    legs = {leg.player_prop_id: leg for leg in db.query(SGPPick).all()}
    assert legs[a].line == 1.5 and legs[b].line == 2.5
    names = sorted((p.player_name, p.line) for p in rows.values())
    assert ("New", 0.5) in names and ("B", 4.5) in names
    assert sum(1 for p in rows.values() if p.player_name == "A") == 1
    db.close()


def test_legacy_leg_line_stays_frozen(env, monkeypatch):
    client, Session, games = env
    (pid,) = _seed(Session, [("Legacy", 27.5)])
    db = Session()
    old = datetime(2020, 1, 1)
    db.get(PlayerProp, pid).fetched_at = old
    pred = Prediction(game_id="g1", sport="mlb", prediction_type="sgp", pick="SGP", game_name="G",
                      confidence=1.0, play_type="power", wager_amount=10)
    db.add(pred)
    db.commit()
    db.add(SGPPick(prediction_id=pred.id, player_prop_id=pid, pick="more"))  # NULL snapshots
    db.commit()
    db.close()
    _refresh_payload(monkeypatch, [_item("Legacy", 27.5, price=-200), _item("Legacy", 29.5, price=-300)])
    assert client.post("/mlb/games/g1/props/refresh").status_code == 200
    db = Session()
    row = db.get(PlayerProp, pid)
    assert row.line == 27.5 and row.price == -200 and row.fetched_at > old
    db.close()
    # Only a new line in the feed: referenced row left untouched
    _refresh_payload(monkeypatch, [_item("Legacy", 29.5, price=-300)])
    assert client.post("/mlb/games/g1/props/refresh").status_code == 200
    db = Session()
    assert db.get(PlayerProp, pid).line == 27.5
    db.close()
