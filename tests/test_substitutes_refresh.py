"""Plan 30-12: NFL odds refresh and advice game read come from nflverse, no ESPN."""
from datetime import datetime, timedelta, timezone

import pytest

import main
import src.core.database as core_db
from src.models import GameOdds, NflverseGame

from tests.test_mlb_picks import _mlb_game, env  # noqa: F401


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
    return client, Session, games, calls


def _seed(Session, espn, kickoff=True):
    db = Session()
    db.add(NflverseGame(
        game_id=f"nflv-{espn}", season=2026, season_type="REG", week=1,
        gameday=datetime(2026, 9, 12), home_team="KC", away_team="BAL", espn=espn,
        kickoff_utc=datetime.now(timezone.utc) + timedelta(hours=3)))
    db.commit()
    db.close()


def _fetch_recorder(monkeypatch, payload):
    seen = []

    async def fake(home, away, sport, **kw):
        seen.append((home, away, sport, kw))
        if isinstance(payload, Exception):
            raise payload
        return payload

    monkeypatch.setattr(main.odds_data, "fetch_game_odds", fake)
    return seen


PAYLOAD = {"home_ml_odds": -170, "away_ml_odds": 150, "spread": -3.5, "total": 46.5}


def test_nfl_refresh_names_from_nflverse(pe, monkeypatch):
    client, Session, games, calls = pe
    _seed(Session, "9501")
    seen = _fetch_recorder(monkeypatch, PAYLOAD)
    r = client.post("/games/9501/odds/refresh")
    assert r.status_code == 200, r.text
    home, away, sport, kw = seen[0]
    assert (home, away, sport) == ("Kansas City Chiefs", "Baltimore Ravens", "nfl")
    assert isinstance(kw["start_time"], str) and kw["start_time"].startswith("20") and "T" in kw["start_time"] and kw["force_refresh"] is True
    assert calls == []


def test_nfl_refresh_then_get_shows_new_row(pe, monkeypatch):
    client, Session, games, calls = pe
    _seed(Session, "9502")
    _fetch_recorder(monkeypatch, PAYLOAD)
    assert client.post("/games/9502/odds/refresh").status_code == 200
    r = client.get("/games/9502/odds")
    assert r.status_code == 200 and r.json()["home_ml_odds"] == -170
    assert r.headers.get("x-live-source") == "db"
    db = Session()
    assert db.query(GameOdds).filter(GameOdds.game_id == "9502", GameOdds.sport == "nfl").count() == 1
    db.close()
    assert calls == []


def test_nfl_refresh_upstream_failure_503(pe, monkeypatch):
    client, Session, games, calls = pe
    _seed(Session, "9503")
    _fetch_recorder(monkeypatch, RuntimeError("down"))
    r = client.post("/games/9503/odds/refresh")
    assert r.status_code == 503 and "Fresh odds temporarily unavailable" in r.text
    _fetch_recorder(monkeypatch, None)
    main.odds_data._forced_refresh_at.clear()  # the next click is a forced fetch again
    r = client.post("/games/9503/odds/refresh")
    assert r.status_code == 404 and "Odds not available" in r.text
    assert calls == []


def test_nfl_refresh_forced_at_most_once_per_15_minutes(pe, monkeypatch):
    """D-30R-1: one forced (paid) fetch per game per 15 minutes; other clicks are not forced
    but still write the stored row."""
    client, Session, games, calls = pe
    _seed(Session, "9506")
    _seed(Session, "9507")
    seen = _fetch_recorder(monkeypatch, PAYLOAD)
    for _ in range(3):
        assert client.post("/games/9506/odds/refresh").status_code == 200
    assert [kw["force_refresh"] for *_, kw in seen] == [True, False, False]
    assert [kw.get("cache_only", False) for *_, kw in seen] == [False, True, True]
    assert client.post("/games/9507/odds/refresh").status_code == 200  # other game: own floor
    assert seen[-1][3]["force_refresh"] is True
    db = Session()
    assert db.query(GameOdds).filter(GameOdds.game_id == "9506", GameOdds.sport == "nfl").count() == 1
    db.close()
    # After the floor passes the next click forces again.
    claimed = main.odds_data._forced_refresh_at[("nfl", "9506")]
    main.odds_data._forced_refresh_at[("nfl", "9506")] = claimed - timedelta(minutes=15, seconds=1)
    assert client.post("/games/9506/odds/refresh").status_code == 200
    assert seen[-1][3]["force_refresh"] is True


def test_nfl_refresh_unknown_game_uses_espn(pe, monkeypatch):
    client, Session, games, calls = pe
    g = _mlb_game("9504")
    g["homeTeam"] = {"abbreviation": "KC", "name": "Kansas City Chiefs"}
    g["awayTeam"] = {"abbreviation": "BAL", "name": "Baltimore Ravens"}
    games[("nfl", "9504")] = g
    seen = _fetch_recorder(monkeypatch, PAYLOAD)
    r = client.post("/games/9504/odds/refresh")
    assert r.status_code == 200, r.text
    assert calls == [("summary", "9504")] and seen[0][0] == "Kansas City Chiefs"


def test_nba_refresh_unchanged(pe, monkeypatch):
    client, Session, games, calls = pe
    seen = []

    async def espn(game_id, sport, **kw):
        seen.append((game_id, sport, kw))
        return {"home_ml_odds": -120, "away_ml_odds": 100, "source": "espn"}

    monkeypatch.setattr(main.odds_data, "fetch_espn_game_odds", espn)
    r = client.post("/nba/games/9505/odds/refresh")
    assert r.status_code == 200, r.text
    assert seen and seen[0][1] == "nba" and seen[0][2].get("force_refresh") is True


def test_nfl_advice_game_from_nflverse(pe, monkeypatch):
    client, Session, games, calls = pe
    _seed(Session, "9506")
    db = Session()
    db.add(GameOdds(game_id="9506", sport="nfl", home_ml_odds=-150, away_ml_odds=130,
                    source="the-odds-api", fetched_at=datetime.utcnow()))
    db.commit()
    db.close()

    async def form(team_id, sport):
        return {}

    monkeypatch.setattr(main, "fetch_team_form", form)
    monkeypatch.setattr(main, "get_advice", lambda payload, base_url, model: "analysis")
    r = client.post("/games/9506/advice", json={"prediction_type": "moneyline", "pick": "KC"})
    assert r.status_code == 200, r.text
    assert calls == []


def _store(Session, gid, fetched_at, ml=-150):
    db = Session()
    db.add(GameOdds(game_id=gid, sport="nfl", home_ml_odds=ml, away_ml_odds=130,
                    source="the_odds_api", fetched_at=fetched_at))
    db.commit()
    db.close()


def _stored(Session, gid):
    db = Session()
    try:
        return db.query(GameOdds).filter(GameOdds.game_id == gid, GameOdds.sport == "nfl").one()
    finally:
        db.close()


def test_stale_tier_payload_never_restamped(pe, monkeypatch):
    """CR-01: a last-known-good (is_stale) payload is not stored, so fetched_at does not move
    and pricing still refuses the old line with odds_stale."""
    import asyncio

    client, Session, games, calls = pe
    _seed(Session, "9510")
    old = datetime.utcnow() - timedelta(hours=10)
    _store(Session, "9510", old)
    _fetch_recorder(monkeypatch, {**PAYLOAD, "is_stale": True, "fetched_at": old.isoformat()})
    db = Session()
    try:
        record = asyncio.run(main._refresh_game_odds("9510", "nfl", db, explicit=False))
        assert record.home_ml_odds == -150
        with pytest.raises(main.HTTPException) as exc:
            asyncio.run(main._refresh_game_odds("9510", "nfl", db, explicit=True))
        assert exc.value.status_code == 503
    finally:
        db.close()
    row = _stored(Session, "9510")
    assert row.fetched_at == old and row.home_ml_odds == -150
    with pytest.raises(main.HTTPException) as exc:
        main._assert_odds_fresh(main._odds_response(row), "nfl")
    assert exc.value.detail["code"] == "odds_stale"


def test_stale_tier_payload_without_stored_row_is_503(pe, monkeypatch):
    import asyncio

    client, Session, games, calls = pe
    _seed(Session, "9511")
    _fetch_recorder(monkeypatch, {**PAYLOAD, "is_stale": True})
    db = Session()
    try:
        with pytest.raises(main.HTTPException) as exc:
            asyncio.run(main._refresh_game_odds("9511", "nfl", db, explicit=False))
        assert exc.value.status_code == 503
    finally:
        db.close()
    db = Session()
    assert db.query(GameOdds).filter(GameOdds.game_id == "9511").count() == 0
    db.close()


def test_refresh_stamps_payload_fetch_time(pe, monkeypatch):
    """CR-01: fetched_at is the payload's real fetch time, not the time of the click."""
    import asyncio

    client, Session, games, calls = pe
    _seed(Session, "9512")
    fetched = datetime.now(timezone.utc) - timedelta(minutes=7)
    _fetch_recorder(monkeypatch, {**PAYLOAD, "fetched_at": fetched.isoformat()})
    db = Session()
    try:
        asyncio.run(main._refresh_game_odds("9512", "nfl", db, explicit=False))
    finally:
        db.close()
    assert _stored(Session, "9512").fetched_at == fetched.replace(tzinfo=None)


def test_nfl_refresh_unclaimed_click_without_cache_keeps_stored_row(pe, monkeypatch):
    """WR-01: inside the 15-minute floor a click makes no Odds API request; with no fresh cache
    hit it returns the stored row unchanged (429 when there is no stored row)."""
    client, Session, games, calls = pe
    _seed(Session, "9513")
    _seed(Session, "9514")
    old = datetime.utcnow() - timedelta(hours=1)
    _store(Session, "9513", old, ml=-111)
    assert main.odds_data.claim_forced_refresh("nfl", "9513")
    assert main.odds_data.claim_forced_refresh("nfl", "9514")
    seen = _fetch_recorder(monkeypatch, None)
    r = client.post("/games/9513/odds/refresh")
    assert r.status_code == 200, r.text
    assert r.json()["home_ml_odds"] == -111
    assert _stored(Session, "9513").fetched_at == old
    r = client.post("/games/9514/odds/refresh")
    assert r.status_code == 429
    assert len(seen) == 2
    assert all(kw.get("cache_only") is True and kw["force_refresh"] is False for *_, kw in seen)
