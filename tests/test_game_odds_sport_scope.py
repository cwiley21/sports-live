"""game_odds rows are scoped by (game_id, sport): a colliding id in another sport never overwrites."""
import asyncio

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

import main
from src.models import GameOdds

from tests.test_mlb_picks import _mlb_game, env  # noqa: F401
from tests._pgdb import pg_engine


def _refresh(Session, sport, gid, payload, monkeypatch):
    async def fake_fetch(*a, **k):
        return payload

    monkeypatch.setattr(main.odds_data, "fetch_game_odds", fake_fetch)
    db = Session()
    try:
        record = asyncio.run(main._refresh_game_odds(gid, sport, db))
        return record.id, record.sport
    finally:
        db.close()


def test_refresh_does_not_overwrite_other_sports_row_with_same_game_id(env, monkeypatch):
    client, Session, games = env
    games[("nfl", "77")] = _mlb_game("77")
    games[("nba", "77")] = _mlb_game("77")
    nfl_id, nfl_sport = _refresh(Session, "nfl", "77", {
        "spread": -3.0, "spread_odds": -110, "spread_away_odds": -105, "total": 44.5, "source": "x"}, monkeypatch)
    nba_id, nba_sport = _refresh(Session, "nba", "77", {
        "spread": -7.5, "spread_odds": -108, "spread_away_odds": -112, "total": 220.5, "source": "y"}, monkeypatch)
    assert (nfl_sport, nba_sport) == ("nfl", "nba") and nfl_id != nba_id
    db = Session()
    rows = {r.sport: r for r in db.query(GameOdds).filter(GameOdds.game_id == "77")}
    assert rows["nfl"].spread == -3.0 and rows["nfl"].total == 44.5
    assert rows["nfl"].spread_away_odds == -105
    assert rows["nba"].spread == -7.5 and rows["nba"].total == 220.5
    db.close()
    # a second refresh of the same sport updates its own row in place
    again_id, _ = _refresh(Session, "nfl", "77", {"spread": -2.5, "total": 45.0, "source": "x"}, monkeypatch)
    assert again_id == nfl_id


def test_baseline_unique_game_id_index_is_scoped_by_sport():
    """The baseline allows cross-sport IDs and rejects duplicate sport/ID pairs."""
    eng = pg_engine()
    with eng.begin() as conn:
        conn.execute(text("INSERT INTO game_odds (game_id, sport, spread) VALUES ('77', 'nfl', -3)"))
        conn.execute(text("INSERT INTO game_odds (game_id, sport, spread) VALUES ('77', 'nba', -7.5)"))
        assert conn.execute(text("SELECT COUNT(*) FROM game_odds")).scalar() == 2
        with pytest.raises(IntegrityError):
            with conn.begin_nested():
                conn.execute(text("INSERT INTO game_odds (game_id, sport, spread) VALUES ('77', 'nba', 1)"))
        assert conn.execute(text("SELECT COUNT(*) FROM game_odds")).scalar() == 2
