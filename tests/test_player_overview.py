"""Overview query, bio parsing/refresh, baseline schema and endpoint (no network)."""
import asyncio
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

import main
from src.api import players as players_api
from src.core.database import get_db
from src.core.migrations import upgrade_to_head
from tests._pgdb import pg_engine
from src.data import player_queries as pq
from src.ingest.rosters import parse_athlete_bio, refresh_player_bio
from src.models import Player
from tests.test_player_queries import add_line, db, mk_game, seed  # noqa: F401  (db fixture)

CANNED = {
    "athlete": {
        "dateOfBirth": "1999-02-28T08:00Z",
        "height": 79,
        "weight": 230,
        "college": {"name": "Real Madrid U"},
        "birthPlace": {"city": "Ljubljana", "country": "Slovenia"},
        "draft": {"year": 2018, "round": 1, "selection": 3},
        "experience": {"years": 7},
    }
}
H79 = "6'7\""


def test_overview_highs_exclude_preseason_and_differ_by_scope(db):
    seed(db, True)
    ov = pq.get_player_overview(db, "nba", "1", current_season=2025)
    assert ov["default_season"] == 2025
    # preseason (99) and playoff (40) rows are excluded
    assert ov["highs"]["career"]["pts"]["value"] == 27
    assert ov["highs"]["season"]["pts"]["value"] == 27
    assert ov["highs"]["career"]["min"]["value"] == 30.0
    ov24 = pq.get_player_overview(db, "nba", "1", current_season=2024)
    assert ov24["highs"]["season"]["pts"]["value"] == 10
    assert ov24["highs"]["career"]["pts"]["value"] == 27


def test_trends_last_10_chronological_with_avg(db):
    seed(db, True)
    ov = pq.get_player_overview(db, "nba", "1", current_season=2025)
    pts = next(s for s in ov["trends"]["stats"] if s["key"] == "pts")
    vals = [p["value"] for p in pts["points"]]
    assert vals == list(range(20, 28))  # 8 regular games, DNP excluded, oldest first
    assert pts["season_avg"] == pytest.approx(sum(vals) / 8)
    dates = [p["date"] for p in pts["points"]]
    assert dates == sorted(dates)


def test_trends_cap_at_ten(db):
    seed(db, True)
    luka = pq._find_player(db, "nba", "1")
    for i in range(5):
        g = mk_game(db, "nba", 2025, 2, 100 + i, "1", "2", 100, 90)
        add_line(db, luka, g, "1", min=30.0, pts=50 + i)
    db.commit()
    ov = pq.get_player_overview(db, "nba", "1", current_season=2025)
    pts = next(s for s in ov["trends"]["stats"] if s["key"] == "pts")
    assert len(pts["points"]) == 10 and pts["points"][-1]["value"] == 54


def test_comparison_and_sections(db):
    seed(db, True)
    ov = pq.get_player_overview(db, "nba", "1", current_season=2025)
    pts = next(c for c in ov["comparison"] if c["key"] == "pts")
    assert pts["season_avg"] == pytest.approx(23.5)
    assert pts["career_avg"] == pytest.approx((sum(range(20, 28)) + 20) / 10)
    assert ov["injury"]["injury_status"] == "Questionable"
    assert len(ov["last_5"]) == 5 and all(r["season_type"] != 1 for r in ov["last_5"])
    assert set(ov["splits"]) == {"last_5", "last_10", "home", "away"}
    assert ov["splits"]["last_5"]["games"] == 5
    assert {o["abbr"] for o in ov["available_opponents"]} == {"T2", "T3"}


def test_bio_formatting_and_null_bio(db):
    p = seed(db, True)
    ov = pq.get_player_overview(db, "nba", "1", current_season=2025, today=date(2026, 3, 1))
    assert ov["bio"]["age"] is None and ov["bio"]["height_display"] is None
    assert ov["bio"]["draft"] is None
    p.birth_date, p.height_in, p.weight_lb = date(1999, 2, 28), 79, 230
    p.draft_year, p.draft_round, p.draft_pick, p.experience_years = 2018, 1, 3, 7
    db.commit()
    bio = pq.get_player_overview(db, "nba", "1", current_season=2025, today=date(2026, 2, 27))["bio"]
    assert bio["age"] == 26  # birthday not yet reached
    on_bday = pq.get_player_overview(db, "nba", "1", current_season=2025, today=date(2026, 2, 28))
    assert on_bday["bio"]["age"] == 27
    assert bio["height_display"] == H79 and bio["draft"] == {"year": 2018, "round": 1, "pick": 3}
    assert bio["years_pro"] == 7


def test_overview_nfl_and_missing(db):
    seed(db, True)
    ov = pq.get_player_overview(db, "nfl", "9", current_season=2025)
    assert ov["keys"][:2] == ["pass_cmp", "pass_att"]
    assert ov["highs"]["career"]["pass_yds"]["value"] == 255
    assert pq.get_player_overview(db, "nba", "nope") is None


def test_baseline_has_bio_columns_idempotently():
    eng = pg_engine()
    def columns():
        with eng.connect() as c:
            return set(c.execute(text("SELECT column_name FROM information_schema.columns "
                                      "WHERE table_schema='public' AND table_name='players'")).scalars())
    cols = columns()
    assert {"birth_date", "height_in", "weight_lb", "college", "birth_place", "draft_year",
            "draft_round", "draft_pick", "bio_fetched_at"} <= cols
    upgrade_to_head(eng.url)
    assert columns() == cols


def test_parse_athlete_bio():
    b = parse_athlete_bio(CANNED)
    assert b["birth_date"] == date(1999, 2, 28) and b["height_in"] == 79 and b["weight_lb"] == 230
    assert b["college"] == "Real Madrid U" and b["birth_place"] == "Ljubljana, Slovenia"
    assert (b["draft_year"], b["draft_round"], b["draft_pick"], b["experience_years"]) == (2018, 1, 3, 7)
    assert all(v is None for v in parse_athlete_bio({}).values())
    assert all(v is None for v in parse_athlete_bio(None).values())


class FakeClient:
    def __init__(self, payload=None, exc=None):
        self.payload, self.exc = payload, exc

    async def get_athlete(self, sport, espn_id):
        if self.exc:
            raise self.exc
        return self.payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return None


def test_refresh_player_bio_success_and_failure(db):
    p = seed(db, False)
    assert asyncio.run(refresh_player_bio(db, FakeClient(CANNED), p)) is True
    assert p.college == "Real Madrid U" and p.bio_fetched_at is not None

    q = db.query(Player).filter_by(espn_id="2", sport="nba").one()
    assert asyncio.run(refresh_player_bio(db, FakeClient(exc=RuntimeError("boom")), q)) is False
    assert q.bio_fetched_at is None


@pytest.fixture()
def client():
    eng = pg_engine()
    Session = sessionmaker(bind=eng)
    s = Session()
    seed(s)
    s.close()

    def override():
        d = Session()
        try:
            yield d
        finally:
            d.close()

    main.app.dependency_overrides[get_db] = override
    yield TestClient(main.app)
    main.app.dependency_overrides.pop(get_db, None)


def test_overview_endpoint_ok_fetches_bio_lazily(client, monkeypatch):
    monkeypatch.setattr(players_api, "_bio_client", lambda: FakeClient(CANNED))
    r = client.get("/players/nba/1/overview")
    assert r.status_code == 200
    body = r.json()
    assert body["bio"]["college"] == "Real Madrid U" and body["bio"]["height_display"] == H79
    assert body["trends"]["stats"] and body["highs"]["career"]["pts"]["value"] == 27
    assert body["splits"]["last_5"]["games"] == 5


def test_overview_endpoint_bio_failure_still_200(client, monkeypatch):
    monkeypatch.setattr(players_api, "_bio_client", lambda: FakeClient(exc=RuntimeError("down")))
    r = client.get("/players/nba/1/overview")
    assert r.status_code == 200 and r.json()["bio"]["college"] is None


def test_overview_endpoint_404(client, monkeypatch):
    monkeypatch.setattr(players_api, "_bio_client", lambda: FakeClient(CANNED))
    assert client.get("/players/nba/zzz/overview").status_code == 404
