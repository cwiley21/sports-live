"""nfl_summary: a DB-built GameDetail body."""
from datetime import datetime, timezone

import pytest

from main import GameDetail
from src.data import db_substitutes as sub
from src.models import GameOdds, NflverseGame

NOW = datetime(2024, 10, 1, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def lab_db(pg_session):
    try:
        yield pg_session
    finally:
        pg_session.rollback()


def _g(game_id, week, home, away, scores=None, *, espn=None, stadium=None, kickoff=None, st="REG"):
    return NflverseGame(
        game_id=game_id, season=2024, season_type=st, week=week, gameday=datetime(2024, 9, min(week, 28)),
        home_team=home, away_team=away, espn=espn, stadium_id=stadium, kickoff_utc=kickoff,
        home_score=None if scores is None else scores[0], away_score=None if scores is None else scores[1])


def _seed(db):
    db.add_all([
        _g("g1", 1, "KC", "BAL", (27, 20), espn="401"),
        _g("g2", 2, "KC", "CIN", (24, 10), espn="402", stadium="KAN00",
           kickoff=datetime(2024, 9, 15, 17, 0, tzinfo=timezone.utc)),
        _g("g3", 3, "KC", "ATL", None, espn="403", stadium="KAN00",
           kickoff=datetime(2024, 9, 22, 17, 0, tzinfo=timezone.utc)),
        _g("g4", 4, "XXX", "KC", None, espn="404", kickoff=datetime(2030, 1, 1, tzinfo=timezone.utc)),
        _g("g5", 19, "KC", "BUF", (1, 0), espn="405", st="POST"),
        _g("g6", 6, None, "KC", None, espn="406"),
    ])
    db.add(GameOdds(game_id="403", sport="nfl", spread=-3.5, total=47.5, source="seed",
                    fetched_at=datetime(2024, 9, 20)))
    db.add(GameOdds(game_id="402", sport="nfl", spread=0.0, total=None, source="seed"))
    db.commit()


def test_final_game(lab_db):
    _seed(lab_db)
    body = sub.nfl_summary(lab_db, "402", NOW)
    GameDetail.model_validate(body)
    assert body["status"] == {"state": "post", "detail": "Final", "description": "Final", "period": 4, "clock": "0:00"}
    assert body["homeTeam"]["score"] == 24 and body["awayTeam"]["score"] == 10
    assert body["homeTeam"]["record"] == "1-0" and body["awayTeam"]["record"] == "0-0"
    assert body["name"].endswith(" at " + body["homeTeam"]["name"])
    assert body["shortName"] == "CIN @ KC"
    assert body["venue"] == "GEHA Field at Arrowhead Stadium"
    assert body["odds"]["details"] == "EVEN"
    assert body["lastFive"]["home"][0]["opponent"] == "BAL"
    assert sub.is_final_summary(body)
    assert body["seasonType"] == 2


def test_pregame_with_odds(lab_db):
    _seed(lab_db)
    body = sub.nfl_summary(lab_db, "403", datetime(2024, 9, 21, tzinfo=timezone.utc))
    GameDetail.model_validate(body)
    assert body["status"]["state"] == "pre" and body["status"]["detail"] == "Scheduled"
    assert body["homeTeam"]["score"] == 0 and body["awayTeam"]["score"] == 0
    assert body["odds"] == {"details": "KC -3.5", "overUnder": 47.5, "spread": -3.5, "provider": "seed"}
    assert body["drives"] == [] and body["leaders"] == [] and body["scoringPlays"] == []
    assert body["injuries"] is None and body["seasonSeries"] is None and body["teamStats"] is None
    assert body["startTime"] == "2024-09-22T17:00:00+00:00"
    assert body["homeTeam"]["record"] == "2-0"
    assert not sub.is_final_summary(body)


def test_kickoff_passed(lab_db):
    _seed(lab_db)
    body = sub.nfl_summary(lab_db, "403", NOW)
    assert body["status"]["detail"] == "Kickoff passed, final score pending"
    GameDetail.model_validate(body)


def test_unknown_team_and_no_stadium_no_odds(lab_db):
    _seed(lab_db)
    body = sub.nfl_summary(lab_db, "404", NOW)
    GameDetail.model_validate(body)
    assert body["homeTeam"]["id"] is None and body["homeTeam"]["abbreviation"] == "XXX"
    assert body["homeTeam"]["name"] == "XXX"
    assert body["venue"] is None and body["odds"] is None


def test_postseason_type(lab_db):
    _seed(lab_db)
    assert sub.nfl_summary(lab_db, "405", NOW)["seasonType"] == 3


def test_none_for_unknown_or_null_team(lab_db):
    _seed(lab_db)
    assert sub.nfl_summary(lab_db, "nope", NOW) is None
    assert sub.nfl_summary(lab_db, "406", NOW) is None


def test_summary_route_db_when_espn_403(lab_db):
    """Gateway-level: a known game is served from the DB and ESPN is never touched."""
    import asyncio
    from src.data import live_gateway
    _seed(lab_db)
    lab_db.commit()
    calls = []

    async def rec(*a, **k):
        calls.append(1)
        raise AssertionError("ESPN called")

    gw = live_gateway.LiveGateway
    orig = gw._run
    gw._run = rec
    import src.core.database as database
    from sqlalchemy.orm import sessionmaker
    orig_sl = database.SessionLocal
    database.SessionLocal = sessionmaker(bind=lab_db.get_bind())
    try:
        res = asyncio.run(live_gateway.for_sport("nfl").summary("402"))
    finally:
        gw._run = orig
        database.SessionLocal = orig_sl
    assert res.source == "db" and res.freshness == "fresh" and calls == []


def test_relocated_codes_resolve_team_objects(lab_db):
    """WR-02: a 2017 OAK home game (and SD/STL) render with the current team's id and name."""
    lab_db.add_all([
        _g("r1", 1, "OAK", "SD", (26, 16), espn="501"),
        _g("r2", 2, "STL", "KC", (10, 20), espn="502"),
    ])
    lab_db.commit()
    body = sub.nfl_summary(lab_db, "501", NOW)
    GameDetail.model_validate(body)
    assert body["homeTeam"]["id"] == "13" and body["homeTeam"]["abbreviation"] == "LV"
    assert body["homeTeam"]["logo"]
    assert body["awayTeam"]["id"] == "24" and body["awayTeam"]["abbreviation"] == "LAC"
    body = sub.nfl_summary(lab_db, "502", NOW)
    assert body["homeTeam"]["id"] == "14" and body["homeTeam"]["abbreviation"] == "LAR"
