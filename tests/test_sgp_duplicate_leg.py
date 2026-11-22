from datetime import datetime, timedelta

from src.models import Prediction, PlayerProp

from tests.test_mlb_picks import _mlb_game, _sgp_body, env  # noqa: F401


def _prop(Session, gid, name, stat, line, fetched_at=None):
    db = Session()
    pr = PlayerProp(game_id=gid, sport="nba", player_id=name, player_name=name,
                    team="X", stat_type=stat, line=line, price=-110)
    if fetched_at is not None:
        pr.fetched_at = fetched_at
    db.add(pr)
    db.commit()
    pid = pr.id
    db.close()
    return pid


def test_duplicate_player_stat_rejected(env):
    client, Session, games = env
    games[("nba", "d1")] = _mlb_game("d1")
    a = _prop(Session, "d1", "Ann", "player_points", 20.5)
    b = _prop(Session, "d1", "Ann", "player_points", 22.5)
    _prop(Session, "d1", "Bob", "player_points", 10.5)
    r = client.post("/nba/games/d1/sgp", json=_sgp_body([a, b]))
    assert r.status_code == 400
    assert "one leg per player" in r.json()["error"]
    db = Session()
    assert db.query(Prediction).count() == 0
    db.close()


def test_same_player_different_stat_ok(env):
    client, Session, games = env
    games[("nba", "d2")] = _mlb_game("d2")
    a = _prop(Session, "d2", "Ann", "player_points", 20.5)
    b = _prop(Session, "d2", "Ann", "player_rebounds", 6.5)
    r = client.post("/nba/games/d2/sgp", json=_sgp_body([a, b]))
    assert r.status_code == 200, r.text


def test_props_get_returns_current_line_only(env):
    client, Session, games = env
    now = datetime.utcnow()
    _prop(Session, "d3", "Ann", "player_points", 20.5, now - timedelta(hours=2))
    new = _prop(Session, "d3", "Ann", "player_points", 22.5, now)
    r = client.get("/nba/games/d3/props")
    assert r.status_code == 200, r.text
    rows = r.json()
    assert len(rows) == 1
    assert rows[0]["id"] == new
    db = Session()
    assert db.query(PlayerProp).count() == 2
    db.close()
