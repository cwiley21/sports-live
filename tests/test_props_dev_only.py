"""POST .../props replaces the lines SGP picks snapshot, so it only works in development."""

from tests._pgdb import pg_engine
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

import main
from src.config import settings
from src.core.database import get_db
from src.models import PlayerProp

ROUTES = [("nfl", "/games/g1/props"), ("nba", "/nba/games/g1/props"), ("mlb", "/mlb/games/g1/props")]
BODY = [{"player_id": "1", "player_name": "Cheat", "team": "X", "stat_type": "batter_hits", "line": 0.5}]


@pytest.fixture
def env():
    engine = pg_engine()

    Session = sessionmaker(bind=engine, expire_on_commit=False)

    def _get_db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    db = Session()
    for sport in ("nfl", "nba", "mlb"):
        db.add(PlayerProp(game_id="g1", sport=sport, player_id="9", player_name="Real", team="X",
                          stat_type="batter_hits", line=2.5))
    db.commit()
    main.app.dependency_overrides[get_db] = _get_db
    yield db, TestClient(main.app)
    main.app.dependency_overrides.pop(get_db, None)
    db.close()


@pytest.mark.parametrize("environment", ["production", "staging"])
@pytest.mark.parametrize("sport,path", ROUTES)
def test_upsert_is_403_outside_development_and_changes_nothing(env, monkeypatch, sport, path, environment):
    db, client = env
    monkeypatch.setattr(settings, "environment", environment)
    r = client.post(path, json=BODY)
    assert r.status_code == 403
    rows = db.query(PlayerProp).filter(PlayerProp.sport == sport).all()
    assert [(p.player_name, p.line) for p in rows] == [("Real", 2.5)]


@pytest.mark.parametrize("sport,path", ROUTES)
def test_upsert_still_works_in_development(env, sport, path):
    db, client = env
    r = client.post(path, json=BODY)
    assert r.status_code == 200, r.text
    rows = db.query(PlayerProp).filter(PlayerProp.sport == sport).all()
    assert [(p.player_name, p.line) for p in rows] == [("Cheat", 0.5)]


@pytest.mark.parametrize("sport,path", ROUTES)
def test_reading_props_is_unaffected_in_production(env, monkeypatch, sport, path):
    _, client = env
    monkeypatch.setattr(settings, "environment", "production")
    r = client.get(path)
    assert r.status_code == 200
    assert [p["player_name"] for p in r.json()] == ["Real"]
